"""End-to-end verification of a static civic portal before it is published.

:func:`check_portal_publish` takes the files of a static portal build -- a
mapping of file name to text (or UTF-8 bytes) -- and checks every file before
it goes live.  The file extension decides which checks run:

* ``.html`` / ``.htm`` (``html``) -- **HTML escaping**: no raw ``<`` or ``&``
  in text or attributes, no unknown entities, balanced elements (an injected
  tag shows up as unclosed or stray), no active content (``script``,
  ``iframe``, ``object``, ``embed``, ``on*`` handlers, ``javascript:`` URLs)
  and a ``<!DOCTYPE html>`` declaration;
* ``.rss`` / ``.atom`` / ``.xml`` (``feed``) -- **RSS 2.0 / Atom 1.0**:
  well-formed XML without a DOCTYPE, the required channel/feed and item/entry
  elements, unique item ids and valid RFC 822 / RFC 3339 dates;
* ``.ics`` (``ics``) -- **RFC 5545 iCalendar**: CRLF line endings, lines of at
  most 75 octets, well-formed content lines, balanced ``BEGIN``/``END``
  components, ``VERSION:2.0`` and ``PRODID``, ``VEVENT`` components with a
  unique ``UID``, a UTC ``DTSTAMP`` and a valid ``DTSTART``, and correctly
  escaped TEXT values;
* ``.json`` (``search_index``) -- **search index integrity** for indexes built
  by :func:`~subnet_contracts.sunlight.citizen_search_index.build_search_index`:
  version, document refs, sorted terms and in-range postings.  When
  ``records`` are given, the published index must equal the index rebuilt from
  them;
* ``.txt`` (``text``) -- plain text, checked for neutrality only.

Every file is also checked for **record-only neutrality**: the visible text
must not contain editorial or advocacy language (:data:`EDITORIAL_TERMS`).
The portal publishes what the records say and nothing more, so a term is
allowed only when it occurs in the text of the supplied ``records`` (it is
then a quotation of the record).

The result is a JSON-compatible report; ``ok`` is ``True`` only when there
are no findings.  Files are checked in name order, so the same input always
yields the same report.  Only the Python standard library is used.
"""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any

from subnet_contracts.sunlight.citizen_search_index import (
    DOCUMENT_KINDS,
    INDEX_VERSION,
    build_search_index,
)

__all__ = [
    "ARTIFACT_KINDS",
    "EDITORIAL_TERMS",
    "REQUIRED_KINDS",
    "check_portal_publish",
]

ARTIFACT_KINDS = ("html", "feed", "ics", "search_index", "text")
REQUIRED_KINDS = ("html", "feed", "ics", "search_index")

EDITORIAL_TERMS = (
    "absurd",
    "boondoggle",
    "call your",
    "corrupt",
    "corruption",
    "disgrace",
    "disgraceful",
    "fight back",
    "outrage",
    "outrageous",
    "rammed through",
    "ridiculous",
    "sabotage",
    "scandal",
    "scandalous",
    "secretly",
    "shameful",
    "shocking",
    "sneaky",
    "speak out",
    "stand up",
    "take action",
    "terrible",
    "vote no",
    "vote yes",
    "wasteful",
    "we urge",
    "you should",
)

_EXTENSION_KINDS = {
    "html": "html",
    "htm": "html",
    "rss": "feed",
    "atom": "feed",
    "xml": "feed",
    "ics": "ics",
    "json": "search_index",
    "txt": "text",
}

_EDITORIAL = re.compile(
    r"\b(?:" + "|".join(re.escape(term).replace(r"\ ", r"\s+") for term in EDITORIAL_TERMS) + r")\b",
    re.IGNORECASE,
)
_SPACE = re.compile(r"\s+")


class _Report:
    def __init__(self, artifact: str, check: str) -> None:
        self.artifact = artifact
        self.check = check
        self.findings: list[dict[str, str]] = []

    def add(self, code: str, message: str) -> None:
        self.findings.append(
            {"artifact": self.artifact, "check": self.check, "code": code, "message": message}
        )


# --------------------------------------------------------------------------- HTML

