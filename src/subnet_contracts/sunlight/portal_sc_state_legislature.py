"""Static civic portal for the South Carolina General Assembly.

:func:`build_sc_state_portal` turns one snapshot of official records into a
self-contained bundle, returned as a mapping of relative path to file text:

* ``index.html`` summarises the session and links to everything else;
* ``calendar-house.html`` and ``calendar-senate.html`` list upcoming and past
  committee meetings (joint committees appear on both);
* ``bills.html`` and ``bills/<h|s>-<number>.html`` are the bill tracking
  dossiers: status, actions, committee meetings and roll-call votes;
* ``votes.html`` lists every roll-call vote;
* ``house.ics``, ``senate.ics`` and ``calendar.ics`` (all meetings) are
  iCalendar feeds;
* ``feed.xml`` is an Atom feed of bill actions, roll-call votes and meetings;
* ``SHA256SUMS`` holds the ``sha256sum``-format digest of every other file.

Snapshot::

    {"session": 126,
     "generated_at": "2026-04-01T12:00:00-04:00",
     "bills": [...],     # payloads for normalize_sc_bill
     "meetings": [...],  # payloads for normalize_sc_committee_meeting
     "votes": [{"chamber": "H", "date": "2026-03-04", "roll_call": 212,
                "bill_number": "H.3001", "question": "Second reading",
                "result": "Passed", "yeas": 80, "nays": 30,
                "not_voting": 8, "excused": 6, "abstain": 0,
                "members": [{"name": "...", "vote": "yea"}],
                "source_url": "https://www.scstatehouse.gov/..."}]}

``session`` may be omitted from individual records and must otherwise match the
snapshot's.  "Strictly from official records" means every ``source_url`` must be
an ``https`` URL on ``scstatehouse.gov``.  It is required for votes; bills and
meetings without one use the official URL derived by
:mod:`~subnet_contracts.sunlight.sc_state_leg_adapter`.  A meeting may set
``"cancelled": True``.

Vote ``members`` are optional.  When given, the tallies are counted from them
and any tally also supplied must agree; otherwise ``yeas`` and ``nays`` are
required.  ``result`` is copied from the record, never inferred.

No clock or network is used, so equal snapshots give byte-identical files.
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from .sc_state_leg_adapter import (
    _bill_id,
    _date_in_session,
    _session,
    normalize_sc_bill,
    normalize_sc_committee_meeting,
)

__all__ = ["build_sc_state_portal"]

GENERATOR = "sunlight.portal-sc-state-legislature.v1"
_TITLE = "South Carolina General Assembly"
_HOSTS = frozenset({"scstatehouse.gov", "www.scstatehouse.gov"})
_CHAMBERS = {"h": "house", "house": "house", "s": "senate", "senate": "senate"}
_TALLIES = ("yeas", "nays", "not_voting", "excused", "abstain")
_MEMBER_VOTES = {"yea": "yeas", "nay": "nays", "not_voting": "not_voting",
                 "excused": "excused", "abstain": "abstain"}
_SNAPSHOT_KEYS = frozenset({"session", "generated_at", "bills", "meetings", "votes"})
# Characters that XML 1.0 forbids or that cannot be encoded as UTF-8.
_BAD_CHARS = re.compile("[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\ud800-\udfff\ufffe\uffff]")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:64rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}"
)
# US Eastern rules in force since 2007, so timed events need no external tz data.
_VTIMEZONE = (
    "BEGIN:VTIMEZONE", "TZID:America/New_York",
    "BEGIN:DAYLIGHT", "TZOFFSETFROM:-0500", "TZOFFSETTO:-0400", "TZNAME:EDT",
    "DTSTART:20070311T020000", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU", "END:DAYLIGHT",
    "BEGIN:STANDARD", "TZOFFSETFROM:-0400", "TZOFFSETTO:-0500", "TZNAME:EST",
    "DTSTART:20071104T020000", "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU", "END:STANDARD",
    "END:VTIMEZONE",
)


# --- validation ---------------------------------------------------------------


def _check_chars(value: Any, label: str) -> None:
    if isinstance(value, str):
        if _BAD_CHARS.search(value):
            raise ValueError(f"{label}: contains control or unencodable characters")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            _check_chars(item, f"{label}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check_chars(item, f"{label}[{index}]")


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _official_url(value: Any, label: str) -> str:
    error = ValueError(f"{label}: must be an https URL on scstatehouse.gov")
    if not isinstance(value, str) or re.search(r'[\s\\<>"]', value):
        raise error
    parts = urlsplit(value)
    # Comparing the whole netloc also rejects userinfo and explicit ports.
    if parts.scheme != "https" or parts.netloc.lower() not in _HOSTS:
        raise error
    return value


def _records(snapshot: Mapping[str, Any], key: str) -> list[tuple[str, dict[str, Any]]]:
    """Return ``(label, payload)`` pairs with the snapshot session filled in."""
    values = snapshot.get(key, [])
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{key}: must be a list")
    out = []
    for index, value in enumerate(values):
        label = f"{key}[{index}]"
        if not isinstance(value, Mapping):
            raise ValueError(f"{label}: must be a mapping")
        payload = {"session": snapshot["session"], **value}
        if str(payload["session"]).strip() != str(snapshot["session"]).strip():
            raise ValueError(f"{label}.session: does not match the snapshot session")
        out.append((label, payload))
    return out


def _normalize(normalizer, label: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    try:
        record = normalizer(payload)
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from None
    if payload.get("source_url") is not None:
        record["official_url"] = _official_url(payload["source_url"], f"{label}.source_url")
    return record


def _bills(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    bills: dict[str, dict[str, Any]] = {}
    for label, payload in _records(snapshot, "bills"):
        record = _normalize(normalize_sc_bill, label, payload)
        if record["bill_id"] in bills:
            raise ValueError(f"{label}: duplicate bill {record['bill_id']}")
        bills[record["bill_id"]] = record
    return dict(sorted(bills.items(), key=lambda kv: (kv[1]["chamber"], kv[1]["bill_number"])))


def _meetings(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    meetings: dict[str, dict[str, Any]] = {}
    for label, payload in _records(snapshot, "meetings"):
        record = _normalize(normalize_sc_committee_meeting, label, payload)
        cancelled = payload.get("cancelled", False)
        if not isinstance(cancelled, bool):
            raise ValueError(f"{label}.cancelled: must be a boolean")
        record["cancelled"] = cancelled
        if record["meeting_id"] in meetings:
            raise ValueError(f"{label}: duplicate meeting {record['meeting_id']}")
        meetings[record["meeting_id"]] = record
    return sorted(meetings.values(), key=lambda m: (m["date"], m["time"] or "", m["meeting_id"]))


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: must be a non-negative integer")
    return value


def _members(values: Any, label: str) -> list[tuple[str, str]]:
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{label}: must be a list")
    members: dict[str, str] = {}
    for index, value in enumerate(values):
        item = f"{label}[{index}]"
        if not isinstance(value, Mapping):
            raise ValueError(f"{item}: must be a mapping")
        name = _text(value.get("name"), f"{item}.name")
        cast = value.get("vote")
        if not isinstance(cast, str) or cast not in _MEMBER_VOTES:
            raise ValueError(f"{item}.vote: must be one of {sorted(_MEMBER_VOTES)}")
        if name in members:
            raise ValueError(f"{item}: duplicate member {name!r}")
        members[name] = cast
    return sorted(members.items())


def _vote(label: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    chamber = _CHAMBERS.get(str(payload.get("chamber", "")).strip().lower())
    if chamber is None:
        raise ValueError(f"{label}.chamber: must be house or senate")
    roll_call = _count(payload.get("roll_call"), f"{label}.roll_call")
    try:
        day = _date_in_session(payload.get("date"), "date", payload["session"]).isoformat()
        bill_id = payload.get("bill_number")
        if bill_id is not None:
            bill_id = _bill_id(bill_id)
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from None

    members = _members(payload.get("members", []), f"{label}.members")
    tallies = {}
    for name in _TALLIES:
        counted = sum(1 for _, cast in members if _MEMBER_VOTES[cast] == name)
        if name in payload:
            tallies[name] = _count(payload[name], f"{label}.{name}")
            if members and tallies[name] != counted:
                raise ValueError(f"{label}.{name}: {tallies[name]} does not match {counted} listed members")
        elif not members and name in ("yeas", "nays"):
            raise ValueError(f"{label}.{name}: is required when members are not listed")
        else:
            tallies[name] = counted

    return {
        "vote_id": f"{chamber}-{day}-{roll_call}",
        "chamber": chamber,
        "date": day,
        "roll_call": roll_call,
        "bill_id": bill_id,
        "question": _text(payload.get("question"), f"{label}.question"),
        "result": _text(payload.get("result"), f"{label}.result"),
        "members": members,
        "official_url": _official_url(payload.get("source_url"), f"{label}.source_url"),
        **tallies,
    }


def _votes(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    votes: dict[str, dict[str, Any]] = {}
    for label, payload in _records(snapshot, "votes"):
        record = _vote(label, payload)
        if record["vote_id"] in votes:
            raise ValueError(f"{label}: duplicate roll call {record['vote_id']}")
        votes[record["vote_id"]] = record
    return sorted(votes.values(), key=lambda v: (v["date"], v["chamber"], v["roll_call"]), reverse=True)


# --- HTML ---------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str, text: str) -> str:
    return f'<a href="{_esc(url)}">{_esc(text)}</a>'


def _bill_path(bill_id: str) -> str:
    return f"bills/{bill_id.lower().replace(' ', '-')}.html"


def _bill_ref(bill_id: str, bills: Mapping[str, Any], root: str = "") -> str:
    """Link a tracked bill to its dossier; an untracked one stays plain text."""
    return _link(root + _bill_path(bill_id), bill_id) if bill_id in bills else _esc(bill_id)


def _page(title: str, body: list[str], generated: datetime, root: str = "") -> str:
    nav = " | ".join(_link(root + path, label) for path, label in (
        ("index.html", "Overview"), ("calendar-house.html", "House calendar"),
        ("calendar-senate.html", "Senate calendar"), ("bills.html", "Bills"),
        ("votes.html", "Roll-call votes"), ("calendar.ics", "iCalendar"), ("feed.xml", "Atom"),
    ))
    return "\n".join([
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(title)}</title>",
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        f"<nav><p>{nav}</p></nav>",
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Compiled from scstatehouse.gov records as of {_esc(generated.isoformat())}. "
        "This is not an official state website.</p></footer>",
        "</body>",
        "</html>",
        "",
    ])


def _table(headers: tuple[str, ...], rows: list[list[str]]) -> list[str]:
    """Render a table; cells are already-escaped HTML."""
    if not rows:
        return ["<p>None.</p>"]
    return [
        "<table>",
        "<thead><tr>" + "".join(f"<th>{h}</th>" for h in headers) + "</tr></thead>",
        "<tbody>",
        *("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows),
        "</tbody>",
        "</table>",
    ]


def _meeting_table(meetings: list[dict], bills: Mapping[str, Any], root: str = "") -> list[str]:
    return _table(("Date", "Time", "Committee", "Location", "Bills", "Status", "Source"), [
        [
            m["date"],
            _esc(m["time"] or "TBA"),
            _esc(f"{m['committee']} ({m['chamber']})"),
            _esc(m["location"] or "TBA"),
            ", ".join(_bill_ref(b, bills, root) for b in m["bill_ids"]),
            "Cancelled" if m["cancelled"] else "Scheduled",
            _link(m["official_url"], "Official record"),
        ]
        for m in meetings
    ])


def _vote_block(vote: dict, bills: Mapping[str, Any], root: str = "") -> list[str]:
    block = [
        f'<section id="{_esc(vote["vote_id"])}">',
        f"<h3>{vote['date']} {vote['chamber'].title()} roll call {vote['roll_call']}: "
        f"{_esc(vote['question'])}</h3>",
        f"<p>Bill: {_bill_ref(vote['bill_id'], bills, root) if vote['bill_id'] else 'None'}. "
        f"Result: {_esc(vote['result'])}. {_link(vote['official_url'], 'Official record')}</p>",
        *_table(("Yeas", "Nays", "Not voting", "Excused", "Abstain"), [[str(vote[n]) for n in _TALLIES]]),
    ]
    if vote["members"]:
        block += [
            "<details><summary>Member votes</summary>",
            *_table(("Member", "Vote"), [[_esc(n), cast.replace("_", " ")] for n, cast in vote["members"]]),
            "</details>",
        ]
    return block + ["</section>"]


def _calendar_page(chamber: str, meetings: list[dict], bills: Mapping[str, Any], generated: datetime) -> str:
    today = generated.date().isoformat()
    upcoming = [m for m in meetings if m["date"] >= today]
    past = [m for m in reversed(meetings) if m["date"] < today]
    name = chamber.title()
    return _page(f"{name} committee calendar", [
        f"<p>{_link(chamber + '.ics', 'Subscribe to this calendar')}</p>",
        f"<h2>Upcoming meetings ({len(upcoming)})</h2>",
        *_meeting_table(upcoming, bills),
        f"<h2>Past meetings ({len(past)})</h2>",
        *_meeting_table(past, bills),
    ], generated)


def _dossier_page(bill: dict, bills: Mapping, meetings: list[dict], votes: list[dict], generated: datetime) -> str:
    bill_id = bill["bill_id"]
    body = [
        f"<p>{_esc(bill['title'])}</p>",
        "<dl>",
        f"<dt>Chamber</dt><dd>{bill['chamber'].title()}</dd>",
        f"<dt>Status</dt><dd>{_esc(bill['status'])}</dd>",
        f"<dt>Introduced</dt><dd>{bill['introduced_date'] or 'Not recorded'}</dd>",
        f"<dt>Last action</dt><dd>{bill['last_action_date'] or 'Not recorded'}</dd>",
        f"<dt>Sponsors</dt><dd>{bill['sponsor_count']}</dd>",
        f"<dt>Source</dt><dd>{_link(bill['official_url'], bill['official_url'])}</dd>",
        "</dl>",
        "<h2>Actions</h2>",
        *_table(("Date", "Chamber", "Action"), [
            [a["date"], a["chamber"].title(), _esc(a["description"])] for a in bill["actions"]
        ]),
        "<h2>Committee meetings</h2>",
        *_meeting_table([m for m in meetings if bill_id in m["bill_ids"]], bills, "../"),
        "<h2>Roll-call votes</h2>",
    ]
    own = [v for v in votes if v["bill_id"] == bill_id]
    for vote in own:
        body += _vote_block(vote, bills, "../")
    if not own:
        body.append("<p>None.</p>")
    return _page(f"{bill_id} ({bill['session']}th General Assembly)", body, generated, "../")


# --- iCalendar ------------------------------------------------------------------


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Fold a content line at 75 octets without splitting characters (RFC 5545 3.1)."""
    chunks, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            chunks.append(current)
            current, size = " ", 1
        current += char
        size += width
    return "\r\n".join([*chunks, current]) + "\r\n"


