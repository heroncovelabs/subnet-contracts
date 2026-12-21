"""Merge a resident's overlapping civic .ics feeds into one calendar.

The public entry point is :func:`merge_ics_feeds`.  A resident's home address
is usually covered by several public bodies at once (town, county, state,
federal), and their published iCalendar feeds often repost the same meeting.
This module parses every ``VEVENT`` from those feeds, collapses duplicates and
renders a single RFC 5545 ``VCALENDAR`` stream.

Parsing
-------
Each feed is the text (``str`` or UTF-8 ``bytes``) of an iCalendar document.
Folded lines are unfolded, property parameters are honoured (quoted values
included) and TEXT values are unescaped.  ``DTSTART``/``DTEND`` may be:

- UTC date-times (``20260310T230000Z``);
- local date-times with an IANA ``TZID`` parameter, resolved with
  :mod:`zoneinfo` so daylight-saving offsets are applied correctly;
- floating date-times, interpreted in the feed's ``X-WR-TIMEZONE`` (a
  :class:`ValueError` is raised when the feed declares none);
- all-day dates (``VALUE=DATE``).

When ``DTEND`` is missing it is derived from ``DURATION`` if present.  A
``DTEND`` equal to ``DTSTART`` is dropped; one before ``DTSTART`` is an error.
Recurring events (``RRULE``, ``RDATE``, ``EXDATE``, ``RECURRENCE-ID``) are
rejected with :class:`ValueError` because expanding them is out of scope.

Deduplication
-------------
Two events are the same meeting when they share a source ``UID`` or when they
have the same summary (case- and whitespace-insensitive) and the same start
instant.  The relation is transitive.  Within a group the event with the
highest ``SEQUENCE``, then latest ``LAST-MODIFIED``, then latest ``DTSTAMP``
wins; fields it lacks (end, location, description, URL) are filled from the
other copies.  Remote-meeting URLs (Zoom, Webex, Teams, Google Meet,
GoToMeeting) found in any copy's ``URL``, ``CONFERENCE``, ``LOCATION``,
``DESCRIPTION`` or vendor ``X-`` properties are collected for the merged event.

Output
------
All date-times are emitted in UTC, so no ``VTIMEZONE`` is needed.  Each merged
event gets a stable UID: a SHA-256 digest of the smallest source UID in its
group, so the result does not depend on feed order and survives rescheduling.
Remote-meeting URLs are emitted as RFC 7986 ``CONFERENCE`` properties.  Events
are sorted by start, summary and UID; lines end with CRLF and are folded at 75
octets without splitting UTF-8 characters.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = ["REMOTE_MEETING_HOSTS", "merge_ics_feeds"]

PRODID = "-//Sunlight on Government//Resident Civic Calendar//EN"
UID_DOMAIN = "resident-calendar.sunlight.subnet-contracts"
DEFAULT_CALENDAR_NAME = "My Civic Calendar"

REMOTE_MEETING_HOSTS: tuple[str, ...] = (
    "zoom.us",
    "zoomgov.com",
    "webex.com",
    "teams.microsoft.com",
    "teams.live.com",
    "meet.google.com",
    "gotomeeting.com",
    "meet.goto.com",
)

_REMOTE_URL_PROPERTIES = (
    "URL",
    "CONFERENCE",
    "LOCATION",
    "DESCRIPTION",
    "X-GOOGLE-CONFERENCE",
    "X-MICROSOFT-SKYPETEAMSMEETINGURL",
    "X-MICROSOFT-ONLINEMEETINGCONFLINK",
)
_RECURRENCE_PROPERTIES = ("RRULE", "RDATE", "EXDATE", "RECURRENCE-ID")

_MAX_LINE_OCTETS = 75
_URL_RE = re.compile(r"https?://[^\s<>\"'\[\]{}|\\^`]+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?)'\""
_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DATETIME_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$")
_DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$"
)


def _unfold(text: str) -> list[str]:
    text = text.removeprefix("\N{ZERO WIDTH NO-BREAK SPACE}").replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw in text.split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw.strip():
            lines.append(raw)
    return lines


def _split_outside_quotes(text: str, separator: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == separator and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _parse_content_line(line: str) -> tuple[str, dict[str, str], str]:
    quoted = False
    for position, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            head, value = line[:position], line[position + 1 :]
            break
    else:
        raise ValueError(f"malformed content line: {line!r}")
    name, *raw_params = _split_outside_quotes(head, ";")
    params: dict[str, str] = {}
    for raw in raw_params:
        key, _, param_value = raw.partition("=")
        params[key.strip().upper()] = param_value.strip().strip('"')
    return name.strip().upper(), params, value


def _unescape_text(value: str) -> str:
    return re.sub(
        r"\\(.)",
        lambda match: "\n" if match.group(1) in "nN" else match.group(1),
        value,
    )


def _escape_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _resolve_zone(name: str, field: str) -> ZoneInfo:
    try:
        return ZoneInfo(name.strip().lstrip("/"))
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"{field} uses an unknown time zone: {name!r}") from None


def _parse_when(
    value: str, params: dict[str, str], default_tz: str | None, field: str
) -> date | datetime:
    """Return a ``date`` for all-day values, otherwise a UTC ``datetime``."""
    value = value.strip()
    date_match = _DATE_RE.match(value)
    if date_match and params.get("VALUE", "DATE").upper() == "DATE":
        return date(*map(int, date_match.groups()))
    match = _DATETIME_RE.match(value)
    if not match:
        raise ValueError(f"{field} is not a valid date or date-time: {value!r}")
    *parts, utc_marker = match.groups()
    local = datetime(*map(int, parts))
    if utc_marker:
        return local.replace(tzinfo=timezone.utc)
    zone_name = params.get("TZID") or default_tz
    if not zone_name:
        raise ValueError(f"{field} is a floating time and the feed declares no time zone: {value!r}")
    return local.replace(tzinfo=_resolve_zone(zone_name, field)).astimezone(timezone.utc)


def _parse_duration(value: str, field: str) -> timedelta:
    match = _DURATION_RE.match(value.strip())
    if not match or not any(match.groups()[1:]):
        raise ValueError(f"{field} is not a valid duration: {value!r}")
    sign, weeks, days, hours, minutes, seconds = match.groups()
    delta = timedelta(
        weeks=int(weeks or 0),
        days=int(days or 0),
        hours=int(hours or 0),
        minutes=int(minutes or 0),
        seconds=int(seconds or 0),
    )
    return -delta if sign == "-" else delta


def _format_when(moment: date | datetime) -> str:
    if isinstance(moment, datetime):
        return moment.strftime("%Y%m%dT%H%M%SZ")
    return moment.strftime("%Y%m%d")


def _when_property(name: str, moment: date | datetime) -> str:
    if isinstance(moment, datetime):
        return f"{name}:{_format_when(moment)}"
    return f"{name};VALUE=DATE:{_format_when(moment)}"


def _remote_urls(text: str) -> list[str]:
    urls = []
    for match in _URL_RE.finditer(text):
        url = match.group(0).rstrip(_URL_TRAILING)
        host = (urlsplit(url).hostname or "").lower()
        if any(host == known or host.endswith("." + known) for known in REMOTE_MEETING_HOSTS):
            urls.append(url)
    return urls


def _summary_key(summary: str) -> str:
    return " ".join(summary.split()).casefold()


def _parse_event(
    properties: list[tuple[str, dict[str, str], str]], default_tz: str | None, label: str
) -> dict[str, Any]:
    first: dict[str, tuple[dict[str, str], str]] = {}
    remote: list[str] = []
    for name, params, value in properties:
        if name in _RECURRENCE_PROPERTIES:
            raise ValueError(f"{label}: recurring events ({name}) are not supported")
        first.setdefault(name, (params, value))
        if name in _REMOTE_URL_PROPERTIES:
            remote += _remote_urls(_unescape_text(value))

    def text(name: str) -> str | None:
        if name not in first:
            return None
        return _unescape_text(first[name][1]).strip() or None

    def when(name: str) -> date | datetime | None:
        if name not in first:
            return None
        params, value = first[name]
        return _parse_when(value, params, default_tz, f"{label} {name}")

    def stamp(name: str) -> datetime:
        moment = when(name) or start
        if isinstance(moment, datetime):
            return moment
        return datetime(moment.year, moment.month, moment.day, tzinfo=timezone.utc)

    start = when("DTSTART")
    if start is None:
        raise ValueError(f"{label} is missing DTSTART")
    end = when("DTEND")
    if end is None and "DURATION" in first:
        end = start + _parse_duration(first["DURATION"][1], f"{label} DURATION")
    if end is not None:
        if type(end) is not type(start):
            raise ValueError(f"{label}: DTSTART and DTEND must both be dates or both date-times")
        if end < start:
            raise ValueError(f"{label}: DTEND is earlier than DTSTART")
        if end == start:
            end = None

    sequence = text("SEQUENCE") or "0"
    if not sequence.isdigit():
        raise ValueError(f"{label}: SEQUENCE must be a non-negative integer: {sequence!r}")
    summary = text("SUMMARY") or ""
    start_text = _format_when(start)
    return {
        "source_uid": text("UID") or f"{start_text}\x1f{_summary_key(summary)}",
        "summary": summary,
        "start": start,
        "end": end,
        "location": text("LOCATION"),
        "description": text("DESCRIPTION"),
        "url": text("URL"),
        "status": (text("STATUS") or "").upper() or None,
        "sequence": int(sequence),
        "last_modified": stamp("LAST-MODIFIED"),
        "dtstamp": stamp("DTSTAMP"),
        "slot": (_summary_key(summary), start_text),
        "remote_urls": remote,
    }


def _parse_feed(index: int, feed: Any) -> list[dict[str, Any]]:
    if isinstance(feed, (bytes, bytearray)):
        feed = bytes(feed).decode("utf-8")
    if not isinstance(feed, str):
        raise TypeError(f"feed {index} must be str or bytes, got {type(feed).__name__}")
    lines = [_parse_content_line(line) for line in _unfold(feed)]
    if not lines or lines[0][0] != "BEGIN" or lines[0][2].strip().upper() != "VCALENDAR":
        raise ValueError(f"feed {index} is not a VCALENDAR document")

    default_tz = next((value.strip() for name, _, value in lines if name == "X-WR-TIMEZONE"), None)
    events: list[dict[str, Any]] = []
    stack: list[str] = []
    current: list[tuple[str, dict[str, str], str]] | None = None
    for name, params, value in lines:
        if name == "BEGIN":
            stack.append(value.strip().upper())
            if stack[-1] == "VEVENT":
                current = []
        elif name == "END":
            component = value.strip().upper()
            if not stack or stack.pop() != component:
                raise ValueError(f"feed {index} has unbalanced END:{component}")
            if component == "VEVENT":
                label = f"feed {index} event {len(events)}"
                events.append(_parse_event(current or [], default_tz, label))
                current = None
        elif current is not None and stack[-1] == "VEVENT":
            current.append((name, params, value))
    if stack:
        raise ValueError(f"feed {index} is missing END:{stack[-1]}")
    return events


def _group_duplicates(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    parent = list(range(len(events)))

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    owner: dict[tuple[str, Any], int] = {}
    for index, event in enumerate(events):
        for key in (("uid", event["source_uid"]), ("slot", event["slot"])):
            if key in owner:
                parent[find(index)] = find(owner[key])
            else:
                owner[key] = index

    groups: dict[int, list[dict[str, Any]]] = {}
    for index, event in enumerate(events):
        groups.setdefault(find(index), []).append(event)
    return list(groups.values())


def _merge_group(group: list[dict[str, Any]]) -> dict[str, Any]:
    ranked = sorted(
        group,
        key=lambda e: (
            e["sequence"],
            e["last_modified"],
            e["dtstamp"],
            e["source_uid"],
            e["summary"],
            e["description"] or "",
        ),
        reverse=True,
    )
    merged = dict(ranked[0])
    for field in ("end", "location", "description", "url", "status"):
        if merged[field] is None:
            merged[field] = next((e[field] for e in ranked if e[field] is not None), None)
    merged["dtstamp"] = max(e["dtstamp"] for e in group)
    merged["remote_urls"] = sorted({url for e in group for url in e["remote_urls"]})
    stable_key = min(e["source_uid"] for e in group)
    merged["uid"] = f"{hashlib.sha256(stable_key.encode('utf-8')).hexdigest()[:32]}@{UID_DOMAIN}"
    return merged


def _event_lines(event: dict[str, Any]) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event['uid']}",
        f"DTSTAMP:{_format_when(event['dtstamp'])}",
        _when_property("DTSTART", event["start"]),
    ]
    if event["end"] is not None:
        lines.append(_when_property("DTEND", event["end"]))
    lines.append(f"SUMMARY:{_escape_text(event['summary'])}")
    if event["location"] is not None:
        lines.append(f"LOCATION:{_escape_text(event['location'])}")
    if event["description"] is not None:
        lines.append(f"DESCRIPTION:{_escape_text(event['description'])}")
    url = event["url"] or (event["remote_urls"][0] if event["remote_urls"] else None)
    if url is not None:
        lines.append(f"URL:{url}")
    lines += [f"CONFERENCE;VALUE=URI:{remote}" for remote in event["remote_urls"]]
    if event["sequence"]:
        lines.append(f"SEQUENCE:{event['sequence']}")
    if event["status"] is not None:
        lines.append(f"STATUS:{event['status']}")
    lines.append("END:VEVENT")
    return lines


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


def merge_ics_feeds(
    feeds: Iterable[str | bytes], *, calendar_name: str = DEFAULT_CALENDAR_NAME
) -> str:
    """Merge iCalendar feeds into one deduplicated ``VCALENDAR`` document.

    ``feeds`` is an iterable of iCalendar texts (``str`` or UTF-8 ``bytes``).
    Raises :class:`TypeError` for a non-text feed and :class:`ValueError` for
    malformed calendars, unknown time zones, floating times without a feed
    time zone, recurring events, or an empty ``calendar_name``.

    Returns the calendar text with CRLF line endings.
    """
    if isinstance(feeds, (str, bytes, bytearray)):
        raise TypeError("feeds must be an iterable of iCalendar documents")
    if not isinstance(calendar_name, str) or not calendar_name.strip():
        raise ValueError("calendar_name must be a non-empty string")

    events = [event for index, feed in enumerate(feeds) for event in _parse_feed(index, feed)]
    merged = [_merge_group(group) for group in _group_duplicates(events)]
    merged.sort(key=lambda e: (_format_when(e["start"]), _summary_key(e["summary"]), e["uid"]))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_text(' '.join(calendar_name.split()))}",
        "X-WR-TIMEZONE:UTC",
    ]
    for event in merged:
        lines += _event_lines(event)
    lines.append("END:VCALENDAR")

    physical = [segment for line in lines for segment in _fold(line)]
    return "\r\n".join(physical) + "\r\n"