_VOID_ELEMENTS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
_ACTIVE_ELEMENTS = frozenset({"applet", "embed", "frame", "frameset", "iframe", "object", "script"})
_RAW_TEXT_ELEMENTS = frozenset({"script", "style"})
_URL_ATTRIBUTES = frozenset({"action", "formaction", "href", "src"})
_RAW_AMPERSAND = re.compile(r"&(?!#[0-9]+;|#[xX][0-9a-fA-F]+;|[A-Za-z][A-Za-z0-9]*;)")
_URL_NOISE = re.compile(r"[\x00-\x20]+")


class _HtmlAudit(HTMLParser):
    def __init__(self, report: _Report) -> None:
        super().__init__(convert_charrefs=False)
        self.report = report
        self.open: list[tuple[str, int]] = []
        self.text: list[str] = []
        self.has_doctype = False

    def _line(self) -> int:
        return self.getpos()[0]

    def _check_tag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _ACTIVE_ELEMENTS:
            self.report.add("active_content", f"line {self._line()}: <{tag}> element")
        for name, value in attrs:
            if name.startswith("on"):
                self.report.add("active_content", f"line {self._line()}: {name} handler on <{tag}>")
            elif name in _URL_ATTRIBUTES and value is not None:
                if _URL_NOISE.sub("", value).lower().startswith("javascript:"):
                    self.report.add("active_content", f"line {self._line()}: javascript: URL in {name}")

    def handle_decl(self, decl: str) -> None:
        if decl.lower().split() == ["doctype", "html"]:
            self.has_doctype = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check_tag(tag, attrs)
        if tag not in _VOID_ELEMENTS:
            self.open.append((tag, self._line()))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._check_tag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_ELEMENTS:
            return
        names = [name for name, _ in self.open]
        if tag not in names:
            self.report.add("unbalanced_markup", f"line {self._line()}: stray </{tag}>")
            return
        while self.open:
            name, line = self.open.pop()
            if name == tag:
                break
            self.report.add("unbalanced_markup", f"line {line}: <{name}> is never closed")

    def handle_data(self, data: str) -> None:
        if self.open and self.open[-1][0] in _RAW_TEXT_ELEMENTS:
            return
        if "<" in data:
            self.report.add("unescaped_markup", f"line {self._line()}: raw '<' in text")
        self.text.append(data)

    def handle_entityref(self, name: str) -> None:
        decoded = html.unescape(f"&{name};")
        if decoded == f"&{name};":
            self.report.add("unknown_entity", f"line {self._line()}: &{name};")
        self.text.append(decoded)

    def handle_charref(self, name: str) -> None:
        self.text.append(html.unescape(f"&#{name};"))


def _check_html(name: str, text: str) -> tuple[list[dict[str, str]], str]:
    report = _Report(name, "html_escaping")
    for match in _RAW_AMPERSAND.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        report.add("unescaped_ampersand", f"line {line}: raw '&' is not part of an entity")
    audit = _HtmlAudit(report)
    audit.feed(text)
    audit.close()
    for tag, line in reversed(audit.open):
        report.add("unbalanced_markup", f"line {line}: <{tag}> is never closed")
    if not audit.has_doctype:
        report.add("missing_doctype", "document does not start with <!DOCTYPE html>")
    return report.findings, " ".join(audit.text)


# --------------------------------------------------------------------------- feeds

_ATOM = "{http://www.w3.org/2005/Atom}"
_XML_DOCTYPE = re.compile(r"<!DOCTYPE", re.IGNORECASE)
_RFC3339 = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def _child_text(element: ET.Element, tag: str) -> str:
    child = element.find(tag)
    return (child.text or "").strip() if child is not None else ""


def _valid_rfc822(value: str) -> bool:
    try:
        parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return False
    return True


