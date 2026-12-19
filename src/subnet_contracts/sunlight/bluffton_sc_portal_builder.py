"""Static HTML portal for the overlapping Bluffton, SC jurisdictions.

A resident of the Town of Bluffton is served at once by the town, Beaufort
County, the State of South Carolina and Congressional District SC-01. This
module unites their public meetings and dossiers (tracked matters such as
zoning cases, ordinances, bills or rulemakings) into one bundle any static
host can serve:

* ``index.html`` shows, per jurisdiction, upcoming and past meeting counts and
  open and historical dossier counts, and links to every other file;
* ``calendar.html`` lists upcoming meetings (soonest first) and past meetings
  (newest first) with links to the dossiers each meeting takes up;
* ``dossiers-open.html`` and ``dossiers-historical.html`` describe every
  dossier with its timeline and the meetings that took it up;
* ``calendar.ics`` is an iCalendar feed with one event per meeting;
* ``feed.xml`` is an RSS 2.0 feed of meetings and dossier timeline entries;
* ``SHA256SUMS`` holds the ``sha256sum``-format digest of every other file.

Meeting payloads::

    {"jurisdiction": "sc-town-bluffton", "body": "Town Council",
     "date": "2026-12-08", "time": "18:00",
     "url": "https://www.townofbluffton.sc.gov/agendas/2026-12-08",
     "dossiers": ["bluffton-zma-2026-04"]}

``time`` (24-hour, Eastern local time) and ``dossiers`` are optional.

Dossier payloads::

    {"dossier_id": "bluffton-zma-2026-04", "jurisdiction": "sc-town-bluffton",
     "title": "Buckwalter Place zoning map amendment",
     "opened_on": "2026-09-01", "closed_on": "2026-12-08",
     "url": "https://www.townofbluffton.sc.gov/zoning/zma-2026-04",
     "events": [{"date": "2026-09-01", "summary": "Application filed",
                 "url": "https://..."}]}

A dossier is historical once ``closed_on`` is on or before ``generated_on``
and open otherwise. Meetings may take up dossiers of any of the four
jurisdictions, which is how county, state and federal matters touching
Bluffton appear on the town's calendar.

No clock is read: ``generated_on`` is an explicit argument, so the same inputs
always yield byte-identical files. Pages use inline CSS and no scripts or
remote assets; every URL must be absolute http(s).
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Union
from urllib.parse import urlsplit

GENERATOR_VERSION = "sunlight.bluffton-sc-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/bluffton-sc/"
DEFAULT_FEED_LIMIT = 50

BLUFFTON = "sc-town-bluffton"
BEAUFORT_COUNTY = "sc-county-beaufort"
SC_STATE = "state-sc"
SC_01 = "cd-sc-01"

# Smallest to largest, the order in which the portal lists jurisdictions.
JURISDICTION_LABELS = {
    BLUFFTON: "Town of Bluffton",
    BEAUFORT_COUNTY: "Beaufort County",
    SC_STATE: "State of South Carolina",
    SC_01: "Congressional District SC-01",
}

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
OPEN_DOSSIERS_FILE = "dossiers-open.html"
HISTORICAL_DOSSIERS_FILE = "dossiers-historical.html"
ICS_FILE = "calendar.ics"
RSS_FILE = "feed.xml"
CHECKSUM_FILE = "SHA256SUMS"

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

_DOSSIER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_SPACE = re.compile(r"\s+")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:64rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}code{font-size:.9em}"
)


@dataclass(frozen=True)
class DossierEvent:
    date: date
    summary: str
    url: str


@dataclass(frozen=True)
class Dossier:
    dossier_id: str
    jurisdiction: str
    title: str
    opened_on: date
    closed_on: Union[date, None]
    url: str
    events: tuple[DossierEvent, ...]

    def is_open(self, on: date) -> bool:
        return self.closed_on is None or self.closed_on > on


@dataclass(frozen=True)
class Meeting:
    meeting_id: str
    jurisdiction: str
    body: str
    date: date
    start_time: str
    url: str
    dossier_ids: tuple[str, ...]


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


def _url(value: Any, label: str) -> str:
    text = _text(value, label)
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{label}: must be an absolute http(s) URL")
    return text


def _jurisdiction(value: Any, label: str) -> str:
    text = _text(value, label).lower()
    if text not in JURISDICTION_LABELS:
        raise ValueError(f"{label}: unsupported jurisdiction {value!r}")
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


def _parse_dossier(raw: Any, label: str) -> Dossier:
    raw = _mapping(raw, label)
    dossier_id = _text(raw.get("dossier_id"), f"{label}.dossier_id")
    if not _DOSSIER_ID.fullmatch(dossier_id):
        raise ValueError(f"{label}.dossier_id: must contain only letters, digits, '.', '_' or '-'")
    opened_on = _date(raw.get("opened_on"), f"{label}.opened_on")
    closed_on = None
    if raw.get("closed_on") not in (None, ""):
        closed_on = _date(raw.get("closed_on"), f"{label}.closed_on")
        if closed_on < opened_on:
            raise ValueError(f"{label}.closed_on: must not precede opened_on")
    url = _url(raw.get("url"), f"{label}.url")
    events = []
    for index, event in enumerate(_list(raw.get("events"), f"{label}.events")):
        event_label = f"{label}.events[{index}]"
        event = _mapping(event, event_label)
        events.append(DossierEvent(
            date=_date(event.get("date"), f"{event_label}.date"),
            summary=_text(event.get("summary"), f"{event_label}.summary"),
            url=url if event.get("url") in (None, "") else _url(event.get("url"), f"{event_label}.url"),
        ))
    return Dossier(
        dossier_id=dossier_id,
        jurisdiction=_jurisdiction(raw.get("jurisdiction"), f"{label}.jurisdiction"),
        title=_text(raw.get("title"), f"{label}.title"),
        opened_on=opened_on,
        closed_on=closed_on,
        url=url,
        events=tuple(sorted(events, key=lambda event: (event.date, event.summary, event.url))),
    )


def _meeting_id(jurisdiction: str, body: str, day: date, start_time: str) -> str:
    material = "|".join((jurisdiction, body.lower(), day.isoformat(), start_time))
    return f"{jurisdiction}-{day.isoformat()}-{hashlib.sha256(material.encode('utf-8')).hexdigest()[:12]}"


def _parse_meeting(raw: Any, label: str, dossier_ids: set[str]) -> Meeting:
    raw = _mapping(raw, label)
    jurisdiction = _jurisdiction(raw.get("jurisdiction"), f"{label}.jurisdiction")
    body = _text(raw.get("body"), f"{label}.body")
    day = _date(raw.get("date"), f"{label}.date")
    start_time = _text(raw.get("time"), f"{label}.time", required=False)
    if start_time and not _TIME.fullmatch(start_time):
        raise ValueError(f"{label}.time: must be HH:MM in 24-hour time")
    linked: list[str] = []
    for index, dossier_id in enumerate(_list(raw.get("dossiers"), f"{label}.dossiers")):
        dossier_id = _text(dossier_id, f"{label}.dossiers[{index}]")
        if dossier_id not in dossier_ids:
            raise ValueError(f"{label}.dossiers[{index}]: unknown dossier {dossier_id!r}")
        if dossier_id not in linked:
            linked.append(dossier_id)
    return Meeting(
        meeting_id=_meeting_id(jurisdiction, body, day, start_time),
        jurisdiction=jurisdiction,
        body=body,
        date=day,
        start_time=start_time,
        url=_url(raw.get("url"), f"{label}.url"),
        dossier_ids=tuple(linked),
    )


def _parse(meetings: Iterable[Any], dossiers: Iterable[Any]) -> tuple[list[Meeting], list[Dossier]]:
    parsed_dossiers: list[Dossier] = []
    for index, raw in enumerate(_list(dossiers, "dossiers")):
        dossier = _parse_dossier(raw, f"dossiers[{index}]")
        if any(other.dossier_id == dossier.dossier_id for other in parsed_dossiers):
            raise ValueError(f"dossiers[{index}]: duplicate dossier_id {dossier.dossier_id!r}")
        parsed_dossiers.append(dossier)
    known = {dossier.dossier_id for dossier in parsed_dossiers}
    parsed_meetings: list[Meeting] = []
    for index, raw in enumerate(_list(meetings, "meetings")):
        meeting = _parse_meeting(raw, f"meetings[{index}]", known)
        if any(other.meeting_id == meeting.meeting_id for other in parsed_meetings):
            raise ValueError(f"meetings[{index}]: duplicate meeting")
        parsed_meetings.append(meeting)
    order = list(JURISDICTION_LABELS)
    parsed_meetings.sort(key=lambda m: (m.date, m.start_time, order.index(m.jurisdiction), m.body))
    parsed_dossiers.sort(key=lambda d: d.dossier_id)
    return parsed_meetings, parsed_dossiers


def _require_site_url(site_url: Any) -> str:
    return _url(site_url, "site_url").rstrip("/") + "/"


def _require_generated_on(value: Any) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError("generated_on must be a datetime.date")
    return value


def _require_feed_limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("feed_limit must be a positive integer")
    return value


# --- HTML -------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str, text: str) -> str:
    return f'<a href="{_esc(url)}">{_esc(text)}</a>'


def _dossier_href(dossier: Dossier, generated_on: date) -> str:
    page = OPEN_DOSSIERS_FILE if dossier.is_open(generated_on) else HISTORICAL_DOSSIERS_FILE
    return f"{page}#{dossier.dossier_id}"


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
        f'<a href="{OPEN_DOSSIERS_FILE}">Open dossiers</a> | '
        f'<a href="{HISTORICAL_DOSSIERS_FILE}">Historical dossiers</a> | '
        f'<a href="{ICS_FILE}">iCalendar</a> | <a href="{RSS_FILE}">RSS</a>'
        "</p></nav>",
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION}.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _render_index(meetings: list[Meeting], dossiers: list[Dossier], generated_on: date) -> str:
    body = [
        "<p>Public meetings and dossiers for the Town of Bluffton and the county, state "
        "and congressional district that overlap it.</p>",
        "<table>",
        "<thead><tr><th>Jurisdiction</th><th>Upcoming meetings</th><th>Past meetings</th>"
        "<th>Open dossiers</th><th>Historical dossiers</th></tr></thead>",
        "<tbody>",
    ]
    totals = [0, 0, 0, 0]
    for jurisdiction, label in JURISDICTION_LABELS.items():
        own_meetings = [m for m in meetings if m.jurisdiction == jurisdiction]
        own_dossiers = [d for d in dossiers if d.jurisdiction == jurisdiction]
        upcoming = sum(1 for m in own_meetings if m.date >= generated_on)
        open_count = sum(1 for d in own_dossiers if d.is_open(generated_on))
        row = [upcoming, len(own_meetings) - upcoming, open_count, len(own_dossiers) - open_count]
        totals = [total + count for total, count in zip(totals, row)]
        body.append(f"<tr><td>{_esc(label)}</td>" + "".join(f"<td>{count}</td>" for count in row) + "</tr>")
    body += [
        "</tbody>",
        "<tfoot><tr><th>Total</th>" + "".join(f"<th>{count}</th>" for count in totals) + "</tr></tfoot>",
        "</table>",
        "<h2>Browse and subscribe</h2>",
        "<ul>",
        f'<li><a href="{CALENDAR_FILE}">Meeting calendar</a></li>',
        f'<li><a href="{OPEN_DOSSIERS_FILE}">Open dossiers</a></li>',
        f'<li><a href="{HISTORICAL_DOSSIERS_FILE}">Historical dossiers</a></li>',
        f'<li><a href="{ICS_FILE}">Meeting calendar (iCalendar)</a></li>',
        f'<li><a href="{RSS_FILE}">RSS feed</a></li>',
        f'<li><a href="{CHECKSUM_FILE}">SHA-256 checksums</a></li>',
        "</ul>",
    ]
    return _page("Bluffton, SC Civic Portal", body, generated_on)


def _meeting_table(meetings: list[Meeting], by_id: Mapping[str, Dossier], generated_on: date) -> list[str]:
    if not meetings:
        return ["<p>None.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Date</th><th>Time</th><th>Jurisdiction</th><th>Body</th>"
        "<th>Dossiers</th><th>Official URL</th></tr></thead>",
        "<tbody>",
    ]
    for meeting in meetings:
        linked = ", ".join(
            _link(_dossier_href(by_id[dossier_id], generated_on), by_id[dossier_id].title)
            for dossier_id in meeting.dossier_ids
        )
        rows.append(
            f"<tr><td>{meeting.date.isoformat()}</td><td>{_esc(meeting.start_time or 'TBA')}</td>"
            f"<td>{_esc(JURISDICTION_LABELS[meeting.jurisdiction])}</td><td>{_esc(meeting.body)}</td>"
            f"<td>{linked}</td><td>{_link(meeting.url, meeting.url)}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_calendar(meetings: list[Meeting], by_id: Mapping[str, Dossier], generated_on: date) -> str:
    upcoming = [m for m in meetings if m.date >= generated_on]
    past = [m for m in reversed(meetings) if m.date < generated_on]
    body = [
        f"<h2>Upcoming meetings ({len(upcoming)})</h2>",
        *_meeting_table(upcoming, by_id, generated_on),
        f"<h2>Past meetings ({len(past)})</h2>",
        *_meeting_table(past, by_id, generated_on),
    ]
    return _page("Bluffton, SC Meeting Calendar", body, generated_on)


def _render_dossiers(
    title: str, dossiers: list[Dossier], meetings: list[Meeting], generated_on: date
) -> str:
    body = [f"<p>Dossiers: {len(dossiers)}</p>"] if dossiers else ["<p>None.</p>"]
    for dossier in dossiers:
        closed = dossier.closed_on.isoformat() if dossier.closed_on else "-"
        body += [
            f'<section id="{_esc(dossier.dossier_id)}">',
            f"<h2>{_esc(dossier.title)}</h2>",
            "<dl>",
            f"<dt>Dossier ID</dt><dd><code>{_esc(dossier.dossier_id)}</code></dd>",
            f"<dt>Jurisdiction</dt><dd>{_esc(JURISDICTION_LABELS[dossier.jurisdiction])}</dd>",
            f"<dt>Opened</dt><dd>{dossier.opened_on.isoformat()}</dd>",
            f"<dt>Closed</dt><dd>{closed}</dd>",
            f"<dt>Official URL</dt><dd>{_link(dossier.url, dossier.url)}</dd>",
            "</dl>",
        ]
        linked = [m for m in meetings if dossier.dossier_id in m.dossier_ids]
        if linked:
            body.append("<h3>Meetings</h3>")
            body.append("<ul>")
            body += [
                f"<li>{m.date.isoformat()} {_esc(JURISDICTION_LABELS[m.jurisdiction])} "
                f"{_esc(m.body)}: {_link(m.url, m.url)}</li>"
                for m in linked
            ]
            body.append("</ul>")
        if dossier.events:
            body.append("<h3>Timeline</h3>")
            body.append("<ol>")
            body += [
                f"<li>{event.date.isoformat()}: {_link(event.url, event.summary)}</li>"
                for event in dossier.events
            ]
            body.append("</ol>")
        body.append("</section>")
    return _page(title, body, generated_on)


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


def _render_ics(meetings: list[Meeting], by_id: Mapping[str, Dossier], generated_on: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Bluffton SC Public Meetings",
        f"X-WR-TIMEZONE:{TIMEZONE_ID}",
        *_VTIMEZONE,
    ]
    stamp = generated_on.strftime("%Y%m%dT000000Z")
    for meeting in meetings:
        if meeting.start_time:
            start = datetime.combine(meeting.date, time.fromisoformat(meeting.start_time))
            when = [f"DTSTART;TZID={TIMEZONE_ID}:{start.strftime('%Y%m%dT%H%M%S')}"]
        else:
            when = [
                f"DTSTART;VALUE=DATE:{meeting.date.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(meeting.date + timedelta(days=1)).strftime('%Y%m%d')}",
            ]
        summary = f"{JURISDICTION_LABELS[meeting.jurisdiction]} - {meeting.body}"
        description = "\n".join(
            f"Dossier {dossier_id}: {by_id[dossier_id].title}" for dossier_id in meeting.dossier_ids
        )
        lines += ["BEGIN:VEVENT", f"UID:{meeting.meeting_id}@sunlight", f"DTSTAMP:{stamp}", *when]
        lines.append(f"SUMMARY:{_ics_text(summary)}")
        if description:
            lines.append(f"DESCRIPTION:{_ics_text(description)}")
        lines += [f"URL:{meeting.url}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


# --- RSS ------------------------------------------------------------------------


def _xml(value: str) -> str:
    return html.escape(value, quote=False)


def _rfc822(day: date) -> str:
    return format_datetime(datetime.combine(day, time(), tzinfo=timezone.utc))


def _feed_entries(meetings: list[Meeting], dossiers: list[Dossier]) -> list[tuple[date, str, str, str]]:
    """``(date, title, link, guid)`` for every meeting and dossier event, newest first."""
    entries = [
        (m.date, f"{JURISDICTION_LABELS[m.jurisdiction]} - {m.body} meeting {m.date.isoformat()}", m.url, m.meeting_id)
        for m in meetings
    ]
    for dossier in dossiers:
        for index, event in enumerate(dossier.events):
            entries.append((
                event.date,
                f"{dossier.title}: {event.summary}",
                event.url,
                f"{dossier.dossier_id}#{index}",
            ))
    entries.sort(key=lambda entry: entry[3])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    return entries


def _render_rss(
    meetings: list[Meeting], dossiers: list[Dossier], site_url: str, generated_on: date, feed_limit: int
) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        "<title>Bluffton, SC Civic Portal</title>",
        f"<link>{_xml(site_url + INDEX_FILE)}</link>",
        "<description>Meetings and dossier updates for the Town of Bluffton, Beaufort County, "
        "the State of South Carolina and Congressional District SC-01.</description>",
        "<language>en-us</language>",
        f"<lastBuildDate>{_rfc822(generated_on)}</lastBuildDate>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for day, title, link, guid in _feed_entries(meetings, dossiers)[:feed_limit]:
        lines += [
            "<item>",
            f"<title>{_xml(title)}</title>",
            f"<link>{_xml(link)}</link>",
            f'<guid isPermaLink="false">{_xml(guid)}</guid>',
            f"<pubDate>{_rfc822(day)}</pubDate>",
            "</item>",
        ]
    lines += ["</channel>", "</rss>", ""]
    return "\n".join(lines)


# --- public API -------------------------------------------------------------------


def build_portal(
    meetings: Iterable[Mapping[str, Any]],
    dossiers: Iterable[Mapping[str, Any]],
    *,
    generated_on: date,
    site_url: str = DEFAULT_SITE_URL,
    feed_limit: int = DEFAULT_FEED_LIMIT,
) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for malformed payloads, unsupported jurisdictions,
    invalid dates, times or URLs, duplicate meetings or dossier IDs, meetings
    that reference unknown dossiers, a non-http(s) ``site_url``, a
    ``generated_on`` that is not a date, or a non-positive ``feed_limit``.
    """
    generated_on = _require_generated_on(generated_on)
    site_url = _require_site_url(site_url)
    feed_limit = _require_feed_limit(feed_limit)
    parsed_meetings, parsed_dossiers = _parse(meetings, dossiers)
    by_id = {dossier.dossier_id: dossier for dossier in parsed_dossiers}
    open_dossiers = [d for d in parsed_dossiers if d.is_open(generated_on)]
    historical = [d for d in parsed_dossiers if not d.is_open(generated_on)]
    open_dossiers.sort(key=lambda d: d.opened_on, reverse=True)
    historical.sort(key=lambda d: d.closed_on, reverse=True)

    files = {
        INDEX_FILE: _render_index(parsed_meetings, parsed_dossiers, generated_on),
        CALENDAR_FILE: _render_calendar(parsed_meetings, by_id, generated_on),
        OPEN_DOSSIERS_FILE: _render_dossiers(
            "Bluffton, SC Open Dossiers", open_dossiers, parsed_meetings, generated_on
        ),
        HISTORICAL_DOSSIERS_FILE: _render_dossiers(
            "Bluffton, SC Historical Dossiers", historical, parsed_meetings, generated_on
        ),
        ICS_FILE: _render_ics(parsed_meetings, by_id, generated_on),
        RSS_FILE: _render_rss(parsed_meetings, parsed_dossiers, site_url, generated_on, feed_limit),
    }
    files[CHECKSUM_FILE] = "".join(
        f"{hashlib.sha256(files[name].encode('utf-8')).hexdigest()}  {name}\n" for name in sorted(files)
    )
    return files


