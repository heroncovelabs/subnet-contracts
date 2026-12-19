"""Static civic portal for the New York City Council on the Upper West Side.

:func:`build_nyc_council_uws_portal` turns a Legistar *snapshot* into three
self-contained files, returned as a mapping of file name to text:

``index.html``
    Committee hearings, introductions and recorded votes, each linked to its
    official record. Inline CSS only; no scripts or remote assets.
``calendar.ics``
    An RFC 5545 calendar with one event per committee hearing.
``feed.atom``
    An RFC 4287 Atom feed of every hearing, introduction and vote.

A snapshot is a mapping::

    generated_at   ISO 8601 timestamp with a UTC offset
    site_url       optional absolute http(s) URL (default DEFAULT_SITE_URL)
    introductions  list of {"file_number", "title", "introduced_on",
                            "sponsors"?, "committee"?, "status"?,
                            "districts"?, "url"}
    hearings       list of {"id", "committee", "start", "end"?, "location"?,
                            "matters"?, "districts"?, "url"}
    votes          list of {"id", "file_number", "date", "body", "action",
                            "result", "tally", "url"}

``file_number`` is a Legistar introduction number such as ``Int 0123-2026``.
``districts`` lists the Council districts a record concerns; an empty or
missing list marks a citywide record. Only District 6 and citywide records are
published, and votes are published only for introductions that are. ``tally``
maps any of :data:`VOTE_POSITIONS` to a list of member names.

The portal is built strictly from official records: every ``url`` must be an
HTTPS link on a NYC Council host (:data:`OFFICIAL_HOSTS`), and the portal adds
no commentary of its own. Unknown keys are ignored. No clock is read, so the
same snapshot always yields byte-identical files. Only the standard library is
used.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from datetime import date, datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = [
    "ATOM_FILE",
    "DEFAULT_SITE_URL",
    "DISTRICT",
    "ICS_FILE",
    "INDEX_FILE",
    "OFFICIAL_HOSTS",
    "VOTE_POSITIONS",
    "build_nyc_council_uws_portal",
]

INDEX_FILE = "index.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.atom"
DEFAULT_SITE_URL = "https://sunlight.example.org/nyc-council-uws/"
DISTRICT = 6
OFFICIAL_HOSTS = frozenset({"legistar.council.nyc.gov", "council.nyc.gov", "www.council.nyc.gov"})
VOTE_POSITIONS = ("affirmative", "negative", "abstain", "absent")
_POSITION_LABELS = {
    "affirmative": "Affirmative",
    "negative": "Negative",
    "abstain": "Abstain",
    "absent": "Absent",
}
_TITLE = "NYC Council: Upper West Side (District 6)"

_FILE_NUMBER = re.compile(r"^Int \d{4}-\d{4}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_ICS_LINE_OCTETS = 75

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left;vertical-align:top}"
    "th{background:#f2f2f2}"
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


def _slug(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SLUG.match(value):
        raise ValueError(f"{field}: must be a lowercase slug")
    return value


def _file_number(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _FILE_NUMBER.match(value):
        raise ValueError(f"{field}: must be a Legistar introduction number like 'Int 0123-2026'")
    return value


def _http_url(value: Any, field: str) -> str:
    if not isinstance(value, str) or _CONTROL.search(value) or " " in value:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    return value


def _official_url(value: Any, field: str) -> str:
    url = _http_url(value, field)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in OFFICIAL_HOSTS:
        raise ValueError(f"{field}: must be an https link to an official NYC Council record")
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
    return moment.astimezone(timezone.utc)


def _date(value: Any, field: str) -> date:
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be an ISO 8601 date string")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field}: must be an ISO 8601 date (YYYY-MM-DD)") from None


def _list(value: Any, field: str, *, required: bool = True) -> list[Any]:
    if value is None and not required:
        return []
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{field}: must be a list")
    return list(value)


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field}: must be a mapping")
    return value


def _names(value: Any, field: str) -> tuple[str, ...]:
    return tuple(_text(item, f"{field}[{index}]") for index, item in enumerate(_list(value, field, required=False)))


def _in_scope(value: Any, field: str) -> bool:
    """True when a record concerns District 6 or is citywide (no districts)."""
    districts = _list(value, field, required=False)
    for index, district in enumerate(districts):
        if isinstance(district, bool) or not isinstance(district, int) or not 1 <= district <= 51:
            raise ValueError(f"{field}[{index}]: must be a Council district number from 1 to 51")
    return not districts or DISTRICT in districts


def _scope_label(districts: Any) -> str:
    return "Citywide" if not districts else f"District {DISTRICT}"


def _introductions(raw: Any) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for index, item in enumerate(_list(raw, "introductions", required=False)):
        field = f"introductions[{index}]"
        item = _mapping(item, field)
        number = _file_number(item.get("file_number"), f"{field}.file_number")
        if number in seen:
            raise ValueError(f"{field}.file_number: duplicate introduction {number!r}")
        seen.add(number)
        record = {
            "file_number": number,
            "anchor": number.lower().replace(" ", "-"),
            "title": _text(item.get("title"), f"{field}.title"),
            "introduced_on": _date(item.get("introduced_on"), f"{field}.introduced_on"),
            "sponsors": _names(item.get("sponsors"), f"{field}.sponsors"),
            "committee": _text(item.get("committee"), f"{field}.committee", required=False),
            "status": _text(item.get("status"), f"{field}.status", required=False),
            "scope": _scope_label(item.get("districts")),
            "url": _official_url(item.get("url"), f"{field}.url"),
        }
        if _in_scope(item.get("districts"), f"{field}.districts"):
            result[number] = record
    return result


def _hearings(raw: Any) -> list[dict[str, Any]]:
    hearings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(_list(raw, "hearings", required=False)):
        field = f"hearings[{index}]"
        item = _mapping(item, field)
        hearing_id = _slug(item.get("id"), f"{field}.id")
        if hearing_id in seen:
            raise ValueError(f"{field}.id: duplicate hearing {hearing_id!r}")
        seen.add(hearing_id)
        start = _timestamp(item.get("start"), f"{field}.start")
        end = _timestamp(item.get("end"), f"{field}.end", required=False)
        if end is not None and end < start:
            raise ValueError(f"{field}.end: must not precede start")
        matters = _list(item.get("matters"), f"{field}.matters", required=False)
        record = {
            "id": hearing_id,
            "anchor": f"hearing-{hearing_id}",
            "committee": _text(item.get("committee"), f"{field}.committee"),
            "start": start,
            "end": end,
            "location": _text(item.get("location"), f"{field}.location", required=False),
            "matters": tuple(
                _file_number(number, f"{field}.matters[{position}]")
                for position, number in enumerate(matters)
            ),
            "scope": _scope_label(item.get("districts")),
            "url": _official_url(item.get("url"), f"{field}.url"),
        }
        if _in_scope(item.get("districts"), f"{field}.districts"):
            hearings.append(record)
    hearings.sort(key=lambda hearing: (hearing["start"], hearing["id"]))
    return hearings


def _tally(raw: Any, field: str) -> dict[str, tuple[str, ...]]:
    raw = _mapping(raw, field)
    unknown = sorted(set(raw) - set(VOTE_POSITIONS))
    if unknown:
        raise ValueError(f"{field}: unknown position {unknown[0]!r}")
    tally = {position: _names(raw.get(position), f"{field}.{position}") for position in VOTE_POSITIONS}
    seen: set[str] = set()
    for position in VOTE_POSITIONS:
        for name in tally[position]:
            if name in seen:
                raise ValueError(f"{field}.{position}: member {name!r} recorded more than once")
            seen.add(name)
    return tally


def _votes(raw: Any, introductions: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    votes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(_list(raw, "votes", required=False)):
        field = f"votes[{index}]"
        item = _mapping(item, field)
        vote_id = _slug(item.get("id"), f"{field}.id")
        if vote_id in seen:
            raise ValueError(f"{field}.id: duplicate vote {vote_id!r}")
        seen.add(vote_id)
        record = {
            "id": vote_id,
            "anchor": f"vote-{vote_id}",
            "file_number": _file_number(item.get("file_number"), f"{field}.file_number"),
            "date": _date(item.get("date"), f"{field}.date"),
            "body": _text(item.get("body"), f"{field}.body"),
            "action": _text(item.get("action"), f"{field}.action"),
            "result": _text(item.get("result"), f"{field}.result"),
            "tally": _tally(item.get("tally"), f"{field}.tally"),
            "url": _official_url(item.get("url"), f"{field}.url"),
        }
        if record["file_number"] in introductions:
            votes.append(record)
    votes.sort(key=lambda vote: (vote["date"], vote["id"]), reverse=True)
    return votes


# --------------------------------------------------------------------------
# Formatting


def _e(value: str) -> str:
    return html.escape(value, quote=True)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _human_time(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _counts(vote: Mapping[str, Any]) -> str:
    return ", ".join(
        f"{_POSITION_LABELS[position]} {len(vote['tally'][position])}" for position in VOTE_POSITIONS
    )


def _matter_link(number: str, introductions: Mapping[str, Mapping[str, Any]]) -> str:
    if number in introductions:
        return f'<a href="#{introductions[number]["anchor"]}">{_e(number)}</a>'
    return _e(number)


def _source(url: str) -> str:
    return f'<a href="{_e(url)}" rel="noopener noreferrer">Official record</a>'


# --------------------------------------------------------------------------
# HTML


def _hearing_rows(hearings: list[Mapping[str, Any]], introductions: Mapping[str, Mapping[str, Any]]) -> list[str]:
    if not hearings:
        return ["<p>No committee hearings in this snapshot.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>When</th><th>Committee</th><th>Scope</th><th>Location</th>"
        "<th>Matters</th><th>Source</th></tr></thead>",
        "<tbody>",
    ]
    for hearing in hearings:
        when = f'<time datetime="{_iso(hearing["start"])}">{_human_time(hearing["start"])}</time>'
        if hearing["end"]:
            when += f' to <time datetime="{_iso(hearing["end"])}">{_human_time(hearing["end"])}</time>'
        matters = ", ".join(_matter_link(number, introductions) for number in hearing["matters"])
        rows.append(
            f'<tr id="{hearing["anchor"]}"><td>{when}</td><td>{_e(hearing["committee"])}</td>'
            f'<td>{hearing["scope"]}</td><td>{_e(hearing["location"] or "")}</td>'
            f'<td>{matters}</td><td>{_source(hearing["url"])}</td></tr>'
        )
    return rows + ["</tbody>", "</table>"]


def _introduction_rows(introductions: list[Mapping[str, Any]]) -> list[str]:
    if not introductions:
        return ["<p>No introductions in this snapshot.</p>"]
    rows = [
        "<table>",
        "<thead><tr><th>File</th><th>Introduced</th><th>Title</th><th>Sponsors</th>"
        "<th>Committee</th><th>Status</th><th>Scope</th><th>Source</th></tr></thead>",
        "<tbody>",
    ]
    for intro in introductions:
        rows.append(
            f'<tr id="{intro["anchor"]}"><td>{_e(intro["file_number"])}</td>'
            f'<td>{intro["introduced_on"].isoformat()}</td><td>{_e(intro["title"])}</td>'
            f'<td>{_e(", ".join(intro["sponsors"]))}</td><td>{_e(intro["committee"] or "")}</td>'
            f'<td>{_e(intro["status"] or "")}</td><td>{intro["scope"]}</td>'
            f'<td>{_source(intro["url"])}</td></tr>'
        )
    return rows + ["</tbody>", "</table>"]


def _vote_blocks(votes: list[Mapping[str, Any]], introductions: Mapping[str, Mapping[str, Any]]) -> list[str]:
    if not votes:
        return ["<p>No recorded votes in this snapshot.</p>"]
    blocks = []
    for vote in votes:
        blocks += [
            f'<article id="{vote["anchor"]}">',
            f'<h3>{_matter_link(vote["file_number"], introductions)}: {_e(vote["action"])} '
            f'({_e(vote["result"])})</h3>',
            f'<p>{_e(vote["body"])}, {vote["date"].isoformat()}. {_counts(vote)}. {_source(vote["url"])}</p>',
            "<ul>",
        ]
        for position in VOTE_POSITIONS:
            names = ", ".join(vote["tally"][position]) or "None"
            blocks.append(f"<li>{_POSITION_LABELS[position]}: {_e(names)}</li>")
        blocks += ["</ul>", "</article>"]
    return blocks


def _render_html(
    generated_at: datetime,
    introductions: Mapping[str, Mapping[str, Any]],
    hearings: list[Mapping[str, Any]],
    votes: list[Mapping[str, Any]],
) -> str:
    ordered = sorted(introductions.values(), key=lambda intro: (intro["introduced_on"], intro["file_number"]),
                     reverse=True)
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_e(_TITLE)}</title>",
        f'<link rel="alternate" type="application/atom+xml" href="{ATOM_FILE}" title="{_e(_TITLE)}">',
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        f"<h1>{_e(_TITLE)}</h1>",
        f"<p>Legistar introductions, committee hearings and recorded votes for Council District {DISTRICT} "
        "and citywide matters, each linked to its official record.</p>",
        f'<p>Subscribe: <a href="{ATOM_FILE}">Atom feed</a> &middot; '
        f'<a href="{ICS_FILE}">Hearing calendar (iCalendar)</a></p>',
        "<h2>Committee hearings</h2>",
        *_hearing_rows(hearings, introductions),
        "<h2>Introductions</h2>",
        *_introduction_rows(ordered),
        "<h2>Recorded votes</h2>",
        *_vote_blocks(votes, introductions),
        f'<footer><p>Generated <time datetime="{_iso(generated_at)}">{_human_time(generated_at)}</time>. '
        "Always consult the official record for the authoritative text.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# iCalendar


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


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


def _render_ics(site_url: str, generated_at: datetime, hearings: list[Mapping[str, Any]]) -> str:
    host = urlsplit(site_url).hostname
    content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight//NYC Council UWS Portal//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(_TITLE)} hearings",
    ]
    for hearing in hearings:
        description = f"{hearing['scope']} hearing."
        if hearing["matters"]:
            description += f" Matters: {', '.join(hearing['matters'])}."
        content += [
            "BEGIN:VEVENT",
            f"UID:{hearing['id']}@{host}",
            f"DTSTAMP:{_ics_time(generated_at)}",
            f"DTSTART:{_ics_time(hearing['start'])}",
        ]
        if hearing["end"]:
            content.append(f"DTEND:{_ics_time(hearing['end'])}")
        content.append(f"SUMMARY:{_ics_text(hearing['committee'])} hearing")
        if hearing["location"]:
            content.append(f"LOCATION:{_ics_text(hearing['location'])}")
        content += [
            f"DESCRIPTION:{_ics_text(description)}",
            f"URL:{hearing['url']}",
            "END:VEVENT",
        ]
    content.append("END:VCALENDAR")
    return "".join(part + "\r\n" for line in content for part in _fold(line))


# --------------------------------------------------------------------------
# Atom


def _feed_entries(
    introductions: Mapping[str, Mapping[str, Any]],
    hearings: list[Mapping[str, Any]],
    votes: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    entries = []
    for intro in introductions.values():
        entries.append({
            "anchor": intro["anchor"],
            "category": "introduction",
            "title": f"{intro['file_number']}: {intro['title']}",
            "updated": _midnight(intro["introduced_on"]),
            "summary": f"{intro['scope']} introduction. Sponsors: {', '.join(intro['sponsors']) or 'none listed'}.",
            "url": intro["url"],
        })
    for hearing in hearings:
        entries.append({
            "anchor": hearing["anchor"],
            "category": "hearing",
            "title": f"{hearing['committee']} hearing",
            "updated": hearing["start"],
            "summary": f"{hearing['scope']} hearing on {_human_time(hearing['start'])}.",
            "url": hearing["url"],
        })
    for vote in votes:
        entries.append({
            "anchor": vote["anchor"],
            "category": "vote",
            "title": f"{vote['file_number']}: {vote['action']} ({vote['result']})",
            "updated": _midnight(vote["date"]),
            "summary": f"{vote['body']}. {_counts(vote)}.",
            "url": vote["url"],
        })
    entries.sort(key=lambda entry: entry["anchor"])
    entries.sort(key=lambda entry: entry["updated"], reverse=True)
    return entries


def _render_atom(site_url: str, generated_at: datetime, entries: list[Mapping[str, Any]]) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{_e(_TITLE)}</title>",
        f"<id>{_e(site_url)}</id>",
        f'<link rel="alternate" type="text/html" href="{_e(site_url)}{INDEX_FILE}"/>',
        f'<link rel="self" type="application/atom+xml" href="{_e(site_url)}{ATOM_FILE}"/>',
        f"<updated>{_iso(generated_at)}</updated>",
        f"<author><name>{_e(_TITLE)}</name></author>",
    ]
    for entry in entries:
        page = f"{site_url}{INDEX_FILE}#{entry['anchor']}"
        lines += [
            "<entry>",
            f"<title>{_e(entry['title'])}</title>",
            f"<id>{_e(page)}</id>",
            f'<link rel="alternate" type="text/html" href="{_e(page)}"/>',
            f'<link rel="related" href="{_e(entry["url"])}" title="Official record"/>',
            f"<updated>{_iso(entry['updated'])}</updated>",
            f'<category term="{entry["category"]}"/>',
            f"<summary>{_e(entry['summary'])}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry point


def build_nyc_council_uws_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal for ``snapshot`` as a mapping of file name to text.

    Records outside District 6 that are not citywide, and votes on
    introductions that are not published, are left out. Raises
    :class:`TypeError` or :class:`ValueError` for an invalid snapshot,
    including any ``url`` that is not an official NYC Council record.
    """
    snapshot = _mapping(snapshot, "snapshot")
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    site_url = _http_url(snapshot.get("site_url", DEFAULT_SITE_URL), "site_url")
    if not site_url.endswith("/"):
        site_url += "/"
    introductions = _introductions(snapshot.get("introductions"))
    hearings = _hearings(snapshot.get("hearings"))
    votes = _votes(snapshot.get("votes"), introductions)
    return {
        INDEX_FILE: _render_html(generated_at, introductions, hearings, votes),
        ICS_FILE: _render_ics(site_url, generated_at, hearings),
        ATOM_FILE: _render_atom(site_url, generated_at, _feed_entries(introductions, hearings, votes)),
    }
