"""Static civic portal for Manhattan Community Board 7 (Upper West Side, NYC).

:func:`build_manhattan_cb7_portal` turns one snapshot of official records into
a self-contained bundle covering Community Board 7 and the overlapping
New York City Council meetings that affect the Upper West Side:

* ``index.html`` counts upcoming meetings, past meetings and resolutions per
  committee group and links to every other file;
* ``calendar.html`` lists meetings grouped by committee calendar (Land Use,
  Preservation, Transportation, Parks, then everything else), upcoming first,
  with each meeting's remote Zoom link and official source;
* ``resolutions.html`` holds one dossier per CB7 resolution: outcome, vote
  tally, official source and the CB7 committee meetings that led up to it;
* ``calendar.ics`` is an iCalendar feed with one event per meeting;
* ``feed.xml`` is an Atom feed with one entry per meeting and resolution.

The snapshot is a JSON-style mapping::

    {
        "generated_on": "2026-03-01",                # required ISO date
        "site_url": "https://example.org/cb7/",      # optional
        "cb7_meetings": [...],                       # nyc_cb7_adapter calendar shape
        "council_meetings": [...],                   # see below
        "resolutions": [...],                        # nyc_cb7_adapter resolution shape
    }

CB7 meetings and resolutions are validated by
:mod:`subnet_contracts.sunlight.nyc_cb7_adapter`, so they must cite official
CB7 URLs. A council meeting is ``{"title", "committee", "date" (ISO),
"url"}`` plus optional ``"time"`` (24-hour ``HH:MM``), ``"location"`` and
``"status"``; its URL must be HTTPS on ``council.nyc.gov``. Any meeting may
carry a ``"zoom_url"``, which must be an HTTPS Zoom link. Nothing is fetched,
no clock is read and pages carry no scripts or remote assets, so the same
snapshot always yields byte-identical files.
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional
from urllib.parse import urlsplit

from subnet_contracts.sunlight.nyc_cb7_adapter import (
    AgendaDiffItem,
    normalize_cb7_calendar,
    normalize_cb7_resolutions,
)

__all__ = ["build_manhattan_cb7_portal"]

GENERATOR_VERSION = "sunlight.manhattan-cb7-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/manhattan-cb7/"
TIMEZONE = "America/New_York"

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
RESOLUTIONS_FILE = "resolutions.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.xml"

CB7 = "cb7"
COUNCIL = "council"
SOURCE_LABELS = {CB7: "Manhattan Community Board 7", COUNCIL: "NYC Council"}

LAND_USE = "land-use"
PRESERVATION = "preservation"
TRANSPORTATION = "transportation"
PARKS = "parks"
OTHER = "other"
GROUP_ORDER = (LAND_USE, PRESERVATION, TRANSPORTATION, PARKS, OTHER)
GROUP_LABELS = {
    LAND_USE: "Land Use",
    PRESERVATION: "Preservation",
    TRANSPORTATION: "Transportation",
    PARKS: "Parks",
    OTHER: "Full Board & Other Committees",
}

_COUNCIL_DOMAIN = "council.nyc.gov"
_ZOOM_DOMAINS = ("zoom.us", "zoomgov.com")
_COUNCIL_STATUSES = ("scheduled", "cancelled", "postponed", "rescheduled")
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d\Z")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:64rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}code{font-size:.9em}"
)
# Static America/New_York rules (in force since 2007) so the feed needs no tz database.
_VTIMEZONE = (
    "BEGIN:VTIMEZONE",
    f"TZID:{TIMEZONE}",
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


@dataclass(frozen=True)
class _Meeting:
    uid: str
    source: str
    title: str
    committee: str
    tags: tuple[str, ...]
    groups: tuple[str, ...]
    day: date
    time: Optional[str]
    location: Optional[str]
    status: str
    url: str
    zoom_url: Optional[str]


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> Optional[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _text(value, label)


def _iso_date(value: Any, label: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError as exc:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD)") from exc


def _https_url(value: Any, domains: tuple[str, ...], label: str, kind: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    on_domain = any(host == domain or host.endswith("." + domain) for domain in domains)
    if parts.scheme.lower() != "https" or parts.username or parts.password or not on_domain:
        raise ValueError(f"{label}: must be an HTTPS {kind} URL")
    return url


def _zoom_url(raw: Mapping[str, Any], label: str) -> Optional[str]:
    if raw.get("zoom_url") is None:
        return None
    return _https_url(raw["zoom_url"], _ZOOM_DOMAINS, f"{label}.zoom_url", "Zoom")


def _groups(names: tuple[str, ...]) -> tuple[str, ...]:
    """Map committee names or tags onto the portal's committee calendars."""
    found = set()
    for name in names:
        words = set(re.findall(r"[a-z]+", name.lower()))
        if words & {"landmark", "landmarks", "preservation"}:
            found.add(PRESERVATION)
        if {"land", "use"} <= words or "zoning" in words:
            found.add(LAND_USE)
        if "transportation" in words:
            found.add(TRANSPORTATION)
        if "parks" in words:
            found.add(PARKS)
    return tuple(group for group in GROUP_ORDER if group in found) or (OTHER,)


