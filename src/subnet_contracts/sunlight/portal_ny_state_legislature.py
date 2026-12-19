"""Static civic portal for the New York State Senate and Assembly.

:func:`build_ny_state_portal` turns a snapshot of official NY Open Legislation
records into a self-contained static bundle:

* ``index.html`` summarises record counts and links to every other file;
* ``calendars.html`` lists chamber floor session calendars and their bills;
* ``agendas.html`` lists committee meeting agendas and their bills;
* ``bills.html`` shows each bill's dated history timeline;
* ``votes.html`` shows recorded floor vote tallies;
* ``calendar.ics`` is an iCalendar file with one all-day event per floor
  calendar and committee agenda;
* ``feed.atom`` is an Atom 1.0 feed of calendars, agendas, bill actions and
  floor votes, newest first;
* ``SHA256SUMS`` holds the ``sha256sum``-format digest of every other file.

A snapshot is a JSON object (every list is optional)::

    {
        "generated_on": "2026-03-01",
        "site_url": "https://sunlight.example.org/ny/",          # optional
        "calendars": [{
            "chamber": "senate", "calendar_no": 12, "date": "2026-03-02",
            "source_url": "https://legislation.nysenate.gov/api/3/calendars/2026/12",
            "entries": [{"bill": "S1234A", "title": "Clean water grants"}],
        }],
        "agendas": [{
            "chamber": "senate", "committee": "Finance", "date": "2026-03-03",
            "time": "10:00", "location": "Room 124 CAP",             # optional
            "source_url": "https://legislation.nysenate.gov/api/3/agendas/2026/9",
            "items": [{"bill": "S1234A", "title": "Clean water grants"}],
        }],
        "bills": [{
            "print_no": "S1234A", "title": "Clean water grants",
            "source_url": "https://www.nysenate.gov/legislation/bills/2025/S1234/amendment/A",
            "actions": [{"date": "2026-01-07", "chamber": "senate",
                         "text": "REFERRED TO FINANCE"}],
        }],
        "votes": [{
            "bill": "S1234A", "chamber": "senate", "date": "2026-03-04",
            "vote_type": "floor",
            "counts": {"AYE": 50, "NAY": 10, "EXC": 2, "ABS": 1},
            "source_url": "https://legislation.nysenate.gov/api/3/bills/2025/S1234",
        }],
    }

Only official records are accepted: every ``source_url`` must be HTTPS on
``nysenate.gov`` or ``nyassembly.gov`` (including subdomains such as
``legislation.nysenate.gov``). Committee votes are skipped because the portal
covers recorded floor votes only; tallies use the Open Legislation vote codes
and carry no member names. Vote outcomes are not inferred from the counts.
No clock is read and pages carry no scripts or remote assets, so the same
snapshot always yields byte-identical files.
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = ["build_ny_state_portal"]

GENERATOR_VERSION = "sunlight.ny-state-legislature-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/ny-state-legislature/"

INDEX_FILE = "index.html"
CALENDARS_FILE = "calendars.html"
AGENDAS_FILE = "agendas.html"
BILLS_FILE = "bills.html"
VOTES_FILE = "votes.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.atom"
CHECKSUM_FILE = "SHA256SUMS"

CHAMBERS = ("senate", "assembly")
CHAMBER_LABELS = {"senate": "Senate", "assembly": "Assembly"}
# Open Legislation member vote codes, in display order.
VOTE_CODES = ("AYE", "AYEWR", "NAY", "EXC", "ABS", "ABD")
VOTE_LABELS = {
    "AYE": "Aye",
    "AYEWR": "Aye with reservations",
    "NAY": "Nay",
    "EXC": "Excused",
    "ABS": "Absent",
    "ABD": "Abstained",
}
_OFFICIAL_DOMAINS = ("nysenate.gov", "nyassembly.gov")
_VOTE_TYPES = ("floor", "committee")

_PRINT_NO = re.compile(r"[SJBRAECKL][0-9]{1,5}[A-Z]?\Z")
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")
_SPACE = re.compile(r"\s+")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}code{font-size:.9em}"
)


@dataclass(frozen=True)
class _Item:
    bill: str
    title: str


@dataclass(frozen=True)
class _Calendar:
    chamber: str
    calendar_no: int
    day: date
    source_url: str
    entries: tuple[_Item, ...]


@dataclass(frozen=True)
class _Agenda:
    chamber: str
    committee: str
    day: date
    time: Optional[str]
    location: Optional[str]
    source_url: str
    items: tuple[_Item, ...]


@dataclass(frozen=True)
class _Action:
    day: date
    chamber: str
    text: str


@dataclass(frozen=True)
class _Bill:
    print_no: str
    title: str
    source_url: str
    actions: tuple[_Action, ...]


@dataclass(frozen=True)
class _Vote:
    bill: str
    chamber: str
    day: date
    counts: tuple[tuple[str, int], ...]
    source_url: str


@dataclass(frozen=True)
class _Snapshot:
    generated_on: date
    site_url: str
    calendars: list[_Calendar]
    agendas: list[_Agenda]
    bills: list[_Bill]
    votes: list[_Vote]


# --- parsing -----------------------------------------------------------------


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _optional_text(value: Any, label: str) -> Optional[str]:
    return None if value is None or value == "" else _text(value, label)


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be a JSON object")
    return value


def _list(value: Any, label: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{label}: must be a list")
    return value


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: must be a non-negative integer")
    return value


def _iso_date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError as exc:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD)") from exc


def _chamber(value: Any, label: str) -> str:
    chamber = _text(value, label).lower()
    if chamber not in CHAMBERS:
        raise ValueError(f"{label}: must be 'senate' or 'assembly'")
    return chamber


def _print_no(value: Any, label: str) -> str:
    print_no = _text(value, label).upper()
    if not _PRINT_NO.match(print_no):
        raise ValueError(f"{label}: must be a NY print number such as S1234 or A567B")
    return print_no


def _official_url(value: Any, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    official = any(host == domain or host.endswith("." + domain) for domain in _OFFICIAL_DOMAINS)
    if parts.scheme != "https" or parts.username or parts.password or not official:
        raise ValueError(f"{label}: must be an HTTPS URL on nysenate.gov or nyassembly.gov")
    return url


def _site_url(value: Any) -> str:
    if value is None:
        return DEFAULT_SITE_URL
    parts = urlsplit(value.strip()) if isinstance(value, str) else None
    if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url: must be an http(s) URL")
    return value.strip().rstrip("/") + "/"


def _items(value: Any, label: str) -> tuple[_Item, ...]:
    items = []
    for index, raw in enumerate(_list(value, label)):
        item_label = f"{label}[{index}]"
        raw = _mapping(raw, item_label)
        items.append(
            _Item(_print_no(raw.get("bill"), f"{item_label}.bill"),
                  _text(raw.get("title"), f"{item_label}.title"))
        )
    return tuple(items)


def _parse_calendar(raw: Any, label: str) -> _Calendar:
    raw = _mapping(raw, label)
    calendar_no = _count(raw.get("calendar_no"), f"{label}.calendar_no")
    if calendar_no == 0:
        raise ValueError(f"{label}.calendar_no: must be a positive integer")
    return _Calendar(
        chamber=_chamber(raw.get("chamber"), f"{label}.chamber"),
        calendar_no=calendar_no,
        day=_iso_date(raw.get("date"), f"{label}.date"),
        source_url=_official_url(raw.get("source_url"), f"{label}.source_url"),
        entries=_items(raw.get("entries"), f"{label}.entries"),
    )


def _parse_agenda(raw: Any, label: str) -> _Agenda:
    raw = _mapping(raw, label)
    time = _optional_text(raw.get("time"), f"{label}.time")
    if time is not None and not _TIME.match(time):
        raise ValueError(f"{label}.time: must be a 24-hour HH:MM time")
    return _Agenda(
        chamber=_chamber(raw.get("chamber"), f"{label}.chamber"),
        committee=_text(raw.get("committee"), f"{label}.committee"),
        day=_iso_date(raw.get("date"), f"{label}.date"),
        time=time,
        location=_optional_text(raw.get("location"), f"{label}.location"),
        source_url=_official_url(raw.get("source_url"), f"{label}.source_url"),
        items=_items(raw.get("items"), f"{label}.items"),
    )


def _parse_bill(raw: Any, label: str) -> _Bill:
    raw = _mapping(raw, label)
    actions = []
    for index, action in enumerate(_list(raw.get("actions"), f"{label}.actions")):
        action_label = f"{label}.actions[{index}]"
        action = _mapping(action, action_label)
        actions.append(
            _Action(
                day=_iso_date(action.get("date"), f"{action_label}.date"),
                chamber=_chamber(action.get("chamber"), f"{action_label}.chamber"),
                text=_text(action.get("text"), f"{action_label}.text"),
            )
        )
    # A stable sort keeps the official sequence for actions on the same day.
    actions.sort(key=lambda action: action.day)
    return _Bill(
        print_no=_print_no(raw.get("print_no"), f"{label}.print_no"),
        title=_text(raw.get("title"), f"{label}.title"),
        source_url=_official_url(raw.get("source_url"), f"{label}.source_url"),
        actions=tuple(actions),
    )


def _parse_vote(raw: Any, label: str) -> Optional[_Vote]:
    raw = _mapping(raw, label)
    vote_type = _text(raw.get("vote_type", "floor"), f"{label}.vote_type").lower()
    if vote_type not in _VOTE_TYPES:
        raise ValueError(f"{label}.vote_type: must be 'floor' or 'committee'")
    if vote_type != "floor":
        return None
    counts = _mapping(raw.get("counts"), f"{label}.counts")
    unknown = sorted(str(code) for code in counts if code not in VOTE_CODES)
    if unknown:
        raise ValueError(f"{label}.counts: unknown vote codes {unknown}")
    return _Vote(
        bill=_print_no(raw.get("bill"), f"{label}.bill"),
        chamber=_chamber(raw.get("chamber"), f"{label}.chamber"),
        day=_iso_date(raw.get("date"), f"{label}.date"),
        counts=tuple(
            (code, _count(counts.get(code, 0), f"{label}.counts.{code}")) for code in VOTE_CODES
        ),
        source_url=_official_url(raw.get("source_url"), f"{label}.source_url"),
    )


def _parse_section(snapshot: Mapping[str, Any], name: str, parse, identity) -> list:
    records = []
    seen = set()
    for index, raw in enumerate(_list(snapshot.get(name), name)):
        record = parse(raw, f"{name}[{index}]")
        if record is None:
            continue
        key = identity(record)
        if key in seen:
            raise ValueError(f"{name}[{index}]: duplicate record {key!r}")
        seen.add(key)
        records.append(record)
    return records


def _parse_snapshot(snapshot: Any) -> _Snapshot:
    snapshot = _mapping(snapshot, "snapshot")
    calendars = _parse_section(
        snapshot, "calendars", _parse_calendar, lambda c: (c.chamber, c.calendar_no, c.day)
    )
    agendas = _parse_section(
        snapshot, "agendas", _parse_agenda, lambda a: (a.chamber, a.committee.lower(), a.day)
    )
    bills = _parse_section(snapshot, "bills", _parse_bill, lambda b: b.print_no)
    votes = _parse_section(snapshot, "votes", _parse_vote, lambda v: (v.bill, v.chamber, v.day))
    chamber_rank = CHAMBERS.index
    return _Snapshot(
        generated_on=_iso_date(snapshot.get("generated_on"), "generated_on"),
        site_url=_site_url(snapshot.get("site_url")),
        calendars=sorted(calendars, key=lambda c: (c.day, chamber_rank(c.chamber), c.calendar_no)),
        agendas=sorted(agendas, key=lambda a: (a.day, chamber_rank(a.chamber), a.time or "", a.committee)),
        bills=sorted(bills, key=lambda b: (chamber_rank(_bill_chamber(b.print_no)), b.print_no)),
        votes=sorted(votes, key=lambda v: (v.day, chamber_rank(v.chamber), v.bill)),
    )


def _bill_chamber(print_no: str) -> str:
    return "senate" if print_no[0] in "SJBR" else "assembly"


# --- HTML --------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str) -> str:
    return f'<a href="{_esc(url)}">{_esc(url)}</a>'


def _bill_ref(print_no: str, known: set[str]) -> str:
    if print_no in known:
        return f'<a href="{BILLS_FILE}#bill-{print_no}">{print_no}</a>'
    return print_no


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
        f'<nav><a href="{INDEX_FILE}">Portal home</a> | <a href="{CALENDARS_FILE}">Session calendars</a>'
        f' | <a href="{AGENDAS_FILE}">Committee agendas</a> | <a href="{BILLS_FILE}">Bills</a>'
        f' | <a href="{VOTES_FILE}">Floor votes</a></nav>',
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION} "
        "from official NY Open Legislation records.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _item_list(items: tuple[_Item, ...], known: set[str]) -> list[str]:
    if not items:
        return ["<p>No bills listed.</p>"]
    return [
        "<ul>",
        *(f"<li>{_bill_ref(item.bill, known)}: {_esc(item.title)}</li>" for item in items),
        "</ul>",
    ]


def _render_index(data: _Snapshot) -> str:
    body = [
        "<p>Session calendars, committee agendas, bill histories and recorded floor votes "
        "of the New York State Senate and Assembly, built from official NY Open "
        "Legislation records.</p>",
        "<table>",
        "<thead><tr><th>Chamber</th><th>Session calendars</th><th>Committee agendas</th>"
        "<th>Bills</th><th>Floor votes</th></tr></thead>",
        "<tbody>",
    ]
    for chamber in CHAMBERS:
        row = (
            sum(1 for c in data.calendars if c.chamber == chamber),
            sum(1 for a in data.agendas if a.chamber == chamber),
            sum(1 for b in data.bills if _bill_chamber(b.print_no) == chamber),
            sum(1 for v in data.votes if v.chamber == chamber),
        )
        cells = "".join(f"<td>{count}</td>" for count in row)
        body.append(f"<tr><td>{CHAMBER_LABELS[chamber]}</td>{cells}</tr>")
    upcoming = sum(1 for c in data.calendars if c.day >= data.generated_on) + sum(
        1 for a in data.agendas if a.day >= data.generated_on
    )
    body += [
        "</tbody>",
        "</table>",
        f"<p>Upcoming sessions and meetings: {upcoming}</p>",
        "<h2>Browse and subscribe</h2>",
        "<ul>",
        f'<li><a href="{CALENDARS_FILE}">Session calendars</a></li>',
        f'<li><a href="{AGENDAS_FILE}">Committee agendas</a></li>',
        f'<li><a href="{BILLS_FILE}">Bill history timelines</a></li>',
        f'<li><a href="{VOTES_FILE}">Recorded floor votes</a></li>',
        f'<li><a href="{ICS_FILE}">Calendar feed (iCalendar)</a></li>',
        f'<li><a href="{ATOM_FILE}">Atom feed</a></li>',
        f'<li><a href="{CHECKSUM_FILE}">SHA-256 checksums</a></li>',
        "</ul>",
    ]
    return _page("New York State Legislature Sunlight Portal", body, data.generated_on)


def _render_calendars(data: _Snapshot, known: set[str]) -> str:
    body = [f'<p>Subscribe: <a href="{ICS_FILE}">{ICS_FILE}</a></p>']
    if not data.calendars:
        body.append("<p>None.</p>")
    for cal in data.calendars:
        body += [
            f'<section id="calendar-{cal.chamber}-{cal.day.isoformat()}-{cal.calendar_no}">',
            f"<h2>{cal.day.isoformat()}: {CHAMBER_LABELS[cal.chamber]} Calendar No. {cal.calendar_no}</h2>",
            f"<p>Source: {_link(cal.source_url)}</p>",
            *_item_list(cal.entries, known),
            "</section>",
        ]
    return _page("Session Calendars", body, data.generated_on)


def _render_agendas(data: _Snapshot, known: set[str]) -> str:
    body = [f'<p>Subscribe: <a href="{ICS_FILE}">{ICS_FILE}</a></p>']
    if not data.agendas:
        body.append("<p>None.</p>")
    for agenda in data.agendas:
        when = agenda.day.isoformat() + (f" {agenda.time}" if agenda.time else "")
        body += [
            "<section>",
            f"<h2>{when}: {CHAMBER_LABELS[agenda.chamber]} {_esc(agenda.committee)} Committee</h2>",
        ]
        if agenda.location:
            body.append(f"<p>Location: {_esc(agenda.location)}</p>")
        body += [
            f"<p>Source: {_link(agenda.source_url)}</p>",
            *_item_list(agenda.items, known),
            "</section>",
        ]
    return _page("Committee Agendas", body, data.generated_on)


def _render_bills(data: _Snapshot) -> str:
    body: list[str] = []
    if not data.bills:
        body.append("<p>None.</p>")
    for bill in data.bills:
        body += [
            f'<section id="bill-{bill.print_no}">',
            f"<h2>{bill.print_no}: {_esc(bill.title)}</h2>",
            f"<p>Source: {_link(bill.source_url)}</p>",
        ]
        if bill.actions:
            body += [
                "<ol>",
                *(
                    f"<li>{action.day.isoformat()} ({CHAMBER_LABELS[action.chamber]}): "
                    f"{_esc(action.text)}</li>"
                    for action in bill.actions
                ),
                "</ol>",
            ]
        else:
            body.append("<p>No recorded actions.</p>")
        body.append("</section>")
    return _page("Bill History Timelines", body, data.generated_on)


def _render_votes(data: _Snapshot, known: set[str]) -> str:
    if not data.votes:
        return _page("Recorded Floor Votes", ["<p>None.</p>"], data.generated_on)
    header = "".join(f"<th>{VOTE_LABELS[code]}</th>" for code in VOTE_CODES)
    body = [
        "<table>",
        f"<thead><tr><th>Date</th><th>Chamber</th><th>Bill</th>{header}<th>Source</th></tr></thead>",
        "<tbody>",
    ]
    for vote in data.votes:
        cells = "".join(f"<td>{count}</td>" for _, count in vote.counts)
        body.append(
            f"<tr><td>{vote.day.isoformat()}</td><td>{CHAMBER_LABELS[vote.chamber]}</td>"
            f"<td>{_bill_ref(vote.bill, known)}</td>{cells}<td>{_link(vote.source_url)}</td></tr>"
        )
    body += ["</tbody>", "</table>"]
    return _page("Recorded Floor Votes", body, data.generated_on)


# --- iCalendar ---------------------------------------------------------------


def _ics_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    )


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


def _render_ics(data: _Snapshot) -> str:
    events: list[tuple[date, str, str, str, str]] = []
    for cal in data.calendars:
        summary = f"NY {CHAMBER_LABELS[cal.chamber]} session - Calendar No. {cal.calendar_no}"
        details = "\n".join(f"{item.bill}: {item.title}" for item in cal.entries)
        uid_key = f"calendar|{cal.chamber}|{cal.calendar_no}|{cal.day}"
        events.append((cal.day, uid_key, summary, details, cal.source_url))
    for agenda in data.agendas:
        summary = f"NY {CHAMBER_LABELS[agenda.chamber]} {agenda.committee} Committee"
        if agenda.time:
            summary += f" at {agenda.time}"
        details = "\n".join(
            ([f"Location: {agenda.location}"] if agenda.location else [])
            + [f"{item.bill}: {item.title}" for item in agenda.items]
        )
        uid_key = f"agenda|{agenda.chamber}|{agenda.committee.lower()}|{agenda.day}"
        events.append((agenda.day, uid_key, summary, details, agenda.source_url))
    events.sort(key=lambda event: (event[0], event[1]))
    stamp = data.generated_on.strftime("%Y%m%dT000000Z")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:New York State Legislature",
    ]
    for day, uid_key, summary, details, url in events:
        digest = hashlib.sha256(uid_key.encode("utf-8")).hexdigest()
        lines += [
            "BEGIN:VEVENT",
            f"UID:ny-legislature-{digest[:16]}@sunlight",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_text(summary)}",
            f"DESCRIPTION:{_ics_text(details)}",
            f"URL:{url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


# --- Atom --------------------------------------------------------------------


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _atom_time(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _tag(site_host: str, generated_on: date, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return f"tag:{site_host},{generated_on.year}:{digest}"


def _render_atom(data: _Snapshot) -> str:
    entries: list[tuple[date, str, str, str]] = []
    for cal in data.calendars:
        title = f"{CHAMBER_LABELS[cal.chamber]} Calendar No. {cal.calendar_no} for {cal.day}"
        entries.append((cal.day, f"calendar|{cal.chamber}|{cal.calendar_no}|{cal.day}", title, cal.source_url))
    for agenda in data.agendas:
        title = f"{CHAMBER_LABELS[agenda.chamber]} {agenda.committee} Committee agenda for {agenda.day}"
        key = f"agenda|{agenda.chamber}|{agenda.committee.lower()}|{agenda.day}"
        entries.append((agenda.day, key, title, agenda.source_url))
    for bill in data.bills:
        for index, action in enumerate(bill.actions):
            title = f"{bill.print_no} ({CHAMBER_LABELS[action.chamber]}): {action.text}"
            entries.append((action.day, f"action|{bill.print_no}|{index}", title, bill.source_url))
    for vote in data.votes:
        tally = ", ".join(f"{VOTE_LABELS[code]} {count}" for code, count in vote.counts if count)
        title = f"{CHAMBER_LABELS[vote.chamber]} floor vote on {vote.bill}: {tally or 'no tally'}"
        entries.append((vote.day, f"vote|{vote.bill}|{vote.chamber}|{vote.day}", title, vote.source_url))
    entries.sort(key=lambda entry: entry[1])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    host = urlsplit(data.site_url).hostname or "sunlight"
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "<title>New York State Legislature Sunlight Portal</title>",
        f"<id>{_xml(data.site_url)}</id>",
        f'<link rel="alternate" href="{_xml(data.site_url + INDEX_FILE)}"/>',
        f'<link rel="self" href="{_xml(data.site_url + ATOM_FILE)}"/>',
        f"<updated>{_atom_time(data.generated_on)}</updated>",
        "<author><name>NY Open Legislation (via Sunlight)</name></author>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for day, key, title, url in entries:
        lines += [
            "<entry>",
            f"<title>{_xml(title)}</title>",
            f"<id>{_tag(host, data.generated_on, key)}</id>",
            f'<link href="{_xml(url)}"/>',
            f"<updated>{_atom_time(day)}</updated>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --- entry point -------------------------------------------------------------


def build_ny_state_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for malformed or duplicate records, unofficial or
    non-HTTPS source URLs, unknown vote codes or a bad ``site_url``.
    """
    data = _parse_snapshot(snapshot)
    known = {bill.print_no for bill in data.bills}
    files = {
        INDEX_FILE: _render_index(data),
        CALENDARS_FILE: _render_calendars(data, known),
        AGENDAS_FILE: _render_agendas(data, known),
        BILLS_FILE: _render_bills(data),
        VOTES_FILE: _render_votes(data, known),
        ICS_FILE: _render_ics(data),
        ATOM_FILE: _render_atom(data),
    }
    files[CHECKSUM_FILE] = "".join(
        f"{hashlib.sha256(files[name].encode('utf-8')).hexdigest()}  {name}\n" for name in sorted(files)
    )
    return files