def write_portal(
    directory: Union[str, Path],
    meetings: Iterable[Mapping[str, Any]],
    dossiers: Iterable[Mapping[str, Any]],
    *,
    generated_on: date,
    site_url: str = DEFAULT_SITE_URL,
    feed_limit: int = DEFAULT_FEED_LIMIT,
) -> list[Path]:
    """Write the bundle from :func:`build_portal` into ``directory``.

    The directory is created if needed; returns the written paths in name order.
    Files are written as UTF-8 bytes so ``calendar.ics`` keeps its CRLF endings.
    """
    files = build_portal(
        meetings, dossiers, generated_on=generated_on, site_url=site_url, feed_limit=feed_limit
    )
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in sorted(files):
        path = root / name
        path.write_bytes(files[name].encode("utf-8"))
        written.append(path)
    return written


__all__ = [
    "BEAUFORT_COUNTY",
    "BLUFFTON",
    "CALENDAR_FILE",
    "CHECKSUM_FILE",
    "DEFAULT_FEED_LIMIT",
    "DEFAULT_SITE_URL",
    "Dossier",
    "DossierEvent",
    "GENERATOR_VERSION",
    "HISTORICAL_DOSSIERS_FILE",
    "ICS_FILE",
    "INDEX_FILE",
    "JURISDICTION_LABELS",
    "Meeting",
    "OPEN_DOSSIERS_FILE",
    "RSS_FILE",
    "SC_01",
    "SC_STATE",
    "build_portal",
    "write_portal",
]
