"""End-to-end verifier for a published static Sunlight portal.

:func:`verify_portal_publish` inspects the files of a static portal (for
example the output of
:func:`subnet_contracts.sunlight.portal_site.build_static_sunlight_portal`)
before it is published, and :func:`verify_portal_directory` does the same for
a directory on disk.  Files are keyed by their ``/``-separated path relative
to the portal root and checked by name:

``*.html``
    ``html_escaping``: no active-content tags (``<script>``, ``<iframe>``
    ...), no ``on*`` event-handler attributes, no ``javascript:`` /
    ``vbscript:`` / ``data:`` links, no raw ``<`` or ``>`` in text, no bare
    ``&`` or unknown named character references, and balanced elements.
``*.atom`` / ``*.rss``
    ``feed_xml``: well-formed XML without a DOCTYPE, and the elements that
    RFC 4287 (Atom) or RSS 2.0 require, with valid timestamps and absolute
    HTTP(S) links.
``*.ics``
    ``ics``: RFC 5545 content lines (CRLF endings, lines of at most 75
    octets, no control characters), one balanced ``VCALENDAR`` with
    ``VERSION:2.0`` and ``PRODID``, events with a unique ``UID``, a UTC
    ``DTSTAMP``, a valid ``DTSTART`` and a ``DTEND`` not before it, and
    escaped ``,`` / ``;`` in text values.
``search-index.json`` / ``search_index.json``
    ``search_index``: a version :data:`INDEX_VERSION` index as built by
    :mod:`subnet_contracts.sunlight.citizen_search_index`, with consistent
    document refs and postings that point at existing documents.

Every human-readable text found in those files is also checked for
``neutrality``: the portal publishes records only, so editorial, advocacy or
partisan wording (:data:`NEUTRALITY_TERMS`) and party tags such as ``(D-NY)``
are reported.  Other files are listed as skipped.

The result is a JSON-serialisable mapping whose findings are sorted, so the
same files always yield the same report.  Only the standard library is used.
"""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.entities import html5
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from subnet_contracts.sunlight.citizen_search_index import DOCUMENT_KINDS, INDEX_VERSION

__all__ = [
    "CHECKS",
    "NEUTRALITY_TERMS",
    "SEARCH_INDEX_NAMES",
    "load_portal_files",
    "verify_portal_directory",
    "verify_portal_publish",
]

CHECKS = ("missing_file", "encoding", "html_escaping", "feed_xml", "ics", "search_index", "neutrality")
SEARCH_INDEX_NAMES = ("search-index.json", "search_index.json")
NEUTRALITY_TERMS = (
    "boycott",
    "conservative",
    "corrupt",
    "democrat",
    "democrats",
    "disgraceful",
    "extremist",
    "gop",
    "incompetent",
    "left-wing",
    "liberal",
    "outrageous",
    "radical",
    "republican",
    "republicans",
    "right-wing",
    "scandal",
    "scandalous",
    "shameful",
    "vote against",
    "vote for",
    "wasteful",
    "we endorse",
    "we oppose",
    "we support",
    "we urge",
)

ATOM_NS = "{http://www.w3.org/2005/Atom}"
ICS_LINE_OCTETS = 75

_ACTIVE_TAGS = frozenset({"applet", "embed", "frame", "frameset", "iframe", "object", "script"})
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
_RAW_TEXT_TAGS = frozenset({"script", "style"})
_URL_ATTRIBUTES = frozenset({"action", "formaction", "href", "src", "xlink:href"})
_UNSAFE_SCHEMES = ("javascript:", "vbscript:", "data:")
_TEXT_ATTRIBUTES = ("alt", "aria-label", "title")
_AMPERSAND = re.compile(r"&(?:#[0-9]+;|#[xX][0-9a-fA-F]+;|([A-Za-z][A-Za-z0-9]*);)?")
_PARTY_TAG = re.compile(r"\((?:D|R|I)(?:-[A-Z]{2})?\)")

_ICS_CONTENT_LINE = re.compile(
    r'^([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^";:,]*)(?:,(?:"[^"]*"|[^";:,]*))*)*):(.*)$'
)
_ICS_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_ICS_UTC_DATE_TIME = re.compile(r"^\d{8}T\d{6}Z$")
_ICS_DATE_TIME = re.compile(r"^\d{8}T\d{6}Z?$")
_ICS_DATE = re.compile(r"^\d{8}$")
_ICS_TEXT_PROPERTIES = frozenset({"COMMENT", "DESCRIPTION", "LOCATION", "SUMMARY", "X-WR-CALNAME"})
_ICS_NEUTRALITY_PROPERTIES = _ICS_TEXT_PROPERTIES | {"CATEGORIES"}
_ICS_ESCAPES = {"\\": "\\", ";": ";", ",": ",", "n": "\n", "N": "\n"}

