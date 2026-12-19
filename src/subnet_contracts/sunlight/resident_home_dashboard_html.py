"""Static "My Civic Home" page for one resident.

:func:`render_resident_home_html` takes a bundle of already-collected records
and returns one self-contained, mobile-responsive HTML document with three
sections:

* **Source freshness** - one banner per record source, so a reader knows how
  far to trust the absence of records;
* **My Calendar** - upcoming meetings of every overlapping body (local,
  county, state, federal), each with its ``.ics`` link and change badges;
* **Open issues** and **Historical issues** - tracked matters split by status.

Bundle
------
A mapping with:

* ``generated_at`` (required) - timezone-aware :class:`datetime.datetime` or
  ISO-8601 string with an explicit offset (a trailing ``Z`` is accepted);
* ``title`` (optional, default :data:`DEFAULT_TITLE`);
* ``meetings`` - sequence of mappings with ``meeting_id``, ``level`` (one of
  :data:`LEVELS`), ``body``, ``title``, ``start`` (timestamp) and optional
  ``location``, ``ics_url``, ``source_url`` and ``badges`` (mappings with
  ``kind`` and ``label``, as produced by
  :mod:`subnet_contracts.sunlight.meeting_change_badges`);
* ``issues`` - sequence of mappings with ``issue_id``, ``title``, ``status``
  (``"open"`` or ``"closed"``) and optional ``level``, ``body``,
  ``opened_on``, ``closed_on`` and ``source_url``;
* ``freshness`` - sequence of mappings with ``source_id``, ``state`` (one of
  :data:`FRESHNESS_STATES`, as classified by
  :mod:`subnet_contracts.sunlight.source_freshness_banner`), ``message`` and
  optional ``label``.

Missing collections render as empty sections with a factual placeholder.
Links must be ``http``/``https`` URLs or relative paths; ``ics_url`` must name
a ``.ics`` file. The page states recorded facts only: there is no commentary,
no scripts and no remote assets, every value is HTML-escaped, and identical
bundles yield byte-identical output. Malformed records raise ``ValueError``.
"""
from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = ["DEFAULT_TITLE", "FRESHNESS_STATES", "LEVELS", "render_resident_home_html"]

DEFAULT_TITLE = "My Civic Home"
LEVELS = ("local", "county", "state", "federal")
FRESHNESS_STATES = ("unavailable", "stale", "new_postings", "verified_no_new_postings")
_ISSUE_STATUSES = ("open", "closed")
_LINK_SCHEMES = ("", "http", "https")

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

_STYLE = """
*{box-sizing:border-box}
body{margin:0 auto;max-width:60rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
h1{font-size:1.5rem;margin:0 0 .25rem}
h2{font-size:1.2rem;margin:1.5rem 0 .5rem;border-bottom:1px solid #ccc}
a{color:#1f4e79;word-break:break-word}
ul{list-style:none;margin:0;padding:0}
li.card{border:1px solid #ccc;border-radius:4px;padding:.5rem .75rem;margin:0 0 .5rem}
.meta{color:#444;font-size:.9rem}
.level{display:inline-block;font-size:.8rem;text-transform:uppercase;padding:0 .3rem;border:1px solid #888;border-radius:3px}
.badge{display:inline-block;font-size:.8rem;padding:0 .3rem;margin:.15rem .25rem 0 0;background:#fff3cd;border:1px solid #c9a227;border-radius:3px}
.banner{padding:.4rem .75rem;margin:0 0 .4rem;border-left:4px solid #888;background:#f4f4f4}
.banner-unavailable{border-color:#a12622;background:#fbeaea}
.banner-stale{border-color:#c9a227;background:#fff8e1}
.banner-new_postings{border-color:#1f4e79;background:#eaf1f8}
.banner-verified_no_new_postings{border-color:#2e7d32;background:#edf7ee}
@media (max-width:40rem){body{padding:.5rem;font-size:15px}h1{font-size:1.25rem}}
"""


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _text(record: Mapping[str, Any], key: str, where: str, *, required: bool = True) -> str | None:
    value = record.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}.{key}: must be a non-empty string")
    return " ".join(value.split())


def _timestamp(value: Any, where: str) -> str:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{where}: must be an ISO 8601 timestamp") from None
    if not isinstance(value, datetime):
        raise ValueError(f"{where}: must be a datetime or ISO 8601 string")
    if value.utcoffset() is None:
        raise ValueError(f"{where}: must include a UTC offset")
    moment = value.astimezone(timezone.utc).replace(microsecond=0)
    return moment.isoformat().replace("+00:00", "Z")


