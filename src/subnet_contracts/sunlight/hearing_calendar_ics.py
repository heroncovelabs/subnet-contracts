"""Deterministic RFC 5545 iCalendar feeds for public meetings and hearings.

The public entry point is :func:`render_public_hearings_ics`.  It turns a list
of public meeting, public hearing and public comment deadline records for the
pilot jurisdictions into a single ``VCALENDAR`` document that any calendar
client can subscribe to.  Only the recorded schedule facts are published: the
public body, the event type, its title, time, location and the official agenda
URL.  No commentary about the body or its members is added.

Events
------
Each event is a mapping with these keys:

``jurisdiction_id`` (required)
    An id from :data:`~subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`.
``kind`` (required)
    One of :data:`EVENT_KINDS`: ``"meeting"``, ``"hearing"`` or
    ``"comment_deadline"``.
``title`` (required)
    Non-empty text used as the ``SUMMARY``.
``start`` (required)
    Timezone-aware :class:`datetime.datetime` or ISO-8601 string with an
    explicit offset (a trailing ``Z`` is accepted).  For a comment deadline
    this is the deadline instant.
``agenda_url`` (required)
    Absolute ``http``/``https`` URL of the official agenda or docket.
``end`` (optional)
    Same format as ``start``; must be strictly later than ``start``.
``location`` (optional)
    Text used as the ``LOCATION``.
``event_id`` (optional)
    Stable source identifier.  When present it alone (with the jurisdiction)
    determines the UID, so rescheduling keeps the same calendar entry.

Determinism
-----------
All times are emitted in UTC (``YYYYMMDDTHHMMSSZ``) so no ``VTIMEZONE`` is
needed.  UIDs are SHA-256 digests of the jurisdiction and the source id (or of
jurisdiction, kind, start and title when no id is given).  Events are sorted
by start, jurisdiction, kind and UID.  ``DTSTAMP`` comes from the caller's
``generated_at`` rather than the wall clock.  Lines end with CRLF and are
folded at 75 octets without splitting UTF-8 characters.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from subnet_contracts.sunlight.pilot_roster import get_jurisdiction

__all__ = ["EVENT_KINDS", "render_public_hearings_ics"]

EVENT_KINDS: tuple[str, ...] = ("meeting", "hearing", "comment_deadline")

_KIND_LABELS = {
    "meeting": "Public meeting",
    "hearing": "Public hearing",
    "comment_deadline": "Public comment deadline",
}

PRODID = "-//Sunlight on Government//Public Hearings Calendar//EN"
UID_DOMAIN = "sunlight.subnet-contracts"
DEFAULT_CALENDAR_NAME = "Sunlight on Government - Public Hearings"

_MAX_LINE_OCTETS = 75
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\"<>\\^`{|}]")


def _parse_timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{field} is not a valid ISO-8601 timestamp: {value!r}") from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise TypeError(f"{field} must be a datetime or ISO-8601 string, got {type(value).__name__}")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset: {value!r}")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_utc(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


def _clean_text(value: Any, field: str, *, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        if required:
            raise ValueError(f"{field} must not be empty")
        return None
    if _FORBIDDEN_CONTROL.search(text):
        raise ValueError(f"{field} contains control characters")
    return text


def _validate_url(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if _URL_UNSAFE.search(value):
        raise ValueError(f"{field} contains characters not allowed in a URI: {value!r}")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{field} must be an absolute http(s) URL: {value!r}")
    return value


def _escape_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> list[str]:
    """Split one content line into RFC 5545 folded physical lines."""
    lines: list[str] = []
    current: list[str] = []
    size = 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > _MAX_LINE_OCTETS:
            lines.append("".join(current))
            current = [" "]
            size = 1
        current.append(char)
        size += width
    lines.append("".join(current))
    return lines


def _make_uid(jurisdiction_id: str, kind: str, start: datetime, title: str, event_id: str | None) -> str:
    if event_id is not None:
        key = "\x1f".join(("id", jurisdiction_id, event_id))
    else:
        key = "\x1f".join(("auto", jurisdiction_id, kind, _format_utc(start), title))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return f"{digest}@{UID_DOMAIN}"


def _normalize_event(index: int, event: Any) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise TypeError(f"event {index} must be a mapping")
    for key in ("jurisdiction_id", "kind", "title", "start", "agenda_url"):
        if key not in event:
            raise ValueError(f"event {index} is missing {key!r}")

    jurisdiction = get_jurisdiction(event["jurisdiction_id"])
    kind = event["kind"]
    if kind not in EVENT_KINDS:
        raise ValueError(f"event {index}: kind must be one of {', '.join(EVENT_KINDS)}")
    title = _clean_text(event["title"], f"event {index} title", required=True)
    start = _parse_timestamp(event["start"], f"event {index} start")
    end = None
    if event.get("end") is not None:
        end = _parse_timestamp(event["end"], f"event {index} end")
        if end <= start:
            raise ValueError(f"event {index}: end must be later than start")
    agenda_url = _validate_url(event["agenda_url"], f"event {index} agenda_url")
    location = _clean_text(event.get("location"), f"event {index} location", required=False)
    event_id = _clean_text(event.get("event_id"), f"event {index} event_id", required=False)

    return {
        "uid": _make_uid(jurisdiction.jurisdiction_id, kind, start, title, event_id),
        "jurisdiction": jurisdiction,
        "kind": kind,
        "title": title,
        "start": start,
        "end": end,
        "agenda_url": agenda_url,
        "location": location,
    }


def _event_lines(event: Mapping[str, Any], dtstamp: str) -> list[str]:
    jurisdiction = event["jurisdiction"]
    label = _KIND_LABELS[event["kind"]]
    description = "\n".join(
        (
            f"Jurisdiction: {jurisdiction.name}",
            f"Type: {label}",
            f"Official agenda: {event['agenda_url']}",
        )
    )
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event['uid']}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART:{_format_utc(event['start'])}",
    ]
    if event["end"] is not None:
        lines.append(f"DTEND:{_format_utc(event['end'])}")
    lines.append(f"SUMMARY:{_escape_text(event['title'])}")
    if event["location"] is not None:
        lines.append(f"LOCATION:{_escape_text(event['location'])}")
    lines += [
        f"DESCRIPTION:{_escape_text(description)}",
        f"URL:{event['agenda_url']}",
        f"CATEGORIES:{_escape_text(label)}",
        f"X-SUNLIGHT-JURISDICTION:{_escape_text(jurisdiction.jurisdiction_id)}",
        f"X-SUNLIGHT-EVENT-KIND:{event['kind']}",
        "STATUS:CONFIRMED",
        "TRANSP:TRANSPARENT",
        "END:VEVENT",
    ]
    return lines


def render_public_hearings_ics(
    events: Iterable[Mapping[str, Any]],
    *,
    generated_at: Any,
    calendar_name: str = DEFAULT_CALENDAR_NAME,
) -> str:
    """Render public meetings, hearings and comment deadlines as an .ics feed.

    ``generated_at`` (timezone-aware datetime or ISO-8601 string) is used as
    every event's ``DTSTAMP`` so identical input always yields identical
    output.  Raises :class:`TypeError` or :class:`ValueError` for malformed
    events, :class:`KeyError` for a jurisdiction not on the pilot roster, and
    :class:`ValueError` when two events resolve to the same UID.

    Returns the calendar text with CRLF line endings.
    """
    if isinstance(events, Mapping) or isinstance(events, (str, bytes, bytearray)):
        raise TypeError("events must be an iterable of mappings")
    dtstamp = _format_utc(_parse_timestamp(generated_at, "generated_at"))
    name = _clean_text(calendar_name, "calendar_name", required=True)

    normalized = [_normalize_event(index, event) for index, event in enumerate(events)]
    seen: set[str] = set()
    for event in normalized:
        if event["uid"] in seen:
            raise ValueError(f"duplicate event UID: {event['uid']}")
        seen.add(event["uid"])
    normalized.sort(
        key=lambda e: (e["start"], e["jurisdiction"].jurisdiction_id, e["kind"], e["uid"])
    )

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_text(name)}",
        "X-WR-TIMEZONE:UTC",
    ]
    for event in normalized:
        lines += _event_lines(event, dtstamp)
    lines.append("END:VCALENDAR")

    physical = [segment for line in lines for segment in _fold(line)]
    return "\r\n".join(physical) + "\r\n"
