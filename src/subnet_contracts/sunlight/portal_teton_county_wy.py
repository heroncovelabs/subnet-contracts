"""Static civic portal for Teton County and the Town of Jackson, Wyoming.

:func:`build_teton_county_portal` turns one snapshot of official meeting
records into a self-contained bundle covering four public bodies: the Teton
County Board of County Commissioners, the Jackson Town Council, the Town &
County Joint Information Meeting (JIM) and the Planning Commission. A snapshot
is a JSON object::

    {
        "generated_at": "2026-12-19T15:00:00Z",          # aware ISO timestamp
        "site_url": "https://sunlight.example.org/teton/",  # optional
        "meetings": [
            {
                "id": "bcc-2027-01-05",                    # letters, digits, ".", "_", "-"
                "body": "Board of County Commissioners",   # body label or key
                "title": "Regular Meeting",
                "start": "2027-01-05T09:00:00-07:00",      # aware ISO timestamp
                "location": "Teton County Administration Building",  # optional
                "status": "scheduled",                     # optional; or "cancelled"
                "source_url": "https://www.tetoncountywy.gov/...",
                "documents": [{"label": "Agenda", "url": "https://..."}],  # optional
            }
        ],
    }

Every source and document URL must be HTTPS on the body's official domain
(``tetoncountywy.gov`` or ``jacksonwy.gov``), so the portal only republishes
official civic records. The bundle holds:

* ``index.html``: upcoming and past meetings across all bodies, with links;
* ``<body-key>.html``: one page per body listing its meetings and documents;
* ``calendar.ics``: an iCalendar file with one timed event per meeting;
* ``feed.xml``: an Atom feed with one entry per meeting, newest start first.

No clock is read and pages carry no scripts or remote assets, so the same
snapshot always yields byte-identical files.
"""
from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from subnet_contracts.sunlight.ical_meeting_exporter import escape_text, fold_line

__all__ = ["BODY_LABELS", "build_teton_county_portal"]

GENERATOR_VERSION = "sunlight.teton-county-wy-portal.v1"
DEFAULT_SITE_URL = "https://sunlight.example.org/teton-county-wy/"

BCC = "board-of-county-commissioners"
TOWN_COUNCIL = "town-council"
JIM = "joint-information-meeting"
PLANNING = "planning-commission"

BODY_ORDER = (BCC, TOWN_COUNCIL, JIM, PLANNING)
BODY_LABELS = {
    BCC: "Teton County Board of County Commissioners",
    TOWN_COUNCIL: "Town of Jackson Town Council",
    JIM: "Town & County Joint Information Meeting",
    PLANNING: "Planning Commission",
}
_COUNTY_DOMAIN = "tetoncountywy.gov"
_TOWN_DOMAIN = "jacksonwy.gov"
_OFFICIAL_DOMAINS = {
    BCC: (_COUNTY_DOMAIN,),
    TOWN_COUNCIL: (_TOWN_DOMAIN,),
    JIM: (_COUNTY_DOMAIN, _TOWN_DOMAIN),
    PLANNING: (_COUNTY_DOMAIN, _TOWN_DOMAIN),
}
_ALIASES = {
    "bcc": BCC,
    "boardofcountycommissioners": BCC,
    "tetoncountyboardofcountycommissioners": BCC,
    "towncouncil": TOWN_COUNCIL,
    "jacksontowncouncil": TOWN_COUNCIL,
    "townofjacksontowncouncil": TOWN_COUNCIL,
    "jim": JIM,
    "jointinformationmeeting": JIM,
    "towncountyjointinformationmeeting": JIM,
    "planningcommission": PLANNING,
    "pc": PLANNING,
}
STATUSES = ("scheduled", "cancelled")

INDEX_FILE = "index.html"
ICS_FILE = "calendar.ics"
ATOM_FILE = "feed.xml"

_MEETING_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_SPACE = re.compile(r"\s+")
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:60rem;"
    "padding:0 1rem;color:#1a1a1a}"
    "table{border-collapse:collapse;width:100%}"
    "th,td{border:1px solid #ccc;padding:.3rem .5rem;text-align:left}"
    "th{background:#f2f2f2}.cancelled{text-decoration:line-through}"
)


@dataclass(frozen=True)
class _Document:
    label: str
    url: str


@dataclass(frozen=True)
class _Meeting:
    meeting_id: str
    body: str
    title: str
    start: datetime
    location: str
    status: str
    source_url: str
    documents: tuple[_Document, ...]

    @property
    def summary(self) -> str:
        prefix = "CANCELLED: " if self.status == "cancelled" else ""
        return f"{prefix}{BODY_LABELS[self.body]} - {self.title}"


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _timestamp(value: Any, label: str) -> datetime:
    try:
        moment = datetime.fromisoformat(_text(value, label))
    except ValueError as exc:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from exc
    if moment.tzinfo is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return moment


def _body(value: Any, label: str) -> str:
    key = re.sub(r"[^a-z]", "", _text(value, label).lower())
    if key not in _ALIASES:
        raise ValueError(f"{label}: unsupported body {value!r}")
    return _ALIASES[key]