_TERM = re.compile(r"^[a-z0-9]{2,}$")
_BOM = "\N{ZERO WIDTH NO-BREAK SPACE}"


class _Report:
    def __init__(self) -> None:
        self.findings: list[dict[str, Any]] = []

    def add(self, path: str, check: str, message: str, line: Optional[int] = None) -> None:
        self.findings.append({"file": path, "check": check, "line": line, "message": message})


def _is_http_url(value: Optional[str]) -> bool:
    if not value:
        return False
    parts = urlsplit(value.strip())
    return parts.scheme in ("http", "https") and bool(parts.netloc)


# --------------------------------------------------------------------------
# HTML


class _HTMLChecker(HTMLParser):
    def __init__(self, path: str, report: _Report) -> None:
        super().__init__(convert_charrefs=False)
        self.path = path
        self.report = report
        self.stack: list[str] = []
        self.texts: list[str] = []
        self.joining = False

    def _add(self, message: str) -> None:
        self.report.add(self.path, "html_escaping", message, self.getpos()[0])

    def _check_tag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self.joining = False
        if tag in _ACTIVE_TAGS:
            self._add(f"active content tag <{tag}>")
        for name, value in attrs:
            if name.startswith("on"):
                self._add(f"event handler attribute {name!r} on <{tag}>")
            if value is None:
                continue
            if name in _URL_ATTRIBUTES:
                scheme = re.sub(r"[\x00-\x20]", "", value).lower()
                if scheme.startswith(_UNSAFE_SCHEMES):
                    self._add(f"unsafe URL in {name!r} on <{tag}>: {value!r}")
            if name in _TEXT_ATTRIBUTES:
                self.texts.append(value)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self._check_tag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self._check_tag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        self.joining = False
        if tag in _VOID_TAGS:
            return
        if not self.stack or self.stack[-1] != tag:
            expected = f"</{self.stack[-1]}>" if self.stack else "no open element"
            self._add(f"unbalanced </{tag}> (expected {expected})")
            if tag in self.stack:
                del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag):]
            return
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        if self.stack and self.stack[-1] in _RAW_TEXT_TAGS:
            return
        if "<" in data or ">" in data:
            self._add(f"unescaped '<' or '>' in text: {data.strip()[:40]!r}")
        self._text(data)

    def handle_entityref(self, name: str) -> None:
        self._text(html.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self._text(html.unescape(f"&#{name};"))

    def _text(self, text: str) -> None:
        # Character references split text into pieces; keep a run of text in
        # one string so phrases spanning a reference are still matched.
        if self.texts and self.joining:
            self.texts[-1] += text
        else:
            self.texts.append(text)
        self.joining = True


def _check_ampersands(path: str, text: str, report: _Report) -> None:
    for match in _AMPERSAND.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        if match.group(0) == "&":
            report.add(path, "html_escaping", "bare '&' (escape it as '&amp;')", line)
        elif match.group(1) and match.group(1) + ";" not in html5:
            report.add(path, "html_escaping", f"unknown character reference {match.group(0)!r}", line)


def _check_html(path: str, text: str, report: _Report) -> list[str]:
    checker = _HTMLChecker(path, report)
    checker.feed(text)
    checker.close()
    for tag in checker.stack:
        report.add(path, "html_escaping", f"unclosed <{tag}>")
    _check_ampersands(path, text, report)
    return checker.texts


# --------------------------------------------------------------------------
# Feeds


def _parse_xml(path: str, text: str, report: _Report) -> Optional[ET.Element]:
    if re.search(r"<!(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        report.add(path, "feed_xml", "DOCTYPE or entity declarations are not allowed")
        return None
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        report.add(path, "feed_xml", f"malformed XML: {exc}", exc.position[0])
        return None


def _child_text(element: ET.Element, tag: str) -> Optional[str]:
    child = element.find(tag)
    if child is None:
        return None
    return "".join(child.itertext()).strip()


def _rfc3339(value: Optional[str]) -> bool:
    if not value or "T" not in value:
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value)
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _check_atom(path: str, root: ET.Element, report: _Report) -> None:
    if root.tag != f"{ATOM_NS}feed":
        report.add(path, "feed_xml", f"root element must be Atom <feed>, got {root.tag!r}")
        return
    for tag in ("id", "title"):
        if not _child_text(root, ATOM_NS + tag):
            report.add(path, "feed_xml", f"feed is missing <{tag}>")
    if not _rfc3339(_child_text(root, ATOM_NS + "updated")):
        report.add(path, "feed_xml", "feed <updated> must be an RFC 3339 timestamp")
    feed_author = root.find(ATOM_NS + "author") is not None
    seen: set[str] = set()
    for position, entry in enumerate(root.findall(ATOM_NS + "entry")):
        label = f"entry {position}"
        entry_id = _child_text(entry, ATOM_NS + "id")
        if not entry_id:
            report.add(path, "feed_xml", f"{label} is missing <id>")
        elif entry_id in seen:
            report.add(path, "feed_xml", f"{label} duplicates id {entry_id!r}")
        else:
            seen.add(entry_id)
        if not _child_text(entry, ATOM_NS + "title"):
            report.add(path, "feed_xml", f"{label} is missing <title>")
        if not _rfc3339(_child_text(entry, ATOM_NS + "updated")):
            report.add(path, "feed_xml", f"{label} <updated> must be an RFC 3339 timestamp")
        if not feed_author and entry.find(ATOM_NS + "author") is None:
            report.add(path, "feed_xml", f"{label} has no <author> and the feed has none")
        for link in entry.findall(ATOM_NS + "link"):
            if not _is_http_url(link.get("href")):
                report.add(path, "feed_xml", f"{label} link must be an absolute HTTP(S) URL")


def _rfc822(value: Optional[str]) -> bool:
    if not value:
        return False
    try:
        return parsedate_to_datetime(value).tzinfo is not None
    except (TypeError, ValueError):
        return False


def _check_rss(path: str, root: ET.Element, report: _Report) -> None:
    if root.tag != "rss" or root.get("version") != "2.0":
        report.add(path, "feed_xml", 'root element must be <rss version="2.0">')
        return
    channels = root.findall("channel")
    if len(channels) != 1:
        report.add(path, "feed_xml", f"rss must contain exactly one <channel>, found {len(channels)}")
        return
    channel = channels[0]
    for tag in ("title", "link", "description"):
        if not _child_text(channel, tag):
            report.add(path, "feed_xml", f"channel is missing <{tag}>")
    if _child_text(channel, "link") and not _is_http_url(_child_text(channel, "link")):
        report.add(path, "feed_xml", "channel <link> must be an absolute HTTP(S) URL")
    for tag in ("lastBuildDate", "pubDate"):
        if channel.find(tag) is not None and not _rfc822(_child_text(channel, tag)):
            report.add(path, "feed_xml", f"channel <{tag}> must be an RFC 822 date")
    seen: set[str] = set()
    for position, item in enumerate(channel.findall("item")):
        label = f"item {position}"
        if not _child_text(item, "title") and not _child_text(item, "description"):
            report.add(path, "feed_xml", f"{label} needs a <title> or <description>")
        link = _child_text(item, "link")
        if link is not None and not _is_http_url(link):
            report.add(path, "feed_xml", f"{label} <link> must be an absolute HTTP(S) URL")
        guid = _child_text(item, "guid")
        if guid:
            if guid in seen:
                report.add(path, "feed_xml", f"{label} duplicates guid {guid!r}")
            seen.add(guid)
        if item.find("pubDate") is not None and not _rfc822(_child_text(item, "pubDate")):
            report.add(path, "feed_xml", f"{label} <pubDate> must be an RFC 822 date")


def _check_feed(path: str, text: str, report: _Report) -> list[str]:
    root = _parse_xml(path, text, report)
    if root is None:
        return []
    if path.endswith(".atom"):
        _check_atom(path, root, report)
    else:
        _check_rss(path, root, report)
    texts = list(root.itertext())
    texts.extend(element.get("title", "") for element in root.iter())
    return texts


# --------------------------------------------------------------------------
# iCalendar


def _unescape_ics_text(value: str) -> tuple[str, Optional[str]]:
    """Return ``(text, problem)`` for an RFC 5545 TEXT value."""
    out: list[str] = []
    chars = iter(value)
    for char in chars:
        if char == "\\":
            following = next(chars, "")
            if following not in _ICS_ESCAPES:
                return "".join(out), f"invalid escape '\\{following}'"
            out.append(_ICS_ESCAPES[following])
        elif char in ";,":
            return "".join(out), f"unescaped {char!r} in text value"
        else:
            out.append(char)
    return "".join(out), None


def _ics_moment(name: str, params: str, value: str) -> tuple[Optional[datetime], Optional[str]]:
    """Parse a DTSTAMP/DTSTART/DTEND value; return ``(moment, problem)``."""
    if "VALUE=DATE" in params.upper().split(";") or (name != "DTSTAMP" and _ICS_DATE.match(value)):
        pattern, layout = _ICS_DATE, "%Y%m%d"
    elif name == "DTSTAMP":
        pattern, layout = _ICS_UTC_DATE_TIME, "%Y%m%dT%H%M%SZ"
    else:
        pattern, layout = _ICS_DATE_TIME, "%Y%m%dT%H%M%SZ" if value.endswith("Z") else "%Y%m%dT%H%M%S"
    if not pattern.match(value):
        return None, f"{name} has an invalid value {value!r}"
    try:
        return datetime.strptime(value, layout), None
    except ValueError:
        return None, f"{name} is not a real date/time: {value!r}"


def _ics_lines(path: str, text: str, report: _Report) -> list[tuple[int, str]]:
    """Split ``text`` into unfolded ``(line_number, content_line)`` pairs."""
    if not text.endswith("\r\n"):
        report.add(path, "ics", "calendar must end with CRLF")
    physical = text.split("\r\n")
    if physical and physical[-1] == "":
        physical.pop()
    logical: list[tuple[int, str]] = []
    for number, line in enumerate(physical, start=1):
        if "\n" in line or "\r" in line:
            report.add(path, "ics", "line break is not CRLF", number)
            line = line.replace("\r", "").replace("\n", "")
        if len(line.encode("utf-8")) > ICS_LINE_OCTETS:
            report.add(path, "ics", f"line exceeds {ICS_LINE_OCTETS} octets", number)
        if line[:1] in (" ", "\t"):
            if logical:
                logical[-1] = (logical[-1][0], logical[-1][1] + line[1:])
            else:
                report.add(path, "ics", "continuation line without a content line", number)
        elif line:
            logical.append((number, line))
        else:
            report.add(path, "ics", "empty content line", number)
    return logical


def _check_event(path: str, line: int, props: list[tuple[str, str, str]], uids: set[str], report: _Report) -> None:
    counts: dict[str, int] = {}
    for name, _params, _value in props:
        counts[name] = counts.get(name, 0) + 1
    for name in ("UID", "DTSTAMP", "DTSTART"):
        if counts.get(name, 0) != 1:
            report.add(path, "ics", f"VEVENT must have exactly one {name}", line)
    if counts.get("DTEND") and counts.get("DURATION"):
        report.add(path, "ics", "VEVENT must not have both DTEND and DURATION", line)
    moments: dict[str, datetime] = {}
    for name, params, value in props:
        if name == "UID":
            if not value.strip():
                report.add(path, "ics", "UID must not be empty", line)
            elif value in uids:
                report.add(path, "ics", f"duplicate UID {value!r}", line)
            uids.add(value)
        elif name in ("DTSTAMP", "DTSTART", "DTEND"):
            moment, problem = _ics_moment(name, params, value)
            if problem:
                report.add(path, "ics", problem, line)
            elif moment is not None:
                moments[name] = moment
    if "DTSTART" in moments and "DTEND" in moments and moments["DTEND"] < moments["DTSTART"]:
        report.add(path, "ics", "DTEND is before DTSTART", line)


def _check_ics(path: str, text: str, report: _Report) -> list[str]:
    texts: list[str] = []
    stack: list[str] = []
    calendars = 0
    calendar_props: dict[str, str] = {}
    event: Optional[tuple[int, list[tuple[str, str, str]]]] = None
    uids: set[str] = set()
    for number, line in _ics_lines(path, text, report):
        match = _ICS_CONTENT_LINE.match(line)
        if not match:
            report.add(path, "ics", f"malformed content line {line[:40]!r}", number)
            continue
        name, params, value = match.group(1).upper(), match.group(2), match.group(3)
        if _ICS_CONTROL.search(value):
            report.add(path, "ics", f"{name} contains a control character", number)
        if name == "BEGIN":
            component = value.upper()
            if not stack and component != "VCALENDAR":
                report.add(path, "ics", f"BEGIN:{component} outside VCALENDAR", number)
            if component == "VCALENDAR":
                calendars += 1
            if component == "VEVENT":
                event = (number, [])
            stack.append(component)
            continue
        if name == "END":
            component = value.upper()
            if not stack or stack[-1] != component:
                report.add(path, "ics", f"END:{component} does not close an open component", number)
                continue
            stack.pop()
            if component == "VEVENT" and event is not None:
                _check_event(path, event[0], event[1], uids, report)
                event = None
            continue
        if not stack:
            report.add(path, "ics", f"{name} outside VCALENDAR", number)
            continue
        if name in _ICS_TEXT_PROPERTIES:
            unescaped, problem = _unescape_ics_text(value)
            if problem:
                report.add(path, "ics", f"{name}: {problem}", number)
            value = unescaped
        if name in _ICS_NEUTRALITY_PROPERTIES:
            texts.append(value)
        if stack == ["VCALENDAR"]:
            calendar_props.setdefault(name, value)
        elif stack[-1] == "VEVENT" and event is not None:
            event[1].append((name, params, value))
    for component in stack:
        report.add(path, "ics", f"BEGIN:{component} is never closed")
    if calendars != 1:
        report.add(path, "ics", f"expected exactly one VCALENDAR, found {calendars}")
    elif calendar_props.get("VERSION") != "2.0":
        report.add(path, "ics", "VCALENDAR must declare VERSION:2.0")
    if calendars == 1 and not calendar_props.get("PRODID"):
        report.add(path, "ics", "VCALENDAR must declare PRODID")
    return texts


# --------------------------------------------------------------------------
# Search index


def _check_search_index(path: str, text: str, report: _Report) -> list[str]:
    try:
        index = json.loads(text)
    except ValueError as exc:
        report.add(path, "search_index", f"invalid JSON: {exc}")
        return []
    if not isinstance(index, dict) or index.get("version") != INDEX_VERSION:
        report.add(path, "search_index", f"must be a version {INDEX_VERSION} search index object")
        return []
    documents, postings = index.get("documents"), index.get("postings")
    if not isinstance(documents, list) or not isinstance(postings, dict):
        report.add(path, "search_index", "documents must be a list and postings an object")
        return []
    texts: list[str] = []
    refs: set[str] = set()
    for position, document in enumerate(documents):
        label = f"documents[{position}]"
        if not isinstance(document, dict):
            report.add(path, "search_index", f"{label} must be an object")
            continue
        kind, doc_id, title = document.get("kind"), document.get("id"), document.get("title")
        if kind not in DOCUMENT_KINDS:
            report.add(path, "search_index", f"{label} has unknown kind {kind!r}")
        if not isinstance(doc_id, str) or not doc_id:
            report.add(path, "search_index", f"{label} must have a non-empty id")
        ref = document.get("ref")
        if ref != f"{kind}:{doc_id}":
            report.add(path, "search_index", f"{label} ref {ref!r} does not match kind and id")
        elif ref in refs:
            report.add(path, "search_index", f"{label} duplicates ref {ref!r}")
        refs.add(ref)
        if not isinstance(title, str) or not title.strip():
            report.add(path, "search_index", f"{label} must have a non-empty title")
        else:
            texts.append(title)
        url = document.get("url")
        if url is not None and not _is_http_url(url):
            report.add(path, "search_index", f"{label} url must be an absolute HTTP(S) URL")
    terms = list(postings)
    if terms != sorted(terms):
        report.add(path, "search_index", "posting terms are not sorted")
    for term in terms:
        if not _TERM.match(term):
            report.add(path, "search_index", f"invalid term {term!r}")
        entries = postings[term]
        if not isinstance(entries, list) or not entries:
            report.add(path, "search_index", f"postings for {term!r} must be a non-empty list")
            continue
        previous = -1
        for entry in entries:
            valid = (
                isinstance(entry, list)
                and len(entry) == 2
                and all(isinstance(number, int) and not isinstance(number, bool) for number in entry)
            )
            if not valid or not 0 <= entry[0] < len(documents) or entry[1] < 1:
                report.add(path, "search_index", f"postings for {term!r} hold an invalid entry {entry!r}")
                break
            if entry[0] <= previous:
                report.add(path, "search_index", f"postings for {term!r} are not in document order")
                break
            previous = entry[0]
    return texts


# --------------------------------------------------------------------------
# Neutrality


def _neutrality_pattern(terms: Iterable[str]) -> Optional[re.Pattern[str]]:
    words = sorted({" ".join(term.lower().split()) for term in terms if term.strip()}, key=lambda t: (-len(t), t))
    if not words:
        return None
    alternatives = "|".join(r"\s+".join(map(re.escape, word.split())) for word in words)
    return re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])", re.IGNORECASE)