def _valid_rfc3339(value: str) -> bool:
    if not _RFC3339.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _check_rss(root: ET.Element, report: _Report) -> None:
    if root.get("version") != "2.0":
        report.add("invalid_feed", "rss version must be 2.0")
    channels = root.findall("channel")
    if len(channels) != 1:
        report.add("invalid_feed", f"rss must contain exactly one channel, found {len(channels)}")
        return
    channel = channels[0]
    for tag in ("title", "link", "description"):
        if not _child_text(channel, tag):
            report.add("missing_element", f"channel has no {tag}")
    for tag in ("pubDate", "lastBuildDate"):
        value = _child_text(channel, tag)
        if value and not _valid_rfc822(value):
            report.add("invalid_date", f"channel {tag} is not an RFC 822 date: {value!r}")
    seen: set[str] = set()
    for number, item in enumerate(channel.findall("item"), 1):
        if not (_child_text(item, "title") or _child_text(item, "description")):
            report.add("missing_element", f"item {number} has neither title nor description")
        guid = _child_text(item, "guid")
        if guid in seen:
            report.add("duplicate_id", f"item {number} repeats guid {guid!r}")
        elif guid:
            seen.add(guid)
        published = _child_text(item, "pubDate")
        if published and not _valid_rfc822(published):
            report.add("invalid_date", f"item {number} pubDate is not an RFC 822 date: {published!r}")


def _check_atom(root: ET.Element, report: _Report) -> None:
    for tag in ("id", "title", "updated"):
        if not _child_text(root, _ATOM + tag):
            report.add("missing_element", f"feed has no {tag}")
    updated = _child_text(root, _ATOM + "updated")
    if updated and not _valid_rfc3339(updated):
        report.add("invalid_date", f"feed updated is not an RFC 3339 date: {updated!r}")
    seen: set[str] = set()
    for number, entry in enumerate(root.findall(_ATOM + "entry"), 1):
        for tag in ("id", "title", "updated"):
            if not _child_text(entry, _ATOM + tag):
                report.add("missing_element", f"entry {number} has no {tag}")
        entry_id = _child_text(entry, _ATOM + "id")
        if entry_id in seen:
            report.add("duplicate_id", f"entry {number} repeats id {entry_id!r}")
        elif entry_id:
            seen.add(entry_id)
        entry_updated = _child_text(entry, _ATOM + "updated")
        if entry_updated and not _valid_rfc3339(entry_updated):
            report.add("invalid_date", f"entry {number} updated is not an RFC 3339 date: {entry_updated!r}")


def _check_feed(name: str, text: str) -> tuple[list[dict[str, str]], str]:
    report = _Report(name, "feed_xml")
    if _XML_DOCTYPE.search(text):
        report.add("doctype_not_allowed", "feeds must not declare a DOCTYPE")
        return report.findings, ""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        report.add("xml_parse_error", str(exc))
        return report.findings, ""
    if root.tag == "rss":
        _check_rss(root, report)
    elif root.tag == _ATOM + "feed":
        _check_atom(root, report)
    else:
        report.add("unknown_feed_root", f"root element {root.tag!r} is neither rss nor Atom feed")
    return report.findings, " ".join(root.itertext())


# --------------------------------------------------------------------------- iCalendar

_ICS_MAX_OCTETS = 75
_ICS_BARE_BREAK = re.compile(r"\r(?!\n)|(?<!\r)\n")
_ICS_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_ICS_CONTENT_LINE = re.compile(
    r'([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^";:,]*)(?:,(?:"[^"]*"|[^";:,]*))*)*):(.*)'
)
_ICS_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_ICS_VALUE_DATE = re.compile(r";VALUE=DATE(?=;|$)", re.IGNORECASE)
_ICS_DATE = re.compile(r"\d{8}")
_ICS_DATE_TIME = re.compile(r"\d{8}T\d{6}Z?")
_ICS_TEXT_PROPERTIES = frozenset({"COMMENT", "CONTACT", "DESCRIPTION", "LOCATION", "SUMMARY"})
_ICS_TEXT_ESCAPES = {"\\": "\\", ";": ";", ",": ",", "n": "\n", "N": "\n"}


def _unescape_ics_text(value: str, label: str, report: _Report) -> str:
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\":
            escaped = value[index + 1 : index + 2]
            if escaped not in _ICS_TEXT_ESCAPES:
                report.add("invalid_text_escape", f"{label}: invalid escape '\\{escaped}'")
                out.append(escaped)
            else:
                out.append(_ICS_TEXT_ESCAPES[escaped])
            index += 2
            continue
        if char in ",;":
            report.add("unescaped_text", f"{label}: unescaped {char!r} in TEXT value")
        out.append(char)
        index += 1
    return "".join(out)


