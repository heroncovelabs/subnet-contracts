"""Static civic portal for the Town of East Hampton (incl. Montauk), NY.

:func:`build_east_hampton_portal` turns one snapshot of official meeting
records for the five Town boards (Town Board, Trustees, Planning Board,
Zoning Board of Appeals and Architectural Review Board) into a bundle any
static host can serve:

* ``index.html`` shows upcoming and past meeting counts per board, the next
  meetings and links to every other file;
* ``calendar.html`` lists upcoming meetings (soonest first) and past meetings
  (newest first);
* ``<board>.html`` (for example ``planning-board.html``) lists one board's
  meetings with their agenda items;
* ``montauk.html`` lists agenda items whose hamlet is Montauk;
* ``calendar.ics`` is an iCalendar feed with one event per meeting;
* ``feed.atom`` is an Atom 1.0 feed with one entry per meeting, newest first.

A snapshot is a JSON object::

    {
        "generated_on": "2026-12-19",
        "site_url": "https://sunlight.example.org/east-hampton/",   # optional
        "meetings": [{
            "body": "planning-board",
            "date": "2026-12-09",
            "time": "18:00",                                         # optional
            "location": "Town Hall, 159 Pantigo Road",               # optional
            "url": "https://ehamptonny.gov/AgendaCenter/ViewFile/Agenda/_12092026-1",
            "items": [{                                              # optional
                "id": "PB-2026-31",
                "title": "Montauk Shores Condominiums site plan",
                "hamlet": "Montauk",                                 # optional
                "url": "https://ehamptonny.gov/DocumentCenter/View/1031",  # optional
            }],
        }],
    }

Only official records are published: every record URL must be HTTPS on
``ehamptonny.gov`` or one of its subdomains. Times are Eastern local time.
No clock is read and pages carry no scripts or remote assets, so the same
snapshot always yields byte-identical files.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "ATOM_FILE",
    "BODY_LABELS",
    "CALENDAR_FILE",
    "DEFAULT_SITE_URL",
    "GENERATOR_VERSION",
    "ICS_FILE",
    "INDEX_FILE",
    "MONTAUK_FILE",
    "OFFICIAL_DOMAIN",
    "AgendaItem",
    "Meeting",
    "build_east_hampton_portal",
]

GENERATOR_VERSION = "sunlight.portal-east-hampton-ny.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/east-hampton/"
OFFICIAL_DOMAIN = "ehamptonny.gov"

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
MONTAUK_FILE = "montauk.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.atom"

# In the order the portal lists them; each key is also the board page's name.
BODY_LABELS = {
    "town-board": "Town Board",
    "trustees": "Town Trustees",
    "planning-board": "Planning Board",
    "zba": "Zoning Board of Appeals",
    "arb": "Architectural Review Board",
}
_BODY_ORDER = tuple(BODY_LABELS)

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

_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_SPACE = re.compile(r"\s+")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:64rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left;vertical-align:top}"
    "th{background:#f2f2f2}code{font-size:.9em}"
)


@dataclass(frozen=True)
class AgendaItem:
    item_id: str
    title: str
    hamlet: str
    url: str


@dataclass(frozen=True)
class Meeting:
    meeting_id: str
    body: str
    date: date
    start_time: str
    location: str
    url: str
    items: tuple[AgendaItem, ...]

    @property
    def label(self) -> str:
        return f"{BODY_LABELS[self.body]} meeting {self.date.isoformat()}"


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


def _official_url(value: Any, label: str) -> str:
    text = _url(value, label)
    parts = urlsplit(text)
    host = parts.hostname or ""
    if parts.scheme != "https" or not (host == OFFICIAL_DOMAIN or host.endswith("." + OFFICIAL_DOMAIN)):
        raise ValueError(f"{label}: must be an official https://{OFFICIAL_DOMAIN} URL")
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


def _body(value: Any, label: str) -> str:
    text = _text(value, label).lower()
    if text not in BODY_LABELS:
        raise ValueError(f"{label}: unsupported body {value!r}")
    return text


def _parse_item(raw: Any, label: str, meeting_url: str) -> AgendaItem:
    raw = _mapping(raw, label)
    url = raw.get("url")
    return AgendaItem(
        item_id=_text(raw.get("id"), f"{label}.id"),
        title=_text(raw.get("title"), f"{label}.title"),
        hamlet=_text(raw.get("hamlet"), f"{label}.hamlet", required=False),
        url=meeting_url if url in (None, "") else _official_url(url, f"{label}.url"),
    )


def _parse_meeting(raw: Any, label: str) -> Meeting:
    raw = _mapping(raw, label)
    body = _body(raw.get("body"), f"{label}.body")
    day = _date(raw.get("date"), f"{label}.date")
    start_time = _text(raw.get("time"), f"{label}.time", required=False)
    if start_time and not _TIME.fullmatch(start_time):
        raise ValueError(f"{label}.time: must be HH:MM in 24-hour time")
    url = _official_url(raw.get("url"), f"{label}.url")
    items: list[AgendaItem] = []
    for index, item in enumerate(_list(raw.get("items"), f"{label}.items")):
        parsed = _parse_item(item, f"{label}.items[{index}]", url)
        if any(other.item_id == parsed.item_id for other in items):
            raise ValueError(f"{label}.items[{index}]: duplicate item id {parsed.item_id!r}")
        items.append(parsed)
    meeting_id = f"{body}-{day.isoformat()}" + (f"-{start_time.replace(':', '')}" if start_time else "")
    return Meeting(
        meeting_id=meeting_id,
        body=body,
        date=day,
        start_time=start_time,
        location=_text(raw.get("location"), f"{label}.location", required=False),
        url=url,
        items=tuple(items),
    )


def _parse_meetings(value: Any) -> list[Meeting]:
    meetings: dict[str, Meeting] = {}
    for index, raw in enumerate(_list(value, "meetings")):
        meeting = _parse_meeting(raw, f"meetings[{index}]")
        if meeting.meeting_id in meetings:
            raise ValueError(f"meetings[{index}]: duplicate meeting {meeting.meeting_id!r}")
        meetings[meeting.meeting_id] = meeting
    return sorted(
        meetings.values(),
        key=lambda m: (m.date, m.start_time, _BODY_ORDER.index(m.body)),
    )


# --- HTML -------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str, text: str) -> str:
    return f'<a href="{_esc(url)}">{_esc(text)}</a>'


def _page(title: str, body: list[str], generated_on: date) -> str:
    boards = " | ".join(f'<a href="{key}.html">{_esc(label)}</a>' for key, label in BODY_LABELS.items())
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
        f'<a href="{MONTAUK_FILE}">Montauk</a> | <a href="{ICS_FILE}">iCalendar</a> | '
        f'<a href="{ATOM_FILE}">Atom</a></p>'
        f"<p>{boards}</p></nav>",
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION} from official "
        f"Town of East Hampton records; follow each link for the source document.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _items_list(items: Iterable[AgendaItem]) -> str:
    entries = "".join(
        f"<li><code>{_esc(item.item_id)}</code> {_link(item.url, item.title)}"
        + (f" ({_esc(item.hamlet)})" if item.hamlet else "")
        + "</li>"
        for item in items
    )
    return f"<ul>{entries}</ul>" if entries else "-"


def _meeting_table(meetings: list[Meeting], *, show_items: bool = False) -> list[str]:
    if not meetings:
        return ["<p>None.</p>"]
    header = "<th>Date</th><th>Time</th><th>Board</th><th>Location</th><th>Official record</th>"
    if show_items:
        header += "<th>Agenda items</th>"
    rows = ["<table>", f"<thead><tr>{header}</tr></thead>", "<tbody>"]
    for meeting in meetings:
        row = (
            f"<tr><td>{meeting.date.isoformat()}</td><td>{_esc(meeting.start_time or 'TBA')}</td>"
            f"<td>{_esc(BODY_LABELS[meeting.body])}</td><td>{_esc(meeting.location or '-')}</td>"
            f"<td>{_link(meeting.url, 'Agenda')}</td>"
        )
        if show_items:
            row += f"<td>{_items_list(meeting.items)}</td>"
        rows.append(row + "</tr>")
    return rows + ["</tbody>", "</table>"]


def _split(meetings: list[Meeting], generated_on: date) -> tuple[list[Meeting], list[Meeting]]:
    """Upcoming meetings soonest first and past meetings newest first."""
    upcoming = [m for m in meetings if m.date >= generated_on]
    past = [m for m in reversed(meetings) if m.date < generated_on]
    return upcoming, past


def _montauk_items(meetings: list[Meeting]) -> list[tuple[Meeting, AgendaItem]]:
    return [
        (meeting, item)
        for meeting in reversed(meetings)
        for item in meeting.items
        if item.hamlet.lower() == "montauk"
    ]


def _render_index(meetings: list[Meeting], generated_on: date) -> str:
    body = [
        "<p>Public meetings of the Town of East Hampton boards, including matters in the "
        "hamlet of Montauk, compiled from official Town records.</p>",
        "<table>",
        "<thead><tr><th>Board</th><th>Upcoming meetings</th><th>Past meetings</th>"
        "<th>Agenda items</th></tr></thead>",
        "<tbody>",
    ]
    totals = [0, 0, 0]
    for key, label in BODY_LABELS.items():
        own = [m for m in meetings if m.body == key]
        upcoming = sum(1 for m in own if m.date >= generated_on)
        row = [upcoming, len(own) - upcoming, sum(len(m.items) for m in own)]
        totals = [total + count for total, count in zip(totals, row)]
        body.append(
            f'<tr><td><a href="{key}.html">{_esc(label)}</a></td>'
            + "".join(f"<td>{count}</td>" for count in row)
            + "</tr>"
        )
    upcoming, _ = _split(meetings, generated_on)
    body += [
        "</tbody>",
        "<tfoot><tr><th>Total</th>" + "".join(f"<th>{count}</th>" for count in totals) + "</tr></tfoot>",
        "</table>",
        f'<p><a href="{MONTAUK_FILE}">Montauk agenda items</a>: {len(_montauk_items(meetings))}</p>',
        "<h2>Next meetings</h2>",
        *_meeting_table(upcoming[:10]),
        "<h2>Subscribe</h2>",
        "<ul>",
        f'<li><a href="{ICS_FILE}">Meeting calendar (iCalendar)</a></li>',
        f'<li><a href="{ATOM_FILE}">Atom feed</a></li>',
        "</ul>",
    ]
    return _page("East Hampton & Montauk Civic Portal", body, generated_on)


def _render_calendar(meetings: list[Meeting], generated_on: date) -> str:
    upcoming, past = _split(meetings, generated_on)
    body = [
        f"<h2>Upcoming meetings ({len(upcoming)})</h2>",
        *_meeting_table(upcoming),
        f"<h2>Past meetings ({len(past)})</h2>",
        *_meeting_table(past),
    ]
    return _page("East Hampton Meeting Calendar", body, generated_on)


def _render_board(key: str, meetings: list[Meeting], generated_on: date) -> str:
    upcoming, past = _split([m for m in meetings if m.body == key], generated_on)
    body = [
        f"<h2>Upcoming meetings ({len(upcoming)})</h2>",
        *_meeting_table(upcoming, show_items=True),
        f"<h2>Past meetings ({len(past)})</h2>",
        *_meeting_table(past, show_items=True),
    ]
    return _page(f"East Hampton {BODY_LABELS[key]}", body, generated_on)


def _render_montauk(meetings: list[Meeting], generated_on: date) -> str:
    entries = _montauk_items(meetings)
    if not entries:
        return _page("Montauk Agenda Items", ["<p>None.</p>"], generated_on)
    body = [
        "<table>",
        "<thead><tr><th>Date</th><th>Board</th><th>Item</th><th>Title</th></tr></thead>",
        "<tbody>",
    ]
    for meeting, item in entries:
        body.append(
            f"<tr><td>{meeting.date.isoformat()}</td><td>{_link(meeting.url, BODY_LABELS[meeting.body])}</td>"
            f"<td><code>{_esc(item.item_id)}</code></td><td>{_link(item.url, item.title)}</td></tr>"
        )
    body += ["</tbody>", "</table>"]
    return _page("Montauk Agenda Items", body, generated_on)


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


def _render_ics(meetings: list[Meeting], generated_on: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:East Hampton & Montauk Public Meetings",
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
        lines += ["BEGIN:VEVENT", f"UID:{meeting.meeting_id}@east-hampton.sunlight", f"DTSTAMP:{stamp}", *when]
        lines.append(f"SUMMARY:{_ics_text(f'East Hampton {BODY_LABELS[meeting.body]}')}")
        if meeting.location:
            lines.append(f"LOCATION:{_ics_text(meeting.location)}")
        if meeting.items:
            description = "\n".join(f"{item.item_id}: {item.title}" for item in meeting.items)
            lines.append(f"DESCRIPTION:{_ics_text(description)}")
        lines += [f"CATEGORIES:{meeting.body}", f"URL:{meeting.url}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


# --- Atom -------------------------------------------------------------------------


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _timestamp(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _render_atom(meetings: list[Meeting], site_url: str, generated_on: date) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "<title>East Hampton &amp; Montauk Civic Portal</title>",
        f"<id>{_xml(site_url + ATOM_FILE)}</id>",
        f'<link rel="self" href="{_xml(site_url + ATOM_FILE)}"/>',
        f'<link rel="alternate" type="text/html" href="{_xml(site_url + INDEX_FILE)}"/>',
        f"<updated>{_timestamp(generated_on)}</updated>",
        "<author><name>Sunlight</name></author>",
        f'<generator version="1">{GENERATOR_VERSION}</generator>',
    ]
    for meeting in reversed(meetings):
        summary = f"{len(meeting.items)} agenda item(s)"
        if meeting.items:
            summary += ": " + "; ".join(item.title for item in meeting.items)
        lines += [
            "<entry>",
            f"<title>{_xml(meeting.label)}</title>",
            f"<id>urn:sunlight:east-hampton-ny:{_xml(meeting.meeting_id)}</id>",
            f'<link rel="alternate" href="{_xml(meeting.url)}"/>',
            f"<updated>{_timestamp(meeting.date)}</updated>",
            f'<category term="{meeting.body}" label="{_xml(BODY_LABELS[meeting.body])}"/>',
            f"<summary>{_xml(summary)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --- public API -------------------------------------------------------------------


def build_east_hampton_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render ``snapshot`` as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot, an unsupported board,
    invalid dates or times, URLs off the official Town domain, duplicate
    meetings or agenda item IDs, or a non-http(s) ``site_url``.
    """
    snapshot = _mapping(snapshot, "snapshot")
    generated_on = _date(snapshot.get("generated_on"), "generated_on")
    site_url = _url(snapshot.get("site_url", DEFAULT_SITE_URL), "site_url").rstrip("/") + "/"
    meetings = _parse_meetings(snapshot.get("meetings"))

    files = {
        INDEX_FILE: _render_index(meetings, generated_on),
        CALENDAR_FILE: _render_calendar(meetings, generated_on),
        MONTAUK_FILE: _render_montauk(meetings, generated_on),
        ICS_FILE: _render_ics(meetings, generated_on),
        ATOM_FILE: _render_atom(meetings, site_url, generated_on),
    }
    for key in _BODY_ORDER:
        files[f"{key}.html"] = _render_board(key, meetings, generated_on)
    return files
