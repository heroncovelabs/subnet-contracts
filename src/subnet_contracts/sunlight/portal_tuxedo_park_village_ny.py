"""Static civic portal for the Village of Tuxedo Park, NY.

:func:`build_tuxedo_park_village_portal` turns one snapshot of official
village records into a self-contained bundle of HTML, iCalendar and Atom files
covering four village bodies: the Board of Trustees, the Board of
Architectural Review, the Planning Board and the Zoning Board of Appeals.

The snapshot is a mapping with these keys:

* ``generated_at`` (required): ISO 8601 timestamp with a UTC offset. It is the
  only notion of "now"; no clock is read, so equal snapshots yield
  byte-identical bundles.
* ``site_url``: http(s) base URL the bundle is published at.
* ``max_source_age_hours``: how long a source check stays fresh (default 72).
* ``sources``: official pages the records were collected from, each with
  ``source_id``, ``body``, ``url``, ``title`` and optionally ``checked_at``
  and ``error`` (the last fetch failure).
* ``meetings``: each with ``meeting_id``, ``body``, ``date`` (``YYYY-MM-DD``),
  ``source_url`` and optionally ``start_time`` (``HH:MM``, village local
  time), ``title``, ``location`` and ``status`` (``scheduled`` or
  ``cancelled``).
* ``issues``: applications, local laws and other matters, each with
  ``issue_id``, ``body``, ``title``, ``status``, ``opened_on``,
  ``source_url`` and optionally ``last_action_on``, ``summary`` and
  ``meeting_ids`` referring to meetings in the snapshot.

Every URL must point at the village's official site (``tuxedopark-ny.gov``),
so nothing on the portal comes from unofficial sources. The bundle holds:

* ``index.html``: source freshness banners, per-body counts and upcoming
  meetings;
* ``calendar.html`` ("My Calendar"): meetings per body with a subscription
  link to that body's calendar, so residents follow only the boards they
  care about;
* ``calendar.ics`` and ``calendars/<body>.ics``: all meetings, and meetings
  per body;
* ``issues.html``: open and historical issues, latest activity first;
* ``feed.xml``: an Atom feed with one entry per meeting and per issue.

Every HTML page repeats the source freshness banners. Pages use inline CSS and
no scripts or remote assets.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

from subnet_contracts.sunlight.ical_meeting_exporter import escape_text, fold_line

__all__ = [
    "BODY_LABELS",
    "CALENDAR_FILE",
    "DEFAULT_MAX_SOURCE_AGE_HOURS",
    "DEFAULT_SITE_URL",
    "FEED_FILE",
    "GENERATOR_VERSION",
    "ICS_FILE",
    "INDEX_FILE",
    "ISSUES_FILE",
    "OFFICIAL_DOMAIN",
    "build_tuxedo_park_village_portal",
    "body_calendar_file",
]

GENERATOR_VERSION = "sunlight.tuxedo-park-village-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/tuxedo-park-village/"
DEFAULT_MAX_SOURCE_AGE_HOURS = 72
OFFICIAL_DOMAIN = "tuxedopark-ny.gov"

INDEX_FILE = "index.html"
CALENDAR_FILE = "calendar.html"
ISSUES_FILE = "issues.html"
ICS_FILE = "calendar.ics"
FEED_FILE = "feed.xml"
CALENDAR_DIR = "calendars"

BODY_LABELS = {
    "board_of_trustees": "Board of Trustees",
    "board_of_architectural_review": "Board of Architectural Review",
    "planning_board": "Planning Board",
    "zoning_board": "Zoning Board of Appeals",
}

MEETING_STATUSES = ("scheduled", "cancelled")
OPEN_ISSUE_STATUSES = frozenset({"open", "pending", "continued", "tabled"})
HISTORICAL_ISSUE_STATUSES = frozenset({"approved", "denied", "adopted", "withdrawn", "closed"})

FRESH = "fresh"
STALE = "stale"
UNAVAILABLE = "unavailable"

_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_TIME_PATTERN = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_UID_DOMAIN = "tuxedo-park-village.sunlight"

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}nav a{margin-right:1rem}"
    ".banner{border-left:.4rem solid;padding:.4rem .8rem;margin:.4rem 0}"
    ".banner-fresh{border-color:#2e7d32;background:#edf7ed}"
    ".banner-stale{border-color:#b26a00;background:#fff4e5}"
    ".banner-unavailable{border-color:#c62828;background:#fdecea}"
)


@dataclass(frozen=True)
class Source:
    source_id: str
    body: str
    title: str
    url: str
    checked_at: Optional[datetime]
    error: Optional[str]


@dataclass(frozen=True)
class Banner:
    body: str
    state: str
    message: str
    url: Optional[str]


@dataclass(frozen=True)
class Meeting:
    meeting_id: str
    body: str
    day: date
    start_time: Optional[time]
    title: str
    location: Optional[str]
    status: str
    source_url: str


@dataclass(frozen=True)
class Issue:
    issue_id: str
    body: str
    title: str
    status: str
    opened_on: date
    last_action_on: date
    summary: Optional[str]
    source_url: str
    meeting_ids: tuple[str, ...]

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_ISSUE_STATUSES


def body_calendar_file(body: str) -> str:
    """Relative path of the iCalendar file holding one body's meetings."""
    return f"{CALENDAR_DIR}/{body.replace('_', '-')}.ics"