def _tag_label(tag: str) -> str:
    return " ".join(word.capitalize() for word in tag.split("-"))


def _records(snapshot: Mapping[str, Any], key: str) -> list[Any]:
    value = snapshot.get(key, [])
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{key}: must be a list")
    for index, record in enumerate(value):
        if not isinstance(record, Mapping):
            raise ValueError(f"{key}[{index}]: must be a JSON object")
    return list(value)


def _cb7_meeting(raw: Mapping[str, Any], label: str) -> _Meeting:
    try:
        [item] = normalize_cb7_calendar([raw])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}: {exc}") from exc
    return _Meeting(
        uid=item.item_id,
        source=CB7,
        title=item.title,
        committee=" / ".join(_tag_label(tag) for tag in item.committee_tags),
        tags=item.committee_tags,
        groups=_groups(item.committee_tags),
        day=date.fromisoformat(item.date),
        time=item.time,
        location=item.location,
        status=item.status,
        url=item.source_url,
        zoom_url=_zoom_url(raw, label),
    )


def _council_meeting(raw: Mapping[str, Any], label: str) -> _Meeting:
    title = _text(raw.get("title"), f"{label}.title")
    committee = _text(raw.get("committee"), f"{label}.committee")
    day = _iso_date(raw.get("date"), f"{label}.date")
    time = _optional_text(raw.get("time"), f"{label}.time")
    if time is not None and not _TIME.match(time):
        raise ValueError(f"{label}.time: must be 24-hour HH:MM")
    status = (_optional_text(raw.get("status"), f"{label}.status") or "scheduled").lower()
    if status == "canceled":
        status = "cancelled"
    if status not in _COUNCIL_STATUSES:
        raise ValueError(f"{label}.status: unrecognized value {raw.get('status')!r}")
    identity = f"{day}|{time}|{committee}|{title}"
    return _Meeting(
        uid=f"nyc-council:meeting:{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]}",
        source=COUNCIL,
        title=title,
        committee=committee,
        tags=(),
        groups=_groups((committee,)),
        day=day,
        time=time,
        location=_optional_text(raw.get("location"), f"{label}.location"),
        status=status,
        url=_https_url(raw.get("url"), (_COUNCIL_DOMAIN,), f"{label}.url", "official NYC Council"),
        zoom_url=_zoom_url(raw, label),
    )


def _meetings(snapshot: Mapping[str, Any]) -> list[_Meeting]:
    by_uid: dict[str, _Meeting] = {}
    for key, parse in (("cb7_meetings", _cb7_meeting), ("council_meetings", _council_meeting)):
        for index, raw in enumerate(_records(snapshot, key)):
            meeting = parse(raw, f"{key}[{index}]")
            if by_uid.setdefault(meeting.uid, meeting) != meeting:
                raise ValueError(f"{key}[{index}]: conflicts with an earlier record of the same meeting")
    return sorted(by_uid.values(), key=lambda m: (m.day, m.time or "", m.source, m.uid))


def _resolutions(snapshot: Mapping[str, Any]) -> list[AgendaDiffItem]:
    try:
        return normalize_cb7_resolutions(_records(snapshot, "resolutions"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"resolutions: {exc}") from exc


def _site_url(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("site_url must be an http(s) URL")
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url must be an http(s) URL")
    return value.strip().rstrip("/") + "/"


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str, text: Optional[str] = None) -> str:
    return f'<a href="{_esc(url)}">{_esc(text or url)}</a>'


def _page(title: str, body: list[str], generated_on: date) -> str:
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{_esc(title)}</title>",
            f"<style>{_STYLE}</style>",
            "</head>",
            "<body>",
            f'<nav><a href="{INDEX_FILE}">Portal home</a> | <a href="{CALENDAR_FILE}">Calendar</a> | '
            f'<a href="{RESOLUTIONS_FILE}">Resolutions</a></nav>',
            f"<h1>{_esc(title)}</h1>",
            *body,
            f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION} "
            "strictly from official CB7 and NYC Council records.</p></footer>",
            "</body>",
            "</html>",
            "",
        ]
    )


