"""Static civic portal for Beaufort County, SC, as it overlaps the Town of Bluffton.

:func:`build_beaufort_county_portal` turns a *snapshot* of official Beaufort
County records into three self-contained files any static host can serve:

``index.html``
    Upcoming events (soonest first) and past events (newest first), each with
    its body, kind, schedule and a citation of the official county record.
``calendar.ics``
    An RFC 5545 calendar with one event per record, times in UTC.
``feed.atom``
    An RFC 4287 Atom feed of the same records, newest first.

A snapshot is a mapping::

    generated_at  ISO 8601 timestamp with a UTC offset
    site_url      optional absolute http(s) URL where the portal is published
    records       list of {"id", "body", "kind", "title", "start", "source_url",
                           "end"?, "location"?, "summary"?, "bluffton"?}

``body`` is a key of :data:`BODIES` (County Council, Planning Commission or
Zoning Board of Appeals) and ``kind`` a key of :data:`KINDS` (meeting or
public hearing). ``start`` and ``end`` are ISO 8601 timestamps with a UTC
offset. ``bluffton`` (default ``False``) marks a record whose subject lies in
or touches the Town of Bluffton. Strictly official county records are
accepted: ``source_url`` must be an https URL on a host in
:data:`OFFICIAL_HOSTS` or one of its subdomains. Unknown keys are ignored.

No clock is read and no file is written: the same snapshot always yields the
same mapping of file name to text. Pages use inline CSS, no scripts and no
remote assets; only the standard library is used.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = [
    "ATOM_FILE",
    "BODIES",
    "DEFAULT_SITE_URL",
    "ICS_FILE",
    "INDEX_FILE",
    "KINDS",
    "OFFICIAL_HOSTS",
    "build_beaufort_county_portal",
]

PORTAL_TITLE = "Beaufort County, SC Civic Portal"
DEFAULT_SITE_URL = "https://sunlight.example.org/beaufort-county-sc/"
OFFICIAL_HOSTS = ("beaufortcountysc.gov",)

BODIES = {
    "county-council": "Beaufort County Council",
    "planning-commission": "Beaufort County Planning Commission",
    "zoning-board-of-appeals": "Beaufort County Zoning Board of Appeals",
}
KINDS = {"meeting": "Meeting", "public-hearing": "Public hearing"}

INDEX_FILE = "index.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.atom"

_ID = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_ICS_LINE_OCTETS = 75
_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;padding:0 1rem;color:#1a1a1a}"
    ".record{border:1px solid #ccc;border-radius:.5rem;padding:.75rem 1rem;margin:.75rem 0}"
    ".record h3{margin:0 0 .25rem}.meta{color:#555;font-size:.9rem}"
    ".badge{background:#1f4e79;color:#fff;border-radius:.3rem;padding:0 .4rem;font-size:.8rem}"
)


# --------------------------------------------------------------------------
# Validation


def _text(value: Any, field: str, *, required: bool = True) -> Optional[str]:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a string")
    cleaned = _WHITESPACE.sub(" ", _CONTROL.sub(" ", value)).strip()
    if not cleaned:
        if required:
            raise ValueError(f"{field}: must not be empty")
        return None
    return cleaned


def _url(value: Any, field: str) -> str:
    if not isinstance(value, str) or _CONTROL.search(value) or " " in value:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    return value


def _official_url(value: Any, field: str) -> str:
    url = _url(value, field)
    parts = urlsplit(url)
    host = parts.hostname
    official = any(host == name or host.endswith("." + name) for name in OFFICIAL_HOSTS)
    if parts.scheme != "https" or not official:
        raise ValueError(f"{field}: must be an https URL of an official Beaufort County record")
    return url


def _timestamp(value: Any, field: str, *, required: bool = True) -> Optional[datetime]:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be an ISO 8601 string")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field}: must be an ISO 8601 timestamp") from None
    if moment.tzinfo is None:
        raise ValueError(f"{field}: must include a UTC offset")
    return moment


def _choice(value: Any, field: str, choices: Mapping[str, str]) -> str:
    if value not in choices:
        raise ValueError(f"{field}: must be one of {', '.join(choices)}")
    return value


def _records(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, (list, tuple)):
        raise TypeError("records: must be a list")
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        field = f"records[{index}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{field}: must be a mapping")
        record_id = item.get("id")
        if not isinstance(record_id, str) or not _ID.fullmatch(record_id):
            raise ValueError(f"{field}.id: must be a lowercase slug")
        if record_id in seen:
            raise ValueError(f"{field}.id: duplicate record {record_id!r}")
        seen.add(record_id)
        start = _timestamp(item.get("start"), f"{field}.start")
        end = _timestamp(item.get("end"), f"{field}.end", required=False)
        if end is not None and end < start:
            raise ValueError(f"{field}.end: must not precede start")
        bluffton = item.get("bluffton", False)
        if not isinstance(bluffton, bool):
            raise TypeError(f"{field}.bluffton: must be a boolean")
        records.append(
            {
                "id": record_id,
                "body": _choice(item.get("body"), f"{field}.body", BODIES),
                "kind": _choice(item.get("kind"), f"{field}.kind", KINDS),
                "title": _text(item.get("title"), f"{field}.title"),
                "start": start,
                "end": end,
                "location": _text(item.get("location"), f"{field}.location", required=False),
                "summary": _text(item.get("summary"), f"{field}.summary", required=False),
                "source_url": _official_url(item.get("source_url"), f"{field}.source_url"),
                "bluffton": bluffton,
            }
        )
    records.sort(key=lambda record: (record["start"], record["id"]))
    return records


# --------------------------------------------------------------------------
# HTML


def _e(value: str) -> str:
    return html.escape(value, quote=True)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M (UTC%z)")


def _html_record(record: Mapping[str, Any]) -> str:
    when = f'<time datetime="{_iso(record["start"])}">{_local(record["start"])}</time>'
    if record["end"]:
        when += f' to <time datetime="{_iso(record["end"])}">{_local(record["end"])}</time>'
    if record["location"]:
        when += f" &middot; {_e(record['location'])}"
    badge = ' <span class="badge">Town of Bluffton</span>' if record["bluffton"] else ""
    lines = [
        f'<article class="record" id="record-{record["id"]}">',
        f"<h3>{_e(record['title'])}{badge}</h3>",
        f'<p class="meta">{_e(BODIES[record["body"]])} &middot; {KINDS[record["kind"]]}</p>',
        f'<p class="meta">Scheduled: {when}</p>',
    ]
    if record["summary"]:
        lines.append(f"<p>{_e(record['summary'])}</p>")
    lines += [
        f'<p class="meta">Official county record: <cite><a href="{_e(record["source_url"])}" '
        f'rel="noopener noreferrer">{_e(record["source_url"])}</a></cite></p>',
        "</article>",
    ]
    return "\n".join(lines)


def _html_section(heading_id: str, heading: str, records: list[Mapping[str, Any]]) -> list[str]:
    body = "\n".join(_html_record(record) for record in records) or "<p>None.</p>"
    return [
        f'<section aria-labelledby="{heading_id}">',
        f'<h2 id="{heading_id}">{heading} ({len(records)})</h2>',
        body,
        "</section>",
    ]


def _render_html(
    generated_at: datetime, upcoming: list[Mapping[str, Any]], past: list[Mapping[str, Any]]
) -> str:
    bluffton = sum(1 for record in upcoming + past if record["bluffton"])
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">',
            f"<title>{PORTAL_TITLE}</title>",
            f'<link rel="alternate" type="application/atom+xml" href="{ATOM_FILE}" title="{PORTAL_TITLE} (Atom)">',
            f"<style>{_STYLE}</style>",
            "</head>",
            "<body>",
            "<header>",
            f"<h1>{PORTAL_TITLE}</h1>",
            "<p>Beaufort County Council, Planning Commission and Zoning Board of Appeals meetings "
            "and public hearings, including those that overlap the Town of Bluffton, taken strictly "
            "from official county records.</p>",
            f'<p class="meta">Records marked Town of Bluffton: {bluffton}</p>',
            f'<p>Subscribe: <a href="{ATOM_FILE}">Atom</a> &middot; <a href="{ICS_FILE}">Calendar (iCalendar)</a></p>',
            "</header>",
            "<main>",
            *_html_section("upcoming-heading", "Upcoming", upcoming),
            *_html_section("past-heading", "Past", past),
            "</main>",
            "<footer>",
            f'<p class="meta">Generated <time datetime="{_iso(generated_at)}">{_iso(generated_at)}</time>.'
            " Always consult the official county record for the authoritative version.</p>",
            "</footer>",
            "</body>",
            "</html>",
            "",
        ]
    )


# --------------------------------------------------------------------------
# iCalendar


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def _ics_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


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


def _render_ics(site_url: str, generated_at: datetime, records: list[Mapping[str, Any]]) -> str:
    host = urlsplit(site_url).hostname
    content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight on Government//Beaufort County SC Portal//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(PORTAL_TITLE)}",
    ]
    for record in records:
        categories = [BODIES[record["body"]], KINDS[record["kind"]]]
        if record["bluffton"]:
            categories.append("Town of Bluffton")
        content += [
            "BEGIN:VEVENT",
            f"UID:{record['id']}@{host}",
            f"DTSTAMP:{_ics_time(generated_at)}",
            f"DTSTART:{_ics_time(record['start'])}",
        ]
        if record["end"]:
            content.append(f"DTEND:{_ics_time(record['end'])}")
        content.append(f"SUMMARY:{_ics_text(record['title'])}")
        if record["location"]:
            content.append(f"LOCATION:{_ics_text(record['location'])}")
        description = f"{BODIES[record['body']]} {KINDS[record['kind']].lower()}."
        if record["summary"]:
            description += f" {record['summary']}"
        content += [
            f"DESCRIPTION:{_ics_text(description)}",
            f"URL:{record['source_url']}",
            "CATEGORIES:" + ",".join(_ics_text(category) for category in categories),
            "END:VEVENT",
        ]
    content.append("END:VCALENDAR")
    return "".join(part + "\r\n" for line in content for part in _fold(line))


# --------------------------------------------------------------------------
# Atom


def _render_atom(site_url: str, generated_at: datetime, records: list[Mapping[str, Any]]) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{PORTAL_TITLE}</title>",
        f"<id>{_e(site_url)}</id>",
        f'<link rel="alternate" type="text/html" href="{_e(site_url)}{INDEX_FILE}"/>',
        f'<link rel="self" type="application/atom+xml" href="{_e(site_url)}{ATOM_FILE}"/>',
        f"<updated>{_iso(generated_at)}</updated>",
        f"<author><name>{PORTAL_TITLE}</name></author>",
    ]
    for record in sorted(records, key=lambda record: (record["start"], record["id"]), reverse=True):
        summary = f"{BODIES[record['body']]} {KINDS[record['kind']].lower()} on {_local(record['start'])}."
        if record["summary"]:
            summary += f" {record['summary']}"
        lines += [
            "<entry>",
            f"<title>{_e(record['title'])}</title>",
            f"<id>{_e(site_url)}{INDEX_FILE}#record-{record['id']}</id>",
            f'<link rel="alternate" type="text/html" href="{_e(record["source_url"])}"/>',
            f"<updated>{_iso(record['start'])}</updated>",
            f'<category term="{record["body"]}" label="{_e(BODIES[record["body"]])}"/>',
            f'<category term="{record["kind"]}" label="{KINDS[record["kind"]]}"/>',
        ]
        if record["bluffton"]:
            lines.append('<category term="bluffton" label="Town of Bluffton"/>')
        lines += [f"<summary>{_e(summary)}</summary>", "</entry>"]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry point


def build_beaufort_county_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render ``snapshot`` as a mapping of file name to file text.

    Records starting at or after ``generated_at`` are upcoming, the rest past.
    Raises :class:`TypeError` or :class:`ValueError` for an invalid snapshot,
    including any record not sourced from an official county URL.
    """
    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot: must be a mapping")
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    site_url = _url(snapshot.get("site_url", DEFAULT_SITE_URL), "site_url").rstrip("/") + "/"
    records = _records(snapshot.get("records"))
    upcoming = [record for record in records if record["start"] >= generated_at]
    past = [record for record in reversed(records) if record["start"] < generated_at]
    return {
        INDEX_FILE: _render_html(generated_at, upcoming, past),
        ICS_FILE: _render_ics(site_url, generated_at, records),
        ATOM_FILE: _render_atom(site_url, generated_at, records),
    }