# --- snapshot validation -------------------------------------------------


def _text(record: Mapping[str, Any], key: str, where: str, *, required: bool = True) -> Optional[str]:
    value = record.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}.{key} must be a non-empty string")
    return value.strip()


def _identifier(record: Mapping[str, Any], key: str, where: str) -> str:
    value = _text(record, key, where)
    if not _ID_PATTERN.fullmatch(value):
        raise ValueError(f"{where}.{key} may only hold letters, digits, '.', '_' and '-'")
    return value


def _body(record: Mapping[str, Any], where: str) -> str:
    value = record.get("body")
    if value not in BODY_LABELS:
        raise ValueError(f"{where}.body must be one of {', '.join(BODY_LABELS)}")
    return value


def _day(record: Mapping[str, Any], key: str, where: str, *, required: bool = True) -> Optional[date]:
    value = _text(record, key, where, required=required)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{where}.{key} must be a YYYY-MM-DD date") from None


def _timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{field} must be an ISO 8601 timestamp") from None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{field} must be a timestamp with a UTC offset")
    return value.astimezone(timezone.utc)


def _official_url(record: Mapping[str, Any], key: str, where: str) -> str:
    value = _text(record, key, where)
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not (
        host == OFFICIAL_DOMAIN or host.endswith("." + OFFICIAL_DOMAIN)
    ):
        raise ValueError(f"{where}.{key} must be an official {OFFICIAL_DOMAIN} URL")
    return value