def _official_url(value: Any, body: str, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    official = any(
        host == domain or host.endswith("." + domain) for domain in _OFFICIAL_DOMAINS[body]
    )
    if parts.scheme != "https" or parts.username or parts.password or not official:
        raise ValueError(f"{label}: must be an HTTPS URL on an official domain")
    return url


def _parse_meeting(raw: Any, index: int) -> _Meeting:
    label = f"meetings[{index}]"
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label}: must be a JSON object")
    meeting_id = _text(raw.get("id"), f"{label}.id")
    if not _MEETING_ID.match(meeting_id):
        raise ValueError(f"{label}.id: must use letters, digits, '.', '_' or '-'")
    body = _body(raw.get("body"), f"{label}.body")
    status = _text(raw.get("status", "scheduled"), f"{label}.status").lower()
    if status not in STATUSES:
        raise ValueError(f"{label}.status: must be one of {', '.join(STATUSES)}")
    location = raw.get("location")
    raw_documents = raw.get("documents", [])
    if not isinstance(raw_documents, list):
        raise ValueError(f"{label}.documents: must be a list")
    documents = []
    for doc_index, document in enumerate(raw_documents):
        doc_label = f"{label}.documents[{doc_index}]"
        if not isinstance(document, Mapping):
            raise ValueError(f"{doc_label}: must be a JSON object")
        documents.append(
            _Document(
                label=_text(document.get("label"), f"{doc_label}.label"),
                url=_official_url(document.get("url"), body, f"{doc_label}.url"),
            )
        )
    return _Meeting(
        meeting_id=meeting_id,
        body=body,
        title=_text(raw.get("title"), f"{label}.title"),
        start=_timestamp(raw.get("start"), f"{label}.start"),
        location="" if location is None else _text(location, f"{label}.location"),
        status=status,
        source_url=_official_url(raw.get("source_url"), body, f"{label}.source_url"),
        documents=tuple(documents),
    )


def _parse_meetings(raw_meetings: Any) -> list[_Meeting]:
    if not isinstance(raw_meetings, list):
        raise ValueError("meetings: must be a list")
    meetings: list[_Meeting] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_meetings):
        meeting = _parse_meeting(raw, index)
        if meeting.meeting_id in seen:
            raise ValueError(f"meetings[{index}].id: duplicate meeting ID {meeting.meeting_id!r}")
        seen.add(meeting.meeting_id)
        meetings.append(meeting)
    return sorted(
        meetings,
        key=lambda m: (m.start.astimezone(timezone.utc), BODY_ORDER.index(m.body), m.meeting_id),
    )