def _valid_ics_time(value: str, params: str, *, utc: bool) -> bool:
    if _ICS_VALUE_DATE.search(params):
        pattern, layout = _ICS_DATE, "%Y%m%d"
    else:
        pattern, layout = _ICS_DATE_TIME, "%Y%m%dT%H%M%S"
    if not pattern.fullmatch(value) or (utc and not value.endswith("Z")):
        return False
    try:
        datetime.strptime(value.rstrip("Z"), layout)
    except ValueError:
        return False
    return True


def _check_component(
    component: str, properties: dict[str, tuple[str, str]], uids: set[str], report: _Report
) -> None:
    if component == "VCALENDAR":
        if "PRODID" not in properties:
            report.add("missing_property", "VCALENDAR has no PRODID")
        if "VERSION" not in properties:
            report.add("missing_property", "VCALENDAR has no VERSION")
        elif properties["VERSION"][1] != "2.0":
            report.add("invalid_value", f"VERSION must be 2.0, got {properties['VERSION'][1]!r}")
        return
    if component != "VEVENT":
        return
    for required in ("UID", "DTSTAMP", "DTSTART"):
        if required not in properties:
            report.add("missing_property", f"VEVENT has no {required}")
    uid = properties.get("UID", ("", ""))[1]
    if uid in uids:
        report.add("duplicate_uid", f"UID {uid!r} is used by more than one VEVENT")
    elif uid:
        uids.add(uid)
    if "DTEND" in properties and "DURATION" in properties:
        report.add("invalid_value", f"VEVENT {uid!r} has both DTEND and DURATION")
    for name in ("DTSTAMP", "DTSTART", "DTEND"):
        if name in properties:
            params, value = properties[name]
            if not _valid_ics_time(value, params, utc=name == "DTSTAMP"):
                report.add("invalid_value", f"VEVENT {uid!r} {name} is not a valid RFC 5545 time: {value!r}")


def _check_ics(name: str, text: str) -> tuple[list[dict[str, str]], str]:
    report = _Report(name, "ics")
    if _ICS_BARE_BREAK.search(text):
        report.add("bare_line_break", "lines must end with CRLF")
    physical = _ICS_LINE_BREAK.split(text)
    if physical[-1]:
        report.add("missing_final_crlf", "the last line must end with CRLF")
    else:
        physical.pop()

    logical: list[tuple[int, str]] = []
    for number, line in enumerate(physical, 1):
        if len(line.encode("utf-8")) > _ICS_MAX_OCTETS:
            report.add("line_too_long", f"line {number} exceeds {_ICS_MAX_OCTETS} octets")
        if line[:1] in (" ", "\t") and logical:
            logical[-1] = (logical[-1][0], logical[-1][1] + line[1:])
        else:
            logical.append((number, line))

    texts: list[str] = []
    uids: set[str] = set()
    stack: list[tuple[str, dict[str, tuple[str, str]]]] = []
    closed = False
    for number, line in logical:
        match = _ICS_CONTENT_LINE.fullmatch(line)
        if not match:
            report.add("malformed_line", f"line {number} is not a valid content line")
            continue
        prop, params, value = match.group(1).upper(), match.group(2), match.group(3)
        if _ICS_CONTROL.search(value):
            report.add("control_character", f"line {number} contains a control character")
        if closed:
            report.add("content_after_end", f"line {number} follows END:VCALENDAR")
            continue
        if not stack and (prop, value.upper()) != ("BEGIN", "VCALENDAR"):
            report.add("missing_vcalendar", f"line {number} is outside BEGIN:VCALENDAR")
            continue
        if prop == "BEGIN":
            stack.append((value.upper(), {}))
        elif prop == "END":
            component, properties = stack[-1]
            if value.upper() != component:
                report.add("unbalanced_component", f"line {number}: END:{value} closes BEGIN:{component}")
            stack.pop()
            _check_component(component, properties, uids, report)
            closed = not stack
        else:
            stack[-1][1].setdefault(prop, (params, value))
            if prop in _ICS_TEXT_PROPERTIES:
                texts.append(_unescape_ics_text(value, f"line {number} {prop}", report))
    for component, _ in reversed(stack):
        report.add("unbalanced_component", f"BEGIN:{component} is never closed")
    if not logical:
        report.add("missing_vcalendar", "calendar is empty")
    return report.findings, " ".join(texts)