def _render_index(
    meetings: list[_Meeting], resolutions: list[AgendaDiffItem], generated_on: date
) -> str:
    body = [
        "<p>Meetings and resolutions of Manhattan Community Board 7 and the overlapping "
        "New York City Council committees serving the Upper West Side.</p>",
        "<h2>Committee calendars</h2>",
        "<table>",
        "<thead><tr><th>Committee group</th><th>Upcoming meetings</th><th>Past meetings</th>"
        "<th>Resolutions</th></tr></thead>",
        "<tbody>",
    ]
    for group in GROUP_ORDER:
        in_group = [m for m in meetings if group in m.groups]
        upcoming = sum(1 for m in in_group if m.day >= generated_on)
        voted = sum(1 for r in resolutions if group in _groups(r.committee_tags))
        body.append(
            f'<tr><td><a href="{CALENDAR_FILE}#{group}">{_esc(GROUP_LABELS[group])}</a></td>'
            f"<td>{upcoming}</td><td>{len(in_group) - upcoming}</td><td>{voted}</td></tr>"
        )
    remote = sum(1 for m in meetings if m.zoom_url and m.day >= generated_on)
    body += [
        "</tbody>",
        "</table>",
        f"<p>Meetings: {len(meetings)}. Resolutions: {len(resolutions)}. "
        f"Upcoming meetings with a Zoom link: {remote}.</p>",
        "<h2>Browse and subscribe</h2>",
        "<ul>",
        f'<li><a href="{CALENDAR_FILE}">Committee calendars</a></li>',
        f'<li><a href="{RESOLUTIONS_FILE}">Resolution dossiers</a></li>',
        f'<li><a href="{ICS_FILE}">Calendar feed (iCalendar)</a></li>',
        f'<li><a href="{ATOM_FILE}">Atom feed</a></li>',
        "</ul>",
    ]
    return _page("Manhattan CB7 Sunlight Portal", body, generated_on)


