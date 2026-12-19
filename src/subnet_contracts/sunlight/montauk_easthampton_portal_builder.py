"""Static HTML portal for the governments overlapping Montauk, NY.

A Montauk resident is served by three overlapping tiers, and the public entry
points :func:`build_portal` and :func:`write_portal` unite them in one bundle:

* the Town of East Hampton (which includes the hamlet of Montauk) and the
  Suffolk County Legislature, given as
  :class:`~subnet_contracts.sunlight.east_hampton_suffolk_adapter.AgendaDiff`
  records;
* Congressional District NY-01, given as bill records from
  :func:`~subnet_contracts.sunlight.congress_v3_adapter.normalize_congress_bill`.
  Bills not attributed to NY-01 are left out.

Every resolution or bill becomes a dossier. Records sharing a ``record_id``
(a resolution seen at several meetings) merge into one dossier whose timeline
lists each meeting and whose status is the latest one. Dossiers still pending
or tabled are *open*; adopted, failed, withdrawn, vetoed or enacted ones are
*historical*. The bundle holds:

* ``index.html``: per-tier open/historical counts, upcoming meetings and links;
* ``calendar.html`` and ``calendar.ics``: one all-day event per town or county
  meeting and per congressional hearing day, linking the dossiers concerned;
* ``open.html`` and ``historical.html``: dossier tables, latest activity first;
* ``dossiers/<dossier-id>.html``: one page per dossier with its timeline;
* ``feed.xml``: an RSS 2.0 feed with one item per dated dossier.

Pages use inline CSS and no scripts or remote assets. No clock is read;
``generated_on`` is an explicit argument, so the same inputs always yield
byte-identical files.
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

from subnet_contracts.sunlight.east_hampton_suffolk_adapter import (
    EAST_HAMPTON_JURISDICTION,
    SUFFOLK_JURISDICTION,
    AgendaDiff,
)
from subnet_contracts.sunlight.ical_meeting_exporter import escape_text, fold_line

__all__ = [
    "CALENDAR_FILE",
    "DEFAULT_SITE_URL",
    "GENERATOR_VERSION",
    "HISTORICAL_FILE",
    "ICS_FILE",
    "INDEX_FILE",
    "OPEN_FILE",
    "RSS_FILE",
    "TIER_LABELS",
    "CalendarEvent",
    "Dossier",
    "build_portal",
    "write_portal",
]

GENERATOR_VERSION = "sunlight.montauk-easthampton-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/montauk/"

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
OPEN_FILE = "open.html"
HISTORICAL_FILE = "historical.html"
RSS_FILE = "feed.xml"
ICS_FILE = "calendar.ics"
DOSSIER_DIR = "dossiers"

TIER_LABELS = {
    "town": "Town of East Hampton (incl. Montauk)",
    "county": "Suffolk County Legislature",
    "federal": "Congressional District NY-01",
}
_TIER_ORDER = tuple(TIER_LABELS)
_LOCAL_TIERS = {EAST_HAMPTON_JURISDICTION: "town", SUFFOLK_JURISDICTION: "county"}
_MEETING_SUMMARIES = {
    "town": "East Hampton Town Board meeting",
    "county": "Suffolk County Legislature meeting",
}
_OPEN_STATUSES = frozenset({"pending", "tabled"})

NY_01 = "NY-01"
_CONGRESS_BILL_PATHS = {
    "HR": "house-bill",
    "S": "senate-bill",
    "HJRES": "house-joint-resolution",
    "SJRES": "senate-joint-resolution",
    "HCONRES": "house-concurrent-resolution",
    "SCONRES": "senate-concurrent-resolution",
    "HRES": "house-resolution",
    "SRES": "senate-resolution",
}
# Latest-action wording that ends a bill's life, checked in order.
_FEDERAL_OUTCOMES = (
    (re.compile(r"became public law|signed by president", re.IGNORECASE), "enacted"),
    (re.compile(r"vetoed", re.IGNORECASE), "vetoed"),
    (re.compile(r"failed", re.IGNORECASE), "failed"),
)

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}code{font-size:.9em}nav a{margin-right:1rem}"
)


@dataclass(frozen=True)
class Dossier:
    dossier_id: str
    tier: str
    record_id: str
    title: str
    status: str
    is_open: bool
    last_date: str | None
    official_url: str
    tags: tuple[str, ...]
    timeline: tuple[tuple[str, str], ...]

    @property
    def page(self) -> str:
        return f"{DOSSIER_DIR}/{self.dossier_id}.html"


@dataclass(frozen=True)
class CalendarEvent:
    day: str
    tier: str
    summary: str
    url: str
    dossier_ids: tuple[str, ...]

    @property
    def uid(self) -> str:
        digest = hashlib.sha256(f"{self.tier}|{self.day}|{self.summary}".encode("utf-8"))
        return f"montauk-{digest.hexdigest()[:16]}@sunlight"


def _require_site_url(site_url: Any) -> str:
    if not isinstance(site_url, str):
        raise ValueError("site_url must be an http(s) URL")
    parts = urlsplit(site_url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url must be an http(s) URL")
    return site_url.strip().rstrip("/") + "/"


def _require_date(value: Any) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError("generated_on must be a datetime.date")
    return value


def _label(slug: str) -> str:
    return slug.replace("_", " ").capitalize()


def _local_dossier_id(record_id: str) -> str:
    return record_id.replace(":", "-")


def _federal_dossier_id(record_id: str) -> str:
    return f"ny-01-{record_id}"


def _local_dossiers(records: Iterable[Any]) -> list[Dossier]:
    grouped: dict[str, dict[str, AgendaDiff]] = {}
    for record in records:
        if not isinstance(record, AgendaDiff) or record.jurisdiction not in _LOCAL_TIERS:
            raise ValueError("local_records: must be East Hampton or Suffolk AgendaDiff records")
        by_date = grouped.setdefault(record.record_id, {})
        seen = by_date.get(record.meeting_date)
        if seen is not None and seen.content_sha256 != record.content_sha256:
            raise ValueError(
                f"local_records: conflicting {record.record_id!r} records on {record.meeting_date}"
            )
        by_date[record.meeting_date] = record
    dossiers = []
    for record_id, by_date in grouped.items():
        history = [by_date[day] for day in sorted(by_date)]
        latest = history[-1]
        tier = _LOCAL_TIERS[latest.jurisdiction]
        dossiers.append(Dossier(
            dossier_id=_local_dossier_id(record_id),
            tier=tier,
            record_id=record_id,
            title=latest.title,
            status=latest.status,
            is_open=latest.status in _OPEN_STATUSES,
            last_date=latest.meeting_date,
            official_url=latest.official_url,
            tags=tuple(sorted({tag for record in history for tag in record.tags})),
            timeline=tuple(
                (record.meeting_date, f"{_MEETING_SUMMARIES[tier]}: {record.status}")
                for record in history
            ),
        ))
    return dossiers


def _ordinal(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _congress_url(bill: Mapping[str, Any]) -> str:
    path = _CONGRESS_BILL_PATHS[bill["bill_type"]]
    return f"https://www.congress.gov/bill/{_ordinal(bill['congress'])}-congress/{path}/{bill['number']}"


def _federal_status(bill: Mapping[str, Any]) -> str:
    latest = bill.get("latest_action") or {}
    for pattern, status in _FEDERAL_OUTCOMES:
        if pattern.search(latest.get("text", "")):
            return status
    return "pending"


def _federal_dossier(bill: Mapping[str, Any]) -> Dossier:
    timeline = {(action["date"], action["text"]) for action in bill.get("actions", [])}
    for hearing in bill.get("hearings", []):
        timeline.update((day, f"Hearing: {hearing['title']}") for day in hearing["dates"])
    if not timeline and bill.get("introduced_date"):
        timeline.add((bill["introduced_date"], "Introduced"))
    latest = bill.get("latest_action")
    if latest:
        timeline.add((latest["date"], latest["text"]))
    ordered = tuple(sorted(timeline))
    status = _federal_status(bill)
    return Dossier(
        dossier_id=_federal_dossier_id(bill["record_id"]),
        tier="federal",
        record_id=bill["record_id"],
        title=bill["title"],
        status=status,
        is_open=status == "pending",
        last_date=ordered[-1][0] if ordered else None,
        official_url=_congress_url(bill),
        tags=tuple(f"district:{district.lower()}" for district in bill.get("pilot_districts", [])),
        timeline=ordered,
    )


def _federal_dossiers(bills: Iterable[Any]) -> list[Dossier]:
    dossiers: dict[str, Dossier] = {}
    for bill in bills:
        if not isinstance(bill, Mapping) or not isinstance(bill.get("record_id"), str):
            raise ValueError("federal_bills: must be normalize_congress_bill records")
        if NY_01 not in bill.get("pilot_districts", []):
            continue
        dossier = _federal_dossier(bill)
        if dossier.dossier_id in dossiers and dossiers[dossier.dossier_id] != dossier:
            raise ValueError(f"federal_bills: conflicting {bill['record_id']!r} records")
        dossiers[dossier.dossier_id] = dossier
    return list(dossiers.values())


def _by_recency(dossiers: Iterable[Dossier]) -> list[Dossier]:
    """Latest activity first, undated last, ties broken by dossier ID."""
    ordered = sorted(dossiers, key=lambda dossier: dossier.dossier_id)
    return sorted(ordered, key=lambda dossier: dossier.last_date or "", reverse=True)


def _calendar(
    local_records: list[AgendaDiff], bills: list[Mapping[str, Any]], dossiers: list[Dossier]
) -> list[CalendarEvent]:
    events: dict[tuple[str, str, str], tuple[list[str], set[str]]] = {}

    def add(day: str, tier: str, summary: str, url: str, dossier_id: str) -> None:
        urls, ids = events.setdefault((day, tier, summary), ([], set()))
        urls.append(url)
        ids.add(dossier_id)

    for record in local_records:
        tier = _LOCAL_TIERS[record.jurisdiction]
        add(record.meeting_date, tier, _MEETING_SUMMARIES[tier], record.official_url,
            _local_dossier_id(record.record_id))
    federal_ids = {dossier.record_id for dossier in dossiers if dossier.tier == "federal"}
    for bill in bills:
        if bill["record_id"] not in federal_ids:
            continue
        for hearing in bill.get("hearings", []):
            urls = [entry["url"] for entry in hearing.get("formats", [])]
            for day in hearing["dates"]:
                add(day, "federal", f"U.S. {hearing['chamber']} hearing: {hearing['title']}",
                    urls[0] if urls else _congress_url(bill), _federal_dossier_id(bill["record_id"]))
    return [
        CalendarEvent(day, tier, summary, min(urls), tuple(sorted(ids)))
        for (day, tier, summary), (urls, ids) in sorted(events.items())
    ]


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _page(title: str, body: list[str], generated_on: date, root: str = "") -> str:
    nav = " ".join(
        f'<a href="{root}{href}">{text}</a>'
        for href, text in (
            (INDEX_FILE, "Home"),
            (CALENDAR_FILE, "Calendar"),
            (OPEN_FILE, "Open dossiers"),
            (HISTORICAL_FILE, "Historical dossiers"),
            (RSS_FILE, "RSS"),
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
        *body,
        f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION}. "
        "Public records only; follow each official link for the source document.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _dossier_links(dossier_ids: Iterable[str], root: str = "") -> str:
    return ", ".join(
        f'<a href="{root}{DOSSIER_DIR}/{_esc(dossier_id)}.html">{_esc(dossier_id)}</a>'
        for dossier_id in dossier_ids
    )


def _event_rows(events: list[CalendarEvent]) -> list[str]:
    if not events:
        return ["<p>No meetings.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Date</th><th>Level</th><th>Event</th><th>Dossiers</th></tr></thead>",
        "<tbody>",
    ]
    for event in events:
        rows.append(
            f"<tr><td>{event.day}</td><td>{_esc(TIER_LABELS[event.tier])}</td>"
            f'<td><a href="{_esc(event.url)}">{_esc(event.summary)}</a></td>'
            f"<td>{_dossier_links(event.dossier_ids)}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _dossier_rows(dossiers: list[Dossier]) -> list[str]:
    if not dossiers:
        return ["<p>No dossiers.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Last activity</th><th>Level</th><th>Dossier</th>"
        "<th>Status</th><th>Tags</th></tr></thead>",
        "<tbody>",
    ]
    for dossier in dossiers:
        rows.append(
            f"<tr><td>{dossier.last_date or 'Undated'}</td>"
            f"<td>{_esc(TIER_LABELS[dossier.tier])}</td>"
            f'<td><a href="{_esc(dossier.page)}">{_esc(dossier.title)}</a></td>'
            f"<td>{_esc(_label(dossier.status))}</td>"
            f"<td>{_esc(', '.join(dossier.tags))}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_index(dossiers: list[Dossier], events: list[CalendarEvent], generated_on: date) -> str:
    body = [
        "<p>Town, county and congressional records for Montauk and the Town of "
        "East Hampton, Suffolk County, New York.</p>",
        "<h2>Overlapping jurisdictions</h2>",
        "<table>",
        "<thead><tr><th>Level</th><th>Open</th><th>Historical</th></tr></thead>",
        "<tbody>",
    ]
    for tier in _TIER_ORDER:
        tiered = [dossier for dossier in dossiers if dossier.tier == tier]
        open_count = sum(dossier.is_open for dossier in tiered)
        body.append(
            f"<tr><td>{_esc(TIER_LABELS[tier])}</td><td>{open_count}</td>"
            f"<td>{len(tiered) - open_count}</td></tr>"
        )
    montauk = sum("hamlet:montauk" in dossier.tags for dossier in dossiers)
    open_total = sum(dossier.is_open for dossier in dossiers)
    body += [
        "</tbody>",
        f'<tfoot><tr><th>Total</th><th><a href="{OPEN_FILE}">{open_total}</a></th>'
        f'<th><a href="{HISTORICAL_FILE}">{len(dossiers) - open_total}</a></th></tr></tfoot>',
        "</table>",
        f"<p>Dossiers tagged for the hamlet of Montauk: {montauk}</p>",
        "<h2>Upcoming meetings</h2>",
        *_event_rows([event for event in events if event.day >= generated_on.isoformat()]),
        "<h2>Subscribe</h2>",
        "<ul>",
        f'<li><a href="{RSS_FILE}">RSS feed</a></li>',
        f'<li><a href="{ICS_FILE}">Meeting calendar (iCalendar)</a></li>',
        "</ul>",
    ]
    return _page("Montauk & East Hampton Civic Portal", body, generated_on)


def _render_dossier(dossier: Dossier, generated_on: date) -> str:
    body = [
        "<dl>",
        f"<dt>Level</dt><dd>{_esc(TIER_LABELS[dossier.tier])}</dd>",
        f"<dt>Record ID</dt><dd><code>{_esc(dossier.record_id)}</code></dd>",
        f"<dt>Status</dt><dd>{_esc(_label(dossier.status))} "
        f"({'open' if dossier.is_open else 'historical'})</dd>",
        f"<dt>Tags</dt><dd>{_esc(', '.join(dossier.tags) or 'None')}</dd>",
        f'<dt>Official record</dt><dd><a href="{_esc(dossier.official_url)}">'
        f"{_esc(dossier.official_url)}</a></dd>",
        "</dl>",
        "<h2>Timeline</h2>",
    ]
    if dossier.timeline:
        body.append("<ol>")
        body += [f"<li>{day}: {_esc(text)}</li>" for day, text in dossier.timeline]
        body.append("</ol>")
    else:
        body.append("<p>No dated activity.</p>")
    return _page(dossier.title, body, generated_on, root="../")


def _xml(value: str) -> str:
    return html.escape(value, quote=False)


def _rfc822(day: date) -> str:
    return format_datetime(datetime.combine(day, time(), tzinfo=timezone.utc))


def _render_rss(dossiers: list[Dossier], site_url: str, generated_on: date) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        "<title>Montauk &amp; East Hampton Civic Portal</title>",
        f"<link>{_xml(site_url + INDEX_FILE)}</link>",
        "<description>Town of East Hampton, Suffolk County Legislature and NY-01 "
        "dossiers.</description>",
        "<language>en-us</language>",
        f"<lastBuildDate>{_rfc822(generated_on)}</lastBuildDate>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for dossier in _by_recency(dossiers):
        if dossier.last_date is None:
            continue
        lines += [
            "<item>",
            f"<title>{_xml(f'{TIER_LABELS[dossier.tier]}: {dossier.title} ({_label(dossier.status)})')}</title>",
            f"<link>{_xml(site_url + dossier.page)}</link>",
            f'<guid isPermaLink="false">{_xml(f"{dossier.dossier_id}:{dossier.last_date}:{dossier.status}")}</guid>',
            f"<pubDate>{_rfc822(date.fromisoformat(dossier.last_date))}</pubDate>",
            f"<category>{dossier.tier}</category>",
            "</item>",
        ]
    lines += ["</channel>", "</rss>", ""]
    return "\n".join(lines)


def _render_ics(events: list[CalendarEvent], site_url: str, generated_on: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Montauk & East Hampton Public Meetings",
    ]
    stamp = generated_on.strftime("%Y%m%dT000000Z")
    for event in events:
        day = date.fromisoformat(event.day)
        description = "\n".join(
            f"{site_url}{DOSSIER_DIR}/{dossier_id}.html" for dossier_id in event.dossier_ids
        )
        lines += [
            "BEGIN:VEVENT",
            f"UID:{event.uid}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{escape_text(event.summary)}",
            f"DESCRIPTION:{escape_text(description)}",
            f"CATEGORIES:{event.tier}",
            f"URL:{event.url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in fold_line(line))


def build_portal(
    *,
    local_records: Iterable[AgendaDiff] = (),
    federal_bills: Iterable[Mapping[str, Any]] = (),
    generated_on: date,
    site_url: str = DEFAULT_SITE_URL,
) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for records of other jurisdictions, conflicting
    records for one dossier and meeting date, a non-http(s) ``site_url`` or a
    ``generated_on`` that is not a date.
    """
    site_url = _require_site_url(site_url)
    generated_on = _require_date(generated_on)
    local_records = list(local_records)
    federal_bills = list(federal_bills)
    dossiers = _local_dossiers(local_records) + _federal_dossiers(federal_bills)
    events = _calendar(local_records, federal_bills, dossiers)
    ordered = _by_recency(dossiers)

    files = {
        INDEX_FILE: _render_index(ordered, events, generated_on),
        CALENDAR_FILE: _page("Meeting Calendar", _event_rows(events), generated_on),
        OPEN_FILE: _page(
            "Open Dossiers", _dossier_rows([d for d in ordered if d.is_open]), generated_on
        ),
        HISTORICAL_FILE: _page(
            "Historical Dossiers", _dossier_rows([d for d in ordered if not d.is_open]), generated_on
        ),
        RSS_FILE: _render_rss(ordered, site_url, generated_on),
        ICS_FILE: _render_ics(events, site_url, generated_on),
    }
    for dossier in sorted(dossiers, key=lambda dossier: dossier.dossier_id):
        files[dossier.page] = _render_dossier(dossier, generated_on)
    return files


def write_portal(
    directory: Union[str, Path],
    *,
    local_records: Iterable[AgendaDiff] = (),
    federal_bills: Iterable[Mapping[str, Any]] = (),
    generated_on: date,
    site_url: str = DEFAULT_SITE_URL,
) -> list[Path]:
    """Write the bundle from :func:`build_portal` into ``directory``.

    Returns the written paths in name order. Files are written as UTF-8 bytes
    so ``calendar.ics`` keeps its CRLF line endings.
    """
    files = build_portal(
        local_records=local_records,
        federal_bills=federal_bills,
        generated_on=generated_on,
        site_url=site_url,
    )
    root = Path(directory)
    written: list[Path] = []
    for name in sorted(files):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(files[name].encode("utf-8"))
        written.append(path)
    return written
