"""Overlapping static portal for the Village of Tuxedo Park and the Town of Tuxedo, NY.

The public entry points are :func:`build_twin_portal` and
:func:`write_twin_portal`.  One bundle unites a meeting calendar, open and
historical issues, an iCalendar file and an RSS 2.0 feed for four overlapping
scopes.  The Village lies inside the Town, which lies in Orange County and
congressional district NY-18, so each page shows everything that applies to its
residents:

=================================  ==========================================
Page                               Scopes shown
=================================  ==========================================
``index.html``                     village, town, county, district
``village-of-tuxedo-park.html``    village, town, county, district
``town-of-tuxedo.html``            town, county, district
``orange-county-ny18.html``        county, district
=================================  ==========================================

The bundle also holds ``calendar.ics``, :data:`RSS_FILE` and ``SHA256SUMS``.

No civic data is built in; callers supply it.

*Events* are mappings with ``event_id``, ``scope`` (one of :data:`SCOPES`),
``title``, ``url`` and exactly one of ``date`` (all-day, ``YYYY-MM-DD``) or
``start`` (ISO 8601 with a UTC offset).  ``end`` (only with ``start``) and
``location`` are optional.

*Issues* are mappings with ``issue_id``, ``scopes`` (non-empty list), ``title``,
``status`` (``"open"`` or ``"historical"``), ``opened_on`` and ``url``.
``closed_on`` is required for historical issues and rejected for open ones.
``summary`` is optional.

*Record payloads* use the
:mod:`~subnet_contracts.sunlight.tuxedo_adapter` shape.  Each dated record is a
feed item, and records of one board on one day form one all-day calendar entry.
Undated and unusable records are counted on the index page.

No clock is read: ``generated_at`` is an explicit argument and input order does
not matter, so the same inputs always yield byte-identical files.  Pages use
inline CSS and no scripts or remote assets.
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional, Union
from urllib.parse import urlsplit

from subnet_contracts.sunlight.ical_meeting_exporter import escape_text, fold_line
from subnet_contracts.sunlight.rss_atom_builder import jurisdiction_slug, render_rss_feed
from subnet_contracts.sunlight.tuxedo_adapter import (
    TOWN_OF_TUXEDO,
    VILLAGE_OF_TUXEDO_PARK,
    normalize_tuxedo_packets,
)

GENERATOR_VERSION = "sunlight.tuxedo-twin-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/tuxedo-twin/"

ORANGE_COUNTY = "orange_county_ny"
NY_18 = "ny_18"
SCOPES = (VILLAGE_OF_TUXEDO_PARK, TOWN_OF_TUXEDO, ORANGE_COUNTY, NY_18)
SCOPE_LABELS = {
    VILLAGE_OF_TUXEDO_PARK: "Village of Tuxedo Park",
    TOWN_OF_TUXEDO: "Town of Tuxedo",
    ORANGE_COUNTY: "Orange County, NY",
    NY_18: "NY-18",
}
ISSUE_STATUSES = ("open", "historical")

PORTAL_TITLE = "Tuxedo Park and Tuxedo, NY Civic Portal"
FEED_NAME = "Tuxedo Park and Tuxedo NY"

INDEX_FILE = "index.html"
VILLAGE_FILE = "village-of-tuxedo-park.html"
TOWN_FILE = "town-of-tuxedo.html"
COUNTY_FILE = "orange-county-ny18.html"
ICS_FILE = "calendar.ics"
RSS_FILE = f"{jurisdiction_slug(FEED_NAME)}/rss.xml"
CHECKSUM_FILE = "SHA256SUMS"

# (file, page title, scopes that apply to readers of the page)
_PAGES = (
    (INDEX_FILE, PORTAL_TITLE, SCOPES),
    (VILLAGE_FILE, SCOPE_LABELS[VILLAGE_OF_TUXEDO_PARK], SCOPES),
    (TOWN_FILE, SCOPE_LABELS[TOWN_OF_TUXEDO], (TOWN_OF_TUXEDO, ORANGE_COUNTY, NY_18)),
    (COUNTY_FILE, "Orange County, NY and NY-18", (ORANGE_COUNTY, NY_18)),
)

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left;vertical-align:top}"
    "th{background:#f2f2f2}nav a{margin-right:1rem}"
)

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f-\x9f\"<>\\^`{|}\ud800-\udfff\ufffe\uffff]")

Payloads = Union[Iterable[Any], Mapping[str, Any]]


class _Event(NamedTuple):
    uid: str
    feed_id: str
    scope: str
    title: str
    day: date
    start: Optional[datetime]  # None for all-day events
    end: Optional[datetime]
    location: Optional[str]
    url: str
    details: tuple[str, ...]


class _Issue(NamedTuple):
    issue_id: str
    scopes: tuple[str, ...]
    title: str
    status: str
    opened_on: date
    closed_on: Optional[date]
    url: str
    summary: str


# --------------------------------------------------------------------------
# Validation


def _text(value: Any, label: str) -> str:
    """A required single-line string without control characters."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    if _CONTROL.search(value.strip()):
        raise ValueError(f"{label} must be a single line without control characters")
    return value.strip()