def _ics(name: str, meetings: list[dict], generated: datetime) -> str:
    stamp = generated.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//Sunlight//{GENERATOR}//EN",
        "CALSCALE:GREGORIAN", f"X-WR-CALNAME:{_ics_text(name)}", *_VTIMEZONE,
    ]
    for m in meetings:
        day = date.fromisoformat(m["date"])
        if m["time"]:
            when = [f"DTSTART;TZID=America/New_York:{day:%Y%m%d}T{m['time'].replace(':', '')}00"]
        else:
            when = [f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
                    f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
        summary = f"SC {m['chamber'].title()}: {m['committee']}"
        lines += ["BEGIN:VEVENT", f"UID:{m['meeting_id']}@sc-legislature.sunlight",
                  f"DTSTAMP:{stamp}", *when, f"SUMMARY:{_ics_text(summary)}"]
        if m["location"]:
            lines.append(f"LOCATION:{_ics_text(m['location'])}")
        if m["bill_ids"]:
            lines.append(f"DESCRIPTION:{_ics_text('Bills: ' + ', '.join(m['bill_ids']))}")
        if m["cancelled"]:
            lines.append("STATUS:CANCELLED")
        lines += [f"URL:{m['official_url']}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) for line in lines)


# --- Atom -----------------------------------------------------------------------


def _atom(bills: Mapping, meetings: list[dict], votes: list[dict], generated: datetime) -> str:
    now = generated.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries = []  # (date, key, title, link)
    for bill in bills.values():
        for a in bill["actions"]:
            entries.append((
                a["date"], f"action|{bill['session']}|{bill['bill_id']}|{a['chamber']}|{a['description']}",
                f"{bill['bill_id']}: {a['description']}", bill["official_url"],
            ))
    for v in votes:
        subject = v["bill_id"] or v["question"]
        entries.append((
            v["date"], f"vote|{v['vote_id']}",
            f"{v['chamber'].title()} roll call {v['roll_call']} on {subject}: "
            f"{v['result']} ({v['yeas']}-{v['nays']})", v["official_url"],
        ))
    for m in meetings:
        state = "cancelled" if m["cancelled"] else "meeting"
        entries.append((
            m["date"], f"meeting|{m['meeting_id']}|{state}",
            f"{m['committee']} ({m['chamber']}) {state} {m['date']}", m["official_url"],
        ))
    entries = sorted(set(entries), key=lambda e: e[1:])
    entries.sort(key=lambda e: e[0], reverse=True)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "<id>urn:sunlight:sc-general-assembly</id>",
        f"<title>{_TITLE}</title>",
        f"<updated>{now}</updated>",
        f"<author><name>{GENERATOR}</name></author>",
    ]
    for day, key, title, link in entries:
        lines += [
            "<entry>",
            f"<id>urn:sha256:{hashlib.sha256(key.encode('utf-8')).hexdigest()}</id>",
            f"<title>{_esc(title)}</title>",
            # Scheduled meetings lie ahead; an entry is never updated in the future.
            f"<updated>{min(day + 'T00:00:00Z', now)}</updated>",
            f'<link rel="alternate" href="{_esc(link)}"/>',
            f"<summary>{_esc(title)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --- public API -------------------------------------------------------------------


def build_sc_state_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render ``snapshot`` as a mapping of relative file path to file text.

    See the module docstring for the snapshot layout.  Raises ``ValueError`` for
    malformed or duplicate records, dates outside the session, unknown snapshot
    keys, inconsistent vote tallies and non-official source URLs.
    """
    if not isinstance(snapshot, Mapping):
        raise ValueError("snapshot: must be a mapping")
    unknown = sorted(str(key) for key in snapshot if key not in _SNAPSHOT_KEYS)
    if unknown:
        raise ValueError(f"snapshot: unknown keys {unknown}")
    if "session" not in snapshot:
        raise ValueError("session: is required")
    _check_chars(snapshot, "snapshot")

    stamp = _text(snapshot.get("generated_at"), "generated_at")
    try:
        generated = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", stamp))
    except ValueError:
        raise ValueError(f"generated_at: invalid ISO timestamp {stamp!r}") from None
    if generated.tzinfo is None:
        raise ValueError("generated_at: must include a UTC offset")

    session = _session(snapshot["session"])
    snapshot = {**snapshot, "session": session}

    bills, meetings, votes = _bills(snapshot), _meetings(snapshot), _votes(snapshot)
    by_chamber = {c: [m for m in meetings if m["chamber"] in (c, "joint")] for c in ("house", "senate")}

    vote_body: list[str] = []
    for vote in votes:
        vote_body += _vote_block(vote, bills)
    files = {
        "index.html": _page(_TITLE, [
            f"<p>{session}th General Assembly: committee calendars, bill dossiers and roll-call votes.</p>",
            "<ul>",
            f"<li>{_link('calendar-house.html', 'House committee calendar')} "
            f"({len(by_chamber['house'])} meetings, {_link('house.ics', 'iCalendar')})</li>",
            f"<li>{_link('calendar-senate.html', 'Senate committee calendar')} "
            f"({len(by_chamber['senate'])} meetings, {_link('senate.ics', 'iCalendar')})</li>",
            f"<li>{_link('bills.html', 'Bill tracking dossiers')} ({len(bills)})</li>",
            f"<li>{_link('votes.html', 'Roll-call votes')} ({len(votes)})</li>",
            f"<li>{_link('calendar.ics', 'All meetings (iCalendar)')}</li>",
            f"<li>{_link('feed.xml', 'Atom feed')}</li>",
            f"<li>{_link('SHA256SUMS', 'SHA-256 checksums')}</li>",
            "</ul>",
        ], generated),
        "bills.html": _page("Bill tracking dossiers", _table(("Bill", "Title", "Status", "Last action"), [
            [_bill_ref(b["bill_id"], bills), _esc(b["title"]), _esc(b["status"]),
             b["last_action_date"] or "Not recorded"]
            for b in bills.values()
        ]), generated),
        "votes.html": _page("Roll-call votes", vote_body or ["<p>None.</p>"], generated),
        "calendar.ics": _ics(_TITLE, meetings, generated),
        "feed.xml": _atom(bills, meetings, votes, generated),
    }
    for chamber, own in by_chamber.items():
        files[f"calendar-{chamber}.html"] = _calendar_page(chamber, own, bills, generated)
        files[f"{chamber}.ics"] = _ics(f"SC {chamber.title()} committees", own, generated)
    for bill_id, bill in bills.items():
        files[_bill_path(bill_id)] = _dossier_page(bill, bills, meetings, votes, generated)

    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(files[name].encode('utf-8')).hexdigest()}  {name}\n" for name in sorted(files)
    )
    return files
