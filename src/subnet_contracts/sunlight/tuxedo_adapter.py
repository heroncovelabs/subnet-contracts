"""Sunlight adapter for Tuxedo, NY board agenda, minutes and document payloads.

Normalizes crawler payloads from the Village of Tuxedo Park and the Town of
Tuxedo into canonical public-record snapshots. The adapter measures *records*
only: it reads a fixed set of structural keys (body, dates, links, document
types) and never copies free text such as titles, attendee lists or authors
into its output, so no personal names can leak into a snapshot.

Each payload is a mapping with these recognised keys:

- ``jurisdiction`` (str, optional): e.g. ``"Village of Tuxedo Park"`` or
  ``"Town of Tuxedo"``. When absent it is inferred from ``body``.
- ``body`` (str): board label, e.g. ``"Planning Board"``.
- ``base_url`` (str, optional): resolves relative links in a PDF link index.
- ``documents`` (list): document-list / PDF link index entries. Each entry is
  either a bare URL string or a mapping with ``url``/``href``, optional
  ``title``/``text``, ``date``/``meeting_date``, ``type`` and ``body``.
- ``meetings`` (list): dated board packets, each a mapping with ``date`` and
  any of ``agenda_url``, ``minutes_url`` and ``packet_url``.

Meeting dates come from an explicit date field first, then the entry title,
then the link's file name. Undated records are kept with ``meeting_date=None``.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

METHODOLOGY_VERSION = "sunlight.tuxedo-adapter.v1"

VILLAGE_OF_TUXEDO_PARK = "village_of_tuxedo_park"
TOWN_OF_TUXEDO = "town_of_tuxedo"
JURISDICTIONS = frozenset({VILLAGE_OF_TUXEDO_PARK, TOWN_OF_TUXEDO})

DOCUMENT_TYPES = ("agenda", "minutes", "board_packet", "resolution", "notice", "other")

# Ordered: the first matching rule wins ("Agenda Packet" is a packet).
_BODY_RULES = (
    ("zoning_board_of_appeals", re.compile(r"\bzoning\b|\bzba\b|\bappeals\b")),
    ("board_of_architectural_review", re.compile(r"architectural\s+review|\bbar\b")),
    ("planning_board", re.compile(r"\bplanning\b")),
    ("conservation_board", re.compile(r"\bconservation\b|\benvironmental\b")),
    ("board_of_trustees", re.compile(r"\btrustees?\b")),
    ("town_board", re.compile(r"\btown\s+board\b|\btown\s+council\b")),
)
_DOCUMENT_TYPE_RULES = (
    ("board_packet", re.compile(r"\bpackets?\b")),
    ("minutes", re.compile(r"\bminutes?\b")),
    ("agenda", re.compile(r"\bagendas?\b")),
    ("resolution", re.compile(r"\bresolutions?\b")),
    ("notice", re.compile(r"\bnotices?\b|public\s+hearing")),
)
_MEETING_LINK_KEYS = (
    ("agenda_url", "agenda"),
    ("minutes_url", "minutes"),
    ("packet_url", "board_packet"),
)
_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".htm": "text/html",
    ".html": "text/html",
}

_MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})[-_.](\d{1,2})[-_.](\d{1,2})(?!\d)")
_US_DATE = re.compile(r"(?<!\d)(\d{1,2})[-_./](\d{1,2})[-_./](\d{4}|\d{2})(?!\d)")
_COMPACT_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)")
_NAMED_DATE = re.compile(
    r"\b(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?[\s-]+"
    r"(\d{1,2})(?:st|nd|rd|th)?,?[\s-]+(\d{4})\b"
)


@dataclass(frozen=True)
class TuxedoBody:
    jurisdiction: Optional[str]
    body: str


@dataclass(frozen=True)
class TuxedoRecord:
    record_id: str
    jurisdiction: str
    body: str
    document_type: str
    meeting_date: Optional[str]
    url: str
    media_type: Optional[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "jurisdiction": self.jurisdiction,
            "body": self.body,
            "document_type": self.document_type,
            "meeting_date": self.meeting_date,
            "url": self.url,
            "media_type": self.media_type,
        }


@dataclass(frozen=True)
class TuxedoSnapshot:
    records: tuple[TuxedoRecord, ...]
    skipped: Mapping[str, int] = field(default_factory=dict)
    methodology_version: str = METHODOLOGY_VERSION

    @property
    def dated_count(self) -> int:
        return sum(1 for record in self.records if record.meeting_date is not None)

    def counts_by_document_type(self) -> dict[str, int]:
        counts = Counter(record.document_type for record in self.records)
        return {name: counts.get(name, 0) for name in DOCUMENT_TYPES}

    def to_dict(self) -> dict[str, Any]:
        return {
            "methodology_version": self.methodology_version,
            "record_count": len(self.records),
            "dated_count": self.dated_count,
            "counts_by_document_type": self.counts_by_document_type(),
            "skipped": dict(sorted(self.skipped.items())),
            "records": [record.to_dict() for record in self.records],
        }


def _lower_text(value: Any) -> str:
    return " ".join(value.lower().split()) if isinstance(value, str) else ""


def _classify_jurisdiction(text: str) -> Optional[str]:
    if "tuxedo park" in text or re.search(r"\bvillage\b|\btrustees?\b", text):
        return VILLAGE_OF_TUXEDO_PARK
    if re.search(r"\btown\b", text):
        return TOWN_OF_TUXEDO
    return None


def classify_tuxedo_body(label: Any, jurisdiction: Any = None) -> TuxedoBody:
    """Classify a board label into a canonical (jurisdiction, body) pair.

    An explicit ``jurisdiction`` wins over one inferred from ``label``; when
    neither identifies the Village or the Town, ``jurisdiction`` is ``None``.
    """
    text = _lower_text(label)
    body = next((name for name, pattern in _BODY_RULES if pattern.search(text)), "other")
    resolved = _classify_jurisdiction(_lower_text(jurisdiction)) or _classify_jurisdiction(text)
    return TuxedoBody(jurisdiction=resolved, body=body)


def _build_date(year: int, month: int, day: int) -> Optional[str]:
    if year < 100:
        year += 2000
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _parse_date(value: Any) -> Optional[str]:
    if isinstance(value, date):
        return _build_date(value.year, value.month, value.day)
    if not isinstance(value, str):
        return None
    text = value.lower()
    for match in _ISO_DATE.finditer(text):
        found = _build_date(int(match[1]), int(match[2]), int(match[3]))
        if found:
            return found
    for match in _US_DATE.finditer(text):
        found = _build_date(int(match[3]), int(match[1]), int(match[2]))
        if found:
            return found
    # Underscores are word characters, so file names need them spaced out.
    for match in _NAMED_DATE.finditer(text.replace("_", " ")):
        found = _build_date(int(match[3]), _MONTHS[match[1]], int(match[2]))
        if found:
            return found
    for match in _COMPACT_DATE.finditer(text):
        found = _build_date(int(match[1]), int(match[2]), int(match[3]))
        if found:
            return found
    return None


def _normalize_url(value: Any, base_url: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if isinstance(base_url, str) and base_url.strip():
        raw = urljoin(base_url.strip(), raw)
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    netloc = parts.netloc.lower()
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def _file_name(url: str) -> str:
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1])


def _media_type(url: str) -> Optional[str]:
    name = _file_name(url).lower()
    extension = name[name.rfind("."):] if "." in name else ""
    return _MEDIA_TYPES.get(extension)


def _document_type(explicit: Any, title: str, url: str) -> str:
    text = _lower_text(explicit)
    if text.replace(" ", "_") in DOCUMENT_TYPES:
        return text.replace(" ", "_")
    haystack = " ".join((text, title, _lower_text(_file_name(url)))).replace("_", " ")
    return next(
        (name for name, pattern in _DOCUMENT_TYPE_RULES if pattern.search(haystack)), "other"
    )


def _record_id(jurisdiction: str, body: str, url: str) -> str:
    digest = hashlib.sha256(f"{jurisdiction}|{body}|{url}".encode("utf-8")).hexdigest()
    return f"tuxedo-{digest[:16]}"


def _iter_entries(payload: Mapping[str, Any]) -> Iterable[Any]:
    """Yield document mappings (or bare URLs) from both payload shapes."""
    documents = payload.get("documents")
    if isinstance(documents, (list, tuple)):
        yield from documents
    meetings = payload.get("meetings")
    if isinstance(meetings, (list, tuple)):
        for meeting in meetings:
            if not isinstance(meeting, Mapping):
                yield None
                continue
            for key, document_type in _MEETING_LINK_KEYS:
                if key in meeting:
                    yield {
                        "url": meeting[key],
                        "type": document_type,
                        "date": meeting.get("date"),
                        "body": meeting.get("body"),
                    }


def normalize_tuxedo_packets(payloads: Iterable[Any]) -> TuxedoSnapshot:
    """Normalize Tuxedo board payloads into a deterministic public-record snapshot.

    Unusable entries are counted in ``skipped`` by reason instead of raising:
    ``malformed_payload``, ``malformed_entry``, ``invalid_url``,
    ``unknown_jurisdiction`` and ``duplicate_url``. Records are sorted by
    jurisdiction, body, meeting date (undated last), document type and URL.
    """
    if isinstance(payloads, Mapping):
        payloads = [payloads]
    records: dict[str, TuxedoRecord] = {}
    skipped: Counter[str] = Counter()
    for payload in payloads:
        if not isinstance(payload, Mapping):
            skipped["malformed_payload"] += 1
            continue
        for entry in _iter_entries(payload):
            if isinstance(entry, str):
                entry = {"url": entry}
            if not isinstance(entry, Mapping):
                skipped["malformed_entry"] += 1
                continue
            url = _normalize_url(entry.get("url") or entry.get("href"), payload.get("base_url"))
            if url is None:
                skipped["invalid_url"] += 1
                continue
            classified = classify_tuxedo_body(
                entry.get("body") or payload.get("body"), payload.get("jurisdiction")
            )
            if classified.jurisdiction is None:
                skipped["unknown_jurisdiction"] += 1
                continue
            if url in records:
                skipped["duplicate_url"] += 1
                continue
            title = _lower_text(entry.get("title") or entry.get("text"))
            meeting_date = (
                _parse_date(entry.get("date") or entry.get("meeting_date"))
                or _parse_date(title)
                or _parse_date(_file_name(url))
            )
            records[url] = TuxedoRecord(
                record_id=_record_id(classified.jurisdiction, classified.body, url),
                jurisdiction=classified.jurisdiction,
                body=classified.body,
                document_type=_document_type(entry.get("type"), title, url),
                meeting_date=meeting_date,
                url=url,
                media_type=_media_type(url),
            )
    ordered = sorted(
        records.values(),
        key=lambda r: (
            r.jurisdiction,
            r.body,
            r.meeting_date is None,
            r.meeting_date or "",
            DOCUMENT_TYPES.index(r.document_type),
            r.url,
        ),
    )
    return TuxedoSnapshot(records=tuple(ordered), skipped=dict(skipped))


__all__ = [
    "DOCUMENT_TYPES",
    "JURISDICTIONS",
    "METHODOLOGY_VERSION",
    "TOWN_OF_TUXEDO",
    "VILLAGE_OF_TUXEDO_PARK",
    "TuxedoBody",
    "TuxedoRecord",
    "TuxedoSnapshot",
    "classify_tuxedo_body",
    "normalize_tuxedo_packets",
]
