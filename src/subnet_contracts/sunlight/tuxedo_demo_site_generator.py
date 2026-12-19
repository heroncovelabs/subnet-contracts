"""Self-contained demo static site for Tuxedo, NY public records.

The public entry points are :func:`build_demo_site` and :func:`write_demo_site`.
Board payloads for the Village of Tuxedo Park and the Town of Tuxedo are
normalized with :func:`~subnet_contracts.sunlight.tuxedo_adapter.normalize_tuxedo_packets`
and rendered into a bundle any static host can serve:

* ``index.html`` shows record counts per jurisdiction and document type, the
  skipped-entry counts, and links to every other file in the bundle;
* ``village-of-tuxedo-park.html`` and ``town-of-tuxedo.html`` list each record's
  meeting date, body, document type, record ID and official source URL;
* ``feed.xml`` is an RSS 2.0 feed with one item per dated record;
* ``calendar.ics`` is an iCalendar file with one all-day event per dated
  meeting (jurisdiction, body and date), linking its records;
* ``SHA256SUMS`` holds the ``sha256sum``-format digest of every other file.

Only counts, record IDs, dates and official URLs are published: titles are
built from canonical labels, never from crawled free text. Pages use inline
CSS and no scripts or remote assets. No clock is read; ``generated_on`` is an
explicit argument, so the same inputs always yield byte-identical files.
"""
from __future__ import annotations

import hashlib
import html
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Union
from urllib.parse import urlsplit

from subnet_contracts.sunlight.tuxedo_adapter import (
    TOWN_OF_TUXEDO,
    VILLAGE_OF_TUXEDO_PARK,
    TuxedoRecord,
    TuxedoSnapshot,
    normalize_tuxedo_packets,
)

GENERATOR_VERSION = "sunlight.tuxedo-demo-site.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/tuxedo/"
DEFAULT_GENERATED_ON = date(2026, 12, 1)

JURISDICTION_LABELS = {
    VILLAGE_OF_TUXEDO_PARK: "Village of Tuxedo Park",
    TOWN_OF_TUXEDO: "Town of Tuxedo",
}
JURISDICTION_PAGES = {
    VILLAGE_OF_TUXEDO_PARK: "village-of-tuxedo-park.html",
    TOWN_OF_TUXEDO: "town-of-tuxedo.html",
}
# Village first, matching how the two municipalities are usually listed.
_JURISDICTION_ORDER = (VILLAGE_OF_TUXEDO_PARK, TOWN_OF_TUXEDO)

INDEX_FILE = "index.html"
RSS_FILE = "feed.xml"
ICS_FILE = "calendar.ics"
CHECKSUM_FILE = "SHA256SUMS"

_VILLAGE_SITE = "https://www.tuxedopark-ny.gov"
_TOWN_SITE = "https://www.tuxedogov.org"

DEMO_PAYLOADS: tuple[Mapping[str, Any], ...] = (
    {
        "jurisdiction": "Village of Tuxedo Park",
        "body": "Board of Trustees",
        "meetings": [
            {
                "date": "2026-10-21",
                "agenda_url": f"{_VILLAGE_SITE}/agendas/2026-10-21-bot-agenda.pdf",
                "minutes_url": f"{_VILLAGE_SITE}/minutes/2026-10-21-bot-minutes.pdf",
            },
            {
                "date": "2026-11-18",
                "agenda_url": f"{_VILLAGE_SITE}/agendas/2026-11-18-bot-agenda.pdf",
                "packet_url": f"{_VILLAGE_SITE}/agendas/2026-11-18-bot-packet.pdf",
            },
        ],
    },
    {
        "jurisdiction": "Village of Tuxedo Park",
        "body": "Planning Board",
        "base_url": f"{_VILLAGE_SITE}/planning-board/",
        "documents": [
            "2026-11-04%20Planning%20Board%20Agenda.pdf",
            {"href": "PB_Minutes_11-04-2026.pdf", "type": "minutes"},
        ],
    },
    {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "meetings": [
            {
                "date": "2026-11-09",
                "agenda_url": f"{_TOWN_SITE}/town-board/2026-11-09-agenda.pdf",
                "minutes_url": f"{_TOWN_SITE}/town-board/2026-11-09-minutes.pdf",
            },
            {
                "date": "2026-11-23",
                "agenda_url": f"{_TOWN_SITE}/town-board/2026-11-23-agenda.pdf",
            },
        ],
    },
    {
        "jurisdiction": "Town of Tuxedo",
        "body": "Zoning Board of Appeals",
        "base_url": f"{_TOWN_SITE}/zba/",
        "documents": [
            {"href": "zba-public-hearing-notice-2026-11-12.pdf", "type": "notice"},
            {"href": "zba-resolutions.pdf", "type": "resolution"},
        ],
    },
)

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}code{font-size:.9em}"
)


