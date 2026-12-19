"""Top-level Sunlight Watch landing page linking every locked pilot portal.

:func:`build_master_sunlight_index` renders one self-contained HTML document
that links all twenty portals from
:data:`subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`, grouped as
New York, South Carolina, Florida, Wyoming and Federal (every federal-tier
entry, including congressional districts, belongs to the Federal group).

The page carries:

* a site-wide data-freshness banner plus a per-portal freshness badge, judged
  from each portal's last capture time against ``stale_after_hours``;
* the unified calendar feed and one calendar feed link per portal;
* the open issues, oldest first.

Links are relative to the site root (``<jurisdiction_id>/index.html`` and
``<jurisdiction_id>/calendar.ics``), so the page works from any host. There
are no scripts or remote assets, every value is HTML-escaped, issue links are
limited to ``http``/``https`` URLs, and identical inputs yield byte-identical
output.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote, urlsplit

from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS, Jurisdiction

__all__ = [
    "DEFAULT_STALE_AFTER_HOURS",
    "DEFAULT_TITLE",
    "PORTAL_GROUPS",
    "UNIFIED_CALENDAR_PATH",
    "build_master_sunlight_index",
]

DEFAULT_TITLE = "Sunlight Watch"
DEFAULT_STALE_AFTER_HOURS = 48
UNIFIED_CALENDAR_PATH = "calendar/all.ics"

# (group key, heading) in page order; the group key is a USPS code or "federal".
PORTAL_GROUPS: tuple[tuple[str, str], ...] = (
    ("NY", "New York"),
    ("SC", "South Carolina"),
    ("FL", "Florida"),
    ("WY", "Wyoming"),
    ("federal", "Federal"),
)

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

_STYLE = """
body{margin:0 auto;max-width:72rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
h1{font-size:1.5rem;margin:0 0 .5rem}
h2{font-size:1.2rem;margin:1.5rem 0 .5rem}
a{color:#1f4e79}
.banner{padding:.5rem .75rem;border:1px solid #ccc}
.banner-ok{background:#e8f5e9}
.banner-warn{background:#fff8e1}
.badge{font-size:.85rem;padding:0 .35rem;border:1px solid #999}
"""

_BADGE_TEXT = {"fresh": "Fresh", "stale": "Stale", "missing": "No data"}

_KNOWN_IDS = frozenset(j.jurisdiction_id for j in PILOT_JURISDICTIONS)


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _parse_utc(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{field}: must be an ISO 8601 timestamp") from None
    if not isinstance(value, datetime):
        raise ValueError(f"{field}: must be a datetime or ISO 8601 string")
    if value.utcoffset() is None:
        raise ValueError(f"{field}: must include a UTC offset")
    return value.astimezone(timezone.utc).replace(microsecond=0)


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _group_key(jurisdiction: Jurisdiction) -> str:
    return "federal" if jurisdiction.tier == "federal" else str(jurisdiction.state)


def _portal_path(jurisdiction_id: str, filename: str) -> str:
    return f"{quote(jurisdiction_id, safe='')}/{filename}"


def _freshness(
    last_captured: Mapping[str, Any], as_of: datetime, stale_after_hours: int
) -> dict[str, tuple[str, Optional[datetime]]]:
    for jurisdiction_id in sorted(last_captured, key=str):
        if jurisdiction_id not in _KNOWN_IDS:
            raise ValueError(f"last_captured: unknown jurisdiction_id {jurisdiction_id!r}")
    result: dict[str, tuple[str, Optional[datetime]]] = {}
    for jurisdiction in PILOT_JURISDICTIONS:
        jurisdiction_id = jurisdiction.jurisdiction_id
        raw = last_captured.get(jurisdiction_id)
        if raw is None:
            result[jurisdiction_id] = ("missing", None)
            continue
        captured = _parse_utc(raw, f"last_captured[{jurisdiction_id!r}]")
        if captured > as_of:
            raise ValueError(f"last_captured[{jurisdiction_id!r}]: is after as_of")
        age_seconds = (as_of - captured).total_seconds()
        status = "stale" if age_seconds > stale_after_hours * 3600 else "fresh"
        result[jurisdiction_id] = (status, captured)
    return result


def _normalize_issues(issues: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(issues, (str, bytes, Mapping)):
        raise ValueError("open_issues: must be an iterable of issue records")
    rows = []
    seen: set[str] = set()
    for index, issue in enumerate(issues):
        field = f"open_issues[{index}]"
        if not isinstance(issue, Mapping):
            raise ValueError(f"{field}: must be an object")
        issue_id = issue.get("issue_id")
        if not isinstance(issue_id, str) or not issue_id.strip():
            raise ValueError(f"{field}.issue_id: must be a non-empty string")
        if issue_id in seen:
            raise ValueError(f"{field}: duplicate issue_id {issue_id!r}")
        seen.add(issue_id)
        title = issue.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"{field}.title: must be a non-empty string")
        jurisdiction_id = issue.get("jurisdiction_id")
        if jurisdiction_id is not None and jurisdiction_id not in _KNOWN_IDS:
            raise ValueError(f"{field}.jurisdiction_id: unknown jurisdiction {jurisdiction_id!r}")
        url = issue.get("url")
        if url is not None:
            if not isinstance(url, str) or urlsplit(url).scheme not in ("http", "https"):
                raise ValueError(f"{field}.url: must be an http or https URL")
        rows.append(
            {
                "issue_id": issue_id,
                "title": " ".join(title.split()),
                "jurisdiction_id": jurisdiction_id,
                "url": url,
                "opened": _parse_utc(issue.get("opened_utc"), f"{field}.opened_utc"),
            }
        )
    rows.sort(key=lambda row: (row["opened"], row["issue_id"]))
    return rows


def _render_banner(freshness: Mapping[str, tuple[str, Optional[datetime]]], hours: int) -> str:
    stale = sum(1 for status, _ in freshness.values() if status == "stale")
    missing = sum(1 for status, _ in freshness.values() if status == "missing")
    total = len(freshness)
    if not stale and not missing:
        return (
            '<p class="banner banner-ok" role="status">'
            f"All {total} portals captured within the last {hours} hours.</p>"
        )
    parts = []
    if stale:
        parts.append(f"{stale} stale (older than {hours} hours)")
    if missing:
        parts.append(f"{missing} with no captured data")
    return (
        '<p class="banner banner-warn" role="status">'
        f"Data freshness warning: {' and '.join(parts)} of {total} portals.</p>"
    )


def _render_portal(jurisdiction: Jurisdiction, status: str, captured: Optional[datetime]) -> str:
    jurisdiction_id = jurisdiction.jurisdiction_id
    if captured is None:
        when = "never captured"
    else:
        text = _format_utc(captured)
        when = f'last captured <time datetime="{text}">{text}</time>'
    return (
        f'<li id="portal-{_escape(jurisdiction_id)}">'
        f'<a href="{_escape(_portal_path(jurisdiction_id, "index.html"))}">'
        f"{_escape(jurisdiction.name)}</a> "
        f'<span class="badge badge-{status}">{_BADGE_TEXT[status]}</span> '
        f"{when} "
        f'(<a href="{_escape(_portal_path(jurisdiction_id, "calendar.ics"))}" '
        'type="text/calendar">calendar feed</a>)'
        "</li>"
    )


def _render_portal_sections(freshness: Mapping[str, tuple[str, Optional[datetime]]]) -> str:
    sections = []
    for key, heading in PORTAL_GROUPS:
        members = [j for j in PILOT_JURISDICTIONS if _group_key(j) == key]
        items = "\n".join(_render_portal(j, *freshness[j.jurisdiction_id]) for j in members)
        sections.append(f"<h3>{_escape(heading)} ({len(members)})</h3>\n<ul>\n{items}\n</ul>")
    return "\n".join(sections)


def _render_issue(issue: Mapping[str, Any], names: Mapping[str, str]) -> str:
    title = _escape(issue["title"])
    if issue["url"] is not None:
        title = f'<a href="{_escape(issue["url"])}" rel="noopener">{title}</a>'
    jurisdiction_id = issue["jurisdiction_id"]
    scope = "Site-wide" if jurisdiction_id is None else names[jurisdiction_id]
    opened = _format_utc(issue["opened"])
    return (
        f"<li>[{_escape(issue['issue_id'])}] {title} &mdash; {_escape(scope)}, "
        f'opened <time datetime="{opened}">{opened}</time></li>'
    )


def build_master_sunlight_index(
    as_of: datetime | str,
    *,
    last_captured: Optional[Mapping[str, Any]] = None,
    open_issues: Iterable[Mapping[str, Any]] = (),
    stale_after_hours: int = DEFAULT_STALE_AFTER_HOURS,
    title: str = DEFAULT_TITLE,
) -> str:
    """Render the Sunlight Watch landing page as a standalone HTML document.

    ``last_captured`` maps roster ``jurisdiction_id`` values to the instant of
    each portal's latest capture; portals absent from it are reported as
    having no data. A capture older than ``stale_after_hours`` before
    ``as_of`` is stale. ``open_issues`` records need ``issue_id``, ``title``
    and ``opened_utc``, and may carry ``jurisdiction_id`` (``None`` for
    site-wide issues) and an ``http``/``https`` ``url``.

    Raises ``ValueError`` for timestamps without a UTC offset, captures after
    ``as_of``, unknown jurisdiction ids, malformed or duplicate issues, a
    non-positive ``stale_after_hours`` or an empty ``title``.
    """
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    if (
        isinstance(stale_after_hours, bool)
        or not isinstance(stale_after_hours, int)
        or stale_after_hours <= 0
    ):
        raise ValueError("stale_after_hours: must be a positive integer")
    if last_captured is None:
        last_captured = {}
    if not isinstance(last_captured, Mapping):
        raise ValueError("last_captured: must be a mapping of jurisdiction_id to timestamp")
    reference = _parse_utc(as_of, "as_of")
    freshness = _freshness(last_captured, reference, stale_after_hours)
    issues = _normalize_issues(open_issues)
    names = {j.jurisdiction_id: j.name for j in PILOT_JURISDICTIONS}
    if issues:
        issue_body = "<ul>\n" + "\n".join(_render_issue(i, names) for i in issues) + "\n</ul>"
    else:
        issue_body = "<p>No open issues.</p>"
    heading = _escape(" ".join(title.split()))
    reference_text = _format_utc(reference)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">\n'
        f"<title>{heading}</title>\n"
        f'<link rel="alternate" type="text/calendar" href="{UNIFIED_CALENDAR_PATH}" '
        'title="All portals calendar">\n'
        f"<style>{_STYLE}</style>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{heading}</h1>\n"
        f'<p>As of <time datetime="{reference_text}">{reference_text}</time></p>\n'
        f"{_render_banner(freshness, stale_after_hours)}\n"
        '<h2 id="calendar">Unified calendar</h2>\n'
        f'<p><a href="{UNIFIED_CALENDAR_PATH}" type="text/calendar">'
        "Subscribe to every portal's meetings and deadlines (iCalendar)</a></p>\n"
        f'<h2 id="portals">Portals ({len(PILOT_JURISDICTIONS)})</h2>\n'
        f"{_render_portal_sections(freshness)}\n"
        f'<h2 id="issues">Open issues ({len(issues)})</h2>\n'
        f"{issue_body}\n"
        "</body>\n"
        "</html>\n"
    )