def _link(record: Mapping[str, Any], key: str, where: str) -> str | None:
    url = _text(record, key, where, required=False)
    if url is None:
        return None
    parts = urlsplit(url)
    if parts.scheme.lower() not in _LINK_SCHEMES or (parts.scheme and not parts.netloc):
        raise ValueError(f"{where}.{key}: must be an http(s) URL or a relative path")
    return url


def _records(bundle: Mapping[str, Any], key: str) -> list[tuple[str, Mapping[str, Any]]]:
    records = bundle.get(key)
    if records is None:
        return []
    if isinstance(records, (str, bytes, Mapping)) or not isinstance(records, Sequence):
        raise ValueError(f"{key}: must be a list of records")
    checked = []
    for index, record in enumerate(records):
        where = f"{key}[{index}]"
        if not isinstance(record, Mapping):
            raise ValueError(f"{where}: must be an object")
        checked.append((where, record))
    return checked


def _unique(seen: set[str], identifier: str, where: str) -> None:
    if identifier in seen:
        raise ValueError(f"{where}: duplicate id {identifier}")
    seen.add(identifier)


def _choice(record: Mapping[str, Any], key: str, where: str, allowed: tuple[str, ...]) -> str:
    value = record.get(key)
    if value not in allowed:
        raise ValueError(f"{where}.{key}: must be one of {', '.join(allowed)}")
    return value


def _time(stamp: str) -> str:
    return f'<time datetime="{stamp}">{stamp}</time>'


def _anchor(url: str, text: str) -> str:
    return f'<a href="{_escape(url)}" rel="noopener">{_escape(text)}</a>'


def _freshness(bundle: Mapping[str, Any]) -> list[dict[str, str]]:
    banners, seen = [], set()
    for where, record in _records(bundle, "freshness"):
        source_id = _text(record, "source_id", where)
        _unique(seen, source_id, where)
        banners.append(
            {
                "source_id": source_id,
                "label": _text(record, "label", where, required=False) or source_id,
                "state": _choice(record, "state", where, FRESHNESS_STATES),
                "message": _text(record, "message", where),
            }
        )
    banners.sort(key=lambda b: (FRESHNESS_STATES.index(b["state"]), b["label"], b["source_id"]))
    return banners


def _badges(record: Mapping[str, Any], where: str) -> list[dict[str, str]]:
    badges = record.get("badges") or []
    if isinstance(badges, (str, bytes, Mapping)) or not isinstance(badges, Sequence):
        raise ValueError(f"{where}.badges: must be a list of badges")
    checked = []
    for index, badge in enumerate(badges):
        badge_where = f"{where}.badges[{index}]"
        if not isinstance(badge, Mapping):
            raise ValueError(f"{badge_where}: must be an object")
        checked.append({"kind": _text(badge, "kind", badge_where), "label": _text(badge, "label", badge_where)})
    return checked


def _meetings(bundle: Mapping[str, Any]) -> list[dict[str, Any]]:
    meetings, seen = [], set()
    for where, record in _records(bundle, "meetings"):
        meeting_id = _text(record, "meeting_id", where)
        _unique(seen, meeting_id, where)
        ics_url = _link(record, "ics_url", where)
        if ics_url is not None and not urlsplit(ics_url).path.lower().endswith(".ics"):
            raise ValueError(f"{where}.ics_url: must point to a .ics file")
        meetings.append(
            {
                "meeting_id": meeting_id,
                "level": _choice(record, "level", where, LEVELS),
                "body": _text(record, "body", where),
                "title": _text(record, "title", where),
                "start": _timestamp(record.get("start"), f"{where}.start"),
                "location": _text(record, "location", where, required=False),
                "ics_url": ics_url,
                "source_url": _link(record, "source_url", where),
                "badges": _badges(record, where),
            }
        )
    meetings.sort(key=lambda m: (m["start"], LEVELS.index(m["level"]), m["body"], m["meeting_id"]))
    return meetings


def _issues(bundle: Mapping[str, Any]) -> list[dict[str, Any]]:
    issues, seen = [], set()
    for where, record in _records(bundle, "issues"):
        issue_id = _text(record, "issue_id", where)
        _unique(seen, issue_id, where)
        level = record.get("level")
        issues.append(
            {
                "issue_id": issue_id,
                "title": _text(record, "title", where),
                "status": _choice(record, "status", where, _ISSUE_STATUSES),
                "level": None if level is None else _choice(record, "level", where, LEVELS),
                "body": _text(record, "body", where, required=False),
                "opened_on": _text(record, "opened_on", where, required=False),
                "closed_on": _text(record, "closed_on", where, required=False),
                "source_url": _link(record, "source_url", where),
            }
        )
    return issues