def _is_url(value: Any) -> bool:
    if not isinstance(value, str) or _URL_UNSAFE.search(value):
        return False
    try:
        parts = urlsplit(value)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def _url(value: Any, label: str) -> str:
    if not _is_url(value):
        raise ValueError(f"{label} must be an absolute http(s) URL")
    return value


def _date(value: Any, label: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and _DATE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(f"{label} must be a YYYY-MM-DD date")


def _timestamp(value: Any, label: str) -> datetime:
    parsed = value
    if isinstance(value, str):
        text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            parsed = None
    if not isinstance(parsed, datetime) or parsed.utcoffset() is None:
        raise ValueError(f"{label} must be an ISO 8601 timestamp with a UTC offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _scope(value: Any, label: str) -> str:
    if value not in SCOPES:
        raise ValueError(f"{label} must be one of {', '.join(SCOPES)}")
    return value


def _mappings(value: Any, label: str) -> list[Mapping[str, Any]]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise TypeError(f"{label} must be an iterable of mappings")
    items = list(value)
    if not all(isinstance(item, Mapping) for item in items):
        raise TypeError(f"{label} must be an iterable of mappings")
    return items


def _uid(*parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]
    return f"{digest}@sunlight.tuxedo-twin"


def _event(item: Mapping[str, Any], label: str) -> _Event:
    event_id = _text(item.get("event_id"), f"{label}.event_id")
    scope = _scope(item.get("scope"), f"{label}.scope")
    if (item.get("date") is None) == (item.get("start") is None):
        raise ValueError(f"{label} needs exactly one of 'date' or 'start'")
    start = end = None
    if item.get("start") is not None:
        start = _timestamp(item["start"], f"{label}.start")
        day = start.date()
    else:
        day = _date(item["date"], f"{label}.date")
    if item.get("end") is not None:
        if start is None:
            raise ValueError(f"{label}.end requires 'start'")
        end = _timestamp(item["end"], f"{label}.end")
        if end <= start:
            raise ValueError(f"{label}.end must be later than start")
    location = item.get("location")
    url = _url(item.get("url"), f"{label}.url")
    return _Event(
        uid=_uid("event", scope, event_id),
        feed_id=f"event:{scope}:{event_id}",
        scope=scope,
        title=_text(item.get("title"), f"{label}.title"),
        day=day,
        start=start,
        end=end,
        location=None if location is None else _text(location, f"{label}.location"),
        url=url,
        details=(url,),
    )


def _issue(item: Mapping[str, Any], label: str) -> _Issue:
    scopes = item.get("scopes")
    if not isinstance(scopes, (list, tuple)) or not scopes:
        raise ValueError(f"{label}.scopes must be a non-empty list")
    chosen = {_scope(scope, f"{label}.scopes") for scope in scopes}
    status = item.get("status")
    if status not in ISSUE_STATUSES:
        raise ValueError(f"{label}.status must be one of {', '.join(ISSUE_STATUSES)}")
    opened_on = _date(item.get("opened_on"), f"{label}.opened_on")
    closed_on = None
    if status == "historical":
        closed_on = _date(item.get("closed_on"), f"{label}.closed_on")
        if closed_on < opened_on:
            raise ValueError(f"{label}.closed_on must not precede opened_on")
    elif item.get("closed_on") is not None:
        raise ValueError(f"{label}.closed_on is not allowed for an open issue")
    summary = item.get("summary")
    return _Issue(
        issue_id=_text(item.get("issue_id"), f"{label}.issue_id"),
        scopes=tuple(scope for scope in SCOPES if scope in chosen),
        title=_text(item.get("title"), f"{label}.title"),
        status=status,
        opened_on=opened_on,
        closed_on=closed_on,
        url=_url(item.get("url"), f"{label}.url"),
        summary="" if summary is None or summary == "" else _text(summary, f"{label}.summary"),
    )


def _label(slug: str) -> str:
    return " ".join(word if word == "of" else word.capitalize() for word in slug.split("_"))


def _records(payloads: Payloads) -> tuple[list[_Event], list[dict[str, str]], dict[str, int]]:
    """Turn adapter records into calendar entries, feed items and skip counts."""
    snapshot = normalize_tuxedo_packets(payloads)
    skipped = dict(snapshot.skipped)
    meetings: dict[tuple[date, str, str], list[Any]] = {}
    feed: list[dict[str, str]] = []
    for record in snapshot.records:
        # The adapter keeps some URLs that are unsafe to publish (e.g. with spaces).
        if not _is_url(record.url):
            reason = "invalid_url"
        elif record.meeting_date is None:
            reason = "undated_record"
        else:
            day = date.fromisoformat(record.meeting_date)
            meetings.setdefault((day, record.jurisdiction, record.body), []).append(record)
            title = " - ".join(
                (
                    SCOPE_LABELS[record.jurisdiction],
                    _label(record.body),
                    _label(record.document_type),
                    record.meeting_date,
                )
            )
            feed.append(_feed_item(record.record_id, "added", title, record.url, day))
            continue
        skipped[reason] = skipped.get(reason, 0) + 1
    events = [
        _Event(
            uid=_uid("meeting", jurisdiction, body, day.isoformat()),
            feed_id="",
            scope=jurisdiction,
            title=_label(body),
            day=day,
            start=None,
            end=None,
            location=None,
            url=records[0].url,
            details=tuple(f"{_label(r.document_type)}: {r.url}" for r in records),
        )
        for (day, jurisdiction, body), records in meetings.items()
    ]
    return events, feed, skipped


# --------------------------------------------------------------------------
# Feed and calendar


def _feed_item(
    record_id: str,
    change: str,
    title: str,
    url: str,
    when: Union[date, datetime],
    summary: str = "",
) -> dict[str, str]:
    if not isinstance(when, datetime):
        when = datetime(when.year, when.month, when.day, tzinfo=timezone.utc)
    return {
        "jurisdiction": FEED_NAME,
        "record_id": record_id,
        "change": change,
        "title": title,
        "summary": summary,
        "url": url,
        "changed_at": when.isoformat(),
    }


def _scope_names(scopes: Iterable[str]) -> str:
    return ", ".join(SCOPE_LABELS[scope] for scope in scopes)


def _ics(events: list[_Event], generated_at: datetime) -> str:
    def utc(moment: datetime) -> str:
        return moment.strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{escape_text(PORTAL_TITLE)}",
    ]
    for event in events:
        lines += ["BEGIN:VEVENT", f"UID:{event.uid}", f"DTSTAMP:{utc(generated_at)}"]
        if event.start is None:
            lines.append(f"DTSTART;VALUE=DATE:{event.day.strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{(event.day + timedelta(days=1)).strftime('%Y%m%d')}")
        else:
            lines.append(f"DTSTART:{utc(event.start)}")
            if event.end is not None:
                lines.append(f"DTEND:{utc(event.end)}")
        lines.append(f"SUMMARY:{escape_text(f'{SCOPE_LABELS[event.scope]} - {event.title}')}")
        if event.location is not None:
            lines.append(f"LOCATION:{escape_text(event.location)}")
        lines.append("DESCRIPTION:" + escape_text("\n".join(event.details)))
        lines += [f"URL:{event.url}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "".join(part + "\r\n" for line in lines for part in fold_line(line))


# --------------------------------------------------------------------------
# HTML


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _link(url: str, text: str) -> str:
    return f'<a href="{_esc(url)}">{_esc(text)}</a>'


def _table(headings: tuple[str, ...], rows: list[list[str]], empty: str) -> list[str]:
    """Render rows of already-escaped cells, or ``empty`` when there are none."""
    if not rows:
        return [f"<p>{_esc(empty)}</p>"]
    head = "".join(f'<th scope="col">{_esc(name)}</th>' for name in headings)
    return [
        "<table>",
        f"<thead><tr>{head}</tr></thead>",
        "<tbody>",
        *("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows),
        "</tbody>",
        "</table>",
    ]


def _when(event: _Event) -> str:
    if event.start is None:
        return event.day.isoformat()
    return event.start.strftime("%Y-%m-%d %H:%M UTC")


def _page(
    filename: str,
    title: str,
    scopes: tuple[str, ...],
    events: list[_Event],
    issues: list[_Issue],
    skipped: Mapping[str, int],
    generated_at: datetime,
) -> str:
    nav = "".join(
        _link(name, "All jurisdictions" if name == INDEX_FILE else page_title)
        for name, page_title, _ in _PAGES
        if name != filename
    )
    event_rows = [
        [
            _esc(_when(event)),
            _esc(SCOPE_LABELS[event.scope]),
            _link(event.url, event.title),
            _esc(event.location or ""),
        ]
        for event in events
        if event.scope in scopes
    ]
    visible = [issue for issue in issues if set(issue.scopes) & set(scopes)]
    open_rows = [
        [
            _esc(issue.opened_on),
            _esc(_scope_names(issue.scopes)),
            _link(issue.url, issue.title),
            _esc(issue.summary),
        ]
        for issue in sorted(visible, key=lambda i: (-i.opened_on.toordinal(), i.issue_id))
        if issue.status == "open"
    ]
    historical = [issue for issue in visible if issue.status == "historical"]
    historical_rows = [
        [
            _esc(issue.opened_on),
            _esc(issue.closed_on),
            _esc(_scope_names(issue.scopes)),
            _link(issue.url, issue.title),
            _esc(issue.summary),
        ]
        for issue in sorted(historical, key=lambda i: (-i.closed_on.toordinal(), i.issue_id))
    ]
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(title)}</title>",
        f'<link rel="alternate" type="application/rss+xml" href="{RSS_FILE}">',
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        f"<nav>{nav}</nav>",
        "<main>",
        f"<h1>{_esc(title)}</h1>",
        f"<p>Covers: {_esc('; '.join(SCOPE_LABELS[scope] for scope in scopes))}.</p>",
        "<h2>Calendar</h2>",
        *_table(("Date", "Jurisdiction", "Event", "Location"), event_rows, "No events."),
        "<h2>Open issues</h2>",
        *_table(("Opened", "Jurisdictions", "Issue", "Summary"), open_rows, "No open issues."),
        "<h2>Historical issues</h2>",
        *_table(
            ("Opened", "Closed", "Jurisdictions", "Issue", "Summary"),
            historical_rows,
            "No historical issues.",
        ),
        "<h2>Subscribe</h2>",
        "<p>Both files cover all jurisdictions.</p>",
        "<ul>",
        f"<li>{_link(ICS_FILE, 'Calendar (iCalendar)')}</li>",
        f"<li>{_link(RSS_FILE, 'RSS feed')}</li>",
        "</ul>",
    ]
    if filename == INDEX_FILE and skipped:
        lines += ["<h2>Records not published</h2>", "<ul>"]
        lines += [f"<li>{_esc(reason)}: {count}</li>" for reason, count in sorted(skipped.items())]
        lines.append("</ul>")
    lines += [
        "</main>",
        f"<footer><p>Generated {generated_at.strftime('%Y-%m-%d %H:%M UTC')} by "
        f"{GENERATOR_VERSION}. Check the linked sources before relying on an entry.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Public API


def build_twin_portal(
    *,
    generated_at: Union[datetime, str],
    events: Iterable[Mapping[str, Any]] = (),
    issues: Iterable[Mapping[str, Any]] = (),
    record_payloads: Payloads = (),
    site_url: str = DEFAULT_SITE_URL,
) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    See the module docstring for the input shapes.  Raises :class:`TypeError`
    when ``events`` or ``issues`` is not an iterable of mappings and
    :class:`ValueError` for an invalid field, a repeated ``issue_id`` or an
    ``event_id`` repeated within one scope.  Unusable record payload entries
    are counted rather than raised.
    """
    generated = _timestamp(generated_at, "generated_at")
    base_url = _url(site_url, "site_url")
    if "?" in base_url or "#" in base_url:
        raise ValueError("site_url must not have a query or fragment")

    supplied = [
        _event(item, f"events[{index}]")
        for index, item in enumerate(_mappings(events, "events"))
    ]
    parsed_issues = [
        _issue(item, f"issues[{index}]")
        for index, item in enumerate(_mappings(issues, "issues"))
    ]
    for label, keys in (
        ("event_id", [event.feed_id for event in supplied]),
        ("issue_id", [issue.issue_id for issue in parsed_issues]),
    ):
        if len(set(keys)) != len(keys):
            raise ValueError(f"duplicate {label}")

    meetings, feed, skipped = _records(record_payloads)
    for event in supplied:
        feed.append(
            _feed_item(
                event.feed_id,
                "added",
                f"{SCOPE_LABELS[event.scope]} - {event.title}",
                event.url,
                event.start or event.day,
            )
        )
    for issue in parsed_issues:
        closed = issue.closed_on is not None
        feed.append(
            _feed_item(
                f"issue:{issue.issue_id}",
                "modified" if closed else "added",
                f"{_scope_names(issue.scopes)} - {issue.status.capitalize()} issue: {issue.title}",
                issue.url,
                issue.closed_on or issue.opened_on,
                issue.summary,
            )
        )

    calendar = sorted(
        supplied + meetings,
        key=lambda e: (e.day, e.start is not None, e.start or generated, e.uid),
    )
    files = {
        filename: _page(filename, title, scopes, calendar, parsed_issues, skipped, generated)
        for filename, title, scopes in _PAGES
    }
    files[ICS_FILE] = _ics(calendar, generated)
    files[RSS_FILE] = render_rss_feed(FEED_NAME, feed, base_url=base_url)
    files[CHECKSUM_FILE] = "".join(
        f"{hashlib.sha256(files[name].encode('utf-8')).hexdigest()}  {name}\n"
        for name in sorted(files)
    )
    return files


def write_twin_portal(directory: Union[str, Path], **kwargs: Any) -> list[Path]:
    """Write :func:`build_twin_portal` output into ``directory``.

    Keyword arguments are passed to :func:`build_twin_portal`.  Nothing is
    written if the input is invalid.  Returns the written paths in name order.
    """
    files = build_twin_portal(**kwargs)
    written: list[Path] = []
    for name in sorted(files):
        path = Path(directory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(files[name].encode("utf-8"))
        written.append(path)
    return written


__all__ = [
    "CHECKSUM_FILE",
    "COUNTY_FILE",
    "DEFAULT_SITE_URL",
    "GENERATOR_VERSION",
    "ICS_FILE",
    "INDEX_FILE",
    "ISSUE_STATUSES",
    "NY_18",
    "ORANGE_COUNTY",
    "RSS_FILE",
    "SCOPES",
    "SCOPE_LABELS",
    "TOWN_FILE",
    "VILLAGE_FILE",
    "build_twin_portal",
    "write_twin_portal",
]
