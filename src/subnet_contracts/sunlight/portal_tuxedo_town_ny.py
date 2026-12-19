"""Static civic portal for the Town of Tuxedo, NY.

The public entry point :func:`build_tuxedo_town_portal` turns one snapshot of
the Town Board, Planning Board and Zoning Board of Appeals into a
self-contained bundle any static host can serve. The snapshot is a mapping:

* ``as_of`` (str, required): ISO date the snapshot describes. No clock is read,
  so the same snapshot always yields byte-identical files.
* ``site_url`` (str, optional): http(s) URL the bundle is published under.
* ``max_source_age_days`` (int, optional): sources fetched more than this many
  days before ``as_of`` are *stale*; defaults to 7.
* ``sources`` (list): at most one ``{"body", "url", "fetched_on"}`` per body.
* ``meetings`` (list): ``{"body", "date", "url"}`` with an optional ``title``.
* ``issues`` (list): ``{"id", "body", "title", "status", "opened_on", "url"}``
  with an optional ``closed_on``.

``body`` is one of the :data:`BODY_LABELS` keys. Issues whose status is in
:data:`OPEN_STATUSES` are *open*; the rest are *historical*. The bundle holds:

* ``index.html``: the My Calendar, Open & Historical Issues and Source
  Freshness banners;
* ``my-calendar.html``: upcoming and past meetings per body, with links to
  subscribe to ``calendar.ics`` (all bodies) or ``calendar-<body>.ics``;
* ``issues.html``: open and historical issue tables, latest activity first;
* ``feed.xml``: an Atom feed with one entry per meeting and per issue.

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
    "DEFAULT_MAX_SOURCE_AGE_DAYS",
    "DEFAULT_SITE_URL",
    "GENERATOR_VERSION",
    "HISTORICAL_STATUSES",
    "ICS_FILE",
    "INDEX_FILE",
    "ISSUES_FILE",
    "MY_CALENDAR_FILE",
    "OPEN_STATUSES",
    "Issue",
    "Meeting",
    "SourceFreshness",
    "body_ics_file",
    "build_tuxedo_town_portal",
]

GENERATOR_VERSION = "sunlight.portal-tuxedo-town-ny.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/tuxedo-town/"
DEFAULT_MAX_SOURCE_AGE_DAYS = 7
PORTAL_TITLE = "Town of Tuxedo, NY Civic Portal"

INDEX_FILE = "index.html"
MY_CALENDAR_FILE = "my-calendar.html"
ISSUES_FILE = "issues.html"
ATOM_FILE = "feed.xml"
ICS_FILE = "calendar.ics"

BODY_LABELS = {
    "town_board": "Town Board",
    "planning_board": "Planning Board",
    "zoning_board_of_appeals": "Zoning Board of Appeals",
}
OPEN_STATUSES = frozenset({"open", "pending", "tabled", "continued"})
HISTORICAL_STATUSES = frozenset({"adopted", "approved", "denied", "withdrawn", "closed"})

_ISSUE_ID = re.compile(r"[a-z0-9][a-z0-9-]*")

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}nav a{margin-right:1rem}"
    ".banner{border:1px solid #999;padding:.5rem 1rem;margin:1rem 0;background:#f8f8f8}"
)


@dataclass(frozen=True)
class SourceFreshness:
    body: str
    url: Optional[str]
    fetched_on: Optional[date]
    age_days: Optional[int]
    status: str


@dataclass(frozen=True)
class Meeting:
    body: str
    day: date
    url: str
    title: str

    @property
    def summary(self) -> str:
        return f"{BODY_LABELS[self.body]}: {self.title}"

    @property
    def uid(self) -> str:
        digest = hashlib.sha256(f"{self.body}|{self.day}|{self.url}".encode("utf-8"))
        return f"tuxedo-town-{digest.hexdigest()[:16]}@sunlight"


@dataclass(frozen=True)
class Issue:
    issue_id: str
    body: str
    title: str
    status: str
    opened_on: date
    closed_on: Optional[date]
    url: str

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    @property
    def last_activity(self) -> date:
        return self.closed_on or self.opened_on


def body_ics_file(body: str) -> str:
    """Name of the per-body iCalendar file, e.g. ``calendar-town-board.ics``."""
    return f"calendar-{body.replace('_', '-')}.ics"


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
    return value.strip()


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
        found[body] = SourceFreshness(body, _require_url(entry, "url", where), fetched_on, age, status)
    return [found.get(body, SourceFreshness(body, None, None, None, "missing")) for body in BODY_LABELS]


def _meetings(snapshot: Mapping[str, Any]) -> list[Meeting]:
    meetings: dict[tuple[str, date, str], Meeting] = {}
    for index, entry in enumerate(_require_list(snapshot, "meetings")):
        where = f"meetings[{index}]"
        body = _require_body(entry, where)
        title = entry.get("title", "Meeting")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"{where}: title must be a non-empty string")
        meeting = Meeting(body, _require_date(entry, "date", where), _require_url(entry, "url", where),
                          title.strip())
        meetings[(meeting.body, meeting.day, meeting.url)] = meeting
    return [meetings[key] for key in sorted(meetings)]


def _issues(snapshot: Mapping[str, Any]) -> list[Issue]:
    issues: dict[str, Issue] = {}
    for index, entry in enumerate(_require_list(snapshot, "issues")):
        where = f"issues[{index}]"
        issue_id = _require_text(entry, "id", where)
        if not _ISSUE_ID.fullmatch(issue_id):
            raise ValueError(f"{where}: id must be lowercase letters, digits and hyphens")
        if issue_id in issues:
            raise ValueError(f"{where}: duplicate issue id {issue_id!r}")
        status = _require_text(entry, "status", where).lower()
        if status not in OPEN_STATUSES | HISTORICAL_STATUSES:
            raise ValueError(f"{where}: unknown status {status!r}")
        opened_on = _require_date(entry, "opened_on", where)
        closed_on = _require_date(entry, "closed_on", where) if entry.get("closed_on") else None
        if closed_on is not None and closed_on < opened_on:
            raise ValueError(f"{where}: closed_on is before opened_on")
        if closed_on is not None and status in OPEN_STATUSES:
            raise ValueError(f"{where}: an open issue cannot have closed_on")
        issues[issue_id] = Issue(
            issue_id=issue_id,
            body=_require_body(entry, where),
            title=_require_text(entry, "title", where),
            status=status,
            opened_on=opened_on,
            closed_on=closed_on,
            url=_require_url(entry, "url", where),
        )
    ordered = sorted(issues.values(), key=lambda issue: issue.issue_id)
    return sorted(ordered, key=lambda issue: issue.last_activity, reverse=True)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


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
            (MY_CALENDAR_FILE, "My Calendar"),
            (ISSUES_FILE, "Issues"),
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


def _meeting_rows(meetings: list[Meeting]) -> list[str]:
    if not meetings:
        return ["<p>No meetings.</p>"]
    rows = ["<table>", "<thead><tr><th>Date</th><th>Body</th><th>Meeting</th></tr></thead>", "<tbody>"]
    for meeting in meetings:
        rows.append(
            f"<tr><td>{meeting.day.isoformat()}</td><td>{_esc(BODY_LABELS[meeting.body])}</td>"
            f'<td><a href="{_esc(meeting.url)}">{_esc(meeting.title)}</a></td></tr>'
        )
    return rows + ["</tbody>", "</table>"]


def _issue_rows(issues: list[Issue]) -> list[str]:
    if not issues:
        return ["<p>No issues.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>Last activity</th><th>Body</th><th>Issue</th><th>Status</th>"
        "<th>Opened</th><th>Closed</th></tr></thead>",
        "<tbody>",
    ]
    for issue in issues:
        rows.append(
            f'<tr id="issue-{issue.issue_id}"><td>{issue.last_activity.isoformat()}</td>'
            f"<td>{_esc(BODY_LABELS[issue.body])}</td>"
            f'<td><a href="{_esc(issue.url)}">{_esc(issue.title)}</a></td>'
            f"<td>{_esc(issue.status.capitalize())}</td><td>{issue.opened_on.isoformat()}</td>"
            f"<td>{issue.closed_on.isoformat() if issue.closed_on else ''}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _render_index(meetings: list[Meeting], issues: list[Issue], sources: list[SourceFreshness],
                  as_of: date) -> str:
    upcoming = [meeting for meeting in meetings if meeting.day >= as_of]
    open_count = sum(issue.is_open for issue in issues)
    next_line = (
        f"Next: {upcoming[0].day.isoformat()}, {_esc(upcoming[0].summary)}."
        if upcoming else "No upcoming meetings in this snapshot."
    )
    body = [
        "<p>Town Board, Planning Board and Zoning Board of Appeals records for the "
        "Town of Tuxedo, Orange County, New York.</p>",
        '<section class="banner" id="my-calendar">',
        "<h2>My Calendar</h2>",
        f"<p>{len(upcoming)} upcoming meetings. {next_line}</p>",
        f'<p><a href="{MY_CALENDAR_FILE}">Choose bodies and subscribe</a></p>',
        "</section>",
        '<section class="banner" id="issues">',
        "<h2>Open &amp; Historical Issues</h2>",
        "<table>",
        "<thead><tr><th>Body</th><th>Open</th><th>Historical</th></tr></thead>",
        "<tbody>",
    ]
    for slug, label in BODY_LABELS.items():
        tracked = [issue for issue in issues if issue.body == slug]
        opened = sum(issue.is_open for issue in tracked)
        body.append(f"<tr><td>{_esc(label)}</td><td>{opened}</td><td>{len(tracked) - opened}</td></tr>")
    body += [
        "</tbody>",
        f'<tfoot><tr><th>Total</th><th><a href="{ISSUES_FILE}#open">{open_count}</a></th>'
        f'<th><a href="{ISSUES_FILE}#historical">{len(issues) - open_count}</a></th></tr></tfoot>',
        "</table>",
        "</section>",
    ]
    return _page(PORTAL_TITLE, body, sources, as_of)


def _render_my_calendar(meetings: list[Meeting], sources: list[SourceFreshness], as_of: date) -> str:
    body = [
        "<h2>Subscribe</h2>",
        "<ul>",
        f'<li><a href="{ICS_FILE}">All bodies (iCalendar)</a></li>',
        *(
            f'<li><a href="{body_ics_file(slug)}">{_esc(label)} only (iCalendar)</a></li>'
            for slug, label in BODY_LABELS.items()
        ),
        "</ul>",
    ]
    for slug, label in BODY_LABELS.items():
        own = [meeting for meeting in meetings if meeting.body == slug]
        body += [
            f'<h2 id="{slug.replace("_", "-")}">{_esc(label)}</h2>',
            "<h3>Upcoming</h3>",
            *_meeting_rows([meeting for meeting in own if meeting.day >= as_of]),
            "<h3>Past</h3>",
            *_meeting_rows([meeting for meeting in reversed(own) if meeting.day < as_of]),
        ]
    return _page("My Calendar", body, sources, as_of)


def _render_issues(issues: list[Issue], sources: list[SourceFreshness], as_of: date) -> str:
    body = [
        '<h2 id="open">Open Issues</h2>',
        *_issue_rows([issue for issue in issues if issue.is_open]),
        '<h2 id="historical">Historical Issues</h2>',
        *_issue_rows([issue for issue in issues if not issue.is_open]),
    ]
    return _page("Open & Historical Issues", body, sources, as_of)


def _render_ics(meetings: list[Meeting], calendar_name: str, as_of: date) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{escape_text(calendar_name)}",
    ]
    stamp = as_of.strftime("%Y%m%dT000000Z")
    for meeting in meetings:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{meeting.uid}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{meeting.day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(meeting.day + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{escape_text(meeting.summary)}",
            f"CATEGORIES:{escape_text(BODY_LABELS[meeting.body])}",
            f"URL:{meeting.url}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in fold_line(line))


def _timestamp(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _render_atom(meetings: list[Meeting], issues: list[Issue], site_url: str, as_of: date) -> str:
    entries = [
        (meeting.day, f"meeting:{meeting.uid}", meeting.summary, meeting.url, meeting.body,
         f"{BODY_LABELS[meeting.body]} meeting on {meeting.day.isoformat()}.")
        for meeting in meetings
    ] + [
        (issue.last_activity, f"issue:{issue.issue_id}:{issue.status}", issue.title, issue.url,
         issue.body, f"{BODY_LABELS[issue.body]} issue, status {issue.status}, "
         f"opened {issue.opened_on.isoformat()}"
         + (f", closed {issue.closed_on.isoformat()}." if issue.closed_on else "."))
        for issue in issues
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
            f"<id>urn:sunlight:tuxedo-town:{_esc(entry_id)}</id>",
            f'<link href="{_esc(url)}"/>',
            f"<updated>{_timestamp(day)}</updated>",
            f'<category term="{body}" label="{_esc(BODY_LABELS[body])}"/>',
            f"<summary>{_esc(summary)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


def build_tuxedo_town_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot: unknown bodies or statuses,
    non-ISO dates, non-http(s) URLs, duplicate issue IDs or sources, sources
    fetched after ``as_of`` and closed dates on open or not-yet-opened issues.
    """
    snapshot = _require_mapping(snapshot, "snapshot")
    as_of = _require_date(snapshot, "as_of", "snapshot")
    site_url = _site_url(snapshot)
    sources = _freshness(snapshot, as_of)
    meetings = _meetings(snapshot)
    issues = _issues(snapshot)

    files = {
        INDEX_FILE: _render_index(meetings, issues, sources, as_of),
        MY_CALENDAR_FILE: _render_my_calendar(meetings, sources, as_of),
        ISSUES_FILE: _render_issues(issues, sources, as_of),
        ATOM_FILE: _render_atom(meetings, issues, site_url, as_of),
        ICS_FILE: _render_ics(meetings, "Town of Tuxedo Public Meetings", as_of),
    }
    for slug, label in BODY_LABELS.items():
        files[body_ics_file(slug)] = _render_ics(
            [meeting for meeting in meetings if meeting.body == slug], f"Town of Tuxedo {label}", as_of
        )
    return files