def _render_banner(banner: Mapping[str, str]) -> str:
    return (
        f'<li class="banner banner-{banner["state"]}" data-source="{_escape(banner["source_id"])}">'
        f'<strong>{_escape(banner["label"])}:</strong> {_escape(banner["message"])}</li>'
    )


def _render_meeting(meeting: Mapping[str, Any]) -> str:
    parts = [
        f'<li class="card" id="meeting-{_escape(meeting["meeting_id"])}">',
        f'<span class="level">{_escape(meeting["level"])}</span> ',
        f'<strong>{_escape(meeting["title"])}</strong>',
        f'<div class="meta">{_escape(meeting["body"])} &middot; {_time(meeting["start"])}',
    ]
    if meeting["location"]:
        parts.append(f' &middot; {_escape(meeting["location"])}')
    parts.append("</div>")
    if meeting["badges"]:
        parts.append(
            "<div>"
            + "".join(
                f'<span class="badge badge-{_escape(badge["kind"])}">{_escape(badge["label"])}</span>'
                for badge in meeting["badges"]
            )
            + "</div>"
        )
    links = []
    if meeting["ics_url"]:
        links.append(_anchor(meeting["ics_url"], "Add to calendar (.ics)"))
    if meeting["source_url"]:
        links.append(_anchor(meeting["source_url"], "Official notice"))
    if links:
        parts.append(f'<div class="meta">{" &middot; ".join(links)}</div>')
    parts.append("</li>")
    return "".join(parts)


def _render_issue(issue: Mapping[str, Any]) -> str:
    meta = []
    if issue["level"]:
        meta.append(f'<span class="level">{_escape(issue["level"])}</span>')
    if issue["body"]:
        meta.append(_escape(issue["body"]))
    if issue["opened_on"]:
        meta.append(f"Opened {_escape(issue['opened_on'])}")
    if issue["closed_on"]:
        meta.append(f"Closed {_escape(issue['closed_on'])}")
    if issue["source_url"]:
        meta.append(_anchor(issue["source_url"], "Source record"))
    meta_html = f'<div class="meta">{" &middot; ".join(meta)}</div>' if meta else ""
    return (
        f'<li class="card" id="issue-{_escape(issue["issue_id"])}">'
        f'<strong>{_escape(issue["title"])}</strong>{meta_html}</li>'
    )


def _section(section_id: str, heading: str, items: list[str], empty: str) -> str:
    body = "\n".join(items) if items else f'<li class="empty">{_escape(empty)}</li>'
    return f'<section id="{section_id}">\n<h2>{_escape(heading)}</h2>\n<ul>\n{body}\n</ul>\n</section>\n'


def render_resident_home_html(bundle: Mapping[str, Any]) -> str:
    """Render ``bundle`` as a standalone "My Civic Home" HTML document.

    Meetings are ordered by start, then level (local, county, state,
    federal), body and id; issues keep their input order within the open and
    historical sections; banners are ordered unavailable, stale, new postings,
    verified, then by label. Raises ``ValueError`` for a malformed bundle.
    """
    if not isinstance(bundle, Mapping):
        raise ValueError("bundle: must be an object")
    title = bundle.get("title", DEFAULT_TITLE)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    heading = _escape(" ".join(title.split()))
    generated_at = _timestamp(bundle.get("generated_at"), "generated_at")
    banners = _freshness(bundle)
    meetings = _meetings(bundle)
    issues = _issues(bundle)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">\n'
        f"<title>{heading}</title>\n"
        f"<style>{_STYLE}</style>\n"
        "</head>\n"
        "<body>\n"
        "<header>\n"
        f"<h1>{heading}</h1>\n"
        f'<p class="meta">Generated {_time(generated_at)}</p>\n'
        "</header>\n"
        "<main>\n"
        + _section(
            "freshness",
            "Source freshness",
            [_render_banner(banner) for banner in banners],
            "No source freshness records.",
        )
        + _section(
            "calendar",
            "My Calendar",
            [_render_meeting(meeting) for meeting in meetings],
            "No meetings on record.",
        )
        + _section(
            "open-issues",
            "Open issues",
            [_render_issue(issue) for issue in issues if issue["status"] == "open"],
            "No open issues on record.",
        )
        + _section(
            "historical-issues",
            "Historical issues",
            [_render_issue(issue) for issue in issues if issue["status"] == "closed"],
            "No historical issues on record.",
        )
        + "</main>\n"
        "</body>\n"
        "</html>\n"
    )
