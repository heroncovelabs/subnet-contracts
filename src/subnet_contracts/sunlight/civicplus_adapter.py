"""Deterministic parsing of CivicPlus Agenda Center payloads.

Many municipalities publish meeting agendas, minutes and packets through the
CivicPlus Agenda Center.  :func:`parse_civicplus_meetings` turns the public
HTML listing pages or JSON payloads of such sites into canonical meeting
records with absolute official document links and ISO 8601 meeting dates.
:func:`normalize_civicplus_packet` wraps one fetched response into a record
carrying the body hash and completeness metadata, so gaps in a public record
fetch are measured rather than silently dropped.

Only the Python standard library is used.  No network access or wall-clock
time is consulted: the same input always produces the same output.
"""
from __future__ import annotations

import codecs
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

__all__ = ["parse_civicplus_meetings", "normalize_civicplus_packet"]

SOURCE = "civicplus"
_BOM = "\N{ZERO WIDTH NO-BREAK SPACE}"

_VIEWFILE_RE = re.compile(r"/AgendaCenter/ViewFile/(Agenda|Minutes)/(_\d{8}-\d+)", re.I)
_ITEM_RE = re.compile(r"/AgendaCenter/ViewFile/Item/\d+", re.I)
_AGENDA_ID_RE = re.compile(r"^_(\d{2})(\d{2})(\d{4})-\d+$")
_TEXT_DATE_RE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\b")
_NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:$|[T ])")
_DOTNET_DATE_RE = re.compile(r"^/Date\((-?\d+)([+-]\d{2})?(\d{2})?\)/$")
_CHARSET_RE = re.compile(r"charset\s*=\s*\"?([\w.:-]+)", re.I)

_MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_MONTHS = {name: number for number, name in enumerate(_MONTH_NAMES, 1)}
_MONTHS.update({name[:3]: number for name, number in list(_MONTHS.items())})
_MONTHS["sept"] = 9

_KIND_ORDER = ("agenda", "agenda_html", "packet", "minutes", "minutes_html", "attachment")
_GENERIC_LABELS = frozenset(
    {"agenda", "agenda packet", "download", "html", "minutes", "packet", "pdf",
     "previous versions", "view"}
)

_JSON_LIST_KEYS = ("meetings", "items", "agendas", "data", "results")
_ID_KEYS = ("id", "agendaid", "meetingid")
_CATEGORY_KEYS = ("category", "categoryname")
_TITLE_KEYS = ("title", "name", "meetingname", "agendatitle")
_DATE_KEYS = ("meetingdate", "date", "startdate", "agendadate")
_URL_FIELDS = (("agendaurl", "agenda"), ("packeturl", "packet"), ("minutesurl", "minutes"))
_DOCUMENT_LIST_KEYS = ("documents", "attachments", "files")
_DOCUMENT_URL_KEYS = ("url", "href", "link", "path")
_DOCUMENT_LABEL_KEYS = ("label", "title", "name")
_DOCUMENT_KIND_KEYS = ("kind", "type")


