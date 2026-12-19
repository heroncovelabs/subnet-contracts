"""Static civic portal for the Florida Legislature and Administrative Register.

:func:`build_florida_state_portal` renders a *snapshot* into three files and
returns them as a ``{filename: text}`` mapping (keys in :data:`OUTPUT_FILES`):

``index.html``
    Committee schedules, bill status timelines, recorded votes and rule
    comment deadlines, every item citing its official source.
``calendar.ics``
    An RFC 5545 calendar with one timed event per committee meeting and one
    all-day event per rule comment deadline.
``feed.atom``
    An RFC 4287 Atom feed with one entry per meeting, bill action, recorded
    vote and rule notice, newest first.

A snapshot is a mapping::

    base_url            absolute http(s) URL where the portal is published
    generated_at        ISO 8601 timestamp with a UTC offset
    title               optional non-empty string (default DEFAULT_TITLE)
    committee_meetings  list of {"id", "chamber", "committee", "start", "end"?,
                                 "location"?, "bill_ids"?, "source_url"}
    bills               list of {"id", "number", "title", "chamber",
                                 "source_url", "actions"?}
                        where actions is a list of {"date", "action",
                                                    "source_url"?}
    votes               list of {"id", "bill_id"?, "chamber", "date", "motion",
                                 "yeas", "nays", "not_voting"?, "result",
                                 "source_url"}
    rules               list of {"id", "rule_number", "agency", "title",
                                 "notice_date", "comment_deadline",
                                 "source_url"}

Every list is optional. ``chamber`` is one of :data:`CHAMBERS`; ids are
lowercase slugs; ``start``/``end`` are ISO 8601 timestamps with an offset and
other dates are ``YYYY-MM-DD``. Bill references must name a bill in the
snapshot. Source URLs must be HTTPS on one of :data:`OFFICIAL_DOMAINS`.

The portal states only what the snapshot records: dates, actions, vote tallies
and results as published, with no commentary. Unknown keys are ignored, so
labels such as party affiliation never reach the output. No clock is read and
no remote asset or script is referenced, so identical snapshots yield
identical files. Only the standard library is used.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = [
    "CHAMBERS",
    "DEFAULT_TITLE",
    "OFFICIAL_DOMAINS",
    "OUTPUT_FILES",
    "build_florida_state_portal",
]

DEFAULT_TITLE = "Florida Legislature & Administrative Register"
OUTPUT_FILES = ("index.html", "calendar.ics", "feed.atom")
CHAMBERS = ("senate", "house", "joint")
CHAMBER_LABELS = {"senate": "Senate", "house": "House", "joint": "Joint"}
OFFICIAL_DOMAINS = (
    "flsenate.gov",
    "myfloridahouse.gov",
    "leg.state.fl.us",
    "flrules.org",
)

_SLUG = re.compile(r"^[a-z0-9]+(?:[-_.][a-z0-9]+)*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_ICS_LINE_OCTETS = 75

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_STYLE = (
    "body{margin:0 auto;max-width:62rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a}"
    "a{color:#1f4e79}"
    ".table-wrap{overflow-x:auto}"
    "table{border-collapse:collapse;width:100%;font-size:.9rem}"
    "th,td{border:1px solid #ccc;padding:.35rem .5rem;text-align:left;vertical-align:top}"
    "td.num{text-align:right;font-variant-numeric:tabular-nums}"
    ".bill{border:1px solid #ccc;border-radius:.5rem;padding:.5rem 1rem;margin:.75rem 0}"
    ".meta{color:#555;font-size:.9rem}"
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


def _chamber(value: Any, field: str) -> str:
    if value not in CHAMBERS:
        raise ValueError(f"{field}: must be one of {', '.join(CHAMBERS)}")
    return value


def _count(value: Any, field: str, *, required: bool = True) -> Optional[int]:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < 0:
        raise ValueError(f"{field}: must not be negative")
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
    host = parts.hostname or ""
    official = any(host == domain or host.endswith("." + domain) for domain in OFFICIAL_DOMAINS)
    if parts.scheme != "https" or not official:
        raise ValueError(f"{field}: must be an HTTPS URL on an official Florida domain")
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
    return moment


def _date(value: Any, field: str) -> date:
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a YYYY-MM-DD string")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field}: must be a YYYY-MM-DD date") from None


def _items(snapshot: Mapping[str, Any], key: str) -> list[tuple[str, Mapping[str, Any]]]:
    raw = snapshot.get(key)
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise TypeError(f"{key}: must be a list")
    items = []
    for index, item in enumerate(raw):
        field = f"{key}[{index}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{field}: must be a mapping")
        items.append((field, item))
    return items


def _unique_id(item: Mapping[str, Any], field: str, seen: set[str]) -> str:
    item_id = _slug(item.get("id"), f"{field}.id")
    if item_id in seen:
        raise ValueError(f"{field}.id: duplicate id {item_id!r}")
    seen.add(item_id)
    return item_id


def _bill_ref(value: Any, field: str, bills: Mapping[str, Mapping[str, Any]]) -> str:
    if value not in bills:
        raise ValueError(f"{field}: unknown bill {value!r}")
    return value


def _bills(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    bills: dict[str, dict[str, Any]] = {}
    for field, item in _items(snapshot, "bills"):
        bill_id = _unique_id(item, field, set(bills))
        source_url = _official_url(item.get("source_url"), f"{field}.source_url")
        raw_actions = item.get("actions") or []
        if not isinstance(raw_actions, (list, tuple)):
            raise TypeError(f"{field}.actions: must be a list")
        actions = []
        for position, action in enumerate(raw_actions):
            action_field = f"{field}.actions[{position}]"
            if not isinstance(action, Mapping):
                raise TypeError(f"{action_field}: must be a mapping")
            actions.append(
                {
                    "date": _date(action.get("date"), f"{action_field}.date"),
                    "action": _text(action.get("action"), f"{action_field}.action"),
                    "source_url": _official_url(
                        action.get("source_url", source_url), f"{action_field}.source_url"
                    ),
                }
            )
        # sorted() is stable, so same-day actions keep their published order.
        actions = sorted(actions, key=lambda action: action["date"])
        for step, action in enumerate(actions, start=1):
            action["anchor"] = f"bill-{bill_id}-action-{step}"
        bills[bill_id] = {
            "id": bill_id,
            "number": _text(item.get("number"), f"{field}.number"),
            "title": _text(item.get("title"), f"{field}.title"),
            "chamber": _chamber(item.get("chamber"), f"{field}.chamber"),
            "source_url": source_url,
            "actions": actions,
        }
    return dict(sorted(bills.items()))


def _meetings(snapshot: Mapping[str, Any], bills: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    meetings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for field, item in _items(snapshot, "committee_meetings"):
        meeting_id = _unique_id(item, field, seen)
        start = _timestamp(item.get("start"), f"{field}.start")
        end = _timestamp(item.get("end"), f"{field}.end", required=False)
        if end is not None and end < start:
            raise ValueError(f"{field}.end: must not precede start")
        bill_ids = item.get("bill_ids") or []
        if not isinstance(bill_ids, (list, tuple)):
            raise TypeError(f"{field}.bill_ids: must be a list")
        meetings.append(
            {
                "id": meeting_id,
                "chamber": _chamber(item.get("chamber"), f"{field}.chamber"),
                "committee": _text(item.get("committee"), f"{field}.committee"),
                "start": start,
                "end": end,
                "location": _text(item.get("location"), f"{field}.location", required=False),
                "bill_ids": [
                    _bill_ref(bill_id, f"{field}.bill_ids[{position}]", bills)
                    for position, bill_id in enumerate(bill_ids)
                ],
                "source_url": _official_url(item.get("source_url"), f"{field}.source_url"),
            }
        )
    meetings.sort(key=lambda meeting: (meeting["start"].astimezone(timezone.utc), meeting["id"]))
    return meetings


def _votes(snapshot: Mapping[str, Any], bills: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    votes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for field, item in _items(snapshot, "votes"):
        vote_id = _unique_id(item, field, seen)
        bill_id = item.get("bill_id")
        votes.append(
            {
                "id": vote_id,
                "bill_id": None if bill_id is None else _bill_ref(bill_id, f"{field}.bill_id", bills),
                "chamber": _chamber(item.get("chamber"), f"{field}.chamber"),
                "date": _date(item.get("date"), f"{field}.date"),
                "motion": _text(item.get("motion"), f"{field}.motion"),
                "yeas": _count(item.get("yeas"), f"{field}.yeas"),
                "nays": _count(item.get("nays"), f"{field}.nays"),
                "not_voting": _count(item.get("not_voting"), f"{field}.not_voting", required=False),
                "result": _text(item.get("result"), f"{field}.result"),
                "source_url": _official_url(item.get("source_url"), f"{field}.source_url"),
            }
        )
    votes.sort(key=lambda vote: (-vote["date"].toordinal(), vote["id"]))
    return votes


def _rules(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    seen: set[str] = set()
    for field, item in _items(snapshot, "rules"):
        rule_id = _unique_id(item, field, seen)
        notice_date = _date(item.get("notice_date"), f"{field}.notice_date")
        deadline = _date(item.get("comment_deadline"), f"{field}.comment_deadline")
        if deadline < notice_date:
            raise ValueError(f"{field}.comment_deadline: must not precede notice_date")
        rules.append(
            {
                "id": rule_id,
                "rule_number": _text(item.get("rule_number"), f"{field}.rule_number"),
                "agency": _text(item.get("agency"), f"{field}.agency"),
                "title": _text(item.get("title"), f"{field}.title"),
                "notice_date": notice_date,
                "comment_deadline": deadline,
                "source_url": _official_url(item.get("source_url"), f"{field}.source_url"),
            }
        )
    rules.sort(key=lambda rule: (rule["comment_deadline"], rule["id"]))
    return rules


# --------------------------------------------------------------------------
# Formatting


def _e(value: str) -> str:
    return html.escape(value, quote=True)


def _local_time(moment: datetime) -> str:
    offset = moment.strftime("%z")
    return f"{moment:%Y-%m-%d %H:%M} (UTC{offset[:3]}:{offset[3:5]})"


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _date_iso(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _time_tag(moment: datetime) -> str:
    return f'<time datetime="{moment.isoformat()}">{_local_time(moment)}</time>'


def _date_tag(day: date) -> str:
    return f'<time datetime="{day.isoformat()}">{day.isoformat()}</time>'


def _cite(url: str, label: str = "Official source") -> str:
    return f'<cite><a href="{_e(url)}" rel="noopener noreferrer">{_e(label)}</a></cite>'


def _bill_link(bill: Mapping[str, Any]) -> str:
    return f'<a href="#bill-{bill["id"]}">{_e(bill["number"])}</a>'


def _comment_status(deadline: date, today: date) -> str:
    return "Open" if deadline >= today else "Closed"


# --------------------------------------------------------------------------
# HTML


def _table(caption: str, headers: list[str], rows: list[str], empty: str) -> str:
    if not rows:
        return f"<p>{empty}</p>"
    head = "".join(f'<th scope="col">{header}</th>' for header in headers)
    return "\n".join(
        [
            '<div class="table-wrap"><table>',
            f"<caption>{caption}</caption>",
            f"<thead><tr>{head}</tr></thead>",
            "<tbody>",
            *rows,
            "</tbody></table></div>",
        ]
    )


def _html_meetings(meetings: list[Mapping[str, Any]], bills: Mapping[str, Mapping[str, Any]]) -> str:
    rows = []
    for meeting in meetings:
        when = _time_tag(meeting["start"])
        if meeting["end"]:
            when += f" to {_time_tag(meeting['end'])}"
        agenda = ", ".join(_bill_link(bills[bill_id]) for bill_id in meeting["bill_ids"]) or "&ndash;"
        rows.append(
            f'<tr id="meeting-{meeting["id"]}"><td>{when}</td>'
            f"<td>{CHAMBER_LABELS[meeting['chamber']]}</td>"
            f"<th scope=\"row\">{_e(meeting['committee'])}</th>"
            f"<td>{_e(meeting['location'] or '') or '&ndash;'}</td>"
            f"<td>{agenda}</td><td>{_cite(meeting['source_url'])}</td></tr>"
        )
    return _table(
        "Committee meetings in chronological order",
        ["When", "Chamber", "Committee", "Location", "Bills on agenda", "Source"],
        rows,
        "No committee meetings in this snapshot.",
    )


def _html_bill(bill: Mapping[str, Any]) -> str:
    lines = [
        f'<article class="bill" id="bill-{bill["id"]}">',
        f"<h3>{_e(bill['number'])}: {_e(bill['title'])}</h3>",
        f'<p class="meta">Originating chamber: {CHAMBER_LABELS[bill["chamber"]]}'
        f" &middot; {_cite(bill['source_url'], 'Official bill page')}</p>",
    ]
    actions = bill["actions"]
    if actions:
        latest = actions[-1]
        lines.append(f"<p>Latest recorded action ({_date_tag(latest['date'])}): {_e(latest['action'])}</p>")
        lines.append("<ol>")
        for action in actions:
            lines.append(
                f'<li id="{action["anchor"]}">{_date_tag(action["date"])}: {_e(action["action"])}'
                f" ({_cite(action['source_url'], 'source')})</li>"
            )
        lines.append("</ol>")
    else:
        lines.append("<p>No actions recorded in this snapshot.</p>")
    lines.append("</article>")
    return "\n".join(lines)


def _html_votes(votes: list[Mapping[str, Any]], bills: Mapping[str, Mapping[str, Any]]) -> str:
    rows = []
    for vote in votes:
        bill = _bill_link(bills[vote["bill_id"]]) if vote["bill_id"] else "&ndash;"
        not_voting = "&ndash;" if vote["not_voting"] is None else str(vote["not_voting"])
        rows.append(
            f'<tr id="vote-{vote["id"]}"><td>{_date_tag(vote["date"])}</td>'
            f"<td>{CHAMBER_LABELS[vote['chamber']]}</td><td>{bill}</td>"
            f"<th scope=\"row\">{_e(vote['motion'])}</th>"
            f'<td class="num">{vote["yeas"]}</td><td class="num">{vote["nays"]}</td>'
            f'<td class="num">{not_voting}</td><td>{_e(vote["result"])}</td>'
            f"<td>{_cite(vote['source_url'])}</td></tr>"
        )
    return _table(
        "Recorded votes, newest first",
        ["Date", "Chamber", "Bill", "Motion", "Yeas", "Nays", "Not voting", "Result", "Source"],
        rows,
        "No recorded votes in this snapshot.",
    )


def _html_rules(rules: list[Mapping[str, Any]], today: date) -> str:
    rows = []
    for rule in rules:
        rows.append(
            f'<tr id="rule-{rule["id"]}"><th scope="row">{_e(rule["rule_number"])}</th>'
            f"<td>{_e(rule['agency'])}</td><td>{_e(rule['title'])}</td>"
            f"<td>{_date_tag(rule['notice_date'])}</td><td>{_date_tag(rule['comment_deadline'])}</td>"
            f"<td>{_comment_status(rule['comment_deadline'], today)}</td>"
            f"<td>{_cite(rule['source_url'])}</td></tr>"
        )
    return _table(
        f"Rule comment deadlines by date; status as of {today.isoformat()}",
        ["Rule", "Agency", "Title", "Notice published", "Comment deadline", "Status", "Source"],
        rows,
        "No rule comment deadlines in this snapshot.",
    )


def _render_html(title: str, generated_at: datetime, data: Mapping[str, Any]) -> str:
    bills = data["bills"]
    bill_body = "\n".join(_html_bill(bill) for bill in bills.values()) or "<p>No bills in this snapshot.</p>"
    sections = [
        ("meetings", "Committee schedules", _html_meetings(data["meetings"], bills)),
        ("bills", "Bill status timelines", bill_body),
        ("votes", "Recorded votes", _html_votes(data["votes"], bills)),
        ("rules", "Rule comment deadlines", _html_rules(data["rules"], generated_at.date())),
    ]
    body = []
    for key, heading, content in sections:
        body.extend(
            [
                f'<section aria-labelledby="{key}-heading">',
                f'<h2 id="{key}-heading">{heading}</h2>',
                content,
                "</section>",
            ]
        )
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">',
            f"<title>{_e(title)}</title>",
            f'<link rel="alternate" type="application/atom+xml" href="feed.atom" title="{_e(title)} (Atom)">',
            f"<style>{_STYLE}</style>",
            "</head>",
            "<body>",
            "<header>",
            f"<h1>{_e(title)}</h1>",
            "<p>Committee schedules, bill actions, recorded votes and rule comment deadlines "
            "as published by the Florida Legislature and the Florida Administrative Register.</p>",
            '<p>Subscribe: <a href="feed.atom">Atom feed</a> &middot; '
            '<a href="calendar.ics">Calendar (iCalendar)</a></p>',
            '<nav><a href="#meetings-heading">Committee schedules</a> &middot; '
            '<a href="#bills-heading">Bills</a> &middot; <a href="#votes-heading">Votes</a> &middot; '
            '<a href="#rules-heading">Rule comment deadlines</a></nav>',
            "</header>",
            "<main>",
            *body,
            "</main>",
            "<footer>",
            f'<p class="meta">Snapshot generated {_time_tag(generated_at)}.'
            " The official source linked with each item is the authoritative record.</p>",
            "</footer>",
            "</body>",
            "</html>",
            "",
        ]
    )


# --------------------------------------------------------------------------
# iCalendar


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def _ics_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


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


def _render_ics(title: str, base_url: str, generated_at: datetime, data: Mapping[str, Any]) -> str:
    host = urlsplit(base_url).hostname
    stamp = f"DTSTAMP:{_ics_time(generated_at)}"
    content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight on Government//Florida State Portal//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(title)}",
    ]
    for meeting in data["meetings"]:
        content.extend(["BEGIN:VEVENT", f"UID:meeting-{meeting['id']}@{host}", stamp])
        content.append(f"DTSTART:{_ics_time(meeting['start'])}")
        if meeting["end"]:
            content.append(f"DTEND:{_ics_time(meeting['end'])}")
        summary = f"{CHAMBER_LABELS[meeting['chamber']]} {meeting['committee']}"
        content.append(f"SUMMARY:{_ics_text(summary)}")
        if meeting["location"]:
            content.append(f"LOCATION:{_ics_text(meeting['location'])}")
        numbers = [data["bills"][bill_id]["number"] for bill_id in meeting["bill_ids"]]
        if numbers:
            content.append(f"DESCRIPTION:{_ics_text('Bills on agenda: ' + ', '.join(numbers))}")
        content.extend([f"URL:{meeting['source_url']}", "CATEGORIES:Committee meeting", "END:VEVENT"])
    for rule in data["rules"]:
        deadline = rule["comment_deadline"]
        summary = f"Comment deadline: Rule {rule['rule_number']} ({rule['agency']})"
        content.extend(
            [
                "BEGIN:VEVENT",
                f"UID:rule-{rule['id']}@{host}",
                stamp,
                f"DTSTART;VALUE=DATE:{deadline.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(deadline + timedelta(days=1)).strftime('%Y%m%d')}",
                f"SUMMARY:{_ics_text(summary)}",
                f"DESCRIPTION:{_ics_text(rule['title'])}",
                f"URL:{rule['source_url']}",
                "CATEGORIES:Rule comment deadline",
                "END:VEVENT",
            ]
        )
    content.append("END:VCALENDAR")
    physical = [part for line in content for part in _fold(line)]
    return "\r\n".join(physical) + "\r\n"


# --------------------------------------------------------------------------
# Atom


def _feed_entries(base_url: str, data: Mapping[str, Any]) -> list[dict[str, str]]:
    page = f"{base_url}index.html#"
    entries = []
    for meeting in data["meetings"]:
        entries.append(
            {
                "id": f"{page}meeting-{meeting['id']}",
                "updated": _utc_iso(meeting["start"]),
                "category": "committee-meeting",
                "title": f"{CHAMBER_LABELS[meeting['chamber']]} {meeting['committee']} meeting",
                "summary": f"Scheduled start {_local_time(meeting['start'])}.",
                "source_url": meeting["source_url"],
            }
        )
    for bill in data["bills"].values():
        for action in bill["actions"]:
            entries.append(
                {
                    "id": f"{page}{action['anchor']}",
                    "updated": _date_iso(action["date"]),
                    "category": "bill-action",
                    "title": f"{bill['number']}: {action['action']}",
                    "summary": f"{bill['number']} ({bill['title']}) action on {action['date'].isoformat()}.",
                    "source_url": action["source_url"],
                }
            )
    for vote in data["votes"]:
        bill = data["bills"][vote["bill_id"]]["number"] + " " if vote["bill_id"] else ""
        entries.append(
            {
                "id": f"{page}vote-{vote['id']}",
                "updated": _date_iso(vote["date"]),
                "category": "recorded-vote",
                "title": f"{CHAMBER_LABELS[vote['chamber']]} vote: {bill}{vote['motion']}",
                "summary": f"Yeas {vote['yeas']}, Nays {vote['nays']}. Result: {vote['result']}.",
                "source_url": vote["source_url"],
            }
        )
    for rule in data["rules"]:
        entries.append(
            {
                "id": f"{page}rule-{rule['id']}",
                "updated": _date_iso(rule["notice_date"]),
                "category": "rule-notice",
                "title": f"Rule {rule['rule_number']}: {rule['title']}",
                "summary": f"{rule['agency']}. Comments due {rule['comment_deadline'].isoformat()}.",
                "source_url": rule["source_url"],
            }
        )
    # ISO strings sort chronologically; two stable sorts give newest first, then by id.
    entries.sort(key=lambda entry: entry["id"])
    entries.sort(key=lambda entry: entry["updated"], reverse=True)
    return entries


def _render_atom(title: str, base_url: str, generated_at: datetime, data: Mapping[str, Any]) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{_e(title)}</title>",
        f"<id>{_e(base_url)}</id>",
        f'<link rel="alternate" type="text/html" href="{_e(base_url)}index.html"/>',
        f'<link rel="self" type="application/atom+xml" href="{_e(base_url)}feed.atom"/>',
        f"<updated>{_utc_iso(generated_at)}</updated>",
        f"<author><name>{_e(title)}</name></author>",
    ]
    for entry in _feed_entries(base_url, data):
        lines.extend(
            [
                "<entry>",
                f"<title>{_e(entry['title'])}</title>",
                f"<id>{_e(entry['id'])}</id>",
                f'<link rel="alternate" type="text/html" href="{_e(entry["id"])}"/>',
                f'<link rel="via" href="{_e(entry["source_url"])}" title="Official source"/>',
                f"<updated>{entry['updated']}</updated>",
                f'<category term="{entry["category"]}"/>',
                f"<summary>{_e(entry['summary'] + ' Official source: ' + entry['source_url'])}</summary>",
                "</entry>",
            ]
        )
    lines.extend(["</feed>", ""])
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry point


def build_florida_state_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render ``snapshot`` into the files named in :data:`OUTPUT_FILES`.

    Returns ``{filename: text}``. Raises :class:`TypeError` or
    :class:`ValueError` when the snapshot is invalid.
    """
    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot: must be a mapping")
    title = _text(snapshot.get("title", DEFAULT_TITLE), "title")
    base_url = _http_url(snapshot.get("base_url"), "base_url")
    if not base_url.endswith("/"):
        base_url += "/"
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    bills = _bills(snapshot)
    data = {
        "bills": bills,
        "meetings": _meetings(snapshot, bills),
        "votes": _votes(snapshot, bills),
        "rules": _rules(snapshot),
    }
    return {
        "index.html": _render_html(title, generated_at, data),
        "calendar.ics": _render_ics(title, base_url, generated_at, data),
        "feed.atom": _render_atom(title, base_url, generated_at, data),
    }
