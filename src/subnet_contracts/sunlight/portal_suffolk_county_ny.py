"""Static civic portal for Suffolk County and the Town of East Hampton / Montauk, NY.

The public entry point :func:`build_suffolk_county_portal` turns one snapshot of
the Suffolk County Legislature, the East Hampton Town Board and the Montauk
Citizens Advisory Committee into a self-contained bundle any static host can
serve. The snapshot is a mapping:

* ``as_of`` (str, required): ISO date the snapshot describes. No clock is read,
  so the same snapshot always yields byte-identical files.
* ``site_url`` (str, optional): http(s) URL the bundle is published under.
* ``max_source_age_days`` (int, optional): sources fetched more than this many
  days before ``as_of`` are *stale*; defaults to 7.
* ``sources`` (list): at most one ``{"body", "url", "fetched_on"}`` per body.
* ``meetings`` (list): ``{"body", "date", "url"}`` with an optional ``title``.
* ``resolutions`` (list): introductory resolutions, ``{"number", "body",
  "title", "status", "introduced_on", "url"}`` with optional ``sponsor`` and
  ``acted_on``.
* ``hearings`` (list): public hearing notices, ``{"body", "date", "title",
  "url"}`` with an optional ``resolution`` naming a resolution ``number``.

``body`` is one of the :data:`BODY_LABELS` keys. Every URL in ``sources``,
``meetings``, ``resolutions`` and ``hearings`` must be HTTPS on one of the
body's :data:`OFFICIAL_HOSTS` (or a subdomain). Resolutions whose status is in
:data:`PENDING_STATUSES` are *pending*; the rest are *final*. A date on which
more than one body holds a meeting or hearing is an *overlap*. The bundle holds:

* ``index.html``: the Upcoming, Overlapping Dates and Introductory Resolutions
  banners;
* ``calendar.html``: every meeting and hearing, upcoming then past, with
  overlapping dates flagged;
* ``resolutions.html``: pending and final resolutions with their hearings;
* ``hearings.html``: upcoming and past public hearing notices;
* ``calendar.ics``: one all-day event per meeting and hearing;
* ``feed.xml``: an Atom feed with one entry per meeting, hearing and resolution.

Every HTML page repeats the Source Freshness banner. Only values present in the
snapshot are published, all through :func:`html.escape`; pages use inline CSS
and no scripts or remote assets.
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

from subnet_contracts.sunlight.ical_meeting_exporter import escape_text, fold_line

__all__ = [
    "ATOM_FILE",
    "BODY_LABELS",
    "CALENDAR_FILE",
    "DEFAULT_MAX_SOURCE_AGE_DAYS",
    "DEFAULT_SITE_URL",
    "FINAL_STATUSES",
    "GENERATOR_VERSION",
    "HEARINGS_FILE",
    "ICS_FILE",
    "INDEX_FILE",
    "OFFICIAL_HOSTS",
    "PENDING_STATUSES",
    "RESOLUTIONS_FILE",
    "Event",
    "Resolution",
    "SourceFreshness",
    "build_suffolk_county_portal",
]

GENERATOR_VERSION = "sunlight.portal-suffolk-county-ny.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/suffolk-county/"
DEFAULT_MAX_SOURCE_AGE_DAYS = 7
PORTAL_TITLE = "Suffolk County & East Hampton / Montauk, NY Civic Portal"

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
RESOLUTIONS_FILE = "resolutions.html"
HEARINGS_FILE = "hearings.html"
ATOM_FILE = "feed.xml"
ICS_FILE = "calendar.ics"

BODY_LABELS = {
    "suffolk_legislature": "Suffolk County Legislature",
    "east_hampton_town_board": "East Hampton Town Board",
    "montauk_cac": "Montauk Citizens Advisory Committee",
}
OFFICIAL_HOSTS = {
    "suffolk_legislature": ("scnylegislature.us", "suffolkcountyny.gov"),
    "east_hampton_town_board": ("ehamptonny.gov",),
    "montauk_cac": ("ehamptonny.gov",),
}
PENDING_STATUSES = frozenset({"introduced", "in committee", "tabled", "hearing scheduled"})
FINAL_STATUSES = frozenset({"adopted", "failed", "withdrawn", "vetoed"})

MEETING = "meeting"
HEARING = "hearing"

_SLUG_CHARS = re.compile(r"[^a-z0-9]+")

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}nav a{margin-right:1rem}"
    ".banner{border:1px solid #999;padding:.5rem 1rem;margin:1rem 0;background:#f8f8f8}"
    "tr.overlap td{background:#fff4d6}"
)


@dataclass(frozen=True)
class SourceFreshness:
    body: str
    url: Optional[str]
    fetched_on: Optional[date]
    age_days: Optional[int]
    status: str


@dataclass(frozen=True)
class Event:
    """A meeting or public hearing notice; ``kind`` is ``meeting`` or ``hearing``."""

    kind: str
    body: str
    day: date
    title: str
    url: str
    resolution: Optional[str] = None

    @property
    def summary(self) -> str:
        label = BODY_LABELS[self.body]
        if self.kind == HEARING:
            return f"{label} public hearing: {self.title}"
        return f"{label}: {self.title}"

    @property
    def uid(self) -> str:
        digest = hashlib.sha256(f"{self.kind}|{self.body}|{self.day}|{self.url}".encode("utf-8"))
        return f"suffolk-county-{digest.hexdigest()[:16]}@sunlight"


@dataclass(frozen=True)
class Resolution:
    number: str
    body: str
    title: str
    status: str
    introduced_on: date
    acted_on: Optional[date]
    url: str
    sponsor: Optional[str]

    @property
    def is_pending(self) -> bool:
        return self.status in PENDING_STATUSES

    @property
    def last_activity(self) -> date:
        return self.acted_on or self.introduced_on

    @property
    def anchor(self) -> str:
        return "res-" + _slug(self.number)


def _slug(text: str) -> str:
    return _SLUG_CHARS.sub("-", text.lower()).strip("-")


def _require_mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{where}: must be a mapping")
    return value


def _require_list(snapshot: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = snapshot.get(key, [])
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{key}: must be a list")
    return [_require_mapping(entry, f"{key}[{index}]") for index, entry in enumerate(value)]


def _require_text(entry: Mapping[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: {key} must be a non-empty string")
    return " ".join(value.split())


def _optional_text(entry: Mapping[str, Any], key: str, where: str) -> Optional[str]:
    return _require_text(entry, key, where) if entry.get(key) is not None else None


def _require_date(entry: Mapping[str, Any], key: str, where: str) -> date:
    value = _require_text(entry, key, where)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{where}: {key} must be an ISO date (YYYY-MM-DD)") from None


def _require_url(entry: Mapping[str, Any], key: str, where: str) -> str:
    value = _require_text(entry, key, where)
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{where}: {key} must be an http(s) URL")
    return value


def _require_official_url(entry: Mapping[str, Any], body: str, where: str) -> str:
    value = _require_url(entry, "url", where)
    parts = urlsplit(value)
    hosts = OFFICIAL_HOSTS[body]
    host = parts.hostname
    if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in hosts):
        raise ValueError(f"{where}: url must be an official https link on {', '.join(hosts)}")
    return value


def _require_body(entry: Mapping[str, Any], where: str) -> str:
    body = entry.get("body")
    if body not in BODY_LABELS:
        raise ValueError(f"{where}: body must be one of {', '.join(BODY_LABELS)}")
    return body


def _site_url(snapshot: Mapping[str, Any]) -> str:
    if "site_url" not in snapshot:
        return DEFAULT_SITE_URL
    return _require_url(snapshot, "site_url", "snapshot").rstrip("/") + "/"


def _max_age(snapshot: Mapping[str, Any]) -> int:
    value = snapshot.get("max_source_age_days", DEFAULT_MAX_SOURCE_AGE_DAYS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("snapshot: max_source_age_days must be a non-negative integer")
    return value


def _freshness(snapshot: Mapping[str, Any], as_of: date) -> list[SourceFreshness]:
    max_age = _max_age(snapshot)
    found: dict[str, SourceFreshness] = {}
    for index, entry in enumerate(_require_list(snapshot, "sources")):
        where = f"sources[{index}]"
        body = _require_body(entry, where)
        if body in found:
            raise ValueError(f"{where}: duplicate source for {body}")
        fetched_on = _require_date(entry, "fetched_on", where)
        age = (as_of - fetched_on).days
        if age < 0:
            raise ValueError(f"{where}: fetched_on is after as_of")
        status = "fresh" if age <= max_age else "stale"
        found[body] = SourceFreshness(body, _require_official_url(entry, body, where), fetched_on, age, status)
    return [found.get(body, SourceFreshness(body, None, None, None, "missing")) for body in BODY_LABELS]


def _resolutions(snapshot: Mapping[str, Any]) -> list[Resolution]:
    resolutions: dict[str, Resolution] = {}
    for index, entry in enumerate(_require_list(snapshot, "resolutions")):
        where = f"resolutions[{index}]"
        number = _require_text(entry, "number", where)
        if not _slug(number):
            raise ValueError(f"{where}: number must contain letters or digits")
        if number in resolutions:
            raise ValueError(f"{where}: duplicate resolution number {number!r}")
        body = _require_body(entry, where)
        status = _require_text(entry, "status", where).lower()
        if status not in PENDING_STATUSES | FINAL_STATUSES:
            raise ValueError(f"{where}: unknown status {status!r}")
        introduced_on = _require_date(entry, "introduced_on", where)
        acted_on = _require_date(entry, "acted_on", where) if entry.get("acted_on") else None
        if acted_on is not None and acted_on < introduced_on:
            raise ValueError(f"{where}: acted_on is before introduced_on")
        if acted_on is not None and status in PENDING_STATUSES:
            raise ValueError(f"{where}: a pending resolution cannot have acted_on")
        resolutions[number] = Resolution(
            number=number,
            body=body,
            title=_require_text(entry, "title", where),
            status=status,
            introduced_on=introduced_on,
            acted_on=acted_on,
            url=_require_official_url(entry, body, where),
            sponsor=_optional_text(entry, "sponsor", where),
        )
    anchors = [resolution.anchor for resolution in resolutions.values()]
    if len(set(anchors)) != len(anchors):
        raise ValueError("resolutions: numbers must stay distinct once lowercased and punctuation removed")
    ordered = sorted(resolutions.values(), key=lambda resolution: resolution.number)
    return sorted(ordered, key=lambda resolution: resolution.last_activity, reverse=True)


def _events(snapshot: Mapping[str, Any], resolution_numbers: set[str]) -> list[Event]:
    events: dict[tuple[date, str, str, str], Event] = {}
    for index, entry in enumerate(_require_list(snapshot, "meetings")):
        where = f"meetings[{index}]"
        body = _require_body(entry, where)
        title = _require_text(entry, "title", where) if "title" in entry else "Meeting"
        event = Event(MEETING, body, _require_date(entry, "date", where), title,
                      _require_official_url(entry, body, where))
        events[(event.day, event.body, event.kind, event.url)] = event
    for index, entry in enumerate(_require_list(snapshot, "hearings")):
        where = f"hearings[{index}]"
        body = _require_body(entry, where)
        resolution = _optional_text(entry, "resolution", where)
        if resolution is not None and resolution not in resolution_numbers:
            raise ValueError(f"{where}: resolution {resolution!r} is not in this snapshot")
        event = Event(HEARING, body, _require_date(entry, "date", where), _require_text(entry, "title", where),
                      _require_official_url(entry, body, where), resolution)
        events[(event.day, event.body, event.kind, event.url)] = event
    return [events[key] for key in sorted(events)]


def _overlaps(events: list[Event]) -> dict[date, list[str]]:
    """Dates on which more than one body meets, mapped to those bodies in label order."""
    by_day: dict[date, set[str]] = {}
    for event in events:
        by_day.setdefault(event.day, set()).add(event.body)
    return {
        day: [body for body in BODY_LABELS if body in bodies]
        for day, bodies in sorted(by_day.items())
        if len(bodies) > 1
    }


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _bodies_text(bodies: list[str]) -> str:
    return ", ".join(BODY_LABELS[body] for body in bodies)


def _freshness_banner(sources: list[SourceFreshness], as_of: date) -> list[str]:
    lines = [
        '<section class="banner" id="source-freshness">',
        "<h2>Source Freshness</h2>",
        f"<p>Snapshot as of {as_of.isoformat()}.</p>",
        "<ul>",
    ]
    for source in sources:
        label = _esc(BODY_LABELS[source.body])
        if source.url is None:
            lines.append(f"<li>{label}: missing (no source in this snapshot)</li>")
        else:
            lines.append(
                f'<li>{label}: {source.status}, fetched {source.fetched_on.isoformat()} '
                f'({source.age_days} days before snapshot) from '
                f'<a href="{_esc(source.url)}">{_esc(source.url)}</a></li>'
            )
    return lines + ["</ul>", "</section>"]


def _page(title: str, body: list[str], sources: list[SourceFreshness], as_of: date) -> str:
    nav = " ".join(
        f'<a href="{href}">{text}</a>'
        for href, text in (
            (INDEX_FILE, "Home"),
            (CALENDAR_FILE, "Calendar"),
            (RESOLUTIONS_FILE, "Resolutions"),
            (HEARINGS_FILE, "Public Hearings"),
            (ATOM_FILE, "Atom feed"),
            (ICS_FILE, "iCalendar"),
        )
    )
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
        f"<nav>{nav}</nav>",
        f"<h1>{_esc(title)}</h1>",
        *_freshness_banner(sources, as_of),
        *body,
        f"<footer><p>Generated for {as_of.isoformat()} by {GENERATOR_VERSION}. "
        "Public records only; follow each official link for the source document.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _event_rows(events: list[Event], overlaps: dict[date, list[str]]) -> list[str]:
    if not events:
        return ["<p>No meetings or hearings.</p>"]
    rows = ["<table>", "<thead><tr><th>Date</th><th>Body</th><th>Type</th><th>Title</th></tr></thead>",
            "<tbody>"]
    for event in events:
        marker = ' class="overlap"' if event.day in overlaps else ""
        kind = "Public hearing" if event.kind == HEARING else "Meeting"
        rows.append(
            f"<tr{marker}><td>{event.day.isoformat()}</td><td>{_esc(BODY_LABELS[event.body])}</td>"
            f'<td>{kind}</td><td><a href="{_esc(event.url)}">{_esc(event.title)}</a></td></tr>'
        )
    return rows + ["</tbody>", "</table>"]


def _overlap_list(overlaps: dict[date, list[str]]) -> list[str]:
    if not overlaps:
        return ["<p>No overlapping dates.</p>"]
    items = [f"<li>{day.isoformat()}: {_esc(_bodies_text(bodies))}</li>" for day, bodies in overlaps.items()]
    return ["<ul>", *items, "</ul>"]


def _resolution_link(number: str) -> str:
    return f'<a href="{RESOLUTIONS_FILE}#res-{_slug(number)}">{_esc(number)}</a>'


def _resolution_rows(resolutions: list[Resolution], hearings: list[Event]) -> list[str]:
    if not resolutions:
        return ["<p>No resolutions.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Number</th><th>Body</th><th>Title</th><th>Sponsor</th><th>Status</th>"
        "<th>Introduced</th><th>Acted</th><th>Public hearings</th></tr></thead>",
        "<tbody>",
    ]
    for resolution in resolutions:
        hearing_days = ", ".join(
            f'<a href="{_esc(hearing.url)}">{hearing.day.isoformat()}</a>'
            for hearing in hearings if hearing.resolution == resolution.number
        )
        rows.append(
            f'<tr id="{resolution.anchor}"><td>{_esc(resolution.number)}</td>'
            f"<td>{_esc(BODY_LABELS[resolution.body])}</td>"
            f'<td><a href="{_esc(resolution.url)}">{_esc(resolution.title)}</a></td>'
            f"<td>{_esc(resolution.sponsor or '')}</td>"
            f"<td>{_esc(resolution.status.capitalize())}</td><td>{resolution.introduced_on.isoformat()}</td>"
            f"<td>{resolution.acted_on.isoformat() if resolution.acted_on else ''}</td>"
            f"<td>{hearing_days}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _hearing_rows(hearings: list[Event]) -> list[str]:
    if not hearings:
        return ["<p>No public hearings.</p>"]
    rows = ["<table>", "<thead><tr><th>Date</th><th>Body</th><th>Notice</th><th>Resolution</th></tr></thead>",
            "<tbody>"]
    for hearing in hearings:
        rows.append(
            f"<tr><td>{hearing.day.isoformat()}</td><td>{_esc(BODY_LABELS[hearing.body])}</td>"
            f'<td><a href="{_esc(hearing.url)}">{_esc(hearing.title)}</a></td>'
            f"<td>{_resolution_link(hearing.resolution) if hearing.resolution else ''}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_index(events: list[Event], resolutions: list[Resolution], overlaps: dict[date, list[str]],
                  sources: list[SourceFreshness], as_of: date) -> str:
    upcoming = [event for event in events if event.day >= as_of]
    meetings = sum(event.kind == MEETING for event in upcoming)
    next_line = (
        f"Next: {upcoming[0].day.isoformat()}, {_esc(upcoming[0].summary)}."
        if upcoming else "Nothing upcoming in this snapshot."
    )
    upcoming_overlaps = {day: bodies for day, bodies in overlaps.items() if day >= as_of}
    body = [
        "<p>Suffolk County Legislature, East Hampton Town Board and Montauk Citizens Advisory "
        "Committee records for Suffolk County, New York.</p>",
        '<section class="banner" id="upcoming">',
        "<h2>Upcoming</h2>",
        f"<p>{meetings} upcoming meetings and {len(upcoming) - meetings} upcoming public hearings. "
        f"{next_line}</p>",
        f'<p><a href="{CALENDAR_FILE}">Full calendar</a> | <a href="{ICS_FILE}">Subscribe (iCalendar)</a></p>',
        "</section>",
        '<section class="banner" id="overlaps">',
        "<h2>Overlapping Dates</h2>",
        *_overlap_list(upcoming_overlaps),
        "</section>",
        '<section class="banner" id="resolutions">',
        "<h2>Introductory Resolutions</h2>",
        "<table>",
        "<thead><tr><th>Body</th><th>Pending</th><th>Final</th></tr></thead>",
        "<tbody>",
    ]
    for slug, label in BODY_LABELS.items():
        own = [resolution for resolution in resolutions if resolution.body == slug]
        pending = sum(resolution.is_pending for resolution in own)
        body.append(f"<tr><td>{_esc(label)}</td><td>{pending}</td><td>{len(own) - pending}</td></tr>")
    pending_total = sum(resolution.is_pending for resolution in resolutions)
    body += [
        "</tbody>",
        f'<tfoot><tr><th>Total</th><th><a href="{RESOLUTIONS_FILE}#pending">{pending_total}</a></th>'
        f'<th><a href="{RESOLUTIONS_FILE}#final">{len(resolutions) - pending_total}</a></th></tr></tfoot>',
        "</table>",
        "</section>",
    ]
    return _page(PORTAL_TITLE, body, sources, as_of)


def _render_calendar(events: list[Event], overlaps: dict[date, list[str]], sources: list[SourceFreshness],
                     as_of: date) -> str:
    body = [
        f'<p><a href="{ICS_FILE}">Subscribe to all meetings and hearings (iCalendar)</a></p>',
        '<h2 id="overlapping">Overlapping Dates</h2>',
        *_overlap_list(overlaps),
        '<h2 id="upcoming">Upcoming</h2>',
        *_event_rows([event for event in events if event.day >= as_of], overlaps),
        '<h2 id="past">Past</h2>',
        *_event_rows([event for event in reversed(events) if event.day < as_of], overlaps),
    ]
    return _page("Meetings & Hearings Calendar", body, sources, as_of)


def _render_resolutions(resolutions: list[Resolution], hearings: list[Event], sources: list[SourceFreshness],
                        as_of: date) -> str:
    body = [
        '<h2 id="pending">Pending Resolutions</h2>',
        *_resolution_rows([resolution for resolution in resolutions if resolution.is_pending], hearings),
        '<h2 id="final">Final Resolutions</h2>',
        *_resolution_rows([resolution for resolution in resolutions if not resolution.is_pending], hearings),
    ]
    return _page("Introductory Resolutions", body, sources, as_of)


def _render_hearings(hearings: list[Event], sources: list[SourceFreshness], as_of: date) -> str:
    body = [
        '<h2 id="upcoming">Upcoming Public Hearings</h2>',
        *_hearing_rows([hearing for hearing in hearings if hearing.day >= as_of]),
        '<h2 id="past">Past Public Hearings</h2>',
        *_hearing_rows([hearing for hearing in reversed(hearings) if hearing.day < as_of]),
    ]
    return _page("Public Hearing Notices", body, sources, as_of)


def _render_ics(events: list[Event], as_of: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Suffolk County & East Hampton Public Meetings",
    ]
    stamp = as_of.strftime("%Y%m%dT000000Z")
    for event in events:
        categories = [BODY_LABELS[event.body]] + (["Public Hearing"] if event.kind == HEARING else [])
        lines += [
            "BEGIN:VEVENT",
            f"UID:{event.uid}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{event.day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(event.day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{escape_text(event.summary)}",
            f"CATEGORIES:{','.join(escape_text(category) for category in categories)}",
            f"URL:{event.url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in fold_line(line))


def _timestamp(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _render_atom(events: list[Event], resolutions: list[Resolution], site_url: str, as_of: date) -> str:
    entries = [
        (event.day, f"{event.kind}:{event.uid}", event.summary, event.url, event.body,
         f"{BODY_LABELS[event.body]} {'public hearing' if event.kind == HEARING else 'meeting'} "
         f"on {event.day.isoformat()}"
         + (f", resolution {event.resolution}." if event.resolution else "."))
        for event in events
    ] + [
        (resolution.last_activity, f"resolution:{_slug(resolution.number)}:{resolution.status}",
         f"{resolution.number}: {resolution.title}", resolution.url, resolution.body,
         f"{BODY_LABELS[resolution.body]} resolution, status {resolution.status}, "
         f"introduced {resolution.introduced_on.isoformat()}"
         + (f", acted on {resolution.acted_on.isoformat()}." if resolution.acted_on else "."))
        for resolution in resolutions
    ]
    entries.sort(key=lambda entry: entry[1])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{_esc(PORTAL_TITLE)}</title>",
        f"<id>{_esc(site_url)}</id>",
        f'<link rel="self" href="{_esc(site_url + ATOM_FILE)}"/>',
        f'<link rel="alternate" href="{_esc(site_url + INDEX_FILE)}"/>',
        f"<updated>{_timestamp(as_of)}</updated>",
        "<author><name>Sunlight</name></author>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for day, entry_id, title, url, body, summary in entries:
        lines += [
            "<entry>",
            f"<title>{_esc(title)}</title>",
            f"<id>urn:sunlight:suffolk-county:{_esc(entry_id)}</id>",
            f'<link href="{_esc(url)}"/>',
            f"<updated>{_timestamp(day)}</updated>",
            f'<category term="{body}" label="{_esc(BODY_LABELS[body])}"/>',
            f"<summary>{_esc(summary)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


def build_suffolk_county_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot: unknown bodies or statuses,
    non-ISO dates, links that are not HTTPS on the body's official hosts,
    duplicate sources or resolution numbers, sources fetched after ``as_of``,
    hearings citing unknown resolutions and action dates on pending or
    not-yet-introduced resolutions.
    """
    snapshot = _require_mapping(snapshot, "snapshot")
    as_of = _require_date(snapshot, "as_of", "snapshot")
    site_url = _site_url(snapshot)
    sources = _freshness(snapshot, as_of)
    resolutions = _resolutions(snapshot)
    events = _events(snapshot, {resolution.number for resolution in resolutions})
    hearings = [event for event in events if event.kind == HEARING]
    overlaps = _overlaps(events)

    return {
        INDEX_FILE: _render_index(events, resolutions, overlaps, sources, as_of),
        CALENDAR_FILE: _render_calendar(events, overlaps, sources, as_of),
        RESOLUTIONS_FILE: _render_resolutions(resolutions, hearings, sources, as_of),
        HEARINGS_FILE: _render_hearings(hearings, sources, as_of),
        ATOM_FILE: _render_atom(events, resolutions, site_url, as_of),
        ICS_FILE: _render_ics(events, as_of),
    }
