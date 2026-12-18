"""Manhattan Community Board 7 (Upper West Side, NYC) agenda adapter.

Normalizes public records published by Manhattan Community Board 7 into
canonical :class:`AgendaDiffItem` records:

* :func:`normalize_cb7_calendar` handles committee calendar entries and
  public-hearing notices.
* :func:`normalize_cb7_resolutions` handles board resolution records.

The adapter measures records objectively: it reads only an allowlist of
factual fields (titles, dates, times, locations, committees, outcomes and vote
tallies) and ignores everything else, so personal names such as chairs,
sponsors or contacts and any free-form commentary never reach the output.
Every item must cite an official CB7 source URL.

Output is deterministic: item IDs are content-derived, committee tags are
canonical slugs, and items are sorted by date, time, committee and ID.  Only
the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

__all__ = [
    "AgendaDiffItem",
    "BODY",
    "normalize_cb7_calendar",
    "normalize_cb7_resolutions",
]

BODY = "nyc-manhattan-cb7"

# Official CB7 hosts mapped to the path prefixes that belong to the board.
_OFFICIAL_SOURCES = {
    "cbmanhattan.cityofnewyork.us": ("/cb7",),
    "www.nyc.gov": ("/html/mancb7", "/site/manhattancb7"),
    "nyc.gov": ("/html/mancb7", "/site/manhattancb7"),
}

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y")
_TIME_PATTERN = re.compile(
    r"^(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?:(?P<meridiem>[ap])\.?\s*m\.?)?$",
    re.IGNORECASE,
)

_COMMITTEE_ALIASES = {
    "bci": "business-consumer-issues",
    "board": "full-board",
    "general-board": "full-board",
    "parks-env": "parks-environment",
}
_COMMITTEE_SPLIT = re.compile(r"\s*[/;]\s*")
_SLUG_DROP_WORDS = frozenset({"and", "committee", "joint", "meeting", "of", "the"})

_CALENDAR_STATUSES = {
    "scheduled": "scheduled",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "postponed": "postponed",
    "rescheduled": "rescheduled",
}
_RESOLUTION_OUTCOMES = {
    "approved": "approved",
    "adopted": "approved",
    "passed": "approved",
    "approved with conditions": "approved_with_conditions",
    "conditionally approved": "approved_with_conditions",
    "disapproved": "disapproved",
    "denied": "disapproved",
    "failed": "failed",
    "tabled": "tabled",
    "withdrawn": "withdrawn",
}
_VOTE_KEYS = ("for", "against", "abstain", "present")


@dataclass(frozen=True)
class AgendaDiffItem:
    """One canonical public agenda record from Manhattan Community Board 7.

    ``kind`` is one of ``committee_meeting``, ``full_board_meeting``,
    ``public_hearing`` or ``resolution``.  ``status`` is the calendar status
    for meetings and hearings, or the recorded outcome for resolutions.
    ``vote`` holds ``(category, count)`` pairs in a fixed category order.
    """

    item_id: str
    body: str
    kind: str
    title: str
    date: str
    time: str | None
    location: str | None
    committee_tags: tuple[str, ...]
    source_url: str
    status: str
    resolution_number: str | None = None
    vote: tuple[tuple[str, int], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible representation of the item."""
        return {
            "item_id": self.item_id,
            "body": self.body,
            "kind": self.kind,
            "title": self.title,
            "date": self.date,
            "time": self.time,
            "location": self.location,
            "committee_tags": list(self.committee_tags),
            "source_url": self.source_url,
            "status": self.status,
            "resolution_number": self.resolution_number,
            "vote": dict(self.vote),
        }


def _clean_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _clean_text(value, label)


def _parse_date(value: Any, label: str) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _clean_text(value, label)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"{label}: unrecognized date {text!r}")


