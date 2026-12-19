"""RFC 5545 reminder calendars for upcoming public hearings.

:func:`build_hearing_reminder_ics` turns :class:`HearingEvent` records for
municipal, state and federal public hearings into one ``VCALENDAR`` document.
Every hearing becomes a ``VEVENT`` carrying two ``VALARM`` reminders, 24 hours
and 2 hours before the start.  Only the recorded schedule facts are published:
the public body, government level, title, time, physical address, remote
(Zoom/livestream) link and official agenda URL.  No commentary is added.

Output is deterministic: times are emitted in UTC, UIDs are SHA-256 digests of
the level and source hearing id, events are sorted by start then UID, and
``DTSTAMP`` comes from the caller's ``generated_at``.  Lines end with CRLF and
are folded at 75 octets without splitting UTF-8 characters.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable
from urllib.parse import urlsplit

__all__ = [
    "GOVERNMENT_LEVELS",
    "REMINDER_OFFSETS",
    "HearingEvent",
    "build_hearing_reminder_ics",
]

GOVERNMENT_LEVELS: tuple[str, ...] = ("municipal", "state", "federal")
REMINDER_OFFSETS: tuple[timedelta, ...] = (timedelta(hours=24), timedelta(hours=2))

PRODID = "-//Sunlight on Government//Public Hearing Reminders//EN"
UID_DOMAIN = "sunlight.subnet-contracts"
CALENDAR_NAME = "Sunlight on Government - Public Hearing Reminders"

_MAX_LINE_OCTETS = 75
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\"<>\\^`{|}]")


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ValueError(f"{field} must not be empty")
    if _FORBIDDEN_CONTROL.search(text):
        raise ValueError(f"{field} contains control characters")
    return text


def _require_url(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if _URL_UNSAFE.search(value):
        raise ValueError(f"{field} contains characters not allowed in a URI: {value!r}")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{field} must be an absolute http(s) URL: {value!r}")
    return value


def _require_aware(value: object, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(timezone.utc).replace(microsecond=0)


@dataclass(frozen=True)
class HearingEvent:
    """One scheduled public hearing.

    ``start``/``end`` must be timezone-aware and are normalized to UTC.  At
    least one of ``address`` (physical venue) and ``remote_url`` (Zoom or
    livestream link) is required; ``agenda_url`` is always required.
    """

    hearing_id: str
    title: str
    level: str
    body: str
    start: datetime
    agenda_url: str
    address: str | None = None
    remote_url: str | None = None
    end: datetime | None = None

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        set_field(self, "hearing_id", _require_text(self.hearing_id, "hearing_id"))
        set_field(self, "title", _require_text(self.title, "title"))
        set_field(self, "body", _require_text(self.body, "body"))
        if self.level not in GOVERNMENT_LEVELS:
            raise ValueError(f"level must be one of {', '.join(GOVERNMENT_LEVELS)}: {self.level!r}")
        set_field(self, "start", _require_aware(self.start, "start"))
        if self.end is not None:
            set_field(self, "end", _require_aware(self.end, "end"))
            if self.end <= self.start:
                raise ValueError("end must be later than start")
        set_field(self, "agenda_url", _require_url(self.agenda_url, "agenda_url"))
        if self.address is not None:
            set_field(self, "address", _require_text(self.address, "address"))
        if self.remote_url is not None:
            set_field(self, "remote_url", _require_url(self.remote_url, "remote_url"))
        if self.address is None and self.remote_url is None:
            raise ValueError("a hearing needs a physical address, a remote_url, or both")

    @property
    def uid(self) -> str:
        key = "\x1f".join((self.level, self.hearing_id))
        return f"{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}@{UID_DOMAIN}"


def _format_utc(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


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


def _event_lines(event: HearingEvent, dtstamp: str) -> list[str]:
    level_label = event.level.capitalize()
    details = [f"Public body: {event.body}", f"Level: {level_label}"]
    if event.address is not None:
        details.append(f"Address: {event.address}")
    if event.remote_url is not None:
        details.append(f"Remote access: {event.remote_url}")
    details.append(f"Official agenda: {event.agenda_url}")

    lines = [
        "BEGIN:VEVENT",
        f"UID:{event.uid}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART:{_format_utc(event.start)}",
    ]
    if event.end is not None:
        lines.append(f"DTEND:{_format_utc(event.end)}")
    lines.append(f"SUMMARY:{_escape_text(event.title)}")
    lines.append(f"LOCATION:{_escape_text(event.address or event.remote_url)}")
    lines += [
        f"DESCRIPTION:{_escape_text(chr(10).join(details))}",
        f"URL:{event.agenda_url}",
    ]
    if event.remote_url is not None:
        lines.append(f"CONFERENCE;VALUE=URI;FEATURE=VIDEO:{event.remote_url}")
    lines += [
        f"CATEGORIES:Public hearing,{level_label}",
        "STATUS:CONFIRMED",
    ]
    for offset in REMINDER_OFFSETS:
        hours = int(offset.total_seconds()) // 3600
        reminder = f"Reminder: {event.title} starts in {hours} hours"
        lines += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"TRIGGER;RELATED=START:-PT{hours}H",
            f"DESCRIPTION:{_escape_text(reminder)}",
            "END:VALARM",
        ]
    lines.append("END:VEVENT")
    return lines


def build_hearing_reminder_ics(
    events: Iterable[HearingEvent],
    *,
    generated_at: datetime | None = None,
) -> str:
    """Render upcoming hearings as an .ics calendar with 24h and 2h alarms.

    ``generated_at`` (timezone-aware, defaults to the current UTC time) is
    every event's ``DTSTAMP``; hearings starting before it are omitted as no
    longer upcoming.  Pass it explicitly for reproducible output.  Raises
    :class:`TypeError` for non-:class:`HearingEvent` items and
    :class:`ValueError` when two hearings share a UID.

    Returns the calendar text with CRLF line endings.
    """
    if generated_at is None:
        generated_at = datetime.now(timezone.utc)
    now = _require_aware(generated_at, "generated_at")

    hearings: list[HearingEvent] = []
    seen: set[str] = set()
    for index, event in enumerate(events):
        if not isinstance(event, HearingEvent):
            raise TypeError(f"event {index} must be a HearingEvent")
        if event.uid in seen:
            raise ValueError(f"duplicate hearing UID: {event.uid}")
        seen.add(event.uid)
        if event.start >= now:
            hearings.append(event)
    hearings.sort(key=lambda e: (e.start, e.uid))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_text(CALENDAR_NAME)}",
        "X-WR-TIMEZONE:UTC",
    ]
    dtstamp = _format_utc(now)
    for event in hearings:
        lines += _event_lines(event, dtstamp)
    lines.append("END:VCALENDAR")

    physical = [segment for line in lines for segment in _fold(line)]
    return "\r\n".join(physical) + "\r\n"