def _site_url(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("site_url must be an http(s) URL")
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url must be an http(s) URL")
    return value.strip().rstrip("/") + "/"


def _max_age(value: Any) -> timedelta:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError("max_source_age_hours must be a positive number")
    return timedelta(hours=value)


def _records(snapshot: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    records = snapshot.get(key, [])
    if not isinstance(records, (list, tuple)):
        raise ValueError(f"{key} must be a list of records")
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"{key}[{index}] must be a mapping")
    return list(records)


def _unique(items: list[Any], attribute: str, key: str) -> None:
    seen: set[str] = set()
    for item in items:
        value = getattr(item, attribute)
        if value in seen:
            raise ValueError(f"{key}: duplicate {attribute} {value!r}")
        seen.add(value)


def _parse_source(record: Mapping[str, Any], where: str, generated_at: datetime) -> Source:
    checked_at = record.get("checked_at")
    if checked_at is not None:
        checked_at = _timestamp(checked_at, f"{where}.checked_at")
        if checked_at > generated_at:
            raise ValueError(f"{where}.checked_at is later than generated_at")
    return Source(
        source_id=_identifier(record, "source_id", where),
        body=_body(record, where),
        title=_text(record, "title", where),
        url=_official_url(record, "url", where),
        checked_at=checked_at,
        error=_text(record, "error", where, required=False),
    )


def _parse_meeting(record: Mapping[str, Any], where: str) -> Meeting:
    body = _body(record, where)
    start = _text(record, "start_time", where, required=False)
    if start is not None:
        match = _TIME_PATTERN.fullmatch(start)
        if not match:
            raise ValueError(f"{where}.start_time must be HH:MM")
        start = time(int(match.group(1)), int(match.group(2)))
    status = record.get("status", "scheduled")
    if status not in MEETING_STATUSES:
        raise ValueError(f"{where}.status must be one of {', '.join(MEETING_STATUSES)}")
    return Meeting(
        meeting_id=_identifier(record, "meeting_id", where),
        body=body,
        day=_day(record, "date", where),
        start_time=start,
        title=_text(record, "title", where, required=False) or f"{BODY_LABELS[body]} meeting",
        location=_text(record, "location", where, required=False),
        status=status,
        source_url=_official_url(record, "source_url", where),
    )


def _parse_issue(record: Mapping[str, Any], where: str, meeting_ids: set[str]) -> Issue:
    status = record.get("status")
    if status not in OPEN_ISSUE_STATUSES | HISTORICAL_ISSUE_STATUSES:
        allowed = sorted(OPEN_ISSUE_STATUSES | HISTORICAL_ISSUE_STATUSES)
        raise ValueError(f"{where}.status must be one of {', '.join(allowed)}")
    opened_on = _day(record, "opened_on", where)
    last_action_on = _day(record, "last_action_on", where, required=False) or opened_on
    if last_action_on < opened_on:
        raise ValueError(f"{where}.last_action_on is earlier than opened_on")
    linked = record.get("meeting_ids", [])
    if isinstance(linked, str) or not isinstance(linked, (list, tuple)):
        raise ValueError(f"{where}.meeting_ids must be a list of meeting IDs")
    unknown = sorted(str(meeting_id) for meeting_id in linked if meeting_id not in meeting_ids)
    if unknown:
        raise ValueError(f"{where}.meeting_ids refers to unknown meetings: {', '.join(unknown)}")
    return Issue(
        issue_id=_identifier(record, "issue_id", where),
        body=_body(record, where),
        title=_text(record, "title", where),
        status=status,
        opened_on=opened_on,
        last_action_on=last_action_on,
        summary=_text(record, "summary", where, required=False),
        source_url=_official_url(record, "source_url", where),
        meeting_ids=tuple(sorted(set(linked))),
    )


# --- derived views -------------------------------------------------------


def _format_utc(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _banners(sources: list[Source], generated_at: datetime, max_age: timedelta) -> list[Banner]:
    banners = []
    for body, label in BODY_LABELS.items():
        tracked = [source for source in sources if source.body == body]
        if not tracked:
            banners.append(Banner(
                body, UNAVAILABLE,
                f"{label}: no official source is tracked; missing records do not "
                "indicate inactivity.",
                None,
            ))
        for source in tracked:
            if source.error is not None:
                state = UNAVAILABLE
                detail = f"last check failed ({source.error})"
            elif source.checked_at is None:
                state = UNAVAILABLE
                detail = "never checked"
            else:
                state = FRESH if generated_at - source.checked_at <= max_age else STALE
                detail = f"checked {_format_utc(source.checked_at)}"
            message = f"{label}: {source.title}, {detail}."
            if state != FRESH:
                message += " Records shown may be incomplete."
            banners.append(Banner(body, state, message, source.url))
    return banners


def _meeting_order(meeting: Meeting) -> tuple[date, time, str]:
    return (meeting.day, meeting.start_time or time.min, meeting.meeting_id)


def _issue_order(issues: list[Issue]) -> list[Issue]:
    """Latest activity first, ties broken by issue ID."""
    ordered = sorted(issues, key=lambda issue: issue.issue_id)
    return sorted(ordered, key=lambda issue: issue.last_action_on, reverse=True)


# --- HTML ----------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _render_banners(banners: list[Banner]) -> list[str]:
    lines = ['<section aria-label="Source freshness">', "<h2>Source freshness</h2>"]
    for banner in banners:
        link = f' <a href="{_esc(banner.url)}">Official source</a>' if banner.url else ""
        lines.append(
            f'<div class="banner banner-{banner.state}" role="status">'
            f"<strong>{banner.state.capitalize()}</strong> {_esc(banner.message)}{link}</div>"
        )
    lines.append("</section>")
    return lines


def _page(title: str, body: list[str], banners: list[Banner], generated_at: datetime) -> str:
    nav = " ".join(
        f'<a href="{href}">{text}</a>'
        for href, text in (
            (INDEX_FILE, "Home"),
            (CALENDAR_FILE, "My Calendar"),
            (ISSUES_FILE, "Open &amp; Historical Issues"),
            (FEED_FILE, "Atom feed"),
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
        f'<link rel="alternate" type="application/atom+xml" href="{FEED_FILE}">',
        "</head>",
        "<body>",
        f"<nav>{nav}</nav>",
        f"<h1>{_esc(title)}</h1>",
        *_render_banners(banners),
        *body,
        f"<footer><p>Generated {_format_utc(generated_at)} by {GENERATOR_VERSION} from "
        f"official Village of Tuxedo Park records ({OFFICIAL_DOMAIN}). Follow each "
        "official link for the source document.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _meeting_when(meeting: Meeting) -> str:
    if meeting.start_time is None:
        return meeting.day.isoformat()
    return f"{meeting.day.isoformat()} {meeting.start_time.strftime('%H:%M')}"


def _meeting_rows(meetings: list[Meeting], *, with_body: bool) -> list[str]:
    if not meetings:
        return ["<p>No meetings.</p>"]
    body_header = "<th>Body</th>" if with_body else ""
    rows = [
        "<table>",
        f"<thead><tr><th>When</th>{body_header}<th>Meeting</th><th>Location</th>"
        "<th>Status</th></tr></thead>",
        "<tbody>",
    ]
    for meeting in meetings:
        body_cell = f"<td>{_esc(BODY_LABELS[meeting.body])}</td>" if with_body else ""
        rows.append(
            f'<tr id="meeting-{_esc(meeting.meeting_id)}"><td>{_meeting_when(meeting)}</td>'
            f'{body_cell}<td><a href="{_esc(meeting.source_url)}">{_esc(meeting.title)}</a></td>'
            f"<td>{_esc(meeting.location or 'Not posted')}</td>"
            f"<td>{meeting.status.capitalize()}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _issue_rows(issues: list[Issue]) -> list[str]:
    if not issues:
        return ["<p>No issues.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Last action</th><th>Body</th><th>Issue</th><th>Status</th>"
        "<th>Opened</th><th>Meetings</th></tr></thead>",
        "<tbody>",
    ]
    for issue in issues:
        meetings = ", ".join(
            f'<a href="{CALENDAR_FILE}#meeting-{_esc(meeting_id)}">{_esc(meeting_id)}</a>'
            for meeting_id in issue.meeting_ids
        )
        summary = f"<br>{_esc(issue.summary)}" if issue.summary else ""
        rows.append(
            f'<tr id="issue-{_esc(issue.issue_id)}"><td>{issue.last_action_on.isoformat()}</td>'
            f"<td>{_esc(BODY_LABELS[issue.body])}</td>"
            f'<td><a href="{_esc(issue.source_url)}">{_esc(issue.title)}</a>{summary}</td>'
            f"<td>{issue.status.capitalize()}</td><td>{issue.opened_on.isoformat()}</td>"
            f"<td>{meetings or 'None'}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_index(
    meetings: list[Meeting], issues: list[Issue], banners: list[Banner], generated_at: datetime
) -> str:
    today = generated_at.date()
    upcoming = [meeting for meeting in meetings if meeting.day >= today]
    body = [
        "<p>Meetings and matters of the Village of Tuxedo Park, Orange County, New York, "
        "taken only from official village records.</p>",
        "<h2>Village bodies</h2>",
        "<table>",
        "<thead><tr><th>Body</th><th>Upcoming meetings</th><th>Open issues</th>"
        "<th>Historical issues</th></tr></thead>",
        "<tbody>",
    ]
    for key, label in BODY_LABELS.items():
        body_issues = [issue for issue in issues if issue.body == key]
        open_count = sum(issue.is_open for issue in body_issues)
        body.append(
            f"<tr><td>{_esc(label)}</td>"
            f"<td>{sum(meeting.body == key for meeting in upcoming)}</td>"
            f"<td>{open_count}</td><td>{len(body_issues) - open_count}</td></tr>"
        )
    body += [
        "</tbody>",
        "</table>",
        "<h2>Upcoming meetings</h2>",
        *_meeting_rows(upcoming, with_body=True),
    ]
    return _page("Village of Tuxedo Park Civic Portal", body, banners, generated_at)


def _render_calendar(meetings: list[Meeting], banners: list[Banner], generated_at: datetime) -> str:
    body = [
        "<p>Subscribe to the bodies you follow; each calendar updates whenever the "
        f'portal is rebuilt. <a href="{ICS_FILE}">Subscribe to all village meetings</a>.</p>',
    ]
    for key, label in BODY_LABELS.items():
        body += [
            f'<h2 id="{key}">{_esc(label)}</h2>',
            f'<p><a href="{body_calendar_file(key)}">Subscribe to {_esc(label)} meetings</a></p>',
            *_meeting_rows([meeting for meeting in meetings if meeting.body == key], with_body=False),
        ]
    return _page("My Calendar", body, banners, generated_at)


def _render_issues(issues: list[Issue], banners: list[Banner], generated_at: datetime) -> str:
    ordered = _issue_order(issues)
    body = [
        "<h2>Open issues</h2>",
        *_issue_rows([issue for issue in ordered if issue.is_open]),
        "<h2>Historical issues</h2>",
        *_issue_rows([issue for issue in ordered if not issue.is_open]),
    ]
    return _page("Open & Historical Issues", body, banners, generated_at)


# --- iCalendar -----------------------------------------------------------


def _render_ics(meetings: list[Meeting], calendar_name: str, generated_at: datetime) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{escape_text(calendar_name)}",
        "X-WR-TIMEZONE:America/New_York",
    ]
    stamp = generated_at.strftime("%Y%m%dT%H%M%SZ")
    for meeting in meetings:
        if meeting.start_time is None:
            start = [
                f"DTSTART;VALUE=DATE:{meeting.day.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(meeting.day + timedelta(days=1)).strftime('%Y%m%d')}",
            ]
        else:
            start = [f"DTSTART:{datetime.combine(meeting.day, meeting.start_time).strftime('%Y%m%dT%H%M%S')}"]
        lines += [
            "BEGIN:VEVENT",
            f"UID:{meeting.meeting_id}@{_UID_DOMAIN}",
            f"DTSTAMP:{stamp}",
            *start,
            f"SUMMARY:{escape_text(meeting.title)}",
            *([f"LOCATION:{escape_text(meeting.location)}"] if meeting.location else []),
            f"DESCRIPTION:{escape_text('Official record: ' + meeting.source_url)}",
            f"CATEGORIES:{escape_text(BODY_LABELS[meeting.body])}",
            f"STATUS:{'CANCELLED' if meeting.status == 'cancelled' else 'CONFIRMED'}",
            f"URL:{meeting.source_url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in fold_line(line))


# --- Atom ----------------------------------------------------------------


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _atom_time(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _render_feed(
    meetings: list[Meeting], issues: list[Issue], site_url: str, generated_at: datetime
) -> str:
    def updated(day: date) -> datetime:
        # A record's own date, never later than the snapshot itself.
        return min(datetime.combine(day, time(), tzinfo=timezone.utc), generated_at)

    entries = [
        (
            updated(meeting.day),
            f"urn:{_UID_DOMAIN}:meeting:{meeting.meeting_id}",
            f"{BODY_LABELS[meeting.body]}: {meeting.title} ({_meeting_when(meeting)}, "
            f"{meeting.status})",
            meeting.source_url,
            meeting.body,
            meeting.location or "Location not posted",
        )
        for meeting in meetings
    ] + [
        (
            updated(issue.last_action_on),
            f"urn:{_UID_DOMAIN}:issue:{issue.issue_id}",
            f"{BODY_LABELS[issue.body]}: {issue.title} ({issue.status})",
            issue.source_url,
            issue.body,
            issue.summary or f"Opened {issue.opened_on.isoformat()}",
        )
        for issue in issues
    ]
    entries.sort(key=lambda entry: entry[1])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<id>{_xml(site_url + FEED_FILE)}</id>",
        "<title>Village of Tuxedo Park Civic Portal</title>",
        f"<updated>{_atom_time(generated_at)}</updated>",
        f'<link rel="self" href="{_xml(site_url + FEED_FILE)}"/>',
        f'<link rel="alternate" type="text/html" href="{_xml(site_url + INDEX_FILE)}"/>',
        "<author><name>Sunlight civic portal</name></author>",
        f'<generator version="1">{GENERATOR_VERSION}</generator>',
    ]
    for moment, entry_id, title, url, body, summary in entries:
        lines += [
            "<entry>",
            f"<id>{_xml(entry_id)}</id>",
            f"<title>{_xml(title)}</title>",
            f"<updated>{_atom_time(moment)}</updated>",
            f'<link rel="alternate" href="{_xml(url)}"/>',
            f'<category term="{body}" label="{_xml(BODY_LABELS[body])}"/>',
            f"<summary>{_xml(summary)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --- entry point ---------------------------------------------------------


def build_tuxedo_park_village_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot: missing or invalid fields,
    unknown bodies or statuses, URLs outside the official village site,
    duplicate IDs, issues linked to unknown meetings or source checks later
    than ``generated_at``. ``.ics`` files use CRLF line endings.
    """
    if not isinstance(snapshot, Mapping):
        raise ValueError("snapshot must be a mapping")
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    site_url = _site_url(snapshot.get("site_url", DEFAULT_SITE_URL))
    max_age = _max_age(snapshot.get("max_source_age_hours", DEFAULT_MAX_SOURCE_AGE_HOURS))

    sources = [
        _parse_source(record, f"sources[{index}]", generated_at)
        for index, record in enumerate(_records(snapshot, "sources"))
    ]
    _unique(sources, "source_id", "sources")
    meetings = sorted(
        (
            _parse_meeting(record, f"meetings[{index}]")
            for index, record in enumerate(_records(snapshot, "meetings"))
        ),
        key=_meeting_order,
    )
    _unique(meetings, "meeting_id", "meetings")
    meeting_ids = {meeting.meeting_id for meeting in meetings}
    issues = [
        _parse_issue(record, f"issues[{index}]", meeting_ids)
        for index, record in enumerate(_records(snapshot, "issues"))
    ]
    _unique(issues, "issue_id", "issues")

    banners = _banners(sources, generated_at, max_age)
    files = {
        INDEX_FILE: _render_index(meetings, issues, banners, generated_at),
        CALENDAR_FILE: _render_calendar(meetings, banners, generated_at),
        ISSUES_FILE: _render_issues(issues, banners, generated_at),
        ICS_FILE: _render_ics(meetings, "Village of Tuxedo Park Meetings", generated_at),
        FEED_FILE: _render_feed(meetings, issues, site_url, generated_at),
    }
    for key, label in BODY_LABELS.items():
        files[body_calendar_file(key)] = _render_ics(
            [meeting for meeting in meetings if meeting.body == key],
            f"Village of Tuxedo Park {label}",
            generated_at,
        )
    return files