def _meeting_table(meetings: list[_Meeting]) -> list[str]:
    if not meetings:
        return ["<p>None.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Date</th><th>Time</th><th>Body</th><th>Meeting</th><th>Status</th>"
        "<th>Remote</th><th>Official record</th></tr></thead>",
        "<tbody>",
    ]
    for m in meetings:
        meeting = _esc(m.title) + (f"<br>{_esc(m.location)}" if m.location else "")
        remote = _link(m.zoom_url, "Join on Zoom") if m.zoom_url else "In person only"
        rows.append(
            f"<tr><td>{m.day.isoformat()}</td><td>{m.time or 'TBA'}</td>"
            f"<td>{_esc(SOURCE_LABELS[m.source])}: {_esc(m.committee)}</td><td>{meeting}</td>"
            f"<td>{_esc(m.status)}</td><td>{remote}</td><td>{_link(m.url)}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_calendar(meetings: list[_Meeting], generated_on: date) -> str:
    body = [f'<p>Subscribe: <a href="{ICS_FILE}">{ICS_FILE}</a></p>']
    for group in GROUP_ORDER:
        in_group = [m for m in meetings if group in m.groups]
        body += [
            f'<section id="{group}">',
            f"<h2>{_esc(GROUP_LABELS[group])}</h2>",
            "<h3>Upcoming</h3>",
            *_meeting_table([m for m in in_group if m.day >= generated_on]),
            "<h3>Past</h3>",
            *_meeting_table([m for m in reversed(in_group) if m.day < generated_on]),
            "</section>",
        ]
    return _page("Manhattan CB7 Committee Calendars", body, generated_on)


def _render_resolutions(
    resolutions: list[AgendaDiffItem], meetings: list[_Meeting], generated_on: date
) -> str:
    body: list[str] = [f"<p>Resolutions: {len(resolutions)}</p>"]
    if not resolutions:
        body.append("<p>None.</p>")
    for res in reversed(resolutions):
        acted_on = date.fromisoformat(res.date)
        related = [
            m
            for m in meetings
            if m.source == CB7 and set(m.tags) & set(res.committee_tags) and m.day <= acted_on
        ]
        vote = ", ".join(f"{key} {count}" for key, count in res.vote) or "Not recorded"
        groups = ", ".join(GROUP_LABELS[group] for group in _groups(res.committee_tags))
        body += [
            f'<section id="{_esc(res.item_id.rsplit(":", 1)[-1])}">',
            f"<h2>{_esc(res.title)}</h2>",
            "<dl>",
            f"<dt>Resolution</dt><dd><code>{_esc(res.resolution_number or 'Unnumbered')}</code></dd>",
            f"<dt>Committee</dt><dd>{_esc(' / '.join(map(_tag_label, res.committee_tags)))}</dd>",
            f"<dt>Calendar</dt><dd>{_esc(groups)}</dd>",
            f"<dt>Board action</dt><dd>{acted_on.isoformat()}</dd>",
            f"<dt>Outcome</dt><dd>{_esc(res.status.replace('_', ' '))}</dd>",
            f"<dt>Vote</dt><dd>{_esc(vote)}</dd>",
            f"<dt>Source</dt><dd>{_link(res.source_url)}</dd>",
            "</dl>",
            "<h3>Committee meetings</h3>",
            *(
                [
                    "<ul>",
                    *(
                        f"<li>{m.day.isoformat()}: {_link(m.url, m.title)}</li>"
                        for m in related
                    ),
                    "</ul>",
                ]
                if related
                else ["<p>None.</p>"]
            ),
            "</section>",
        ]
    return _page("Manhattan CB7 Resolution Dossiers", body, generated_on)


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


def _render_ics(meetings: list[_Meeting], generated_on: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Manhattan CB7 & UWS Council Meetings",
        f"X-WR-TIMEZONE:{TIMEZONE}",
        *_VTIMEZONE,
    ]
    for m in meetings:
        if m.time:
            start = f"DTSTART;TZID={TIMEZONE}:{m.day.strftime('%Y%m%d')}T{m.time.replace(':', '')}00"
        else:
            start = f"DTSTART;VALUE=DATE:{m.day.strftime('%Y%m%d')}"
        details = [f"Committee: {m.committee}", f"Official record: {m.url}"]
        if m.zoom_url:
            details.append(f"Join on Zoom: {m.zoom_url}")
        lines += [
            "BEGIN:VEVENT",
            f"UID:{hashlib.sha256(m.uid.encode('utf-8')).hexdigest()[:24]}@sunlight-manhattan-cb7",
            f"DTSTAMP:{generated_on.strftime('%Y%m%d')}T000000Z",
            start,
            f"SUMMARY:{_ics_text(SOURCE_LABELS[m.source] + ' - ' + m.title)}",
            f"DESCRIPTION:{_ics_text(chr(10).join(details))}",
            f"CATEGORIES:{','.join(_ics_text(GROUP_LABELS[group]) for group in m.groups)}",
            f"STATUS:{'CANCELLED' if m.status == 'cancelled' else 'CONFIRMED'}",
            f"URL:{m.url}",
        ]
        if m.location:
            lines.append(f"LOCATION:{_ics_text(m.location)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _render_atom(
    meetings: list[_Meeting], resolutions: list[AgendaDiffItem], site_url: str, generated_on: date
) -> str:
    entries: list[tuple[date, str, str, str, str, tuple[str, ...]]] = []
    for m in meetings:
        summary = f"{SOURCE_LABELS[m.source]} {m.committee}, {m.status}"
        if m.zoom_url:
            summary += f". Join on Zoom: {m.zoom_url}"
        entries.append((m.day, m.uid, m.title, m.url, summary, m.groups))
    for res in resolutions:
        summary = f"Resolution {res.resolution_number or 'unnumbered'}: {res.status.replace('_', ' ')}"
        entries.append(
            (date.fromisoformat(res.date), res.item_id, res.title, res.source_url, summary,
             _groups(res.committee_tags))
        )
    entries.sort(key=lambda entry: entry[1])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "<title>Manhattan CB7 Sunlight Portal</title>",
        f"<id>{_xml(site_url)}</id>",
        f'<link rel="alternate" href="{_xml(site_url + INDEX_FILE)}"/>',
        f'<link rel="self" href="{_xml(site_url + ATOM_FILE)}"/>',
        f"<updated>{generated_on.isoformat()}T00:00:00Z</updated>",
        "<author><name>Manhattan Community Board 7 and NYC Council public records</name></author>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for day, uid, title, url, summary, groups in entries:
        lines += [
            "<entry>",
            f"<title>{_xml(title)}</title>",
            f"<id>urn:sunlight:{_xml(uid)}</id>",
            f'<link href="{_xml(url)}"/>',
            f"<updated>{day.isoformat()}T00:00:00Z</updated>",
            *(f'<category term="{group}" label="{_xml(GROUP_LABELS[group])}"/>' for group in groups),
            f"<summary>{_xml(summary)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


def build_manhattan_cb7_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot: missing ``generated_on``,
    invalid or unofficial records, non-Zoom remote links, conflicting
    duplicate meetings or a non-http(s) ``site_url``.
    """
    if not isinstance(snapshot, Mapping):
        raise ValueError("snapshot: must be a JSON object")
    generated_on = _iso_date(snapshot.get("generated_on"), "generated_on")
    site_url = _site_url(snapshot.get("site_url", DEFAULT_SITE_URL))
    meetings = _meetings(snapshot)
    resolutions = _resolutions(snapshot)
    return {
        INDEX_FILE: _render_index(meetings, resolutions, generated_on),
        CALENDAR_FILE: _render_calendar(meetings, generated_on),
        RESOLUTIONS_FILE: _render_resolutions(resolutions, meetings, generated_on),
        ICS_FILE: _render_ics(meetings, generated_on),
        ATOM_FILE: _render_atom(meetings, resolutions, site_url, generated_on),
    }