# --------------------------------------------------------------------------- search index


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_documents(documents: list[Any], report: _Report) -> list[str]:
    titles: list[str] = []
    refs: set[str] = set()
    for position, document in enumerate(documents):
        label = f"documents[{position}]"
        if not isinstance(document, Mapping):
            report.add("invalid_document", f"{label} is not an object")
            continue
        kind, doc_id, title = document.get("kind"), document.get("id"), document.get("title")
        if kind not in DOCUMENT_KINDS:
            report.add("invalid_document", f"{label}.kind {kind!r} is not a known kind")
        if not isinstance(doc_id, str) or not doc_id:
            report.add("invalid_document", f"{label}.id must be a non-empty string")
        if not isinstance(title, str) or not title:
            report.add("invalid_document", f"{label}.title must be a non-empty string")
        else:
            titles.append(title)
        ref = document.get("ref")
        if ref != f"{kind}:{doc_id}":
            report.add("invalid_document", f"{label}.ref {ref!r} does not match kind and id")
        if ref in refs:
            report.add("duplicate_document", f"{label} repeats ref {ref!r}")
        elif isinstance(ref, str):
            refs.add(ref)
    return titles


def _check_postings(postings: Mapping[str, Any], count: int, report: _Report) -> None:
    terms = list(postings)
    if terms != sorted(terms):
        report.add("unsorted_terms", "postings terms are not sorted")
    for term, pairs in postings.items():
        if not isinstance(pairs, list) or not pairs:
            report.add("invalid_posting", f"term {term!r} has no postings list")
            continue
        previous = -1
        for pair in pairs:
            if not (isinstance(pair, list) and len(pair) == 2 and all(_is_int(v) for v in pair)):
                report.add("invalid_posting", f"term {term!r} has a malformed posting {pair!r}")
                continue
            position, weight = pair
            if not 0 <= position < count:
                report.add("dangling_posting", f"term {term!r} points at missing document {position}")
            if weight <= 0:
                report.add("invalid_posting", f"term {term!r} has non-positive weight {weight}")
            if position <= previous:
                report.add("invalid_posting", f"term {term!r} postings are not in document order")
            previous = position


def _check_search_index(
    name: str, text: str, records: list[Mapping[str, Any]] | None
) -> tuple[list[dict[str, str]], str]:
    report = _Report(name, "search_index")
    try:
        index = json.loads(text)
    except ValueError as exc:
        report.add("json_parse_error", str(exc))
        return report.findings, ""
    if not isinstance(index, dict):
        report.add("invalid_index", "index must be a JSON object")
        return report.findings, ""
    if index.get("version") != INDEX_VERSION:
        report.add("invalid_index", f"version must be {INDEX_VERSION}, got {index.get('version')!r}")
    documents, postings = index.get("documents"), index.get("postings")
    if not isinstance(documents, list) or not isinstance(postings, dict):
        report.add("invalid_index", "index needs a documents list and a postings object")
        return report.findings, ""
    titles = _check_documents(documents, report)
    _check_postings(postings, len(documents), report)
    if records is not None and not report.findings and index != build_search_index(records):
        report.add("index_mismatch", "published index differs from the index rebuilt from the records")
    return report.findings, " ".join(titles)


# --------------------------------------------------------------------------- neutrality


def _record_corpus(records: list[Mapping[str, Any]] | None) -> str:
    if not records:
        return ""
    values = [value for record in records for value in record.values() if isinstance(value, str)]
    return _SPACE.sub(" ", " ".join(values)).lower()


def _check_neutrality(name: str, text: str, corpus: str) -> list[dict[str, str]]:
    report = _Report(name, "neutrality")
    seen: set[str] = set()
    for match in _EDITORIAL.finditer(text):
        term = _SPACE.sub(" ", match.group(0)).lower()
        if term in seen or re.search(rf"\b{re.escape(term)}\b", corpus):
            continue
        seen.add(term)
        report.add("editorial_language", f"{term!r} is not record text")
    return report.findings


