"""Static HTML portal for the overlapping Upper West Side civic jurisdictions.

The Upper West Side is governed by several overlapping bodies at once:
Manhattan Community Board 7, the New York City Council, the New York State
Legislature and the NY-12 congressional district. :func:`build_uws_portal`
unites their matters (legislation, resolutions) and meetings into one static
site, returned as a mapping of relative path to file text:

* ``index.html`` -- coverage summary, next meetings and latest actions.
* ``calendar.html`` -- upcoming and past meetings across every body.
* ``dossiers/open.html`` / ``dossiers/historical.html`` -- one dossier per
  matter, split by whether the matter is still pending.
* ``calendar.ics`` -- an RFC 5545 feed of every meeting.
* ``feed.xml`` -- an RSS 2.0 feed of the most recently acted-on matters.

Records use a small generic shape (see :func:`normalize_matter` and
:func:`normalize_event`); :func:`matter_from_legistar` and
:func:`event_from_legistar` convert raw Legistar Web API records. Naive
meeting times are read as New York local time using the US Eastern daylight
saving rules, so no time-zone database is needed.

Output is deterministic: the build never reads the clock, every collection is
sorted, every value is escaped, and identical inputs yield identical files.
Only the Python standard library is used.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

__all__ = [
    "CLOSED_STATUSES",
    "DEFAULT_TITLE",
    "JURISDICTIONS",
    "PORTAL_FILES",
    "build_uws_portal",
    "event_from_legistar",
    "matter_from_legistar",
    "normalize_event",
    "normalize_matter",
    "write_portal",
]

DEFAULT_TITLE = "Upper West Side Civic Portal"

# Display order of the overlapping bodies, smallest to largest.
JURISDICTIONS: dict[str, str] = {
    "cb7": "Manhattan Community Board 7",
    "council": "New York City Council",
    "ny_state": "New York State Legislature",
    "ny12": "NY-12 (U.S. House)",
}
_JURISDICTION_ORDER = {key: index for index, key in enumerate(JURISDICTIONS)}
_SHORT_NAMES = {"cb7": "CB7", "council": "Council", "ny_state": "NY State", "ny12": "NY-12"}

# A matter whose status starts with one of these words is no longer pending.
CLOSED_STATUSES = frozenset(
    {
        "adopted",
        "approved",
        "chaptered",
        "disapproved",
        "enacted",
        "failed",
        "filed",
        "signed",
        "vetoed",
        "withdrawn",
    }
)

PORTAL_FILES = (
    "index.html",
    "calendar.html",
    "dossiers/open.html",
    "dossiers/historical.html",
    "calendar.ics",
    "feed.xml",
)

NYC_LEGISTAR = "https://legistar.council.nyc.gov"

_EST = timedelta(hours=-5)
_EDT = timedelta(hours=-4)
_INDEX_LIMIT = 5

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

_STYLE = """
body{margin:0 auto;max-width:72rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
nav a{margin-right:1rem}
a{color:#1f4e79}
table{border-collapse:collapse;width:100%;font-size:.95rem}
th,td{border:1px solid #ccc;padding:.35rem .5rem;text-align:left;vertical-align:top}
article.dossier{border-top:1px solid #ccc;padding:.5rem 0}
dl{display:grid;grid-template-columns:max-content 1fr;gap:.2rem 1rem;margin:0}
dt{font-weight:600}
dd{margin:0}
"""


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else " ".join(str(value).split())


def _required_text(raw: Mapping[str, Any], key: str, kind: str) -> str:
    value = _text(raw.get(key))
    if not value:
        raise ValueError(f"{kind}.{key}: must be a non-empty value")
    return value


def _jurisdiction(raw: Mapping[str, Any], kind: str) -> str:
    value = _text(raw.get("jurisdiction")).lower()
    if value not in JURISDICTIONS:
        raise ValueError(f"{kind}.jurisdiction: must be one of {', '.join(JURISDICTIONS)}")
    return value


def _parse_date(value: Any, field: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            pass
    raise ValueError(f"{field}: must be an ISO 8601 date")


def _url(value: Any, field: str) -> str:
    text = _text(value)
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    return text


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _eastern_offset(instant: datetime) -> timedelta:
    """UTC offset of New York at a UTC instant (US rules since 2007)."""
    dst_start = datetime.combine(_nth_sunday(instant.year, 3, 2), time(7), timezone.utc)
    dst_end = datetime.combine(_nth_sunday(instant.year, 11, 1), time(6), timezone.utc)
    return _EDT if dst_start <= instant < dst_end else _EST


def _localize_eastern(naive: datetime) -> datetime:
    """Interpret a naive New York wall-clock time as a UTC instant."""
    for offset in (_EDT, _EST):
        candidate = (naive - offset).replace(tzinfo=timezone.utc)
        if _eastern_offset(candidate) == offset:
            return candidate
    # Wall-clock time skipped by the spring-forward transition.
    return (naive - _EST).replace(tzinfo=timezone.utc)


def _to_eastern(instant: datetime) -> tuple[datetime, str]:
    offset = _eastern_offset(instant)
    return (instant + offset).replace(tzinfo=None), "EDT" if offset == _EDT else "EST"


def _parse_instant(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{field}: must be an ISO 8601 timestamp") from None
    if not isinstance(value, datetime):
        raise ValueError(f"{field}: must be a datetime or ISO 8601 string")
    if value.utcoffset() is None:
        return _localize_eastern(value)
    return value.astimezone(timezone.utc)


def _is_open(raw: Mapping[str, Any], status: str) -> bool:
    explicit = raw.get("open")
    if isinstance(explicit, bool):
        return explicit
    words = re.findall(r"[a-z]+", status.lower())
    return not words or words[0] not in CLOSED_STATUSES


# --------------------------------------------------------------------------
# Record normalisation
# --------------------------------------------------------------------------


def normalize_matter(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a generic matter record.

    Required keys: ``id``, ``jurisdiction`` (a :data:`JURISDICTIONS` key) and
    ``title``. Optional keys: ``file`` (e.g. ``"Int 0123-2026"``), ``status``,
    ``body``, ``intro_date``, ``action_date``, ``url`` and ``open``; when
    ``open`` is not a bool it is derived from ``status`` via
    :data:`CLOSED_STATUSES`.
    """
    status = _text(raw.get("status"))
    intro_date = _parse_date(raw.get("intro_date"), "matter.intro_date")
    action_date = _parse_date(raw.get("action_date"), "matter.action_date") or intro_date
    return {
        "id": _required_text(raw, "id", "matter"),
        "jurisdiction": _jurisdiction(raw, "matter"),
        "file": _text(raw.get("file")),
        "title": _required_text(raw, "title", "matter"),
        "status": status,
        "body": _text(raw.get("body")),
        "intro_date": intro_date,
        "action_date": action_date,
        "url": _url(raw.get("url"), "matter.url"),
        "open": _is_open(raw, status),
    }


def normalize_event(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a generic meeting record.

    Required keys: ``id``, ``jurisdiction``, ``title`` and ``start`` (an ISO
    8601 timestamp or datetime; naive values are New York local time).
    Optional keys: ``end``, ``body``, ``location`` and ``url``.
    """
    start = _parse_instant(raw.get("start"), "event.start")
    end = None
    if raw.get("end") not in (None, ""):
        end = _parse_instant(raw.get("end"), "event.end")
        if end < start:
            raise ValueError("event.end: must not precede event.start")
    return {
        "id": _required_text(raw, "id", "event"),
        "jurisdiction": _jurisdiction(raw, "event"),
        "title": _required_text(raw, "title", "event"),
        "body": _text(raw.get("body")),
        "start": start,
        "end": end,
        "location": _text(raw.get("location")),
        "url": _url(raw.get("url"), "event.url"),
    }


def matter_from_legistar(raw: Mapping[str, Any], *, jurisdiction: str = "council") -> dict[str, Any]:
    """Normalise a Legistar Web API ``Matters`` record."""
    guid = _text(raw.get("MatterGuid"))
    matter_id = _text(raw.get("MatterId"))
    url = f"{NYC_LEGISTAR}/LegislationDetail.aspx?ID={matter_id}&GUID={guid}" if guid and matter_id else ""
    return normalize_matter(
        {
            "id": matter_id,
            "jurisdiction": jurisdiction,
            "file": raw.get("MatterFile"),
            "title": raw.get("MatterName") or raw.get("MatterTitle"),
            "status": raw.get("MatterStatusName"),
            "body": raw.get("MatterBodyName"),
            "intro_date": raw.get("MatterIntroDate"),
            "action_date": raw.get("MatterPassedDate") or raw.get("MatterAgendaDate"),
            "url": url,
        }
    )


def event_from_legistar(raw: Mapping[str, Any], *, jurisdiction: str = "council") -> dict[str, Any]:
    """Normalise a Legistar Web API ``Events`` record (``EventTime`` like ``"1:00 PM"``)."""
    day = _parse_date(raw.get("EventDate"), "event.EventDate")
    if day is None:
        raise ValueError("event.EventDate: must be a non-empty value")
    clock = time(0)
    time_text = _text(raw.get("EventTime"))
    if time_text:
        try:
            clock = datetime.strptime(time_text.upper(), "%I:%M %p").time()
        except ValueError:
            raise ValueError("event.EventTime: must look like '1:00 PM'") from None
    body = raw.get("EventBodyName")
    return normalize_event(
        {
            "id": raw.get("EventId"),
            "jurisdiction": jurisdiction,
            "title": body,
            "body": body,
            "start": datetime.combine(day, clock),
            "location": raw.get("EventLocation"),
            "url": raw.get("EventInSiteURL"),
        }
    )


def _dedupe(records: Iterable[Mapping[str, Any]], normalize) -> list[dict[str, Any]]:
    """Normalise records; a later record with the same key replaces an earlier one."""
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in records:
        record = normalize(raw)
        by_key[(record["jurisdiction"], record["id"])] = record
    return list(by_key.values())


def _matter_recency_key(matter: Mapping[str, Any]) -> tuple:
    action = matter["action_date"]
    return (
        action is None,
        -(action or date.min).toordinal(),
        _JURISDICTION_ORDER[matter["jurisdiction"]],
        matter["id"],
    )


def _event_key(event: Mapping[str, Any]) -> tuple:
    return (event["start"], _JURISDICTION_ORDER[event["jurisdiction"]], event["id"])


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _anchor(matter: Mapping[str, Any]) -> str:
    return f"m-{matter['jurisdiction']}-{re.sub(r'[^A-Za-z0-9_-]+', '-', matter['id'])}"


def _dossier_path(matter: Mapping[str, Any]) -> str:
    page = "open" if matter["open"] else "historical"
    return f"dossiers/{page}.html#{_anchor(matter)}"


def _link(url: str, label: str) -> str:
    if not url:
        return _escape(label)
    return f'<a href="{_escape(url)}" rel="noopener noreferrer">{_escape(label)}</a>'


def _matter_label(matter: Mapping[str, Any]) -> str:
    return f"{matter['file']}: {matter['title']}" if matter["file"] else matter["title"]


def _date_text(value: date | None) -> str:
    return value.isoformat() if value else "\u2014"


def _when_text(instant: datetime) -> tuple[str, str]:
    local, label = _to_eastern(instant)
    return local.date().isoformat(), f"{local:%H:%M} {label}"


def _page(site_title: str, heading: str, body: str, *, root: str, generated: str) -> str:
    nav = "".join(
        f'<a href="{root}{path}">{label}</a>'
        for path, label in (
            ("index.html", "Home"),
            ("calendar.html", "Calendar"),
            ("dossiers/open.html", "Open matters"),
            ("dossiers/historical.html", "Historical matters"),
            ("calendar.ics", "iCalendar feed"),
            ("feed.xml", "RSS"),
        )
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_escape(heading)} \u2014 {_escape(site_title)}</title>\n"
        f'<link rel="alternate" type="application/rss+xml" title="{_escape(site_title)}" href="{root}feed.xml">\n'
        f"<style>{_STYLE}</style>\n</head>\n<body>\n"
        f"<header><p>{_escape(site_title)}</p><nav>{nav}</nav></header>\n"
        f"<main>\n<h1>{_escape(heading)}</h1>\n{body}</main>\n"
        f"<footer><p>Generated {_escape(generated)}</p></footer>\n"
        "</body>\n</html>\n"
    )


def _events_table(events: list[dict[str, Any]], empty: str) -> str:
    if not events:
        return f"<p>{_escape(empty)}</p>\n"
    rows = []
    for event in events:
        day, clock = _when_text(event["start"])
        rows.append(
            "<tr>"
            f"<td>{day}</td><td>{clock}</td>"
            f"<td>{_escape(JURISDICTIONS[event['jurisdiction']])}</td>"
            f"<td>{_link(event['url'], event['title'])}</td>"
            f"<td>{_escape(event['location'])}</td>"
            "</tr>\n"
        )
    return (
        "<table>\n<thead><tr><th>Date</th><th>Time</th><th>Jurisdiction</th>"
        "<th>Meeting</th><th>Location</th></tr></thead>\n<tbody>\n"
        + "".join(rows)
        + "</tbody>\n</table>\n"
    )


def _dossier(matter: Mapping[str, Any]) -> str:
    fields = [
        ("Jurisdiction", _escape(JURISDICTIONS[matter["jurisdiction"]])),
        ("File", _escape(matter["file"] or "\u2014")),
        ("Status", _escape(matter["status"] or "\u2014")),
        ("Body", _escape(matter["body"] or "\u2014")),
        ("Introduced", _date_text(matter["intro_date"])),
        ("Last action", _date_text(matter["action_date"])),
    ]
    if matter["url"]:
        fields.append(("Source", _link(matter["url"], "Official record")))
    details = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in fields)
    return (
        f'<article class="dossier" id="{_anchor(matter)}">\n'
        f"<h3>{_escape(_matter_label(matter))}</h3>\n<dl>{details}</dl>\n</article>\n"
    )


def _dossier_listing(matters: list[dict[str, Any]], empty: str) -> str:
    if not matters:
        return f"<p>{_escape(empty)}</p>\n"
    sections = []
    for key, name in JURISDICTIONS.items():
        group = [matter for matter in matters if matter["jurisdiction"] == key]
        if group:
            sections.append(
                f'<section id="{key}">\n<h2>{_escape(name)}</h2>\n'
                + "".join(_dossier(matter) for matter in group)
                + "</section>\n"
            )
    return "".join(sections)


def _index_body(matters: list[dict[str, Any]], upcoming: list[dict[str, Any]], root: str) -> str:
    counts = []
    for key, name in JURISDICTIONS.items():
        open_count = sum(1 for m in matters if m["jurisdiction"] == key and m["open"])
        closed_count = sum(1 for m in matters if m["jurisdiction"] == key and not m["open"])
        meeting_count = sum(1 for e in upcoming if e["jurisdiction"] == key)
        counts.append(
            f"<tr><td>{_escape(name)}</td><td>{open_count}</td>"
            f"<td>{closed_count}</td><td>{meeting_count}</td></tr>\n"
        )
    latest = matters[:_INDEX_LIMIT]
    if latest:
        items = "".join(
            f'<li>{_date_text(m["action_date"])} \u2014 [{_SHORT_NAMES[m["jurisdiction"]]}] '
            f'<a href="{root}{_dossier_path(m)}">{_escape(_matter_label(m))}</a></li>\n'
            for m in latest
        )
        latest_html = f"<ul>\n{items}</ul>\n"
    else:
        latest_html = "<p>No matters on record.</p>\n"
    return (
        "<p>One place for the overlapping bodies that govern the Upper West Side: "
        "Manhattan Community Board 7, the New York City Council, the New York State "
        "Legislature and the NY-12 congressional district.</p>\n"
        "<h2>Coverage</h2>\n<table>\n<thead><tr><th>Jurisdiction</th><th>Open matters</th>"
        "<th>Historical matters</th><th>Upcoming meetings</th></tr></thead>\n<tbody>\n"
        + "".join(counts)
        + "</tbody>\n</table>\n<h2>Next meetings</h2>\n"
        + _events_table(upcoming[:_INDEX_LIMIT], "No upcoming meetings.")
        + "<h2>Latest actions</h2>\n"
        + latest_html
    )


# --------------------------------------------------------------------------
# Feeds
# --------------------------------------------------------------------------


def _ics_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fold(line: str) -> str:
    """Fold a content line at 75 octets without splitting UTF-8 characters."""
    pieces, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            pieces.append(current)
            current, size = " ", 1
        current += char
        size += width
    pieces.append(current)
    return "\r\n".join(pieces)


def _ics_stamp(instant: datetime) -> str:
    return instant.strftime("%Y%m%dT%H%M%SZ")


def _render_ics(events: list[dict[str, Any]], site_title: str, host: str, generated: datetime) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//subnet-contracts//uws-nyc-portal//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(site_title)}",
    ]
    for event in events:
        summary = f"[{_SHORT_NAMES[event['jurisdiction']]}] {event['title']}"
        description = JURISDICTIONS[event["jurisdiction"]]
        if event["body"] and event["body"] != event["title"]:
            description += f"\n{event['body']}"
        lines += [
            "BEGIN:VEVENT",
            f"UID:{_ics_escape(event['jurisdiction'] + '-' + event['id'])}@{host}",
            f"DTSTAMP:{_ics_stamp(generated)}",
            f"DTSTART:{_ics_stamp(event['start'])}",
        ]
        if event["end"]:
            lines.append(f"DTEND:{_ics_stamp(event['end'])}")
        lines.append(f"SUMMARY:{_ics_escape(summary)}")
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")
        if event["location"]:
            lines.append(f"LOCATION:{_ics_escape(event['location'])}")
        if event["url"]:
            lines.append(f"URL:{event['url']}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(_ics_fold(line) + "\r\n" for line in lines)


def _render_rss(
    matters: list[dict[str, Any]], site_title: str, site_url: str, generated: datetime, limit: int
) -> str:
    items = []
    for matter in matters[:limit]:
        title = f"[{_SHORT_NAMES[matter['jurisdiction']]}] {_matter_label(matter)}"
        link = f"{site_url}/{_dossier_path(matter)}"
        parts = [
            f"<title>{xml_escape(title)}</title>",
            f"<link>{xml_escape(link)}</link>",
            f'<guid isPermaLink="false">{xml_escape(matter["jurisdiction"] + "-" + matter["id"])}</guid>',
            f"<category>{xml_escape(JURISDICTIONS[matter['jurisdiction']])}</category>",
            f"<description>{xml_escape('Status: ' + (matter['status'] or 'unknown'))}</description>",
        ]
        if matter["action_date"]:
            moment = datetime.combine(matter["action_date"], time(0), timezone.utc)
            parts.append(f"<pubDate>{format_datetime(moment, usegmt=True)}</pubDate>")
        items.append("<item>" + "".join(parts) + "</item>\n")
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0">\n<channel>\n'
        f"<title>{xml_escape(site_title)}</title>\n"
        f"<link>{xml_escape(site_url)}/index.html</link>\n"
        "<description>Latest actions on Upper West Side matters across CB7, the City Council, "
        "New York State and NY-12.</description>\n"
        f"<lastBuildDate>{format_datetime(generated, usegmt=True)}</lastBuildDate>\n"
        + "".join(items)
        + "</channel>\n</rss>\n"
    )


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------


def build_uws_portal(
    matters: Iterable[Mapping[str, Any]],
    events: Iterable[Mapping[str, Any]],
    *,
    generated_at: datetime | str,
    site_url: str,
    title: str = DEFAULT_TITLE,
    rss_limit: int = 50,
) -> dict[str, str]:
    """Build every portal file, keyed by the relative paths in :data:`PORTAL_FILES`.

    ``matters`` and ``events`` are generic records (see
    :func:`normalize_matter` / :func:`normalize_event`); a later record with
    the same jurisdiction and ID replaces an earlier one. ``generated_at``
    splits upcoming from past meetings and stamps the feeds; naive values are
    New York local time. ``site_url`` is the absolute URL the site is served
    from and is used for feed links and calendar UIDs.
    """
    generated = _parse_instant(generated_at, "generated_at").replace(microsecond=0)
    base = _url(site_url, "site_url").rstrip("/")
    if not base:
        raise ValueError("site_url: must be an absolute http(s) URL")
    if isinstance(rss_limit, bool) or not isinstance(rss_limit, int) or rss_limit < 1:
        raise ValueError("rss_limit: must be a positive integer")
    site_title = _text(title) or DEFAULT_TITLE

    all_matters = sorted(_dedupe(matters, normalize_matter), key=_matter_recency_key)
    all_events = sorted(_dedupe(events, normalize_event), key=_event_key)
    upcoming = [event for event in all_events if event["start"] >= generated]
    past = [event for event in all_events if event["start"] < generated][::-1]
    generated_text = generated.isoformat().replace("+00:00", "Z")

    open_matters = [matter for matter in all_matters if matter["open"]]
    closed_matters = [matter for matter in all_matters if not matter["open"]]

    return {
        "index.html": _page(
            site_title,
            site_title,
            _index_body(all_matters, upcoming, ""),
            root="",
            generated=generated_text,
        ),
        "calendar.html": _page(
            site_title,
            "Meeting calendar",
            "<h2>Upcoming meetings</h2>\n"
            + _events_table(upcoming, "No upcoming meetings.")
            + "<h2>Past meetings</h2>\n"
            + _events_table(past, "No past meetings."),
            root="",
            generated=generated_text,
        ),
        "dossiers/open.html": _page(
            site_title,
            "Open matters",
            _dossier_listing(open_matters, "No open matters."),
            root="../",
            generated=generated_text,
        ),
        "dossiers/historical.html": _page(
            site_title,
            "Historical matters",
            _dossier_listing(closed_matters, "No historical matters."),
            root="../",
            generated=generated_text,
        ),
        "calendar.ics": _render_ics(all_events, site_title, urlsplit(base).hostname or "", generated),
        "feed.xml": _render_rss(all_matters, site_title, base, generated, rss_limit),
    }


def write_portal(files: Mapping[str, str], out_dir: str | Path) -> list[Path]:
    """Write portal files under ``out_dir`` and return the written paths in sorted order."""
    root = Path(out_dir)
    written = []
    for relative in sorted(files):
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"{relative}: must stay inside the output directory")
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[relative].encode("utf-8"))
        written.append(target)
    return written
