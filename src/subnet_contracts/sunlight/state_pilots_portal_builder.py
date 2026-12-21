"""Unified static HTML portal for the locked state-legislature pilots.

:func:`build_state_pilots_portal` renders one self-contained HTML document
with a section for each pilot state in :data:`PILOT_STATES` (NY, SC, FL, WY),
always in that order and always all four, even when a state has no data.
Each section lists:

- the legislative calendar: events dated on or after the as-of date,
  soonest first;
- open bills and historical (closed) bills, most recent status date first,
  bills without a status date last;
- official legislature links: the built-in :data:`OFFICIAL_LINKS` followed
  by any extra links supplied for that state.

Input is a mapping from state code to ``{"calendar": [...], "bills": [...],
"links": [...]}``; every key is optional. Calendar events need ``date`` and
``title`` and may carry ``chamber`` and ``url``. Bills need ``bill_id``,
``title`` and a boolean ``open`` and may carry ``status``, ``status_date``
and ``url``. Links need ``label`` and ``url``. Every URL must be ``https``.

The page has no scripts or remote assets, every value is HTML-escaped, and
identical inputs yield byte-identical output.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from subnet_contracts.sunlight.state_leg_fetcher import PILOT_STATES

__all__ = [
    "DEFAULT_TITLE",
    "OFFICIAL_LINKS",
    "PILOT_STATES",
    "STATE_NAMES",
    "build_state_pilots_portal",
]

DEFAULT_TITLE = "State Legislature Pilots"

STATE_NAMES: Mapping[str, str] = {
    "NY": "New York",
    "SC": "South Carolina",
    "FL": "Florida",
    "WY": "Wyoming",
}

OFFICIAL_LINKS: Mapping[str, tuple[tuple[str, str], ...]] = {
    "NY": (
        ("New York State Senate", "https://www.nysenate.gov"),
        ("New York State Assembly", "https://nyassembly.gov"),
        ("Open Legislation API", "https://legislation.nysenate.gov"),
    ),
    "SC": (("South Carolina Legislature", "https://www.scstatehouse.gov"),),
    "FL": (
        ("Florida Senate", "https://www.flsenate.gov"),
        ("Florida House of Representatives", "https://www.myfloridahouse.gov"),
    ),
    "WY": (("Wyoming Legislature", "https://wyoleg.gov"),),
}

_SECTIONS = ("calendar", "bills", "links")

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

_STYLE = """
body{margin:0 auto;max-width:72rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
h1{font-size:1.5rem;margin:0 0 .5rem}
h2{font-size:1.3rem;margin:2rem 0 .5rem;border-bottom:1px solid #ccc}
h3{font-size:1.1rem;margin:1rem 0 .25rem}
a{color:#1f4e79}
table{border-collapse:collapse;width:100%;font-size:.95rem}
th,td{border:1px solid #ccc;padding:.35rem .5rem;text-align:left;vertical-align:top}
"""


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _text(value: Any, label: str, required: bool = True) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f"{label}: is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    return " ".join(value.split())


def _date(value: Any, label: str, required: bool = True) -> str | None:
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value, label, required)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise ValueError(f"{label}: must be an ISO date") from None


def _url(value: Any, label: str, required: bool = True) -> str | None:
    text = _text(value, label, required)
    if text is None:
        return None
    parts = urlsplit(text)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError(f"{label}: must be an https URL")
    return text


def _records(value: Any, label: str) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list of objects")
    records = list(value)
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"{label}[{index}]: must be an object")
    return records


def _as_of(value: datetime | date | str) -> str:
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("as_of: datetime must include a UTC offset")
        value = value.astimezone(timezone.utc)
    return _date(value, "as_of")


def _calendar(raw: Any, label: str, as_of: str) -> list[dict[str, Any]]:
    events = []
    for index, record in enumerate(_records(raw, label)):
        where = f"{label}[{index}]"
        event = {
            "date": _date(record.get("date"), f"{where}.date"),
            "title": _text(record.get("title"), f"{where}.title"),
            "chamber": _text(record.get("chamber"), f"{where}.chamber", required=False),
            "url": _url(record.get("url"), f"{where}.url", required=False),
        }
        if event["date"] >= as_of:
            events.append(event)
    events.sort(key=lambda e: (e["date"], e["chamber"] or "", e["title"], e["url"] or ""))
    return events


def _bills(raw: Any, label: str) -> list[dict[str, Any]]:
    bills = []
    seen: set[str] = set()
    for index, record in enumerate(_records(raw, label)):
        where = f"{label}[{index}]"
        bill_id = _text(record.get("bill_id"), f"{where}.bill_id")
        if bill_id in seen:
            raise ValueError(f"{where}: duplicate bill {bill_id}")
        seen.add(bill_id)
        is_open = record.get("open")
        if not isinstance(is_open, bool):
            raise ValueError(f"{where}.open: must be a boolean")
        bills.append({
            "bill_id": bill_id,
            "title": _text(record.get("title"), f"{where}.title"),
            "open": is_open,
            "status": _text(record.get("status"), f"{where}.status", required=False),
            "status_date": _date(record.get("status_date"), f"{where}.status_date", required=False),
            "url": _url(record.get("url"), f"{where}.url", required=False),
        })
    # Most recent status date first; undated bills last; ties by bill ID.
    bills.sort(key=lambda b: b["bill_id"])
    bills.sort(key=lambda b: b["status_date"] or "", reverse=True)
    return bills


def _links(state: str, raw: Any, label: str) -> list[tuple[str, str]]:
    links = list(OFFICIAL_LINKS[state])
    for index, record in enumerate(_records(raw, label)):
        where = f"{label}[{index}]"
        link = (_text(record.get("label"), f"{where}.label"), _url(record.get("url"), f"{where}.url"))
        if link not in links:
            links.append(link)
    return links


def _state_data(state: str, raw: Any, as_of: str) -> dict[str, Any]:
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError(f"pilots[{state}]: must be an object")
    unknown = sorted(str(key) for key in raw if key not in _SECTIONS)
    if unknown:
        raise ValueError(f"pilots[{state}]: unknown keys {', '.join(unknown)}")
    bills = _bills(raw.get("bills"), f"pilots[{state}].bills")
    return {
        "calendar": _calendar(raw.get("calendar"), f"pilots[{state}].calendar", as_of),
        "open_bills": [bill for bill in bills if bill["open"]],
        "historical_bills": [bill for bill in bills if not bill["open"]],
        "links": _links(state, raw.get("links"), f"pilots[{state}].links"),
    }


def _link_or_text(text: str, url: str | None) -> str:
    if url is None:
        return _escape(text)
    return f'<a href="{_escape(url)}" rel="noopener">{_escape(text)}</a>'


def _table(headers: tuple[str, ...], rows: list[str], empty: str) -> str:
    if not rows:
        rows = [f'<tr><td colspan="{len(headers)}">{_escape(empty)}</td></tr>']
    head = "".join(f'<th scope="col">{_escape(header)}</th>' for header in headers)
    body = "\n".join(rows)
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>\n"


def _calendar_table(events: list[dict[str, Any]]) -> str:
    rows = [
        "<tr>"
        f'<td><time datetime="{event["date"]}">{event["date"]}</time></td>'
        f"<td>{_escape(event['chamber'] or '')}</td>"
        f"<td>{_link_or_text(event['title'], event['url'])}</td>"
        "</tr>"
        for event in events
    ]
    return _table(("Date", "Chamber", "Event"), rows, "No upcoming calendar events.")


def _bill_table(bills: list[dict[str, Any]], empty: str) -> str:
    rows = []
    for bill in bills:
        status_date = bill["status_date"]
        when = f'<time datetime="{status_date}">{status_date}</time>' if status_date else ""
        rows.append(
            "<tr>"
            f"<td>{_link_or_text(bill['bill_id'], bill['url'])}</td>"
            f"<td>{_escape(bill['title'])}</td>"
            f"<td>{_escape(bill['status'] or '')}</td>"
            f"<td>{when}</td>"
            "</tr>"
        )
    return _table(("Bill", "Title", "Status", "Status date"), rows, empty)


def _state_section(state: str, data: Mapping[str, Any]) -> str:
    links = "\n".join(
        f'<li><a href="{_escape(url)}" rel="noopener">{_escape(label)}</a></li>'
        for label, url in data["links"]
    )
    return (
        f'<section id="state-{state.lower()}">\n'
        f"<h2>{_escape(STATE_NAMES[state])} ({state})</h2>\n"
        "<h3>Legislative calendar</h3>\n"
        f"{_calendar_table(data['calendar'])}"
        "<h3>Open bills</h3>\n"
        f"{_bill_table(data['open_bills'], 'No open bills.')}"
        "<h3>Historical bills</h3>\n"
        f"{_bill_table(data['historical_bills'], 'No historical bills.')}"
        "<h3>Official links</h3>\n"
        f"<ul>\n{links}\n</ul>\n"
        "</section>\n"
    )


def build_state_pilots_portal(
    pilots: Mapping[str, Mapping[str, Any]],
    as_of: datetime | date | str,
    *,
    title: str = DEFAULT_TITLE,
) -> str:
    """Render the four pilot states as one standalone HTML portal page.

    ``pilots`` maps state codes (case-insensitive) to their calendar, bill
    and link records; states may be omitted. ``as_of`` is the date calendar
    events are filtered against; datetimes must carry a UTC offset. Raises
    ``ValueError`` for non-pilot or repeated state codes, malformed records,
    non-https URLs, duplicate bill IDs within a state, or an empty ``title``.
    """
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    if not isinstance(pilots, Mapping):
        raise ValueError("pilots: must be an object keyed by state code")
    reference = _as_of(as_of)
    by_state: dict[str, Any] = {}
    for key, raw in pilots.items():
        state = key.strip().upper() if isinstance(key, str) else key
        if state not in PILOT_STATES:
            raise ValueError(f"pilots: {key!r} is not a pilot state")
        if state in by_state:
            raise ValueError(f"pilots: state {state} given more than once")
        by_state[state] = raw
    sections = "".join(
        _state_section(state, _state_data(state, by_state.get(state), reference))
        for state in PILOT_STATES
    )
    nav = "\n".join(
        f'<li><a href="#state-{state.lower()}">{_escape(STATE_NAMES[state])}</a></li>'
        for state in PILOT_STATES
    )
    heading = _escape(" ".join(title.split()))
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
        f"<h1>{heading}</h1>\n"
        f'<p>As of <time datetime="{reference}">{reference}</time></p>\n'
        f'<nav aria-label="Pilot states">\n<ul>\n{nav}\n</ul>\n</nav>\n'
        f"<main>\n{sections}</main>\n"
        "</body>\n"
        "</html>\n"
    )
