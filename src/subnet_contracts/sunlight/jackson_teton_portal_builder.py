"""Static portal uniting the overlapping governments of Jackson Hole, Wyoming.

A Jackson Hole resident is served at once by the Town of Jackson, Teton County
(the two meet jointly as the JIM), the State of Wyoming and Wyoming's
at-large U.S. House district (WY-AL). :func:`build_portal` renders one
static bundle covering all five layers:

* ``index.html`` lists meeting, open-dossier and historical-dossier counts per
  layer and links to every other file;
* ``calendar.html`` lists upcoming (on or after ``generated_on``) and past
  calendar entries: docket meetings plus dated dossier events;
* ``dossiers-open.html`` and ``dossiers-historical.html`` show each dossier's
  layer, dates, official source URL and timeline;
* ``calendar.ics`` is an iCalendar file with one all-day event per calendar
  entry;
* ``feed.xml`` is an RSS 2.0 feed with one item per docket record and per
  dossier timeline entry, newest first;
* ``SHA256SUMS`` holds the ``sha256sum``-format digest of every other file.

Docket payloads use the
:func:`~subnet_contracts.sunlight.jackson_teton_wy_adapter.normalize_jackson_teton_docket`
shape. A dossier is a JSON object::

    {
        "id": "wy-hb0042",                     # letters, digits, ".", "_", "-"
        "jurisdiction": "WY State",            # any layer label or ID
        "title": "Property tax relief",
        "opened_on": "2026-01-12",
        "closed_on": "2026-03-04",             # optional
        "source_url": "https://wyoleg.gov/Legislation/2026/HB0042",
        "events": [{"date": "2026-02-10", "label": "Committee hearing"}],  # optional
    }

A dossier is historical once ``closed_on`` is on or before ``generated_on``
and open otherwise. Source URLs must be HTTPS on the layer's official domain.
No clock is read and pages carry no scripts or remote assets, so the same
inputs always yield byte-identical files.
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
from typing import Any, Optional, Union
from urllib.parse import urlsplit

from subnet_contracts.sunlight.jackson_teton_wy_adapter import (
    AgendaDiff,
    normalize_jackson_teton_docket,
)

__all__ = ["build_portal", "write_portal"]

GENERATOR_VERSION = "sunlight.jackson-teton-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/jackson-hole/"

TOWN = "town_of_jackson_wy"
COUNTY = "teton_county_wy"
JIM = "jackson_teton_jim_wy"
WY_STATE = "wy_state"
WY_AL = "wy_al"

# Local to wider, matching how the overlapping layers nest.
LAYER_ORDER = (TOWN, COUNTY, JIM, WY_STATE, WY_AL)
LAYER_LABELS = {
    TOWN: "Town of Jackson",
    COUNTY: "Teton County",
    JIM: "Town & County Joint Information Meeting",
    WY_STATE: "State of Wyoming",
    WY_AL: "Wyoming At-Large Congressional District (WY-AL)",
}
_OFFICIAL_DOMAINS = {
    TOWN: ("jacksonwy.gov",),
    COUNTY: ("tetoncountywy.gov",),
    JIM: ("jacksonwy.gov", "tetoncountywy.gov"),
    WY_STATE: ("wyoleg.gov", "wyo.gov"),
    WY_AL: ("house.gov", "congress.gov"),
}
_ALIASES = {
    "townofjackson": TOWN,
    "townofjacksonwy": TOWN,
    "jackson": TOWN,
    "tetoncounty": COUNTY,
    "tetoncountywy": COUNTY,
    "jim": JIM,
    "jacksontetonjimwy": JIM,
    "jointinformationmeeting": JIM,
    "wystate": WY_STATE,
    "wyoming": WY_STATE,
    "stateofwyoming": WY_STATE,
    "wyal": WY_AL,
    "wyatlarge": WY_AL,
    "wyomingatlarge": WY_AL,
}

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
OPEN_DOSSIERS_FILE = "dossiers-open.html"
HISTORICAL_DOSSIERS_FILE = "dossiers-historical.html"
ICS_FILE = "calendar.ics"
RSS_FILE = "feed.xml"
CHECKSUM_FILE = "SHA256SUMS"

_DOSSIER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_SPACE = re.compile(r"\s+")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}code{font-size:.9em}"
)


@dataclass(frozen=True)
class _Event:
    day: date
    label: str


@dataclass(frozen=True)
class _Dossier:
    dossier_id: str
    layer: str
    title: str
    opened_on: date
    closed_on: Optional[date]
    source_url: str
    events: tuple[_Event, ...]

    def is_open(self, as_of: date) -> bool:
        return self.closed_on is None or self.closed_on > as_of

    def timeline(self) -> list[_Event]:
        entries = [_Event(self.opened_on, "Opened"), *self.events]
        if self.closed_on is not None:
            entries.append(_Event(self.closed_on, "Closed"))
        return entries


@dataclass(frozen=True)
class _CalendarEntry:
    day: date
    layer: str
    summary: str
    url: str
    uid_key: str
    details: tuple[str, ...]


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _iso_date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError as exc:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD)") from exc


def _layer(value: Any, label: str) -> str:
    key = re.sub(r"[^a-z]", "", _text(value, label).lower())
    if key not in _ALIASES:
        raise ValueError(f"{label}: unsupported layer {value!r}")
    return _ALIASES[key]


def _official_url(value: Any, layer: str, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    official = any(
        host == domain or host.endswith("." + domain) for domain in _OFFICIAL_DOMAINS[layer]
    )
    if parts.scheme != "https" or parts.username or parts.password or not official:
        raise ValueError(f"{label}: must be an HTTPS URL on an official domain")
    return url


def _parse_dossier(raw: Any, index: int) -> _Dossier:
    label = f"dossiers[{index}]"
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label}: must be a JSON object")
    dossier_id = _text(raw.get("id"), f"{label}.id")
    if not _DOSSIER_ID.match(dossier_id):
        raise ValueError(f"{label}.id: must use letters, digits, '.', '_' or '-'")
    layer = _layer(raw.get("jurisdiction"), f"{label}.jurisdiction")
    opened_on = _iso_date(raw.get("opened_on"), f"{label}.opened_on")
    closed_on = None
    if raw.get("closed_on") is not None:
        closed_on = _iso_date(raw.get("closed_on"), f"{label}.closed_on")
        if closed_on < opened_on:
            raise ValueError(f"{label}.closed_on: must not precede opened_on")
    raw_events = raw.get("events", [])
    if not isinstance(raw_events, list):
        raise ValueError(f"{label}.events: must be a list")
    events = []
    for event_index, event in enumerate(raw_events):
        event_label = f"{label}.events[{event_index}]"
        if not isinstance(event, Mapping):
            raise ValueError(f"{event_label}: must be a JSON object")
        events.append(
            _Event(
                _iso_date(event.get("date"), f"{event_label}.date"),
                _text(event.get("label"), f"{event_label}.label"),
            )
        )
    return _Dossier(
        dossier_id=dossier_id,
        layer=layer,
        title=_text(raw.get("title"), f"{label}.title"),
        opened_on=opened_on,
        closed_on=closed_on,
        source_url=_official_url(raw.get("source_url"), layer, f"{label}.source_url"),
        events=tuple(sorted(events, key=lambda event: (event.day, event.label))),
    )


def _parse_dossiers(dossiers: Iterable[Any]) -> list[_Dossier]:
    parsed: list[_Dossier] = []
    seen: set[str] = set()
    for index, raw in enumerate(dossiers):
        dossier = _parse_dossier(raw, index)
        if dossier.dossier_id in seen:
            raise ValueError(f"dossiers[{index}].id: duplicate dossier ID {dossier.dossier_id!r}")
        seen.add(dossier.dossier_id)
        parsed.append(dossier)
    return sorted(parsed, key=lambda dossier: (dossier.opened_on, dossier.dossier_id))


def _parse_dockets(dockets: Iterable[Any]) -> list[AgendaDiff]:
    records: list[AgendaDiff] = []
    seen: set[tuple[str, str, str]] = set()
    for index, payload in enumerate(dockets):
        try:
            docket = normalize_jackson_teton_docket(payload)
        except ValueError as exc:
            raise ValueError(f"dockets[{index}]: {exc}") from exc
        if not docket:
            continue
        identity = (docket[0].jurisdiction, docket[0].document_type, docket[0].meeting_date)
        if identity in seen:
            raise ValueError(f"dockets[{index}]: duplicate docket {identity!r}")
        seen.add(identity)
        records.extend(docket)
    return records


def _calendar(records: list[AgendaDiff], dossiers: list[_Dossier]) -> list[_CalendarEntry]:
    meetings: dict[tuple[str, str, str], list[AgendaDiff]] = {}
    for record in records:
        meetings.setdefault((record.meeting_date, record.jurisdiction, record.body), []).append(record)
    entries = [
        _CalendarEntry(
            day=date.fromisoformat(meeting_date),
            layer=layer,
            summary=body,
            url=items[0].source_url,
            uid_key=f"meeting|{layer}|{body}|{meeting_date}",
            details=tuple(
                f"{item.document_type.capitalize()} {item.record_id}: {item.title}" for item in items
            ),
        )
        for (meeting_date, layer, body), items in meetings.items()
    ]
    for dossier in dossiers:
        for event in dossier.events:
            entries.append(
                _CalendarEntry(
                    day=event.day,
                    layer=dossier.layer,
                    summary=f"{dossier.title}: {event.label}",
                    url=dossier.source_url,
                    uid_key=f"dossier|{dossier.dossier_id}|{event.day}|{event.label}",
                    details=(f"Dossier {dossier.dossier_id}",),
                )
            )
    return sorted(entries, key=lambda entry: (entry.day, LAYER_ORDER.index(entry.layer), entry.uid_key))


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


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
        f'<nav><a href="{INDEX_FILE}">Portal home</a> | <a href="{CALENDAR_FILE}">Calendar</a> | '
        f'<a href="{OPEN_DOSSIERS_FILE}">Open dossiers</a> | '
        f'<a href="{HISTORICAL_DOSSIERS_FILE}">Historical dossiers</a></nav>',
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION} "
        "from official public records.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _render_index(
    records: list[AgendaDiff], dossiers: list[_Dossier], calendar: list[_CalendarEntry], generated_on: date
) -> str:
    body = [
        "<p>One portal for the overlapping governments serving Jackson Hole: the Town of "
        "Jackson, Teton County, the State of Wyoming and Wyoming's at-large U.S. House "
        "district.</p>",
        "<h2>Layers</h2>",
        "<table>",
        "<thead><tr><th>Layer</th><th>Meetings</th><th>Docket records</th>"
        "<th>Open dossiers</th><th>Historical dossiers</th></tr></thead>",
        "<tbody>",
    ]
    totals = [0, 0, 0, 0]
    for layer in LAYER_ORDER:
        row = [
            len({(r.meeting_date, r.body) for r in records if r.jurisdiction == layer}),
            sum(1 for r in records if r.jurisdiction == layer),
            sum(1 for d in dossiers if d.layer == layer and d.is_open(generated_on)),
            sum(1 for d in dossiers if d.layer == layer and not d.is_open(generated_on)),
        ]
        totals = [total + count for total, count in zip(totals, row)]
        cells = "".join(f"<td>{count}</td>" for count in row)
        body.append(f"<tr><td>{_esc(LAYER_LABELS[layer])}</td>{cells}</tr>")
    total_cells = "".join(f"<th>{count}</th>" for count in totals)
    upcoming = sum(1 for entry in calendar if entry.day >= generated_on)
    body += [
        "</tbody>",
        f"<tfoot><tr><th>Total</th>{total_cells}</tr></tfoot>",
        "</table>",
        f"<p>Upcoming calendar entries: {upcoming}</p>",
        "<h2>Browse and subscribe</h2>",
        "<ul>",
        f'<li><a href="{CALENDAR_FILE}">Calendar</a></li>',
        f'<li><a href="{OPEN_DOSSIERS_FILE}">Open dossiers</a></li>',
        f'<li><a href="{HISTORICAL_DOSSIERS_FILE}">Historical dossiers</a></li>',
        f'<li><a href="{ICS_FILE}">Calendar feed (iCalendar)</a></li>',
        f'<li><a href="{RSS_FILE}">RSS feed</a></li>',
        f'<li><a href="{CHECKSUM_FILE}">SHA-256 checksums</a></li>',
        "</ul>",
    ]
    return _page("Jackson Hole Sunlight Portal", body, generated_on)


def _calendar_table(entries: list[_CalendarEntry]) -> list[str]:
    if not entries:
        return ["<p>None.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Date</th><th>Layer</th><th>Event</th><th>Official URL</th></tr></thead>",
        "<tbody>",
    ]
    for entry in entries:
        rows.append(
            f"<tr><td>{entry.day.isoformat()}</td><td>{_esc(LAYER_LABELS[entry.layer])}</td>"
            f"<td>{_esc(entry.summary)}</td>"
            f'<td><a href="{_esc(entry.url)}">{_esc(entry.url)}</a></td></tr>'
        )
    return rows + ["</tbody>", "</table>"]


def _render_calendar(calendar: list[_CalendarEntry], generated_on: date) -> str:
    upcoming = [entry for entry in calendar if entry.day >= generated_on]
    past = [entry for entry in reversed(calendar) if entry.day < generated_on]
    body = [
        f'<p>Subscribe: <a href="{ICS_FILE}">{ICS_FILE}</a></p>',
        "<h2>Upcoming</h2>",
        *_calendar_table(upcoming),
        "<h2>Past</h2>",
        *_calendar_table(past),
    ]
    return _page("Jackson Hole Public Calendar", body, generated_on)


def _render_dossiers(title: str, dossiers: list[_Dossier], generated_on: date) -> str:
    body: list[str] = [f"<p>Dossiers: {len(dossiers)}</p>"]
    if not dossiers:
        body.append("<p>None.</p>")
    for dossier in dossiers:
        closed = dossier.closed_on.isoformat() if dossier.closed_on else "Open"
        body += [
            f'<section id="dossier-{_esc(dossier.dossier_id)}">',
            f"<h2>{_esc(dossier.title)}</h2>",
            "<dl>",
            f"<dt>ID</dt><dd><code>{_esc(dossier.dossier_id)}</code></dd>",
            f"<dt>Layer</dt><dd>{_esc(LAYER_LABELS[dossier.layer])}</dd>",
            f"<dt>Opened</dt><dd>{dossier.opened_on.isoformat()}</dd>",
            f"<dt>Closed</dt><dd>{closed}</dd>",
            f'<dt>Source</dt><dd><a href="{_esc(dossier.source_url)}">'
            f"{_esc(dossier.source_url)}</a></dd>",
            "</dl>",
            "<ol>",
            *(
                f"<li>{event.day.isoformat()}: {_esc(event.label)}</li>"
                for event in dossier.timeline()
            ),
            "</ol>",
            "</section>",
        ]
    return _page(title, body, generated_on)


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


def _render_ics(calendar: list[_CalendarEntry], generated_on: date) -> str:
    stamp = generated_on.strftime("%Y%m%dT000000Z")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Jackson Hole Public Calendar",
    ]
    for entry in calendar:
        digest = hashlib.sha256(entry.uid_key.encode("utf-8")).hexdigest()
        lines += [
            "BEGIN:VEVENT",
            f"UID:jackson-teton-{digest[:16]}@sunlight",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{entry.day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(entry.day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_text(LAYER_LABELS[entry.layer] + ' - ' + entry.summary)}",
            f"DESCRIPTION:{_ics_text(chr(10).join(entry.details))}",
            f"URL:{entry.url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


def _xml(value: str) -> str:
    return html.escape(value, quote=False)


def _rfc822(day: date) -> str:
    return format_datetime(datetime.combine(day, time(), tzinfo=timezone.utc))


def _render_rss(
    records: list[AgendaDiff], dossiers: list[_Dossier], site_url: str, generated_on: date
) -> str:
    items: list[tuple[date, str, str, str, str]] = []
    for record in records:
        guid = f"{record.jurisdiction}:{record.document_type}:{record.meeting_date}:{record.record_id}"
        title = f"{record.body} {record.document_type} {record.meeting_date}: {record.title}"
        items.append((date.fromisoformat(record.meeting_date), guid, title, record.source_url, record.jurisdiction))
    for dossier in dossiers:
        for event in dossier.timeline():
            guid = f"dossier:{dossier.dossier_id}:{event.day.isoformat()}:{event.label}"
            title = f"{dossier.title}: {event.label}"
            items.append((event.day, guid, title, dossier.source_url, dossier.layer))
    items.sort(key=lambda item: item[1])
    items.sort(key=lambda item: item[0], reverse=True)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        "<title>Jackson Hole Sunlight Portal</title>",
        f"<link>{_xml(site_url + INDEX_FILE)}</link>",
        "<description>Dockets and dossiers for the Town of Jackson, Teton County, the "
        "State of Wyoming and WY-AL.</description>",
        "<language>en-us</language>",
        f"<lastBuildDate>{_rfc822(generated_on)}</lastBuildDate>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for day, guid, title, url, layer in items:
        lines += [
            "<item>",
            f"<title>{_xml(title)}</title>",
            f"<link>{_xml(url)}</link>",
            f'<guid isPermaLink="false">{_xml(guid)}</guid>',
            f"<pubDate>{_rfc822(day)}</pubDate>",
            f"<category>{_xml(LAYER_LABELS[layer])}</category>",
            "</item>",
        ]
    lines += ["</channel>", "</rss>", ""]
    return "\n".join(lines)


def _require_site_url(site_url: Any) -> str:
    if not isinstance(site_url, str):
        raise ValueError("site_url must be an http(s) URL")
    parts = urlsplit(site_url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url must be an http(s) URL")
    return site_url.strip().rstrip("/") + "/"


def build_portal(
    dockets: Iterable[Any] = (),
    dossiers: Iterable[Any] = (),
    *,
    generated_on: date,
    site_url: str = DEFAULT_SITE_URL,
) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for malformed or duplicate dockets and dossiers,
    unofficial source URLs, a non-http(s) ``site_url`` or a ``generated_on``
    that is not a plain ``datetime.date``.
    """
    if isinstance(generated_on, datetime) or not isinstance(generated_on, date):
        raise ValueError("generated_on must be a datetime.date")
    site_url = _require_site_url(site_url)
    records = _parse_dockets(dockets)
    parsed = _parse_dossiers(dossiers)
    calendar = _calendar(records, parsed)
    files = {
        INDEX_FILE: _render_index(records, parsed, calendar, generated_on),
        CALENDAR_FILE: _render_calendar(calendar, generated_on),
        OPEN_DOSSIERS_FILE: _render_dossiers(
            "Open Dossiers", [d for d in parsed if d.is_open(generated_on)], generated_on
        ),
        HISTORICAL_DOSSIERS_FILE: _render_dossiers(
            "Historical Dossiers", [d for d in parsed if not d.is_open(generated_on)], generated_on
        ),
        ICS_FILE: _render_ics(calendar, generated_on),
        RSS_FILE: _render_rss(records, parsed, site_url, generated_on),
    }
    files[CHECKSUM_FILE] = "".join(
        f"{hashlib.sha256(files[name].encode('utf-8')).hexdigest()}  {name}\n" for name in sorted(files)
    )
    return files


def write_portal(
    directory: Union[str, Path],
    dockets: Iterable[Any] = (),
    dossiers: Iterable[Any] = (),
    *,
    generated_on: date,
    site_url: str = DEFAULT_SITE_URL,
) -> list[Path]:
    """Write the bundle from :func:`build_portal` into ``directory``.

    The directory is created if needed; returns the written paths in name order.
    Files are written as UTF-8 bytes so ``calendar.ics`` keeps its CRLF endings.
    """
    files = build_portal(dockets, dossiers, generated_on=generated_on, site_url=site_url)
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in sorted(files):
        path = root / name
        path.write_bytes(files[name].encode("utf-8"))
        written.append(path)
    return written
