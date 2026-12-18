"""Static, self-contained public portal for a Sunlight on Government pilot.

:func:`build_static_sunlight_portal` turns a *pilot bundle* into a browsable
static site written to ``out_dir``:

``index.html``
    A responsive page with Local / County / State / Federal filter tabs
    (pure CSS radio tabs, no scripts), every public record with its official
    source citation, and the 5-D Accessibility leaderboard.
``feed.atom`` / ``feed.rss``
    RFC 4287 Atom and RSS 2.0 feeds of the same records.
``calendar.ics``
    An RFC 5545 calendar of records that carry an ``event_start``.
``manifest.webmanifest`` / ``icon.svg``
    A PWA manifest and its locally hosted icon.

A pilot bundle is a mapping::

    title          optional non-empty string (default "Sunlight on Government")
    base_url       absolute HTTP(S) URL where the portal is published
    generated_at   ISO 8601 timestamp with a UTC offset
    jurisdictions  list of {"id", "name", "tier", "accessibility"?}
    records        list of {"id", "jurisdiction_id", "title", "summary"?,
                            "published_at", "source_name", "source_url",
                            "event_start"?, "event_end"?, "location"?}

``tier`` is one of :data:`TIERS`. ``accessibility`` maps any of the five
:data:`DIMENSIONS` to a ratio in ``[0, 1]`` (or ``None`` when unmeasured).
Unknown keys are ignored, so labels such as party affiliation never reach the
output, and the portal adds no commentary of its own: it reports records and
how accessibly they are published, nothing more.

All text is passed through :func:`html.escape`, illegal control characters are
removed, and output depends only on the bundle, so identical bundles yield
byte-identical files. No asset is loaded from another origin; only the
standard library is used.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = [
    "DIMENSIONS",
    "OUTPUT_FILES",
    "TIERS",
    "TIER_LABELS",
    "build_static_sunlight_portal",
]

TIERS = ("local", "county", "state", "federal")
TIER_LABELS = {"local": "Local", "county": "County", "state": "State", "federal": "Federal"}
DIMENSIONS = (
    "machine_readability",
    "timeliness",
    "change_history",
    "structured_exports",
    "completeness",
)
DIMENSION_LABELS = {
    "machine_readability": "Machine readability",
    "timeliness": "Timeliness",
    "change_history": "Change history",
    "structured_exports": "Structured exports",
    "completeness": "Completeness",
}
OUTPUT_FILES = (
    "index.html",
    "feed.atom",
    "feed.rss",
    "calendar.ics",
    "manifest.webmanifest",
    "icon.svg",
)
DEFAULT_TITLE = "Sunlight on Government"
RATIO_DIGITS = 4

_SLUG = re.compile(r"^[a-z0-9]+(?:[-_.][a-z0-9]+)*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_ICS_LINE_OCTETS = 75
_THEME_COLOR = "#1f4e79"
_BACKGROUND_COLOR = "#ffffff"

_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
    "manifest-src 'self'; base-uri 'none'; form-action 'none'"
)

_STYLE = """
*{box-sizing:border-box}
body{margin:0;font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1a1a1a;background:#fff}
header,.portal,footer{max-width:60rem;margin:0 auto;padding:1rem}
header{border-bottom:3px solid #1f4e79}
h1{margin:0;font-size:1.6rem}
a{color:#1f4e79}
a:focus{outline:3px solid #f0a500}
.tab-input{position:absolute;opacity:0;width:1px;height:1px}
.portal>label{display:inline-block;margin:0 .4rem .5rem 0;padding:.4rem .9rem;border:1px solid #1f4e79;border-radius:1rem;cursor:pointer}
.tab-input:focus-visible+label{outline:3px solid #f0a500}
.record{border:1px solid #ccc;border-radius:.5rem;padding:.75rem 1rem;margin:.75rem 0}
.record h3{margin:0 0 .25rem;font-size:1.1rem}
.meta{color:#555;font-size:.9rem}
.table-wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{border:1px solid #ccc;padding:.35rem .5rem;text-align:left}
td.num{text-align:right;font-variant-numeric:tabular-nums}
@media (max-width:40rem){body{font-size:15px}h1{font-size:1.3rem}.record{padding:.5rem}}
"""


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


def _slug(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SLUG.match(value):
        raise ValueError(f"{field}: must be a lowercase slug")
    return value


def _http_url(value: Any, field: str) -> str:
    if not isinstance(value, str) or _CONTROL.search(value) or " " in value:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    return value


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
    return moment.astimezone(timezone.utc)


def _list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{field}: must be a list")
    return list(value)


def _accessibility(value: Any, field: str) -> dict[str, Optional[float]]:
    if value is None:
        value = {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{field}: must be a mapping")
    unknown = sorted(set(value) - set(DIMENSIONS))
    if unknown:
        raise ValueError(f"{field}: unknown dimension {unknown[0]!r}")
    scores: dict[str, Optional[float]] = {}
    for name in DIMENSIONS:
        ratio = value.get(name)
        if ratio is not None:
            if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
                raise TypeError(f"{field}.{name}: must be a number or None")
            if not math.isfinite(ratio) or not 0 <= ratio <= 1:
                raise ValueError(f"{field}.{name}: must be between 0 and 1")
            ratio = round(float(ratio), RATIO_DIGITS)
        scores[name] = ratio
    return scores


def _jurisdictions(raw: Any) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(_list(raw, "jurisdictions")):
        field = f"jurisdictions[{index}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{field}: must be a mapping")
        jurisdiction_id = _slug(item.get("id"), f"{field}.id")
        if jurisdiction_id in result:
            raise ValueError(f"{field}.id: duplicate jurisdiction {jurisdiction_id!r}")
        tier = item.get("tier")
        if tier not in TIERS:
            raise ValueError(f"{field}.tier: must be one of {', '.join(TIERS)}")
        result[jurisdiction_id] = {
            "id": jurisdiction_id,
            "name": _text(item.get("name"), f"{field}.name"),
            "tier": tier,
            "accessibility": _accessibility(item.get("accessibility"), f"{field}.accessibility"),
        }
    return result


def _records(raw: Any, jurisdictions: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(_list(raw, "records")):
        field = f"records[{index}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{field}: must be a mapping")
        record_id = _slug(item.get("id"), f"{field}.id")
        if record_id in seen:
            raise ValueError(f"{field}.id: duplicate record {record_id!r}")
        seen.add(record_id)
        jurisdiction_id = item.get("jurisdiction_id")
        if jurisdiction_id not in jurisdictions:
            raise ValueError(f"{field}.jurisdiction_id: unknown jurisdiction {jurisdiction_id!r}")
        start = _timestamp(item.get("event_start"), f"{field}.event_start", required=False)
        end = _timestamp(item.get("event_end"), f"{field}.event_end", required=False)
        if end is not None and (start is None or end < start):
            raise ValueError(f"{field}.event_end: requires event_start and must not precede it")
        records.append(
            {
                "id": record_id,
                "jurisdiction": jurisdictions[jurisdiction_id],
                "title": _text(item.get("title"), f"{field}.title"),
                "summary": _text(item.get("summary"), f"{field}.summary", required=False),
                "published_at": _timestamp(item.get("published_at"), f"{field}.published_at"),
                "source_name": _text(item.get("source_name"), f"{field}.source_name"),
                "source_url": _http_url(item.get("source_url"), f"{field}.source_url"),
                "event_start": start,
                "event_end": end,
                "location": _text(item.get("location"), f"{field}.location", required=False),
            }
        )
    records.sort(key=lambda record: (-record["published_at"].timestamp(), record["id"]))
    return records


# --------------------------------------------------------------------------
# Leaderboard


def _leaderboard(jurisdictions: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rank jurisdictions by the mean of their measured dimensions.

    Ties share a rank (1, 1, 3) and are ordered by id; jurisdictions with no
    measured dimension come last with ``rank=None``.
    """
    rows = []
    for jurisdiction in jurisdictions.values():
        scores = jurisdiction["accessibility"]
        measured = [ratio for ratio in scores.values() if ratio is not None]
        overall = round(math.fsum(measured) / len(measured), RATIO_DIGITS) if measured else None
        rows.append(
            {
                "rank": None,
                "jurisdiction_id": jurisdiction["id"],
                "name": jurisdiction["name"],
                "tier": jurisdiction["tier"],
                "dimensions": dict(scores),
                "overall": overall,
            }
        )
    rows.sort(key=lambda row: (row["overall"] is None, -(row["overall"] or 0.0), row["jurisdiction_id"]))
    previous: Optional[float] = None
    for position, row in enumerate(rows, start=1):
        if row["overall"] is None:
            break
        row["rank"] = rows[position - 2]["rank"] if row["overall"] == previous else position
        previous = row["overall"]
    return rows


# --------------------------------------------------------------------------
# HTML


def _e(value: str) -> str:
    return html.escape(value, quote=True)


def _percent(ratio: Optional[float]) -> str:
    return "not measured" if ratio is None else f"{ratio * 100:.1f}%"


def _human_time(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _html_record(record: Mapping[str, Any]) -> str:
    jurisdiction = record["jurisdiction"]
    lines = [
        f'<article class="record" id="record-{_e(record["id"])}" data-tier="{jurisdiction["tier"]}">',
        f"<h3>{_e(record['title'])}</h3>",
        f'<p class="meta">{_e(jurisdiction["name"])} &middot; {TIER_LABELS[jurisdiction["tier"]]}'
        f' &middot; Published <time datetime="{_iso(record["published_at"])}">'
        f"{_human_time(record['published_at'])}</time></p>",
    ]
    if record["summary"]:
        lines.append(f"<p>{_e(record['summary'])}</p>")
    if record["event_start"]:
        when = f'<time datetime="{_iso(record["event_start"])}">{_human_time(record["event_start"])}</time>'
        if record["event_end"]:
            when += f' to <time datetime="{_iso(record["event_end"])}">{_human_time(record["event_end"])}</time>'
        if record["location"]:
            when += f" &middot; {_e(record['location'])}"
        lines.append(f'<p class="meta">Scheduled: {when}</p>')
    lines.append(
        f'<p class="meta">Official source: <cite><a href="{_e(record["source_url"])}" '
        f'rel="noopener noreferrer">{_e(record["source_name"])}</a></cite></p>'
    )
    lines.append("</article>")
    return "\n".join(lines)


def _html_leaderboard(rows: list[Mapping[str, Any]]) -> str:
    headers = "".join(f'<th scope="col">{DIMENSION_LABELS[name]}</th>' for name in DIMENSIONS)
    lines = [
        '<div class="table-wrap"><table>',
        "<caption>5-D Accessibility leaderboard: how fully each jurisdiction publishes public records</caption>",
        f'<thead><tr><th scope="col">Rank</th><th scope="col">Jurisdiction</th>'
        f'<th scope="col">Level</th>{headers}<th scope="col">Overall</th></tr></thead>',
        "<tbody>",
    ]
    for row in rows:
        cells = "".join(f'<td class="num">{_percent(row["dimensions"][name])}</td>' for name in DIMENSIONS)
        rank = "&ndash;" if row["rank"] is None else str(row["rank"])
        lines.append(
            f'<tr data-tier="{row["tier"]}"><td class="num">{rank}</td>'
            f'<th scope="row">{_e(row["name"])}</th><td>{TIER_LABELS[row["tier"]]}</td>'
            f'{cells}<td class="num">{_percent(row["overall"])}</td></tr>'
        )
    lines.append("</tbody></table></div>")
    return "\n".join(lines)


def _tab_css() -> str:
    rules = []
    for tier in TIERS:
        rules.append(
            f'#tab-{tier}:checked~main [data-tier]:not([data-tier="{tier}"]){{display:none}}'
        )
    for tab in ("all",) + TIERS:
        rules.append(f"#tab-{tab}:checked+label{{background:#1f4e79;color:#fff}}")
    return "\n".join(rules)


def _render_html(
    title: str,
    generated_at: datetime,
    records: list[Mapping[str, Any]],
    leaderboard: list[Mapping[str, Any]],
) -> str:
    counts = {tier: sum(1 for r in records if r["jurisdiction"]["tier"] == tier) for tier in TIERS}
    tabs = [
        '<input class="tab-input" type="radio" name="tier" id="tab-all" checked>'
        f'<label for="tab-all">All ({len(records)})</label>'
    ]
    for tier in TIERS:
        tabs.append(
            f'<input class="tab-input" type="radio" name="tier" id="tab-{tier}">'
            f'<label for="tab-{tier}">{TIER_LABELS[tier]} ({counts[tier]})</label>'
        )
    body = "\n".join(_html_record(record) for record in records) or "<p>No public records yet.</p>"
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">',
            f'<meta name="theme-color" content="{_THEME_COLOR}">',
            f"<title>{_e(title)}</title>",
            '<link rel="manifest" href="manifest.webmanifest">',
            '<link rel="icon" href="icon.svg" type="image/svg+xml">',
            f'<link rel="alternate" type="application/atom+xml" href="feed.atom" title="{_e(title)} (Atom)">',
            f'<link rel="alternate" type="application/rss+xml" href="feed.rss" title="{_e(title)} (RSS)">',
            f"<style>{_STYLE}{_tab_css()}\n</style>",
            "</head>",
            "<body>",
            "<header>",
            f"<h1>{_e(title)}</h1>",
            "<p>Public records from Local, County, State and Federal government, "
            "each linked to its official source.</p>",
            '<p>Subscribe: <a href="feed.atom">Atom</a> &middot; <a href="feed.rss">RSS</a>'
            ' &middot; <a href="calendar.ics">Calendar (iCalendar)</a></p>',
            "</header>",
            '<div class="portal">',
            '<p class="meta">Filter by level of government:</p>',
            "\n".join(tabs),
            "<main>",
            '<section aria-labelledby="records-heading">',
            '<h2 id="records-heading">Public records</h2>',
            body,
            "</section>",
            '<section aria-labelledby="leaderboard-heading">',
            '<h2 id="leaderboard-heading">Accessibility leaderboard</h2>',
            "<p>Scores measure how public records are published (machine readability, timeliness, "
            "change history, structured exports and completeness). Overall is the mean of measured "
            "dimensions; unmeasured dimensions are not scored.</p>",
            _html_leaderboard(leaderboard),
            "</section>",
            "</main>",
            "</div>",
            "<footer>",
            f'<p class="meta">Generated <time datetime="{_iso(generated_at)}">{_human_time(generated_at)}</time>.'
            " Always consult the official source for the authoritative record.</p>",
            "</footer>",
            "</body>",
            "</html>",
            "",
        ]
    )


# --------------------------------------------------------------------------
# Feeds


def _xml_text(value: str) -> str:
    return html.escape(value, quote=True)


def _entry_url(base_url: str, record: Mapping[str, Any]) -> str:
    return f"{base_url}index.html#record-{record['id']}"


def _feed_summary(record: Mapping[str, Any]) -> str:
    jurisdiction = record["jurisdiction"]
    parts = [f"{jurisdiction['name']} ({TIER_LABELS[jurisdiction['tier']]})"]
    if record["summary"]:
        parts.append(record["summary"])
    parts.append(f"Official source: {record['source_name']} {record['source_url']}")
    return ". ".join(parts)


def _render_atom(title: str, base_url: str, updated: datetime, records: list[Mapping[str, Any]]) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{_xml_text(title)}</title>",
        f"<id>{_xml_text(base_url)}</id>",
        f'<link rel="alternate" type="text/html" href="{_xml_text(base_url)}index.html"/>',
        f'<link rel="self" type="application/atom+xml" href="{_xml_text(base_url)}feed.atom"/>',
        f"<updated>{_iso(updated)}</updated>",
        f"<author><name>{_xml_text(title)}</name></author>",
    ]
    for record in records:
        lines.extend(
            [
                "<entry>",
                f"<title>{_xml_text(record['title'])}</title>",
                f"<id>{_xml_text(_entry_url(base_url, record))}</id>",
                f'<link rel="alternate" type="text/html" href="{_xml_text(_entry_url(base_url, record))}"/>',
                f'<link rel="related" href="{_xml_text(record["source_url"])}"'
                f' title="{_xml_text(record["source_name"])}"/>',
                f"<updated>{_iso(record['published_at'])}</updated>",
                f"<published>{_iso(record['published_at'])}</published>",
                f'<category term="{record["jurisdiction"]["tier"]}"/>',
                f"<summary>{_xml_text(_feed_summary(record))}</summary>",
                "</entry>",
            ]
        )
    lines.extend(["</feed>", ""])
    return "\n".join(lines)


def _render_rss(title: str, base_url: str, updated: datetime, records: list[Mapping[str, Any]]) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0">',
        "<channel>",
        f"<title>{_xml_text(title)}</title>",
        f"<link>{_xml_text(base_url)}index.html</link>",
        "<description>Public records with official source citations.</description>",
        f"<lastBuildDate>{format_datetime(updated, usegmt=True)}</lastBuildDate>",
    ]
    for record in records:
        lines.extend(
            [
                "<item>",
                f"<title>{_xml_text(record['title'])}</title>",
                f"<link>{_xml_text(_entry_url(base_url, record))}</link>",
                f'<guid isPermaLink="true">{_xml_text(_entry_url(base_url, record))}</guid>',
                f"<pubDate>{format_datetime(record['published_at'], usegmt=True)}</pubDate>",
                f"<category>{TIER_LABELS[record['jurisdiction']['tier']]}</category>",
                f"<description>{_xml_text(_feed_summary(record))}</description>",
                f'<source url="{_xml_text(record["source_url"])}">{_xml_text(record["source_name"])}</source>',
                "</item>",
            ]
        )
    lines.extend(["</channel>", "</rss>", ""])
    return "\n".join(lines)


# --------------------------------------------------------------------------
# iCalendar


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def _ics_time(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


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


def _render_ics(title: str, base_url: str, generated_at: datetime, records: list[Mapping[str, Any]]) -> str:
    host = urlsplit(base_url).hostname
    content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight on Government//Static Portal//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(title)}",
    ]
    events = sorted(
        (record for record in records if record["event_start"]),
        key=lambda record: (record["event_start"], record["id"]),
    )
    for record in events:
        description = f"{record['jurisdiction']['name']}. Official source: {record['source_name']}"
        content.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{record['id']}@{host}",
                f"DTSTAMP:{_ics_time(generated_at)}",
                f"DTSTART:{_ics_time(record['event_start'])}",
            ]
        )
        if record["event_end"]:
            content.append(f"DTEND:{_ics_time(record['event_end'])}")
        content.append(f"SUMMARY:{_ics_text(record['title'])}")
        if record["location"]:
            content.append(f"LOCATION:{_ics_text(record['location'])}")
        content.extend(
            [
                f"DESCRIPTION:{_ics_text(description)}",
                f"URL:{record['source_url']}",
                f"CATEGORIES:{TIER_LABELS[record['jurisdiction']['tier']]}",
                "END:VEVENT",
            ]
        )
    content.append("END:VCALENDAR")
    physical = [part for line in content for part in _fold(line)]
    return "\r\n".join(physical) + "\r\n"


# --------------------------------------------------------------------------
# PWA


def _render_manifest(title: str) -> str:
    manifest = {
        "name": title,
        "short_name": title if len(title) <= 12 else "Sunlight",
        "description": "Public records with official source citations.",
        "lang": "en",
        "start_url": "./index.html",
        "scope": "./",
        "display": "standalone",
        "background_color": _BACKGROUND_COLOR,
        "theme_color": _THEME_COLOR,
        "icons": [{"src": "icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
    }
    return json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    f'<rect width="64" height="64" rx="12" fill="{_THEME_COLOR}"/>'
    '<circle cx="32" cy="32" r="14" fill="#f0a500"/></svg>\n'
)


# --------------------------------------------------------------------------
# Entry point


def build_static_sunlight_portal(pilot_bundle: Mapping[str, Any], out_dir: str | Path) -> dict[str, Any]:
    """Write the static portal for ``pilot_bundle`` into ``out_dir``.

    ``out_dir`` is created if needed; files listed in :data:`OUTPUT_FILES` are
    overwritten. Returns a JSON-serialisable summary with the SHA-256 of every
    written file, record/event counts per tier and the ranked leaderboard.
    Raises :class:`TypeError` or :class:`ValueError` for an invalid bundle
    before anything is written.
    """
    if not isinstance(pilot_bundle, Mapping):
        raise TypeError("pilot_bundle: must be a mapping")
    title = _text(pilot_bundle.get("title", DEFAULT_TITLE), "title")
    base_url = _http_url(pilot_bundle.get("base_url"), "base_url")
    if not base_url.endswith("/"):
        base_url += "/"
    generated_at = _timestamp(pilot_bundle.get("generated_at"), "generated_at")
    jurisdictions = _jurisdictions(pilot_bundle.get("jurisdictions"))
    records = _records(pilot_bundle.get("records"), jurisdictions)
    leaderboard = _leaderboard(jurisdictions)
    updated = max((record["published_at"] for record in records), default=generated_at)

    contents = {
        "index.html": _render_html(title, generated_at, records, leaderboard),
        "feed.atom": _render_atom(title, base_url, updated, records),
        "feed.rss": _render_rss(title, base_url, updated, records),
        "calendar.ics": _render_ics(title, base_url, generated_at, records),
        "manifest.webmanifest": _render_manifest(title),
        "icon.svg": _ICON_SVG,
    }
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in OUTPUT_FILES:
        data = contents[name].encode("utf-8")
        (target / name).write_bytes(data)
        files[name] = hashlib.sha256(data).hexdigest()

    return {
        "out_dir": str(target),
        "files": files,
        "record_count": len(records),
        "event_count": sum(1 for record in records if record["event_start"]),
        "tier_counts": {
            tier: sum(1 for record in records if record["jurisdiction"]["tier"] == tier) for tier in TIERS
        },
        "leaderboard": leaderboard,
    }