def _site_url(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("site_url: must be an http(s) URL")
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("site_url: must be an http(s) URL")
    return value.strip().rstrip("/") + "/"


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _utc_stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _page(title: str, body: list[str], generated_at: datetime) -> str:
    nav = " | ".join(
        [f'<a href="{INDEX_FILE}">Portal home</a>']
        + [f'<a href="{key}.html">{_esc(BODY_LABELS[key])}</a>' for key in BODY_ORDER]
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
        *body,
        f"<footer><p>Generated {_rfc3339(generated_at)} by {GENERATOR_VERSION} "
        "strictly from official Teton County and Town of Jackson records.</p></footer>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(lines)


def _meeting_table(meetings: list[_Meeting], *, show_body: bool) -> list[str]:
    if not meetings:
        return ["<p>None.</p>"]
    body_header = "<th>Body</th>" if show_body else ""
    rows = [
        "<table>",
        f"<thead><tr><th>Start</th>{body_header}<th>Meeting</th><th>Location</th>"
        "<th>Status</th><th>Official records</th></tr></thead>",
        "<tbody>",
    ]
    for meeting in meetings:
        links = [f'<a href="{_esc(meeting.source_url)}">Meeting page</a>'] + [
            f'<a href="{_esc(doc.url)}">{_esc(doc.label)}</a>' for doc in meeting.documents
        ]
        body_cell = (
            f'<td><a href="{meeting.body}.html">{_esc(BODY_LABELS[meeting.body])}</a></td>'
            if show_body
            else ""
        )
        rows.append(
            f'<tr id="meeting-{_esc(meeting.meeting_id)}" class="{meeting.status}">'
            f"<td>{_esc(meeting.start.isoformat())}</td>{body_cell}"
            f"<td>{_esc(meeting.title)}</td><td>{_esc(meeting.location)}</td>"
            f"<td>{meeting.status.capitalize()}</td><td>{' | '.join(links)}</td></tr>"
        )
    return rows + ["</tbody>", "</table>"]


def _split(meetings: list[_Meeting], generated_at: datetime) -> tuple[list[_Meeting], list[_Meeting]]:
    upcoming = [m for m in meetings if m.start >= generated_at]
    past = [m for m in reversed(meetings) if m.start < generated_at]
    return upcoming, past


def _render_index(meetings: list[_Meeting], generated_at: datetime) -> str:
    upcoming, past = _split(meetings, generated_at)
    body = [
        "<p>Public meetings of Teton County and the Town of Jackson, Wyoming, "
        "built only from official civic records.</p>",
        "<h2>Bodies</h2>",
        "<ul>",
        *(
            f'<li><a href="{key}.html">{_esc(BODY_LABELS[key])}</a>: '
            f"{sum(1 for m in meetings if m.body == key)} meetings</li>"
            for key in BODY_ORDER
        ),
        "</ul>",
        "<h2>Subscribe</h2>",
        "<ul>",
        f'<li><a href="{ICS_FILE}">Meeting calendar (iCalendar)</a></li>',
        f'<li><a href="{ATOM_FILE}">Meeting feed (Atom)</a></li>',
        "</ul>",
        "<h2>Upcoming meetings</h2>",
        *_meeting_table(upcoming, show_body=True),
        "<h2>Past meetings</h2>",
        *_meeting_table(past, show_body=True),
    ]
    return _page("Teton County & Town of Jackson Civic Portal", body, generated_at)


def _render_body_page(key: str, meetings: list[_Meeting], generated_at: datetime) -> str:
    upcoming, past = _split([m for m in meetings if m.body == key], generated_at)
    body = [
        "<h2>Upcoming meetings</h2>",
        *_meeting_table(upcoming, show_body=False),
        "<h2>Past meetings</h2>",
        *_meeting_table(past, show_body=False),
    ]
    return _page(BODY_LABELS[key], body, generated_at)


def _render_ics(meetings: list[_Meeting], generated_at: datetime) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Sunlight//{GENERATOR_VERSION}//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Teton County & Town of Jackson Meetings",
    ]
    for meeting in meetings:
        digest = hashlib.sha256(meeting.meeting_id.encode("utf-8")).hexdigest()
        description = "\n".join(
            [f"Official record: {meeting.source_url}"]
            + [f"{doc.label}: {doc.url}" for doc in meeting.documents]
        )
        lines += [
            "BEGIN:VEVENT",
            f"UID:teton-county-wy-{digest[:16]}@sunlight",
            f"DTSTAMP:{_utc_stamp(generated_at)}",
            f"DTSTART:{_utc_stamp(meeting.start)}",
            f"SUMMARY:{escape_text(meeting.summary)}",
            f"DESCRIPTION:{escape_text(description)}",
        ]
        if meeting.location:
            lines.append(f"LOCATION:{escape_text(meeting.location)}")
        lines += [
            f"URL:{meeting.source_url}",
            f"STATUS:{'CANCELLED' if meeting.status == 'cancelled' else 'CONFIRMED'}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "".join(folded + "\r\n" for line in lines for folded in fold_line(line))


def _xml(value: str) -> str:
    return html.escape(value, quote=True)


def _render_atom(meetings: list[_Meeting], site_url: str, generated_at: datetime) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "<title>Teton County &amp; Town of Jackson Meetings</title>",
        f"<id>{_xml(site_url + ATOM_FILE)}</id>",
        f'<link rel="self" href="{_xml(site_url + ATOM_FILE)}"/>',
        f'<link rel="alternate" type="text/html" href="{_xml(site_url + INDEX_FILE)}"/>',
        f"<updated>{_rfc3339(generated_at)}</updated>",
        "<author><name>Sunlight</name></author>",
        f"<generator>{GENERATOR_VERSION}</generator>",
    ]
    for meeting in reversed(meetings):
        content = f"{meeting.start.isoformat()} ({meeting.status})"
        if meeting.location:
            content += f" at {meeting.location}"
        lines += [
            "<entry>",
            f"<title>{_xml(meeting.summary)}</title>",
            f"<id>{_xml(site_url + meeting.body + '.html#meeting-' + meeting.meeting_id)}</id>",
            f'<link rel="alternate" href="{_xml(meeting.source_url)}"/>',
            *(
                f'<link rel="related" title="{_xml(doc.label)}" href="{_xml(doc.url)}"/>'
                for doc in meeting.documents
            ),
            f"<updated>{_rfc3339(generated_at)}</updated>",
            f'<category term="{meeting.body}" label="{_xml(BODY_LABELS[meeting.body])}"/>',
            f"<summary>{_xml(content)}</summary>",
            "</entry>",
        ]
    lines += ["</feed>", ""]
    return "\n".join(lines)


def build_teton_county_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the portal as a mapping of relative file path to file text.

    Raises ``ValueError`` for a malformed snapshot: missing or naive
    timestamps, unknown bodies or statuses, duplicate meeting IDs, URLs that
    are not HTTPS on the body's official domain, or a non-http(s) ``site_url``.
    """
    if not isinstance(snapshot, Mapping):
        raise ValueError("snapshot: must be a JSON object")
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    site_url = _site_url(snapshot.get("site_url", DEFAULT_SITE_URL))
    meetings = _parse_meetings(snapshot.get("meetings", []))
    files = {INDEX_FILE: _render_index(meetings, generated_at)}
    for key in BODY_ORDER:
        files[f"{key}.html"] = _render_body_page(key, meetings, generated_at)
    files[ICS_FILE] = _render_ics(meetings, generated_at)
    files[ATOM_FILE] = _render_atom(meetings, site_url, generated_at)
    return files