def _label(slug: str) -> str:
    """Turn a canonical slug such as ``board_of_trustees`` into a display label."""
    return " ".join(word if word == "of" else word.capitalize() for word in slug.split("_"))


def _feed_title(record: TuxedoRecord) -> str:
    return " - ".join(
        (
            JURISDICTION_LABELS[record.jurisdiction],
            _label(record.body),
            _label(record.document_type),
            record.meeting_date,
        )
    )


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
        f"<h1>{_esc(title)}</h1>",
        *body,
        f"<footer><p>Generated {generated_on.isoformat()} by {GENERATOR_VERSION}. "
        "Demo data: counts, record IDs, dates and official URLs only.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _records_for(snapshot: TuxedoSnapshot, jurisdiction: str) -> list[TuxedoRecord]:
    return [record for record in snapshot.records if record.jurisdiction == jurisdiction]


def _render_index(snapshot: TuxedoSnapshot, generated_on: date) -> str:
    body = [
        "<h2>Jurisdictions</h2>",
        "<table>",
        "<thead><tr><th>Jurisdiction</th><th>Records</th><th>Dated</th></tr></thead>",
        "<tbody>",
    ]
    for jurisdiction in _JURISDICTION_ORDER:
        records = _records_for(snapshot, jurisdiction)
        dated = sum(1 for record in records if record.meeting_date)
        body.append(
            f'<tr><td><a href="{JURISDICTION_PAGES[jurisdiction]}">'
            f"{_esc(JURISDICTION_LABELS[jurisdiction])}</a></td>"
            f"<td>{len(records)}</td><td>{dated}</td></tr>"
        )
    body += [
        "</tbody>",
        f"<tfoot><tr><th>Total</th><th>{len(snapshot.records)}</th>"
        f"<th>{snapshot.dated_count}</th></tr></tfoot>",
        "</table>",
        "<h2>Records by document type</h2>",
        "<table>",
        "<thead><tr><th>Document type</th><th>Records</th></tr></thead>",
        "<tbody>",
    ]
    for document_type, count in snapshot.counts_by_document_type().items():
        body.append(f"<tr><td>{_esc(_label(document_type))}</td><td>{count}</td></tr>")
    body += ["</tbody>", "</table>", "<h2>Skipped entries</h2>"]
    if snapshot.skipped:
        body.append("<ul>")
        for reason, count in sorted(snapshot.skipped.items()):
            body.append(f"<li><code>{_esc(reason)}</code>: {count}</li>")
        body.append("</ul>")
    else:
        body.append("<p>None.</p>")
    body += [
        "<h2>Subscribe</h2>",
        "<ul>",
        f'<li><a href="{RSS_FILE}">RSS feed</a></li>',
        f'<li><a href="{ICS_FILE}">Meeting calendar (iCalendar)</a></li>',
        f'<li><a href="{CHECKSUM_FILE}">SHA-256 checksums</a></li>',
        "</ul>",
    ]
    return _page("Tuxedo, NY Public Records (Demo)", body, generated_on)


def _render_jurisdiction(snapshot: TuxedoSnapshot, jurisdiction: str, generated_on: date) -> str:
    records = _records_for(snapshot, jurisdiction)
    body = ['<p><a href="index.html">All jurisdictions</a></p>', f"<p>Records: {len(records)}</p>"]
    if records:
        body += [
            "<table>",
            "<thead><tr><th>Meeting date</th><th>Body</th><th>Document type</th>"
            "<th>Record ID</th><th>Official URL</th></tr></thead>",
            "<tbody>",
        ]
        for record in records:
            body.append(
                f"<tr><td>{_esc(record.meeting_date or 'Undated')}</td>"
                f"<td>{_esc(_label(record.body))}</td>"
                f"<td>{_esc(_label(record.document_type))}</td>"
                f"<td><code>{_esc(record.record_id)}</code></td>"
                f'<td><a href="{_esc(record.url)}">{_esc(record.url)}</a></td></tr>'
            )
        body += ["</tbody>", "</table>"]
    else:
        body.append("<p>No records.</p>")
    return _page(f"{JURISDICTION_LABELS[jurisdiction]} Public Records", body, generated_on)


def _xml(value: str) -> str:
    return html.escape(value, quote=False)


def _rfc822(day: date) -> str:
    return format_datetime(datetime.combine(day, time(), tzinfo=timezone.utc))


def _dated(snapshot: TuxedoSnapshot) -> list[TuxedoRecord]:
    """Dated records, newest first, ties broken by record ID."""
    dated = sorted(
        (record for record in snapshot.records if record.meeting_date),
        key=lambda record: record.record_id,
    )
    return sorted(dated, key=lambda record: record.meeting_date, reverse=True)