def _clean_text(value: Any) -> str | None:
    """Collapse whitespace in ``value``; return ``None`` for blank or non-text."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _build_date(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _parse_date(value: Any) -> str | None:
    """Parse the date formats CivicPlus payloads use into ``YYYY-MM-DD``."""
    text = _clean_text(value)
    if text is None:
        return None
    dotnet = _DOTNET_DATE_RE.match(text)
    if dotnet:
        moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(
            milliseconds=int(dotnet.group(1))
        )
        if dotnet.group(2):
            hours = int(dotnet.group(2))
            minutes = int(dotnet.group(3) or 0)
            moment += timedelta(hours=hours, minutes=minutes if hours >= 0 else -minutes)
        return moment.date().isoformat()
    iso = _ISO_DATE_RE.match(text)
    if iso:
        return _build_date(*(int(part) for part in iso.groups()))
    numeric = _NUMERIC_DATE_RE.search(text)
    if numeric:
        month, day, year = (int(part) for part in numeric.groups())
        return _build_date(year, month, day)
    for match in _TEXT_DATE_RE.finditer(text):
        month = _MONTHS.get(match.group(1).lower())
        if month is not None:
            return _build_date(int(match.group(3)), month, int(match.group(2)))
    return None


def _date_from_agenda_id(meeting_id: str) -> str | None:
    """CivicPlus agenda ids look like ``_MMDDYYYY-NNN``; recover the date."""
    match = _AGENDA_ID_RE.match(meeting_id)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    return _build_date(year, month, day)


def _absolute_url(href: Any, base_url: str) -> str | None:
    """Resolve ``href`` against ``base_url``; keep only HTTP(S) URLs."""
    text = href.strip() if isinstance(href, str) else ""
    if not text:
        return None
    parts = urlsplit(urljoin(base_url, text))
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, ""))


def _require_base_url(base_url: Any) -> str:
    url = _absolute_url(base_url, "") if isinstance(base_url, str) else None
    if url is None:
        raise ValueError("base_url: must be an absolute http(s) URL")
    return url


def _query_flag(query: dict[str, list[str]], name: str) -> bool:
    return any(value.lower() == "true" for value in query.get(name, ()))


def _classify(url: str) -> tuple[str, str | None] | None:
    """Return ``(kind, agenda_id)`` for an Agenda Center document URL."""
    parts = urlsplit(url)
    query = {key.lower(): values for key, values in parse_qs(parts.query).items()}
    match = _VIEWFILE_RE.search(parts.path)
    if match:
        base, meeting_id = match.group(1).lower(), match.group(2)
        if base == "agenda" and _query_flag(query, "packet"):
            return "packet", meeting_id
        if _query_flag(query, "html"):
            return f"{base}_html", meeting_id
        return base, meeting_id
    if _ITEM_RE.search(parts.path):
        return "attachment", None
    return None


def _document_format(kind: str, url: str) -> str:
    if kind.endswith("_html"):
        return "html"
    if kind != "attachment":
        return "pdf"
    last_segment = urlsplit(url).path.rsplit("/", 1)[-1]
    if "." in last_segment:
        return last_segment.rsplit(".", 1)[-1].lower()
    return "unknown"


class _MeetingSet:
    """Accumulates meetings keyed by id and counts dropped input."""

    def __init__(self) -> None:
        self._meetings: dict[str, dict[str, Any]] = {}
        self.skipped_records = 0
        self.skipped_documents = 0

    def meeting(
        self,
        meeting_id: str,
        *,
        category: str | None = None,
        title: str | None = None,
        meeting_date: str | None = None,
    ) -> dict[str, Any]:
        record = self._meetings.setdefault(
            meeting_id,
            {"meeting_id": meeting_id, "category": None, "title": None,
             "meeting_date": None, "documents": {}},
        )
        for key, value in (("category", category), ("title", title), ("meeting_date", meeting_date)):
            if record[key] is None and value:
                record[key] = value
        return record

    @staticmethod
    def add_document(record: dict[str, Any], kind: str, url: str, label: str | None) -> None:
        record["documents"].setdefault(
            url,
            {"kind": kind, "url": url, "label": label, "format": _document_format(kind, url)},
        )

    def records(self) -> list[dict[str, Any]]:
        result = []
        for record in self._meetings.values():
            documents = sorted(
                record["documents"].values(),
                key=lambda doc: (_KIND_ORDER.index(doc["kind"]), doc["url"]),
            )
            official = next(
                (doc["url"] for doc in documents if doc["kind"] == "agenda"),
                documents[0]["url"] if documents else None,
            )
            result.append({
                "meeting_id": record["meeting_id"],
                "category": record["category"],
                "title": record["title"],
                "meeting_date": record["meeting_date"] or _date_from_agenda_id(record["meeting_id"]),
                "official_url": official,
                "documents": documents,
            })
        result.sort(key=lambda r: (r["meeting_date"] or "", r["category"] or "", r["meeting_id"]))
        return result


class _AgendaCenterParser(HTMLParser):
    """Collects category headings, agenda rows and document links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self.loose_links: list[dict[str, Any]] = []
        self._category: str | None = None
        self._heading: list[str] | None = None
        self._row: dict[str, Any] | None = None
        self._anchor: tuple[str, list[str]] | None = None
        self._strong: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag == "h2":
            self._heading = []
        elif tag == "tr":
            self._row = {"category": self._category, "date_labels": [], "links": []}
        elif tag == "a":
            self._anchor = (attributes.get("href", ""), [])
        elif tag == "strong" and self._row is not None:
            self._strong = []
        if self._row is not None and attributes.get("aria-label"):
            self._row["date_labels"].append(attributes["aria-label"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "h2" and self._heading is not None:
            self._category = _clean_text("".join(self._heading))
            self._heading = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
        elif tag == "a" and self._anchor is not None:
            href, parts = self._anchor
            link = {"href": href, "label": _clean_text("".join(parts)), "category": self._category}
            (self._row["links"] if self._row is not None else self.loose_links).append(link)
            self._anchor = None
        elif tag == "strong" and self._strong is not None:
            if self._row is not None:
                self._row["date_labels"].append("".join(self._strong))
            self._strong = None

    def handle_data(self, data: str) -> None:
        for buffer in (self._heading, self._strong, self._anchor[1] if self._anchor else None):
            if buffer is not None:
                buffer.append(data)


def _title_candidate(kind: str, label: str | None) -> str | None:
    if kind in ("agenda", "agenda_html") and label and label.lower() not in _GENERIC_LABELS:
        return label
    return None


def _parse_html(text: str, base_url: str, meetings: _MeetingSet) -> None:
    parser = _AgendaCenterParser()
    parser.feed(text)
    parser.close()
    for row in parser.rows:
        classified = []
        for link in row["links"]:
            url = _absolute_url(link["href"], base_url)
            kind_and_id = _classify(url) if url else None
            if kind_and_id:
                classified.append((url, kind_and_id[0], kind_and_id[1], link["label"]))
        row_id = next((meeting_id for _, _, meeting_id, _ in classified if meeting_id), None)
        if row_id is None:
            meetings.skipped_documents += len(classified)
            continue
        row_date = next(filter(None, map(_parse_date, row["date_labels"])), None)
        title = next(filter(None, (_title_candidate(k, label) for _, k, _, label in classified)), None)
        meetings.meeting(row_id, category=row["category"], title=title, meeting_date=row_date)
        for url, kind, meeting_id, label in classified:
            record = meetings.meeting(meeting_id or row_id, category=row["category"])
            meetings.add_document(record, kind, url, label)
    for link in parser.loose_links:
        url = _absolute_url(link["href"], base_url)
        kind_and_id = _classify(url) if url else None
        if kind_and_id is None:
            continue
        kind, meeting_id = kind_and_id
        if meeting_id is None:
            meetings.skipped_documents += 1
            continue
        record = meetings.meeting(
            meeting_id, category=link["category"], title=_title_candidate(kind, link["label"])
        )
        meetings.add_document(record, kind, url, link["label"])


def _lookup(record: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    lowered = {str(key).lower(): value for key, value in record.items()}
    return next((lowered[key] for key in keys if lowered.get(key) not in (None, "")), None)


def _json_records(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, Mapping):
        nested = _lookup(data, _JSON_LIST_KEYS)
        if isinstance(nested, list):
            return nested
    raise ValueError("JSON payload must be a list of meetings or an object containing one")


def _json_documents(record: Mapping[str, Any], base_url: str) -> tuple[list[tuple], int]:
    """Return ``(url, kind, agenda_id, label)`` tuples and the invalid entry count."""
    entries: list[tuple[Any, str | None, Any]] = [
        (_lookup(record, (key,)), default_kind, None) for key, default_kind in _URL_FIELDS
    ]
    entries = [entry for entry in entries if entry[0] is not None]
    listed = _lookup(record, _DOCUMENT_LIST_KEYS)
    for item in listed if isinstance(listed, list) else ():
        if isinstance(item, Mapping):
            declared = _clean_text(_lookup(item, _DOCUMENT_KIND_KEYS))
            entries.append((
                _lookup(item, _DOCUMENT_URL_KEYS),
                declared.lower() if declared else None,
                _clean_text(_lookup(item, _DOCUMENT_LABEL_KEYS)),
            ))
        else:
            entries.append((None, None, None))
    documents, invalid = [], 0
    for href, declared_kind, label in entries:
        url = _absolute_url(href, base_url)
        if url is None:
            invalid += 1
            continue
        kind, agenda_id = _classify(url) or (None, None)
        if kind is None:
            kind = declared_kind if declared_kind in _KIND_ORDER else "attachment"
        documents.append((url, kind, agenda_id, label))
    return documents, invalid


def _parse_json(data: Any, base_url: str, meetings: _MeetingSet) -> None:
    for item in _json_records(data):
        if not isinstance(item, Mapping):
            meetings.skipped_records += 1
            continue
        documents, invalid = _json_documents(item, base_url)
        raw_id = _lookup(item, _ID_KEYS)
        if isinstance(raw_id, (str, int)) and not isinstance(raw_id, bool):
            meeting_id = _clean_text(str(raw_id))
        else:
            meeting_id = next((agenda_id for _, _, agenda_id, _ in documents if agenda_id), None)
        if meeting_id is None:
            meetings.skipped_records += 1
            continue
        meetings.skipped_documents += invalid
        record = meetings.meeting(
            meeting_id,
            category=_clean_text(_lookup(item, _CATEGORY_KEYS)),
            title=_clean_text(_lookup(item, _TITLE_KEYS)),
            meeting_date=_parse_date(_lookup(item, _DATE_KEYS)),
        )
        for url, kind, _, label in documents:
            meetings.add_document(record, kind, url, label)


def _parse(payload: Any, base_url: str, format_hint: str | None = None) -> tuple[_MeetingSet, str]:
    meetings = _MeetingSet()
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    if isinstance(payload, str):
        stripped = payload.lstrip(_BOM + " \t\r\n")
        payload_format = format_hint or ("json" if stripped[:1] in ("{", "[") else "html")
        if payload_format == "html":
            _parse_html(stripped, base_url, meetings)
            return meetings, "html"
        payload = json.loads(stripped)
    elif not isinstance(payload, (list, Mapping)):
        raise TypeError("payload: must be str, bytes, list or mapping")
    _parse_json(payload, base_url, meetings)
    return meetings, "json"


def parse_civicplus_meetings(payload: Any, *, base_url: str) -> list[dict[str, Any]]:
    """Parse an Agenda Center HTML page or JSON payload into meeting records.

    ``payload`` may be HTML or JSON text (``str`` or UTF-8 ``bytes``) or an
    already decoded JSON list/object.  Relative links resolve against
    ``base_url``; only HTTP(S) links are kept.  Each record has
    ``meeting_id``, ``category``, ``title``, ``meeting_date`` (ISO date or
    ``None``), ``official_url`` and ``documents``; records are sorted by date,
    category and id.  Malformed JSON raises :class:`ValueError`.
    """
    meetings, _ = _parse(payload, _require_base_url(base_url))
    return meetings.records()


def _parse_timestamp(value: Any) -> str:
    if isinstance(value, str):
        text = value.strip()
        try:
            value = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
        except ValueError:
            raise ValueError("fetched_at: must be an ISO 8601 timestamp") from None
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("fetched_at: must be a timezone-aware timestamp")
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decode_body(body: bytes, content_type: str | None) -> str:
    match = _CHARSET_RE.search(content_type or "")
    encoding = "utf-8"
    if match:
        try:
            encoding = codecs.lookup(match.group(1)).name
        except LookupError:
            pass
    return body.decode(encoding, errors="replace")


def _format_hint(content_type: str | None) -> str | None:
    lowered = (content_type or "").lower()
    if "json" in lowered:
        return "json"
    if "html" in lowered:
        return "html"
    return None


def normalize_civicplus_packet(packet: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize one fetched Agenda Center response into a canonical record.

    ``packet`` holds ``url`` (absolute HTTP(S)), ``fetched_at`` (timezone-aware
    ISO 8601), ``status`` (HTTP status code), ``body`` (``str`` or ``bytes``)
    and optionally ``content_type`` and ``truncated``.  Structural problems
    in the packet raise :class:`ValueError` or :class:`TypeError`; problems in
    the fetched content are reported under ``completeness["issues"]`` and make
    ``completeness["complete"]`` false.
    """
    if not isinstance(packet, Mapping):
        raise TypeError("packet: must be a mapping")
    source_url = _absolute_url(packet.get("url"), "")
    if source_url is None:
        raise ValueError("url: must be an absolute http(s) URL")
    fetched_at = _parse_timestamp(packet.get("fetched_at"))
    status = packet.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        raise ValueError("status: must be an HTTP status code")
    content_type = _clean_text(packet.get("content_type"))
    body = packet.get("body", b"")
    if isinstance(body, str):
        body = body.encode("utf-8")
    if not isinstance(body, bytes):
        raise TypeError("body: must be str or bytes")
    truncated = packet.get("truncated", False)
    if not isinstance(truncated, bool):
        raise TypeError("truncated: must be a bool")

    issues = []
    meetings, payload_format = _MeetingSet(), None
    if truncated:
        issues.append("truncated_body")
    if not 200 <= status <= 299:
        issues.append("http_status_not_ok")
    elif not body.strip():
        issues.append("empty_body")
    else:
        try:
            meetings, payload_format = _parse(
                _decode_body(body, content_type), source_url, _format_hint(content_type)
            )
        except ValueError:
            issues.append("unparseable_payload")
    records = meetings.records()
    if payload_format is not None and not records:
        issues.append("no_meetings_found")
    missing_date = sum(1 for record in records if record["meeting_date"] is None)
    for issue, count in (
        ("meetings_missing_date", missing_date),
        ("skipped_records", meetings.skipped_records),
        ("skipped_documents", meetings.skipped_documents),
    ):
        if count:
            issues.append(issue)

    return {
        "source": SOURCE,
        "source_url": source_url,
        "fetched_at": fetched_at,
        "http_status": status,
        "content_type": content_type,
        "payload_format": payload_format,
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "body_bytes": len(body),
        "meetings": records,
        "completeness": {
            "complete": not issues,
            "issues": sorted(issues),
            "meeting_count": len(records),
            "document_count": sum(len(record["documents"]) for record in records),
            "meetings_missing_date": missing_date,
            "meetings_missing_agenda": sum(
                1 for record in records
                if not any(doc["kind"] == "agenda" for doc in record["documents"])
            ),
            "meetings_with_minutes": sum(
                1 for record in records
                if any(doc["kind"] in ("minutes", "minutes_html") for doc in record["documents"])
            ),
            "skipped_records": meetings.skipped_records,
            "skipped_documents": meetings.skipped_documents,
        },
    }
