"""Static civic portal for the Wyoming Legislature and Teton County / Jackson Hole.

A Jackson Hole resident follows several overlapping governments at once: the
Wyoming State Legislature (including its interim committees, which meet
between sessions), the Teton County Board of County Commissioners and the
Town of Jackson. :func:`build_wyoming_state_portal` turns one *snapshot* of
their official records into a self-contained static bundle:

``index.html``
    The combined civic calendar, the interim committee agendas and one
    dossier per tracked bill, each item linked to its official source.
``calendar.ics``
    An RFC 5545 calendar with one event per meeting.
``feed.atom``
    An RFC 4287 Atom feed with one entry per meeting and per bill action,
    newest first.

A snapshot is a mapping::

    generated_at  ISO 8601 timestamp with a UTC offset
    site_url      optional absolute http(s) URL where the portal is published
    meetings      list of {"id", "jurisdiction", "body", "title", "start",
                           "end"?, "location"?, "source_url",
                           "kind"?, "agenda"?}
    bills         list of {"number", "session", "title", "source_url",
                           "actions"?}

``jurisdiction`` is one of :data:`JURISDICTIONS`. ``kind`` is ``"meeting"``
(the default) or ``"interim_committee"``, which only the Legislature may use.
``agenda`` is a list of ``{"title", "bill"?}`` where ``bill`` may name a
tracked bill number. A bill ``number`` such as ``HB0042`` or ``SF0007`` is
unique in the snapshot; ``actions`` is a list of ``{"date", "action"}``.

Strictly official records: every source URL must be HTTPS on the official
domain of its government (``wyoleg.gov``, ``tetoncountywy.gov`` or
``jacksonwy.gov``). Unknown keys such as sponsor or party are ignored and the
portal adds no commentary of its own. No clock is read, pages carry no
scripts or remote assets, and only the standard library is used, so the same
snapshot always yields byte-identical files.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = [
    "ATOM_FILE",
    "ICS_FILE",
    "INDEX_FILE",
    "JURISDICTIONS",
    "build_wyoming_state_portal",
]

WY_LEGISLATURE = "wy_legislature"
TETON_COUNTY = "teton_county"
TOWN_OF_JACKSON = "town_of_jackson"
# Statewide to local, matching how the overlapping governments nest.
JURISDICTIONS = (WY_LEGISLATURE, TETON_COUNTY, TOWN_OF_JACKSON)
JURISDICTION_LABELS = {
    WY_LEGISLATURE: "Wyoming State Legislature",
    TETON_COUNTY: "Teton County",
    TOWN_OF_JACKSON: "Town of Jackson",
}
_OFFICIAL_DOMAINS = {
    WY_LEGISLATURE: "wyoleg.gov",
    TETON_COUNTY: "tetoncountywy.gov",
    TOWN_OF_JACKSON: "jacksonwy.gov",
}

MEETING = "meeting"
INTERIM_COMMITTEE = "interim_committee"

INDEX_FILE = "index.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.atom"

PORTAL_TITLE = "Wyoming & Jackson Hole Civic Portal"
DEFAULT_SITE_URL = "https://sunlight.example.org/wyoming/"

_SLUG = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*\Z")
_BILL_NUMBER = re.compile(r"(?:HB|SF|HJ|SJ)\d{4}\Z")
_SESSION = re.compile(r"\d{4}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SPACE = re.compile(r"\s+")
_ICS_LINE_OCTETS = 75
_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}section{margin-bottom:1.5rem}"
)


@dataclass(frozen=True)
class _AgendaItem:
    title: str
    bill: Optional[str]


@dataclass(frozen=True)
class _Meeting:
    meeting_id: str
    jurisdiction: str
    kind: str
    body: str
    title: str
    start: datetime
    end: Optional[datetime]
    location: Optional[str]
    source_url: str
    agenda: tuple[_AgendaItem, ...]


@dataclass(frozen=True)
class _Action:
    day: date
    action: str


@dataclass(frozen=True)
class _Bill:
    number: str
    session: str
    title: str
    source_url: str
    actions: tuple[_Action, ...]


# --------------------------------------------------------------------------
# Validation


def _text(value: Any, label: str, *, required: bool = True) -> Optional[str]:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    cleaned = _SPACE.sub(" ", _CONTROL.sub(" ", value)).strip()
    if not cleaned:
        if required:
            raise ValueError(f"{label}: must not be empty")
        return None
    return cleaned


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be a mapping")
    return value


def _list(value: Any, label: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{label}: must be a list")
    return list(value)


def _timestamp(value: Any, label: str) -> datetime:
    text = _text(value, label)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if moment.tzinfo is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return moment


def _iso_date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD)") from None


def _official_url(value: Any, jurisdiction: str, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    domain = _OFFICIAL_DOMAINS[jurisdiction]
    official = host == domain or host.endswith("." + domain)
    if parts.scheme != "https" or parts.username or parts.password or not official:
        raise ValueError(f"{label}: must be an HTTPS URL on {domain}")
    return url


def _site_url(value: Any) -> str:
    url = _text(value, "site_url")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or " " in url:
        raise ValueError("site_url: must be an absolute http(s) URL")
    return url.rstrip("/") + "/"


def _parse_agenda(raw: Any, label: str) -> tuple[_AgendaItem, ...]:
    items = []
    for index, item in enumerate(_list(raw, label)):
        item_label = f"{label}[{index}]"
        item = _mapping(item, item_label)
        bill = _text(item.get("bill"), f"{item_label}.bill", required=False)
        if bill is not None and not _BILL_NUMBER.match(bill):
            raise ValueError(f"{item_label}.bill: must be a bill number such as HB0042")
        items.append(_AgendaItem(_text(item.get("title"), f"{item_label}.title"), bill))
    return tuple(items)


def _parse_meeting(raw: Any, index: int) -> _Meeting:
    label = f"meetings[{index}]"
    raw = _mapping(raw, label)
    meeting_id = raw.get("id")
    if not isinstance(meeting_id, str) or not _SLUG.match(meeting_id):
        raise ValueError(f"{label}.id: must be a lowercase slug")
    jurisdiction = raw.get("jurisdiction")
    if jurisdiction not in JURISDICTIONS:
        raise ValueError(f"{label}.jurisdiction: must be one of {', '.join(JURISDICTIONS)}")
    kind = raw.get("kind", MEETING)
    if kind not in (MEETING, INTERIM_COMMITTEE):
        raise ValueError(f"{label}.kind: must be {MEETING!r} or {INTERIM_COMMITTEE!r}")
    if kind == INTERIM_COMMITTEE and jurisdiction != WY_LEGISLATURE:
        raise ValueError(f"{label}.kind: interim committees belong to {WY_LEGISLATURE}")
    start = _timestamp(raw.get("start"), f"{label}.start")
    end = None
    if raw.get("end") is not None:
        end = _timestamp(raw.get("end"), f"{label}.end")
        if end < start:
            raise ValueError(f"{label}.end: must not precede start")
    return _Meeting(
        meeting_id=meeting_id,
        jurisdiction=jurisdiction,
        kind=kind,
        body=_text(raw.get("body"), f"{label}.body"),
        title=_text(raw.get("title"), f"{label}.title"),
        start=start,
        end=end,
        location=_text(raw.get("location"), f"{label}.location", required=False),
        source_url=_official_url(raw.get("source_url"), jurisdiction, f"{label}.source_url"),
        agenda=_parse_agenda(raw.get("agenda"), f"{label}.agenda"),
    )


def _parse_bill(raw: Any, index: int) -> _Bill:
    label = f"bills[{index}]"
    raw = _mapping(raw, label)
    number = _text(raw.get("number"), f"{label}.number")
    if not _BILL_NUMBER.match(number):
        raise ValueError(f"{label}.number: must be a bill number such as HB0042")
    session = _text(raw.get("session"), f"{label}.session")
    if not _SESSION.match(session):
        raise ValueError(f"{label}.session: must be a four-digit year")
    actions = []
    for action_index, action in enumerate(_list(raw.get("actions"), f"{label}.actions")):
        action_label = f"{label}.actions[{action_index}]"
        action = _mapping(action, action_label)
        actions.append(
            _Action(
                _iso_date(action.get("date"), f"{action_label}.date"),
                _text(action.get("action"), f"{action_label}.action"),
            )
        )
    return _Bill(
        number=number,
        session=session,
        title=_text(raw.get("title"), f"{label}.title"),
        source_url=_official_url(raw.get("source_url"), WY_LEGISLATURE, f"{label}.source_url"),
        # A stable sort keeps same-day actions in their official order.
        actions=tuple(sorted(actions, key=lambda action: action.day)),
    )


def _parse_meetings(raw: Any) -> list[_Meeting]:
    meetings: list[_Meeting] = []
    seen: set[str] = set()
    for index, item in enumerate(_list(raw, "meetings")):
        meeting = _parse_meeting(item, index)
        if meeting.meeting_id in seen:
            raise ValueError(f"meetings[{index}].id: duplicate meeting {meeting.meeting_id!r}")
        seen.add(meeting.meeting_id)
        meetings.append(meeting)
    return sorted(
        meetings,
        key=lambda m: (m.start.astimezone(timezone.utc), JURISDICTIONS.index(m.jurisdiction), m.meeting_id),
    )


def _parse_bills(raw: Any) -> list[_Bill]:
    bills: list[_Bill] = []
    seen: set[str] = set()
    for index, item in enumerate(_list(raw, "bills")):
        bill = _parse_bill(item, index)
        if bill.number in seen:
            raise ValueError(f"bills[{index}].number: duplicate bill {bill.number!r}")
        seen.add(bill.number)
        bills.append(bill)
    return sorted(bills, key=lambda bill: (bill.session, bill.number))


# --------------------------------------------------------------------------
# HTML


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _local_time(moment: datetime) -> str:
    """Render a timestamp in the offset the official record gave it."""
    return moment.isoformat(timespec="minutes").replace("T", " ")


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


def _iso_utc(moment: datetime) -> str:
    return _utc(moment).strftime("%Y-%m-%dT%H:%M:%SZ")


def _source_link(url: str) -> str:
    return f'<a href="{_esc(url)}" rel="noopener noreferrer">Official source</a>'


def _when(meeting: _Meeting) -> str:
    when = f'<time datetime="{_iso_utc(meeting.start)}">{_local_time(meeting.start)}</time>'
    if meeting.end is not None:
        when += f' to <time datetime="{_iso_utc(meeting.end)}">{_local_time(meeting.end)}</time>'
    return when


def _render_calendar(meetings: list[_Meeting]) -> list[str]:
    lines = ['<section id="calendar">', "<h2>Civic calendar</h2>"]
    if not meetings:
        return lines + ["<p>No meetings on record.</p>", "</section>"]
    lines += [
        "<table>",
        "<thead><tr><th>When</th><th>Government</th><th>Body</th><th>Meeting</th>"
        "<th>Location</th><th>Source</th></tr></thead>",
        "<tbody>",
    ]
    for meeting in meetings:
        lines.append(
            f'<tr id="meeting-{meeting.meeting_id}" data-jurisdiction="{meeting.jurisdiction}">'
            f"<td>{_when(meeting)}</td><td>{_esc(JURISDICTION_LABELS[meeting.jurisdiction])}</td>"
            f"<td>{_esc(meeting.body)}</td><td>{_esc(meeting.title)}</td>"
            f"<td>{_esc(meeting.location or '')}</td><td>{_source_link(meeting.source_url)}</td></tr>"
        )
    return lines + ["</tbody>", "</table>", "</section>"]


def _agenda_entry(item: _AgendaItem, tracked: set[str]) -> str:
    entry = _esc(item.title)
    if item.bill is not None:
        bill = f'<a href="#bill-{item.bill}">{item.bill}</a>' if item.bill in tracked else item.bill
        entry += f" ({bill})"
    return f"<li>{entry}</li>"


def _render_interim(meetings: list[_Meeting], tracked: set[str]) -> list[str]:
    interim = [meeting for meeting in meetings if meeting.kind == INTERIM_COMMITTEE]
    lines = ['<section id="interim">', "<h2>Interim committee agendas</h2>"]
    if not interim:
        return lines + ["<p>No interim committee meetings on record.</p>", "</section>"]
    for meeting in interim:
        lines += [
            f'<article id="interim-{meeting.meeting_id}">',
            f"<h3>{_esc(meeting.body)}: {_esc(meeting.title)}</h3>",
            f"<p>{_when(meeting)}" + (f" &middot; {_esc(meeting.location)}" if meeting.location else "")
            + f" &middot; {_source_link(meeting.source_url)}</p>",
        ]
        if meeting.agenda:
            lines += ["<ol>", *(_agenda_entry(item, tracked) for item in meeting.agenda), "</ol>"]
        else:
            lines.append("<p>Agenda not yet published.</p>")
        lines.append("</article>")
    return lines + ["</section>"]


def _render_bills(bills: list[_Bill], meetings: list[_Meeting]) -> list[str]:
    lines = ['<section id="bills">', "<h2>Tracked bills</h2>"]
    if not bills:
        return lines + ["<p>No bills tracked.</p>", "</section>"]
    for bill in bills:
        hearings = [
            meeting for meeting in meetings if any(item.bill == bill.number for item in meeting.agenda)
        ]
        latest = f"{bill.actions[-1].day.isoformat()}: {_esc(bill.actions[-1].action)}" if bill.actions else "None"
        lines += [
            f'<article id="bill-{bill.number}">',
            f"<h3>{bill.number} ({bill.session}): {_esc(bill.title)}</h3>",
            f"<p>Latest action: {latest} &middot; {_source_link(bill.source_url)}</p>",
        ]
        if bill.actions:
            lines += [
                "<ol>",
                *(f"<li>{action.day.isoformat()}: {_esc(action.action)}</li>" for action in bill.actions),
                "</ol>",
            ]
        if hearings:
            lines.append("<p>On meeting agendas:</p>")
            lines.append("<ul>")
            lines += [
                f'<li><a href="#meeting-{meeting.meeting_id}">{_local_time(meeting.start)} '
                f"{_esc(meeting.body)}</a></li>"
                for meeting in hearings
            ]
            lines.append("</ul>")
        lines.append("</article>")
    return lines + ["</section>"]


def _render_index(meetings: list[_Meeting], bills: list[_Bill], generated_at: datetime) -> str:
    tracked = {bill.number for bill in bills}
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">',
        f"<title>{_esc(PORTAL_TITLE)}</title>",
        f'<link rel="alternate" type="application/atom+xml" href="{ATOM_FILE}" title="{_esc(PORTAL_TITLE)}">',
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        "<header>",
        f"<h1>{_esc(PORTAL_TITLE)}</h1>",
        "<p>Official public records from the Wyoming State Legislature, Teton County and "
        "the Town of Jackson.</p>",
        f'<p>Subscribe: <a href="{ICS_FILE}">Calendar (iCalendar)</a> &middot; '
        f'<a href="{ATOM_FILE}">Atom feed</a></p>',
        "</header>",
        "<main>",
        *_render_calendar(meetings),
        *_render_interim(meetings, tracked),
        *_render_bills(bills, meetings),
        "</main>",
        "<footer>",
        f'<p>Generated <time datetime="{_iso_utc(generated_at)}">{_iso_utc(generated_at)}</time>'
        " from official public records. Always consult the official source for the "
        "authoritative record.</p>",
        "</footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# iCalendar


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_time(moment: datetime) -> str:
    return _utc(moment).strftime("%Y%m%dT%H%M%SZ")


def _fold(line: str) -> list[str]:
    """Split a content line into RFC 5545 physical lines of at most 75 octets."""
    lines: list[str] = []
    current = ""
    size = 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > _ICS_LINE_OCTETS:
            lines.append(current)
            current, size = " ", 1
        current += char
        size += width
    lines.append(current)
    return lines


def _render_ics(meetings: list[_Meeting], site_url: str, generated_at: datetime) -> str:
    host = urlsplit(site_url).hostname
    content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight on Government//Wyoming State Portal//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(PORTAL_TITLE)}",
    ]
    for meeting in meetings:
        description = [JURISDICTION_LABELS[meeting.jurisdiction] + " - " + meeting.body]
        description += [f"{number}. {item.title}" for number, item in enumerate(meeting.agenda, start=1)]
        content += [
            "BEGIN:VEVENT",
            f"UID:{meeting.meeting_id}@{host}",
            f"DTSTAMP:{_ics_time(generated_at)}",
            f"DTSTART:{_ics_time(meeting.start)}",
        ]
        if meeting.end is not None:
            content.append(f"DTEND:{_ics_time(meeting.end)}")
        content.append(f"SUMMARY:{_ics_text(meeting.body + ': ' + meeting.title)}")
        if meeting.location:
            content.append(f"LOCATION:{_ics_text(meeting.location)}")
        content += [
            f"DESCRIPTION:{_ics_text(chr(10).join(description))}",
            f"URL:{meeting.source_url}",
            f"CATEGORIES:{_ics_text(JURISDICTION_LABELS[meeting.jurisdiction])}",
            "END:VEVENT",
        ]
    content.append("END:VCALENDAR")
    return "".join(part + "\r\n" for line in content for part in _fold(line))


# --------------------------------------------------------------------------
# Atom


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _render_atom(
    meetings: list[_Meeting], bills: list[_Bill], site_url: str, generated_at: datetime
) -> str:
    # (updated, entry id, title, official URL, category)
    entries: list[tuple[datetime, str, str, str, str]] = []
    for meeting in meetings:
        entries.append(
            (
                _utc(meeting.start),
                f"{site_url}{INDEX_FILE}#meeting-{meeting.meeting_id}",
                f"{meeting.body}: {meeting.title}",
                meeting.source_url,
                meeting.jurisdiction,
            )
        )
    for bill in bills:
        for position, action in enumerate(bill.actions, start=1):
            entries.append(
                (
                    datetime(action.day.year, action.day.month, action.day.day, tzinfo=timezone.utc),
                    f"{site_url}{INDEX_FILE}#bill-{bill.number}-action-{position}",
                    f"{bill.number}: {action.action}",
                    bill.source_url,
                    WY_LEGISLATURE,
                )
            )
    entries.sort(key=lambda entry: entry[1])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{_xml(PORTAL_TITLE)}</title>",
        f"<id>{_xml(site_url)}</id>",
        f'<link rel="alternate" type="text/html" href="{_xml(site_url + INDEX_FILE)}"/>',
        f'<link rel="self" type="application/atom+xml" href="{_xml(site_url + ATOM_FILE)}"/>',
        f"<updated>{_iso_utc(generated_at)}</updated>",
        f"<author><name>{_xml(PORTAL_TITLE)}</name></author>",
    ]
    for updated, entry_id, title, url, jurisdiction in entries:
        lines += [
            "<entry>",
            f"<title>{_xml(title)}</title>",
            f"<id>{_xml(entry_id)}</id>",
            f'<link rel="alternate" type="text/html" href="{_xml(url)}"/>',
            f"<updated>{_iso_utc(updated)}</updated>",
            f'<category term="{jurisdiction}" label="{_xml(JURISDICTION_LABELS[jurisdiction])}"/>',
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry point


def build_wyoming_state_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render ``snapshot`` as a mapping of file name to file text.

    Returns :data:`INDEX_FILE`, :data:`ICS_FILE` and :data:`ATOM_FILE`.
    Raises ``ValueError`` for a malformed snapshot, duplicate meetings or
    bills, or a source URL that is not on its government's official domain.
    """
    snapshot = _mapping(snapshot, "snapshot")
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    site_url = _site_url(snapshot.get("site_url", DEFAULT_SITE_URL))
    meetings = _parse_meetings(snapshot.get("meetings"))
    bills = _parse_bills(snapshot.get("bills"))
    return {
        INDEX_FILE: _render_index(meetings, bills, generated_at),
        ICS_FILE: _render_ics(meetings, site_url, generated_at),
        ATOM_FILE: _render_atom(meetings, bills, site_url, generated_at),
    }