def _parse_time(value: Any, label: str) -> str | None:
    text = _optional_text(value, label)
    if text is None:
        return None
    match = _TIME_PATTERN.match(text)
    if match is None:
        raise ValueError(f"{label}: unrecognized time {text!r}")
    hour = int(match["hour"])
    minute = int(match["minute"] or 0)
    meridiem = (match["meridiem"] or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            raise ValueError(f"{label}: invalid 12-hour time {text!r}")
        hour = hour % 12 + (12 if meridiem == "p" else 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"{label}: invalid time {text!r}")
    return f"{hour:02d}:{minute:02d}"


def _official_url(value: Any, label: str) -> str:
    text = _clean_text(value, label)
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    prefixes = _OFFICIAL_SOURCES.get(host)
    if (
        parts.scheme.lower() != "https"
        or prefixes is None
        or parts.username is not None
        or parts.port is not None
        or not any(
            parts.path.lower() == prefix or parts.path.lower().startswith(prefix + "/")
            for prefix in prefixes
        )
    ):
        raise ValueError(f"{label}: not an official CB7 source URL: {text!r}")
    return urlunsplit(("https", host, parts.path, parts.query, ""))


def _committee_slug(name: str) -> str:
    words = re.findall(r"[a-z0-9]+", name.lower())
    slug = "-".join(word for word in words if word not in _SLUG_DROP_WORDS)
    slug = _COMMITTEE_ALIASES.get(slug, slug)
    if not slug:
        raise ValueError(f"committee: cannot derive a tag from {name!r}")
    return slug


def _committee_tags(value: Any, label: str) -> tuple[str, ...]:
    if isinstance(value, str):
        names = _COMMITTEE_SPLIT.split(_clean_text(value, label))
    elif isinstance(value, (list, tuple)) and value:
        names = [_clean_text(name, label) for name in value]
    else:
        raise ValueError(f"{label}: must be a non-empty string or list of strings")
    tags: list[str] = []
    for name in names:
        tag = _committee_slug(name)
        if tag not in tags:
            tags.append(tag)
    return tuple(tags)


def _lookup(value: Any, table: Mapping[str, str], label: str, default: str | None) -> str:
    if value is None and default is not None:
        return default
    key = _clean_text(value, label).lower()
    if key not in table:
        raise ValueError(f"{label}: unrecognized value {value!r}")
    return table[key]


def _vote(value: Any, label: str) -> tuple[tuple[str, int], ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be a mapping of vote counts")
    unknown = set(value) - set(_VOTE_KEYS)
    if unknown:
        raise ValueError(f"{label}: unknown vote categories {sorted(map(str, unknown))}")
    tally = []
    for key in _VOTE_KEYS:
        if key not in value:
            continue
        count = value[key]
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError(f"{label}.{key}: must be a non-negative integer")
        tally.append((key, count))
    return tuple(tally)


def _item_id(prefix: str, *parts: Any) -> str:
    canonical = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return f"{BODY}:{prefix}:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:16]}"


def _calendar_kind(entry: Mapping[str, Any], title: str, tags: tuple[str, ...], label: str) -> str:
    raw = entry.get("type")
    if raw is not None:
        kind = _clean_text(raw, f"{label}.type").lower().replace("-", " ")
        if "hearing" in kind:
            return "public_hearing"
        if "meeting" not in kind:
            raise ValueError(f"{label}.type: unrecognized value {raw!r}")
    elif "public hearing" in title.lower():
        return "public_hearing"
    return "full_board_meeting" if tags == ("full-board",) else "committee_meeting"


def _sorted_unique(items: list[AgendaDiffItem]) -> list[AgendaDiffItem]:
    by_id: dict[str, AgendaDiffItem] = {}
    for item in items:
        existing = by_id.setdefault(item.item_id, item)
        if existing != item:
            raise ValueError(f"conflicting records share item_id {item.item_id!r}")
    return sorted(
        by_id.values(),
        key=lambda item: (item.date, item.time or "", item.committee_tags, item.item_id),
    )


def _records(records: Iterable[Mapping[str, Any]], name: str) -> list[Mapping[str, Any]]:
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError(f"{name}: expected an iterable of mappings")
    result = list(records)
    for index, record in enumerate(result):
        if not isinstance(record, Mapping):
            raise TypeError(f"{name}[{index}]: expected a mapping")
    return result


def normalize_cb7_calendar(entries: Iterable[Mapping[str, Any]]) -> list[AgendaDiffItem]:
    """Normalize CB7 committee calendar entries and public-hearing notices.

    Each entry requires ``title``, ``committee`` (a name, a ``/``- or
    ``;``-separated list of names, or a list of names), ``date`` and ``url``.
    Optional fields are ``time``, ``location``, ``type`` (``meeting`` or
    ``public hearing``; inferred from the title when absent) and ``status``.
    Exact duplicates collapse to one item; conflicting duplicates raise
    :class:`ValueError`.
    """
    items = []
    for index, entry in enumerate(_records(entries, "entries")):
        label = f"entries[{index}]"
        title = _clean_text(entry.get("title"), f"{label}.title")
        tags = _committee_tags(entry.get("committee"), f"{label}.committee")
        kind = _calendar_kind(entry, title, tags, label)
        day = _parse_date(entry.get("date"), f"{label}.date")
        time = _parse_time(entry.get("time"), f"{label}.time")
        items.append(
            AgendaDiffItem(
                item_id=_item_id("calendar", kind, day, time, tags, title),
                body=BODY,
                kind=kind,
                title=title,
                date=day,
                time=time,
                location=_optional_text(entry.get("location"), f"{label}.location"),
                committee_tags=tags,
                source_url=_official_url(entry.get("url"), f"{label}.url"),
                status=_lookup(
                    entry.get("status"), _CALENDAR_STATUSES, f"{label}.status", "scheduled"
                ),
            )
        )
    return _sorted_unique(items)


def normalize_cb7_resolutions(records: Iterable[Mapping[str, Any]]) -> list[AgendaDiffItem]:
    """Normalize CB7 board resolution records.

    Each record requires ``title``, ``committee``, ``date`` (the date the board
    acted), ``url`` and ``outcome``.  Optional fields are ``number`` (the
    board's resolution identifier) and ``vote``, a mapping with any of the
    non-negative integer counts ``for``, ``against``, ``abstain`` and
    ``present``.  Exact duplicates collapse to one item; conflicting
    duplicates raise :class:`ValueError`.
    """
    items = []
    for index, record in enumerate(_records(records, "records")):
        label = f"records[{index}]"
        title = _clean_text(record.get("title"), f"{label}.title")
        tags = _committee_tags(record.get("committee"), f"{label}.committee")
        day = _parse_date(record.get("date"), f"{label}.date")
        number = _optional_text(record.get("number"), f"{label}.number")
        identity = (number,) if number is not None else (day, tags, title)
        items.append(
            AgendaDiffItem(
                item_id=_item_id("resolution", *identity),
                body=BODY,
                kind="resolution",
                title=title,
                date=day,
                time=None,
                location=None,
                committee_tags=tags,
                source_url=_official_url(record.get("url"), f"{label}.url"),
                status=_lookup(record.get("outcome"), _RESOLUTION_OUTCOMES, f"{label}.outcome", None),
                resolution_number=number,
                vote=_vote(record.get("vote"), f"{label}.vote"),
            )
        )
    return _sorted_unique(items)