def _check_neutrality(path: str, texts: list[str], pattern: Optional[re.Pattern[str]], report: _Report) -> None:
    found: set[str] = set()
    for text in texts:
        if pattern is not None:
            found.update(" ".join(match.lower().split()) for match in pattern.findall(text))
        found.update(_PARTY_TAG.findall(text))
    for term in sorted(found):
        report.add(path, "neutrality", f"non-neutral wording {term!r}: publish record fields only")


# --------------------------------------------------------------------------
# Entry points


def _kind(path: str) -> Optional[str]:
    name = path.rsplit("/", 1)[-1].lower()
    if name.endswith(".html"):
        return "html"
    if name.endswith((".atom", ".rss")):
        return "feed"
    if name.endswith(".ics"):
        return "ics"
    if name in SEARCH_INDEX_NAMES:
        return "search_index"
    return None


_CHECKERS = {
    "html": _check_html,
    "feed": _check_feed,
    "ics": _check_ics,
    "search_index": _check_search_index,
}


def verify_portal_publish(
    files: Mapping[str, str | bytes],
    *,
    required_files: Iterable[str] = ("index.html",),
    neutrality_terms: Iterable[str] = NEUTRALITY_TERMS,
) -> dict[str, Any]:
    """Verify the files of a static portal before it is published.

    ``files`` maps relative paths to their content (``str`` or UTF-8
    ``bytes``).  ``required_files`` must all be present.
    ``neutrality_terms`` replaces :data:`NEUTRALITY_TERMS` (words or phrases,
    matched case-insensitively as whole words).

    Returns ``{"ok", "checked", "skipped", "findings", "counts"}``: ``ok`` is
    true when there are no findings, ``checked`` and ``skipped`` list file
    paths, ``findings`` are ``{"file", "check", "line", "message"}`` mappings
    sorted by file, check, line and message, and ``counts`` maps every name
    in :data:`CHECKS` to its number of findings.  Raises :class:`TypeError`
    for arguments of the wrong type.
    """
    if not isinstance(files, Mapping):
        raise TypeError("files must be a mapping of path to content")
    if isinstance(required_files, str) or isinstance(neutrality_terms, str):
        raise TypeError("required_files and neutrality_terms must be iterables of strings")
    pattern = _neutrality_pattern(neutrality_terms)
    report = _Report()
    checked: list[str] = []
    skipped: list[str] = []
    for path in sorted(files):
        content = files[path]
        if not isinstance(path, str) or not isinstance(content, (str, bytes)):
            raise TypeError("files must map str paths to str or bytes content")
        kind = _kind(path)
        if kind is None:
            skipped.append(path)
            continue
        checked.append(path)
        if isinstance(content, bytes):
            try:
                content = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                report.add(path, "encoding", f"not valid UTF-8: {exc.reason} at byte {exc.start}")
                continue
        texts = _CHECKERS[kind](path, content.removeprefix(_BOM), report)
        _check_neutrality(path, texts, pattern, report)
    for path in sorted(set(required_files) - set(files)):
        report.add(path, "missing_file", "required file is missing")

    findings = sorted(
        report.findings,
        key=lambda f: (f["file"], f["check"], f["line"] or 0, f["message"]),
    )
    counts = {check: sum(1 for f in findings if f["check"] == check) for check in CHECKS}
    return {
        "ok": not findings,
        "checked": checked,
        "skipped": skipped,
        "findings": findings,
        "counts": counts,
    }


def load_portal_files(out_dir: str | Path) -> dict[str, bytes]:
    """Read every file under ``out_dir`` keyed by its ``/``-separated relative path."""
    root = Path(out_dir)
    if not root.is_dir():
        raise ValueError(f"out_dir is not a directory: {str(out_dir)!r}")
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def verify_portal_directory(out_dir: str | Path, **options: Any) -> dict[str, Any]:
    """Run :func:`verify_portal_publish` on the files under ``out_dir``."""
    return verify_portal_publish(load_portal_files(out_dir), **options)