# --------------------------------------------------------------------------- entry point


def _artifact_kind(name: str) -> str | None:
    _, dot, extension = name.rpartition(".")
    return _EXTENSION_KINDS.get(extension.lower()) if dot else None


def _check_artifact(
    name: str, content: Any, records: list[Mapping[str, Any]] | None, corpus: str
) -> list[dict[str, str]]:
    if not isinstance(content, (str, bytes)):
        raise TypeError(f"artifact {name!r} must be str or bytes")
    kind = _artifact_kind(name)
    if kind is None:
        report = _Report(name, "publish")
        report.add("unsupported_artifact", "file extension is not a known portal artifact")
        return report.findings
    if isinstance(content, bytes):
        try:
            content = content.decode("utf-8")
        except UnicodeDecodeError:
            report = _Report(name, "publish")
            report.add("invalid_utf8", "content is not valid UTF-8")
            return report.findings
    if kind == "html":
        findings, visible = _check_html(name, content)
    elif kind == "feed":
        findings, visible = _check_feed(name, content)
    elif kind == "ics":
        findings, visible = _check_ics(name, content)
    elif kind == "search_index":
        findings, visible = _check_search_index(name, content, records)
    else:
        findings, visible = [], content
    return findings + _check_neutrality(name, visible, corpus)


def check_portal_publish(
    artifacts: Mapping[str, str | bytes],
    *,
    records: Iterable[Mapping[str, Any]] | None = None,
    required_kinds: Iterable[str] = REQUIRED_KINDS,
) -> dict[str, Any]:
    """Verify a static portal build before it is published.

    ``artifacts`` maps file names to their text or UTF-8 bytes.  ``records``
    are the public records (search index documents) the portal was built
    from; when given, ``.json`` search indexes must match the index rebuilt
    from them and editorial terms quoted from them are allowed.
    ``required_kinds`` lists the artifact kinds (see :data:`ARTIFACT_KINDS`)
    the build must contain at least one file of.

    Returns a mapping with:

    * ``ok`` -- ``True`` when there are no findings;
    * ``artifacts`` -- ``{"name", "kind", "ok"}`` per file, in name order;
    * ``findings`` -- ``{"artifact", "check", "code", "message"}`` mappings;
    * ``summary`` -- finding counts per check, sorted by check name.

    Raises :class:`TypeError` for malformed arguments and :class:`ValueError`
    for an empty build or an unknown required kind.
    """
    if not isinstance(artifacts, Mapping):
        raise TypeError("artifacts must be a mapping of file name to content")
    if not artifacts:
        raise ValueError("artifacts must not be empty")
    if not all(isinstance(name, str) for name in artifacts):
        raise TypeError("artifact names must be strings")
    record_list: list[Mapping[str, Any]] | None = None
    if records is not None:
        if isinstance(records, (str, bytes, Mapping)):
            raise TypeError("records must be an iterable of mappings")
        record_list = list(records)
        if not all(isinstance(record, Mapping) for record in record_list):
            raise TypeError("records must be an iterable of mappings")
    required = tuple(required_kinds)
    unknown = sorted(set(required) - set(ARTIFACT_KINDS))
    if unknown:
        raise ValueError(f"unknown required kinds: {', '.join(unknown)}")
    corpus = _record_corpus(record_list)

    findings: list[dict[str, str]] = []
    checked: list[dict[str, Any]] = []
    for name in sorted(artifacts):
        file_findings = _check_artifact(name, artifacts[name], record_list, corpus)
        checked.append({"name": name, "kind": _artifact_kind(name), "ok": not file_findings})
        findings += file_findings

    publish = _Report("", "publish")
    present = {entry["kind"] for entry in checked}
    for kind in required:
        if kind not in present:
            publish.add("missing_artifact", f"build has no {kind} artifact")
    findings += publish.findings

    summary: dict[str, int] = {}
    for finding in findings:
        summary[finding["check"]] = summary.get(finding["check"], 0) + 1
    return {
        "ok": not findings,
        "artifacts": checked,
        "findings": findings,
        "summary": dict(sorted(summary.items())),
    }
