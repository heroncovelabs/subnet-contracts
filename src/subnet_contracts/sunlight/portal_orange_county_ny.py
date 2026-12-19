"""Static civic portal for Orange County, NY as it touches Tuxedo.

Residents of the Village of Tuxedo Park and the Town of Tuxedo are also served
by the Orange County Legislature. This module turns a snapshot of official
county records -- Legislature and committee meetings, resolutions and public
hearings -- into a self-contained bundle any static host can serve:

* ``index.html`` summarises the snapshot and links to every other file;
* ``calendar.html`` lists the full Legislature's meetings, then each
  committee's calendar, upcoming (soonest first) then past (newest first);
* ``resolutions.html`` lists every resolution with its status;
* ``hearings.html`` lists public hearings and their comment deadlines;
* ``tuxedo.html`` collects the records that concern Tuxedo Park or the Town
  of Tuxedo;
* ``calendar.ics`` is an iCalendar feed of meetings and hearings;
* ``feed.xml`` is an Atom feed of meetings, hearings and resolutions.

Snapshot payload::

    {"generated_on": "2026-12-19",
     "site_url": "https://sunlight.example.org/orange-county-ny/",
     "meetings": [{"body": "County Legislature", "date": "2026-12-03",
                   "time": "14:00", "location": "Legislative Chambers",
                   "url": "https://www.orangecountygov.com/AgendaCenter/...",
                   "resolutions": ["2026-312"],
                   "municipalities": ["town-of-tuxedo"]}],
     "resolutions": [{"number": "2026-312", "title": "...",
                      "introduced_on": "2026-11-05", "status": "adopted",
                      "acted_on": "2026-12-03", "url": "https://...",
                      "municipalities": ["tuxedo-park"]}],
     "hearings": [{"title": "...", "date": "2026-12-03", "time": "13:30",
                   "location": "...", "comment_deadline": "2026-12-03",
                   "url": "https://...", "resolutions": ["2026-312"],
                   "municipalities": []}]}

Only ``generated_on`` is required at the top level. Every URL must be an
https URL on an official Orange County host (``orangecountygov.com`` or one of
its subdomains), so the portal is built strictly from county records. A
meeting or hearing concerns Tuxedo when it is tagged with a Tuxedo
municipality or takes up a resolution that is.

No clock is read: the same snapshot always yields byte-identical files. Pages
use inline CSS and no scripts or remote assets.
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Union
from urllib.parse import urlsplit

GENERATOR_VERSION = "sunlight.orange-county-ny-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/orange-county-ny/"
OFFICIAL_DOMAIN = "orangecountygov.com"
LEGISLATURE = "County Legislature"

TUXEDO_PARK = "tuxedo-park"
TOWN_OF_TUXEDO = "town-of-tuxedo"
MUNICIPALITY_LABELS = {
    TUXEDO_PARK: "Village of Tuxedo Park",
    TOWN_OF_TUXEDO: "Town of Tuxedo",
}

RESOLUTION_STATUSES = ("pending", "adopted", "failed", "tabled", "withdrawn")

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
RESOLUTIONS_FILE = "resolutions.html"
HEARINGS_FILE = "hearings.html"
TUXEDO_FILE = "tuxedo.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.xml"

TIMEZONE_ID = "America/New_York"
# US Eastern rules in force since 2007, so timed events need no external tz data.
_VTIMEZONE = (
    "BEGIN:VTIMEZONE",
    f"TZID:{TIMEZONE_ID}",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:-0500",
    "TZOFFSETTO:-0400",
    "TZNAME:EDT",
    "DTSTART:20070311T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:-0400",
    "TZOFFSETTO:-0500",
    "TZNAME:EST",
    "DTSTART:20071104T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
)

_RESOLUTION_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_SPACE = re.compile(r"\s+")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:64rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}"
)


@dataclass(frozen=True)
class Resolution:
    number: str
    title: str
    introduced_on: date
    status: str
    acted_on: Union[date, None]
    url: str
    municipalities: tuple[str, ...]


@dataclass(frozen=True)
class Event:
    """A Legislature or committee meeting, or a public hearing."""

    event_id: str
    kind: str  # "meeting" or "hearing"
    title: str
    date: date
    start_time: str
    location: str
    url: str
    resolutions: tuple[str, ...]
    municipalities: tuple[str, ...]
    comment_deadline: Union[date, None] = None


# --- input validation -------------------------------------------------------


def _text(value: Any, label: str, *, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    text = _SPACE.sub(" ", value).strip()
    if required and not text:
        raise ValueError(f"{label}: must be a non-empty string")
    return text


def _date(value: Any, label: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD)") from None


def _optional_date(value: Any, label: str) -> Union[date, None]:
    return None if value in (None, "") else _date(value, label)


def _official_url(value: Any, label: str) -> str:
    text = _text(value, label)
    host = (urlsplit(text).hostname or "").lower()
    if not text.lower().startswith("https://") or not (
        host == OFFICIAL_DOMAIN or host.endswith("." + OFFICIAL_DOMAIN)
    ):
        raise ValueError(f"{label}: must be an https URL on {OFFICIAL_DOMAIN}")
    return text


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    return value


def _list(value: Any, label: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list")
    return list(value)


def _municipalities(value: Any, label: str) -> tuple[str, ...]:
    tags = set()
    for index, tag in enumerate(_list(value, label)):
        tag = _text(tag, f"{label}[{index}]").lower()
        if tag not in MUNICIPALITY_LABELS:
            raise ValueError(f"{label}[{index}]: unsupported municipality {tag!r}")
        tags.add(tag)
    return tuple(tag for tag in MUNICIPALITY_LABELS if tag in tags)


def _time(value: Any, label: str) -> str:
    text = _text(value, label, required=False)
    if text and not _TIME.fullmatch(text):
        raise ValueError(f"{label}: must be HH:MM in 24-hour time")
    return text


def _parse_resolution(raw: Any, label: str) -> Resolution:
    raw = _mapping(raw, label)
    number = _text(raw.get("number"), f"{label}.number")
    if not _RESOLUTION_NUMBER.fullmatch(number):
        raise ValueError(f"{label}.number: must contain only letters, digits, '.', '_' or '-'")
    introduced_on = _date(raw.get("introduced_on"), f"{label}.introduced_on")
    status = _text(raw.get("status"), f"{label}.status").lower()
    if status not in RESOLUTION_STATUSES:
        raise ValueError(f"{label}.status: must be one of {', '.join(RESOLUTION_STATUSES)}")
    acted_on = _optional_date(raw.get("acted_on"), f"{label}.acted_on")
    if status == "pending" and acted_on is not None:
        raise ValueError(f"{label}.acted_on: a pending resolution has not been acted on")
    if status != "pending" and acted_on is None:
        raise ValueError(f"{label}.acted_on: required once a resolution is {status}")
    if acted_on is not None and acted_on < introduced_on:
        raise ValueError(f"{label}.acted_on: must not precede introduced_on")
    return Resolution(
        number=number,
        title=_text(raw.get("title"), f"{label}.title"),
        introduced_on=introduced_on,
        status=status,
        acted_on=acted_on,
        url=_official_url(raw.get("url"), f"{label}.url"),
        municipalities=_municipalities(raw.get("municipalities"), f"{label}.municipalities"),
    )


def _parse_event(raw: Any, label: str, kind: str, known: Mapping[str, Resolution]) -> Event:
    raw = _mapping(raw, label)
    title_key = "body" if kind == "meeting" else "title"
    title = _text(raw.get(title_key), f"{label}.{title_key}")
    day = _date(raw.get("date"), f"{label}.date")
    start_time = _time(raw.get("time"), f"{label}.time")
    linked: list[str] = []
    for index, number in enumerate(_list(raw.get("resolutions"), f"{label}.resolutions")):
        number = _text(number, f"{label}.resolutions[{index}]")
        if number not in known:
            raise ValueError(f"{label}.resolutions[{index}]: unknown resolution {number!r}")
        if number not in linked:
            linked.append(number)
    comment_deadline = None
    if kind == "hearing":
        comment_deadline = _optional_date(raw.get("comment_deadline"), f"{label}.comment_deadline")
    material = "|".join((kind, title.lower(), day.isoformat(), start_time))
    return Event(
        event_id=f"{kind}-{day.isoformat()}-{hashlib.sha256(material.encode('utf-8')).hexdigest()[:12]}",
        kind=kind,
        title=title,
        date=day,
        start_time=start_time,
        location=_text(raw.get("location"), f"{label}.location", required=False),
        url=_official_url(raw.get("url"), f"{label}.url"),
        resolutions=tuple(linked),
        municipalities=_municipalities(raw.get("municipalities"), f"{label}.municipalities"),
        comment_deadline=comment_deadline,
    )


def _parse_events(raw: Any, kind: str, known: Mapping[str, Resolution]) -> list[Event]:
    label = f"{kind}s"
    events: list[Event] = []
    for index, item in enumerate(_list(raw, label)):
        event = _parse_event(item, f"{label}[{index}]", kind, known)
        if any(other.event_id == event.event_id for other in events):
            raise ValueError(f"{label}[{index}]: duplicate {kind}")
        events.append(event)
    events.sort(key=lambda e: (e.date, e.start_time, e.title))
    return events


@dataclass(frozen=True)
class _Snapshot:
    generated_on: date
    site_url: str
    meetings: list[Event]
    resolutions: list[Resolution]
    hearings: list[Event]


def _parse_snapshot(snapshot: Any) -> _Snapshot:
    snapshot = _mapping(snapshot, "snapshot")
    resolutions: dict[str, Resolution] = {}
    for index, raw in enumerate(_list(snapshot.get("resolutions"), "resolutions")):
        resolution = _parse_resolution(raw, f"resolutions[{index}]")
        if resolution.number in resolutions:
            raise ValueError(f"resolutions[{index}]: duplicate number {resolution.number!r}")
        resolutions[resolution.number] = resolution
    site_url = _text(snapshot.get("site_url") or DEFAULT_SITE_URL, "site_url")
    parts = urlsplit(site_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url: must be an absolute http(s) URL")
    return _Snapshot(
        generated_on=_date(snapshot.get("generated_on"), "generated_on"),
        site_url=site_url.rstrip("/") + "/",
        meetings=_parse_events(snapshot.get("meetings"), "meeting", resolutions),
        resolutions=sorted(resolutions.values(), key=lambda r: (r.introduced_on, r.number), reverse=True),
        hearings=_parse_events(snapshot.get("hearings"), "hearing", resolutions),
    )


def _event_municipalities(event: Event, by_number: Mapping[str, Resolution]) -> tuple[str, ...]:
    tags = set(event.municipalities)
    for number in event.resolutions:
        tags.update(by_number[number].municipalities)
    return tuple(tag for tag in MUNICIPALITY_LABELS if tag in tags)


# --- HTML -------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str, text: str) -> str:
    return f'<a href="{_esc(url)}">{_esc(text)}</a>'


def _page(title: str, body: list[str], generated_on: date) -> str:
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(title)}</title>",
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        "<nav><p>"
        f'<a href="{INDEX_FILE}">Overview</a> | <a href="{CALENDAR_FILE}">Calendar</a> | '
        f'<a href="{RESOLUTIONS_FILE}">Resolutions</a> | <a href="{HEARINGS_FILE}">Public hearings</a> | '
        f'<a href="{TUXEDO_FILE}">Tuxedo</a> | <a href="{ICS_FILE}">iCalendar</a> | '
        f'<a href="{ATOM_FILE}">Atom</a>'
        "</p></nav>",
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Built from official Orange County records on {generated_on.isoformat()} "
        f"by {GENERATOR_VERSION}.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _resolution_links(numbers: Iterable[str]) -> str:
    return ", ".join(_link(f"{RESOLUTIONS_FILE}#res-{number}", number) for number in numbers)


def _event_table(events: list[Event]) -> list[str]:
    if not events:
        return ["<p>None.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Date</th><th>Time</th><th>Title</th><th>Location</th>"
        "<th>Resolutions</th><th>Official record</th></tr></thead>",
        "<tbody>",
    ]
    for event in events:
        rows.append(
            f"<tr><td>{event.date.isoformat()}</td><td>{_esc(event.start_time or 'TBA')}</td>"
            f"<td>{_esc(event.title)}</td><td>{_esc(event.location or '-')}</td>"
            f"<td>{_resolution_links(event.resolutions)}</td><td>{_link(event.url, 'Record')}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _upcoming_and_past(events: list[Event], generated_on: date, heading: str) -> list[str]:
    upcoming = [e for e in events if e.date >= generated_on]
    past = [e for e in reversed(events) if e.date < generated_on]
    return [
        f"<h3>Upcoming {heading} ({len(upcoming)})</h3>",
        *_event_table(upcoming),
        f"<h3>Past {heading} ({len(past)})</h3>",
        *_event_table(past),
    ]


def _render_calendar(meetings: list[Event], generated_on: date) -> str:
    committees = sorted({m.title for m in meetings if m.title != LEGISLATURE})
    body: list[str] = []
    for body_name in [LEGISLATURE, *committees]:
        own = [m for m in meetings if m.title == body_name]
        body.append(f"<h2>{_esc(body_name)}</h2>")
        body += _upcoming_and_past(own, generated_on, "meetings")
    return _page("Orange County Legislature and Committee Calendars", body, generated_on)


def _resolution_table(resolutions: list[Resolution]) -> list[str]:
    if not resolutions:
        return ["<p>None.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Number</th><th>Title</th><th>Introduced</th><th>Status</th>"
        "<th>Acted on</th><th>Municipalities</th><th>Official record</th></tr></thead>",
        "<tbody>",
    ]
    for res in resolutions:
        places = ", ".join(MUNICIPALITY_LABELS[tag] for tag in res.municipalities) or "-"
        rows.append(
            f'<tr id="res-{_esc(res.number)}"><td>{_esc(res.number)}</td><td>{_esc(res.title)}</td>'
            f"<td>{res.introduced_on.isoformat()}</td><td>{_esc(res.status)}</td>"
            f"<td>{res.acted_on.isoformat() if res.acted_on else '-'}</td><td>{_esc(places)}</td>"
            f"<td>{_link(res.url, 'Record')}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_hearings(hearings: list[Event], generated_on: date) -> str:
    open_comment = [
        h for h in hearings if h.comment_deadline is not None and h.comment_deadline >= generated_on
    ]
    body = _upcoming_and_past(hearings, generated_on, "public hearings")
    body.append(f"<h2>Written comment still open ({len(open_comment)})</h2>")
    if open_comment:
        body.append("<ul>")
        body += [
            f"<li>{_esc(h.title)}: comments due {h.comment_deadline.isoformat()} ({_link(h.url, 'Record')})</li>"
            for h in sorted(open_comment, key=lambda h: (h.comment_deadline, h.title))
        ]
        body.append("</ul>")
    else:
        body.append("<p>None.</p>")
    return _page("Orange County Public Hearings", body, generated_on)


def _render_tuxedo(snap: _Snapshot, by_number: Mapping[str, Resolution]) -> str:
    body = [
        "<p>County records that concern the Village of Tuxedo Park or the Town of Tuxedo, "
        "either directly or through a resolution they take up.</p>"
    ]
    for tag, label in MUNICIPALITY_LABELS.items():
        meetings = [m for m in snap.meetings if tag in _event_municipalities(m, by_number)]
        hearings = [h for h in snap.hearings if tag in _event_municipalities(h, by_number)]
        resolutions = [r for r in snap.resolutions if tag in r.municipalities]
        body += [
            f'<h2 id="{tag}">{_esc(label)}</h2>',
            f"<h3>Meetings ({len(meetings)})</h3>",
            *_event_table(meetings),
            f"<h3>Public hearings ({len(hearings)})</h3>",
            *_event_table(hearings),
            f"<h3>Resolutions ({len(resolutions)})</h3>",
            *_resolution_table(resolutions),
        ]
    return _page("Orange County Records for Tuxedo", body, snap.generated_on)


def _render_index(snap: _Snapshot) -> str:
    on = snap.generated_on
    pending = sum(1 for r in snap.resolutions if r.status == "pending")
    body = [
        "<p>Orange County Legislature meetings, committee calendars, resolutions and public "
        "hearings for residents of Tuxedo Park and the Town of Tuxedo, taken only from official "
        f"county records on {_esc(OFFICIAL_DOMAIN)}.</p>",
        "<table>",
        "<thead><tr><th>Record</th><th>Upcoming or pending</th><th>Total</th></tr></thead>",
        "<tbody>",
        f"<tr><td>Meetings</td><td>{sum(1 for m in snap.meetings if m.date >= on)}</td>"
        f"<td>{len(snap.meetings)}</td></tr>",
        f"<tr><td>Public hearings</td><td>{sum(1 for h in snap.hearings if h.date >= on)}</td>"
        f"<td>{len(snap.hearings)}</td></tr>",
        f"<tr><td>Resolutions</td><td>{pending}</td><td>{len(snap.resolutions)}</td></tr>",
        "</tbody>",
        "</table>",
        "<h2>Browse and subscribe</h2>",
        "<ul>",
        f'<li><a href="{CALENDAR_FILE}">Legislature and committee calendars</a></li>',
        f'<li><a href="{RESOLUTIONS_FILE}">Resolutions</a></li>',
        f'<li><a href="{HEARINGS_FILE}">Public hearings</a></li>',
        f'<li><a href="{TUXEDO_FILE}">Records concerning Tuxedo</a></li>',
        f'<li><a href="{ICS_FILE}">Meetings and hearings (iCalendar)</a></li>',
        f'<li><a href="{ATOM_FILE}">Atom feed</a></li>',
        "</ul>",
    ]
    return _page("Orange County, NY Civic Portal", body, on)


# --- iCalendar ----------------------------------------------------------------


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """Fold a content line into chunks of at most 75 octets (RFC 5545 3.1)."""
    chunks: list[str] = []
    current = ""
    for char in line:
        limit = 75 if not chunks else 74
        if len((current + char).encode("utf-8")) > limit:
            chunks.append(current)
            current = ""
        current += char
    chunks.append(current)
    return [chunks[0]] + [" " + chunk for chunk in chunks[1:]]


def _render_ics(events: list[Event], by_number: Mapping[str, Resolution], generated_on: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Orange County NY Legislature and Public Hearings",
        f"X-WR-TIMEZONE:{TIMEZONE_ID}",
        *_VTIMEZONE,
    ]
    stamp = generated_on.strftime("%Y%m%dT000000Z")
    for event in events:
        if event.start_time:
            start = datetime.combine(event.date, time.fromisoformat(event.start_time))
            when = [f"DTSTART;TZID={TIMEZONE_ID}:{start.strftime('%Y%m%dT%H%M%S')}"]
        else:
            when = [
                f"DTSTART;VALUE=DATE:{event.date.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(event.date + timedelta(days=1)).strftime('%Y%m%d')}",
            ]
        summary = f"Public hearing: {event.title}" if event.kind == "hearing" else event.title
        description = [f"Resolution {n}: {by_number[n].title}" for n in event.resolutions]
        if event.comment_deadline is not None:
            description.append(f"Written comments due {event.comment_deadline.isoformat()}")
        lines += ["BEGIN:VEVENT", f"UID:{event.event_id}@orange-county-ny.sunlight", f"DTSTAMP:{stamp}", *when]
        lines.append(f"SUMMARY:{_ics_text(summary)}")
        if event.location:
            lines.append(f"LOCATION:{_ics_text(event.location)}")
        if description:
            lines.append(f"DESCRIPTION:{_ics_text(chr(10).join(description))}")
        lines += [f"URL:{event.url}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


# --- Atom ---------------------------------------------------------------------


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _atom_time(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _feed_entries(snap: _Snapshot) -> list[tuple[date, str, str, str]]:
    """``(date, title, link, id)`` for every record, newest first."""
    entries = [(m.date, f"{m.title} meeting {m.date.isoformat()}", m.url, m.event_id) for m in snap.meetings]
    entries += [(h.date, f"Public hearing: {h.title}", h.url, h.event_id) for h in snap.hearings]
    entries += [
        (r.acted_on or r.introduced_on, f"Resolution {r.number} ({r.status}): {r.title}", r.url, f"resolution-{r.number}")
        for r in snap.resolutions
    ]
    entries.sort(key=lambda entry: entry[3])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    return entries


def _render_atom(snap: _Snapshot) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "<title>Orange County, NY Civic Portal</title>",
        f"<id>{_xml(snap.site_url + ATOM_FILE)}</id>",
        f'<link rel="self" href="{_xml(snap.site_url + ATOM_FILE)}"/>',
        f'<link rel="alternate" href="{_xml(snap.site_url + INDEX_FILE)}"/>',
        f"<updated>{_atom_time(snap.generated_on)}</updated>",
        "<author><name>Orange County, NY (official records)</name></author>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for day, title, link, entry_id in _feed_entries(snap):
        lines += [
            "<entry>",
            f"<title>{_xml(title)}</title>",
            f'<link href="{_xml(link)}"/>',
            f"<id>urn:sunlight:orange-county-ny:{_xml(entry_id)}</id>",
            f"<updated>{_atom_time(day)}</updated>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --- public API -------------------------------------------------------------------


def build_orange_county_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot: missing or invalid dates,
    times or text, URLs that are not https on an official Orange County host,
    unknown resolution statuses or municipalities, duplicate records, or
    meetings and hearings that reference unknown resolutions.
    """
    snap = _parse_snapshot(snapshot)
    by_number = {r.number: r for r in snap.resolutions}
    events = sorted(snap.meetings + snap.hearings, key=lambda e: (e.date, e.start_time, e.kind, e.title))
    return {
        INDEX_FILE: _render_index(snap),
        CALENDAR_FILE: _render_calendar(snap.meetings, snap.generated_on),
        RESOLUTIONS_FILE: _page(
            "Orange County Resolutions", _resolution_table(snap.resolutions), snap.generated_on
        ),
        HEARINGS_FILE: _render_hearings(snap.hearings, snap.generated_on),
        TUXEDO_FILE: _render_tuxedo(snap, by_number),
        ICS_FILE: _render_ics(events, by_number, snap.generated_on),
        ATOM_FILE: _render_atom(snap),
    }


__all__ = [
    "ATOM_FILE",
    "CALENDAR_FILE",
    "DEFAULT_SITE_URL",
    "GENERATOR_VERSION",
    "HEARINGS_FILE",
    "ICS_FILE",
    "INDEX_FILE",
    "LEGISLATURE",
    "MUNICIPALITY_LABELS",
    "OFFICIAL_DOMAIN",
    "RESOLUTIONS_FILE",
    "RESOLUTION_STATUSES",
    "TOWN_OF_TUXEDO",
    "TUXEDO_FILE",
    "TUXEDO_PARK",
    "build_orange_county_portal",
]