def _render_rss(snapshot: TuxedoSnapshot, site_url: str, generated_on: date) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        "<title>Tuxedo, NY Public Records (Demo)</title>",
        f"<link>{_xml(site_url + INDEX_FILE)}</link>",
        "<description>Dated board records for the Village of Tuxedo Park and the "
        "Town of Tuxedo.</description>",
        "<language>en-us</language>",
        f"<lastBuildDate>{_rfc822(generated_on)}</lastBuildDate>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for record in _dated(snapshot):
        lines += [
            "<item>",
            f"<title>{_xml(_feed_title(record))}</title>",
            f"<link>{_xml(record.url)}</link>",
            f'<guid isPermaLink="false">{_xml(record.record_id)}</guid>',
            f"<pubDate>{_rfc822(date.fromisoformat(record.meeting_date))}</pubDate>",
            f"<category>{_xml(record.document_type)}</category>",
            "</item>",
        ]
    lines += ["</channel>", "</rss>", ""]
    return "\n".join(lines)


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


def _render_ics(snapshot: TuxedoSnapshot, generated_on: date) -> str:
    meetings: dict[tuple[str, str, str], list[TuxedoRecord]] = {}
    for record in snapshot.records:
        if record.meeting_date:
            meetings.setdefault((record.meeting_date, record.jurisdiction, record.body), []).append(record)
    stamp = generated_on.strftime("%Y%m%dT000000Z")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Tuxedo NY Public Meetings (Demo)",
    ]
    for (meeting_date, jurisdiction, body), records in sorted(meetings.items()):
        day = date.fromisoformat(meeting_date)
        digest = hashlib.sha256(f"{jurisdiction}|{body}|{meeting_date}".encode("utf-8")).hexdigest()
        summary = f"{JURISDICTION_LABELS[jurisdiction]} - {_label(body)}"
        description = "\n".join(
            f"{_label(record.document_type)} {record.record_id}: {record.url}" for record in records
        )
        lines += [
            "BEGIN:VEVENT",
            f"UID:tuxedo-meeting-{digest[:16]}@sunlight",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_text(summary)}",
            f"DESCRIPTION:{_ics_text(description)}",
            f"URL:{records[0].url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in _fold(line))


def build_demo_site(
    payloads: Union[Iterable[Any], Mapping[str, Any]] = DEMO_PAYLOADS,
    *,
    site_url: str = DEFAULT_SITE_URL,
    generated_on: date = DEFAULT_GENERATED_ON,
) -> dict[str, str]:
    """Render the demo bundle as a mapping of relative file path to file text.

    ``payloads`` uses the :mod:`~subnet_contracts.sunlight.tuxedo_adapter`
    payload shape and defaults to :data:`DEMO_PAYLOADS`. Raises ``ValueError``
    when ``site_url`` is not an http(s) URL or ``generated_on`` is not a date.
    """
    site_url = _require_site_url(site_url)
    generated_on = _require_date(generated_on)
    snapshot = normalize_tuxedo_packets(payloads)
    files = {INDEX_FILE: _render_index(snapshot, generated_on)}
    for jurisdiction in _JURISDICTION_ORDER:
        files[JURISDICTION_PAGES[jurisdiction]] = _render_jurisdiction(snapshot, jurisdiction, generated_on)
    files[RSS_FILE] = _render_rss(snapshot, site_url, generated_on)
    files[ICS_FILE] = _render_ics(snapshot, generated_on)
    files[CHECKSUM_FILE] = "".join(
        f"{hashlib.sha256(files[name].encode('utf-8')).hexdigest()}  {name}\n" for name in sorted(files)
    )
    return files


def write_demo_site(
    directory: Union[str, Path],
    payloads: Union[Iterable[Any], Mapping[str, Any]] = DEMO_PAYLOADS,
    *,
    site_url: str = DEFAULT_SITE_URL,
    generated_on: date = DEFAULT_GENERATED_ON,
) -> list[Path]:
    """Write the bundle from :func:`build_demo_site` into ``directory``.

    The directory is created if needed; returns the written paths in name order.
    Files are written as UTF-8 bytes so ``calendar.ics`` keeps its CRLF endings.
    """
    files = build_demo_site(payloads, site_url=site_url, generated_on=generated_on)
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in sorted(files):
        path = root / name
        path.write_bytes(files[name].encode("utf-8"))
        written.append(path)
    return written


__all__ = [
    "CHECKSUM_FILE",
    "DEFAULT_GENERATED_ON",
    "DEFAULT_SITE_URL",
    "DEMO_PAYLOADS",
    "GENERATOR_VERSION",
    "ICS_FILE",
    "INDEX_FILE",
    "JURISDICTION_LABELS",
    "JURISDICTION_PAGES",
    "RSS_FILE",
    "build_demo_site",
    "write_demo_site",
]
