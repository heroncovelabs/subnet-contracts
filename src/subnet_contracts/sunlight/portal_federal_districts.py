"""Static civic portal for the five locked Federal pilot districts.

:func:`build_federal_districts_portal` unites three federal record streams for
Congressional districts NY-18, NY-01, NY-12, SC-01 and WY-AL into one
self-contained bundle any static host can serve:

``index.html``
    Freshness banners for every source, then one section per district with
    its committee hearings, Federal Register (RuleClock) comment windows and
    USAspending (ContractTrail) awards, each linked to its official source.
``calendar.ics``
    An RFC 5545 calendar with one timed event per hearing and one all-day
    event per comment deadline that has not yet passed.
``feed.atom``
    An RFC 4287 Atom feed of every hearing, comment window and award.

A snapshot is a mapping::

    generated_at  ISO 8601 timestamp with a UTC offset (no clock is read)
    site_url      optional absolute http(s) URL where the portal is published
    freshness     {"congress" | "federal_register" | "usaspending":
                   ISO 8601 timestamp of the last successful fetch, or None}
    hearings      list of {"id", "districts", "committee", "title", "start",
                           "end"?, "location"?, "source_url"}
    rules         list of {"document_number", "districts", "agency", "title",
                           "published_on", "comment_start"?, "comment_end",
                           "source_url"}
    awards        list of {"award_id", "districts", "recipient", "agency",
                           "amount", "action_date", "description"?,
                           "source_url"}

``districts`` lists pilot district codes (case-insensitive); any other code is
rejected. Dates are ``YYYY-MM-DD``. ``source_url`` must be an https URL on the
official host of its stream (see :data:`OFFICIAL_HOSTS`). Unknown keys are
ignored. Output depends only on the snapshot, so identical snapshots yield
byte-identical files; only the standard library is used.
"""
from __future__ import annotations

import html
import math
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

__all__ = [
    "DISTRICT_LABELS",
    "MAX_AGE",
    "OFFICIAL_HOSTS",
    "OUTPUT_FILES",
    "PILOT_DISTRICTS",
    "SOURCE_LABELS",
    "build_federal_districts_portal",
]

PILOT_DISTRICTS = ("NY-18", "NY-01", "NY-12", "SC-01", "WY-AL")
DISTRICT_LABELS = {
    "NY-18": "New York's 18th Congressional District",
    "NY-01": "New York's 1st Congressional District",
    "NY-12": "New York's 12th Congressional District",
    "SC-01": "South Carolina's 1st Congressional District",
    "WY-AL": "Wyoming's At-Large Congressional District",
}
OUTPUT_FILES = ("index.html", "calendar.ics", "feed.atom")
DEFAULT_SITE_URL = "https://sunlight.example.org/federal-districts/"
TITLE = "Sunlight on Government: Federal Pilot Districts"

SOURCES = ("congress", "federal_register", "usaspending")
SOURCE_LABELS = {
    "congress": "Congressional committee hearings",
    "federal_register": "Federal Register comment windows (RuleClock)",
    "usaspending": "USAspending awards (ContractTrail)",
}
# Official hosts per source; subdomains of these hosts are accepted too.
OFFICIAL_HOSTS = {
    "congress": ("congress.gov", "house.gov", "senate.gov"),
    "federal_register": ("federalregister.gov", "regulations.gov"),
    "usaspending": ("usaspending.gov",),
}
# A source is stale once its last successful fetch is older than this.
MAX_AGE = {
    "congress": timedelta(hours=24),
    "federal_register": timedelta(hours=24),
    "usaspending": timedelta(days=7),
}

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WHITESPACE = re.compile(r"\s+")
_ICS_LINE_OCTETS = 75

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_STYLE = """
*{box-sizing:border-box}
body{margin:0;font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1a1a1a;background:#fff}
header,main,footer{max-width:60rem;margin:0 auto;padding:1rem}
header{border-bottom:3px solid #1f4e79}
h1{margin:0;font-size:1.6rem}
a{color:#1f4e79}
.banner{border-left:6px solid;padding:.5rem .75rem;margin:.5rem 0}
.banner-fresh{border-color:#2e7d32;background:#edf7ed}
.banner-stale{border-color:#b26a00;background:#fff4e5}
.banner-missing{border-color:#c62828;background:#fdecea}
.item{border:1px solid #ccc;border-radius:.5rem;padding:.5rem 1rem;margin:.5rem 0}
.meta{color:#555;font-size:.9rem}
"""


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


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise ValueError(f"{field}: must be a non-empty identifier of letters, digits, '.', '_' or '-'")
    return value


def _http_url(value: Any, field: str) -> str:
    if not isinstance(value, str) or _CONTROL.search(value) or " " in value:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{field}: must be an absolute http(s) URL")
    return value


def _official_url(value: Any, field: str, source: str) -> str:
    url = _http_url(value, field)
    parts = urlsplit(url)
    host = parts.hostname or ""
    official = OFFICIAL_HOSTS[source]
    if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in official):
        raise ValueError(f"{field}: must be an https URL on {', '.join(official)}")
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


def _date(value: Any, field: str, *, required: bool = True) -> Optional[date]:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a YYYY-MM-DD string")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field}: must be a YYYY-MM-DD date") from None


def _list(value: Any, field: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{field}: must be a list")
    return list(value)


def _districts(value: Any, field: str) -> tuple[str, ...]:
    codes = []
    for index, code in enumerate(_list(value, field)):
        if not isinstance(code, str):
            raise TypeError(f"{field}[{index}]: must be a string")
        normalized = code.strip().upper()
        if normalized not in PILOT_DISTRICTS:
            raise ValueError(f"{field}[{index}]: {code!r} is not a pilot district")
        codes.append(normalized)
    if not codes:
        raise ValueError(f"{field}: must name at least one pilot district")
    return tuple(code for code in PILOT_DISTRICTS if code in codes)


def _amount(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field}: must be a number")
    if not math.isfinite(value):
        raise ValueError(f"{field}: must be finite")
    return float(value)


def _items(raw: Any, stream: str, id_key: str, parse) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(_list(raw, stream)):
        field = f"{stream}[{index}]"
        if not isinstance(entry, Mapping):
            raise TypeError(f"{field}: must be a mapping")
        item_id = _identifier(entry.get(id_key), f"{field}.{id_key}")
        if item_id in seen:
            raise ValueError(f"{field}.{id_key}: duplicate {item_id!r}")
        seen.add(item_id)
        item = parse(entry, field)
        item["id"] = item_id
        item["districts"] = _districts(entry.get("districts"), f"{field}.districts")
        items.append(item)
    return items


def _hearing(entry: Mapping[str, Any], field: str) -> dict[str, Any]:
    start = _timestamp(entry.get("start"), f"{field}.start")
    end = _timestamp(entry.get("end"), f"{field}.end", required=False)
    if end is not None and end < start:
        raise ValueError(f"{field}.end: must not precede start")
    return {
        "committee": _text(entry.get("committee"), f"{field}.committee"),
        "title": _text(entry.get("title"), f"{field}.title"),
        "start": start,
        "end": end,
        "location": _text(entry.get("location"), f"{field}.location", required=False),
        "source_url": _official_url(entry.get("source_url"), f"{field}.source_url", "congress"),
    }


def _rule(entry: Mapping[str, Any], field: str) -> dict[str, Any]:
    published = _date(entry.get("published_on"), f"{field}.published_on")
    start = _date(entry.get("comment_start"), f"{field}.comment_start", required=False)
    end = _date(entry.get("comment_end"), f"{field}.comment_end")
    if end < (start or published):
        raise ValueError(f"{field}.comment_end: must not precede the window start")
    return {
        "agency": _text(entry.get("agency"), f"{field}.agency"),
        "title": _text(entry.get("title"), f"{field}.title"),
        "published_on": published,
        "comment_start": start or published,
        "comment_end": end,
        "source_url": _official_url(entry.get("source_url"), f"{field}.source_url", "federal_register"),
    }


def _award(entry: Mapping[str, Any], field: str) -> dict[str, Any]:
    return {
        "recipient": _text(entry.get("recipient"), f"{field}.recipient"),
        "agency": _text(entry.get("agency"), f"{field}.agency"),
        "amount": _amount(entry.get("amount"), f"{field}.amount"),
        "action_date": _date(entry.get("action_date"), f"{field}.action_date"),
        "description": _text(entry.get("description"), f"{field}.description", required=False),
        "source_url": _official_url(entry.get("source_url"), f"{field}.source_url", "usaspending"),
    }


# --------------------------------------------------------------------------
# Derived state


def _freshness(raw: Any, generated_at: datetime) -> dict[str, dict[str, Any]]:
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise TypeError("freshness: must be a mapping")
    unknown = sorted(set(raw) - set(SOURCES))
    if unknown:
        raise ValueError(f"freshness: unknown source {unknown[0]!r}")
    result = {}
    for source in SOURCES:
        fetched = _timestamp(raw.get(source), f"freshness.{source}", required=False)
        if fetched is None:
            status, age = "missing", None
        else:
            age = generated_at - fetched
            if age < timedelta(0):
                raise ValueError(f"freshness.{source}: must not be after generated_at")
            status = "stale" if age > MAX_AGE[source] else "fresh"
        result[source] = {"fetched_at": fetched, "age": age, "status": status}
    return result


def _window_status(rule: Mapping[str, Any], today: date) -> tuple[str, Optional[int]]:
    """Return the RuleClock status of a comment window and its days left."""
    if today < rule["comment_start"]:
        return "upcoming", (rule["comment_end"] - today).days
    days_left = (rule["comment_end"] - today).days
    if days_left < 0:
        return "closed", None
    return "open", days_left


# --------------------------------------------------------------------------
# Formatting


def _e(value: str) -> str:
    return html.escape(value, quote=True)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _human_time(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _money(amount: float) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def _age_text(age: timedelta) -> str:
    minutes = int(age.total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hour{'' if hours == 1 else 's'}"
    days = hours // 24
    return f"{days} days"


def _anchor(district: str, kind: str, item_id: str) -> str:
    return f"{district.lower()}-{kind}-{item_id.lower()}"


def _official_link(url: str, label: str) -> str:
    return (
        f'<p class="meta">Official source: <a href="{_e(url)}" '
        f'rel="noopener noreferrer">{_e(label)}</a></p>'
    )


# --------------------------------------------------------------------------
# HTML


def _html_banner(source: str, state: Mapping[str, Any]) -> str:
    label = SOURCE_LABELS[source]
    hosts = ", ".join(OFFICIAL_HOSTS[source])
    if state["status"] == "missing":
        message = (
            f"No successful fetch from {hosts} is recorded. Missing records here do not mean "
            "there was no activity."
        )
    else:
        fetched = state["fetched_at"]
        message = (
            f'Last fetched from {hosts} <time datetime="{_iso(fetched)}">{_human_time(fetched)}</time> '
            f"({_age_text(state['age'])} ago)."
        )
        if state["status"] == "stale":
            message += f" Stale: older than the {_age_text(MAX_AGE[source])} freshness target."
    return (
        f'<div class="banner banner-{state["status"]}" role="status" data-source="{source}">'
        f"<strong>{_e(label)}</strong>: {message}</div>"
    )


def _html_hearing(district: str, hearing: Mapping[str, Any]) -> str:
    when = f'<time datetime="{_iso(hearing["start"])}">{_human_time(hearing["start"])}</time>'
    if hearing["end"]:
        when += f' to <time datetime="{_iso(hearing["end"])}">{_human_time(hearing["end"])}</time>'
    if hearing["location"]:
        when += f" &middot; {_e(hearing['location'])}"
    return "\n".join(
        [
            f'<article class="item" id="{_e(_anchor(district, "hearing", hearing["id"]))}">',
            f"<h4>{_e(hearing['title'])}</h4>",
            f'<p class="meta">{_e(hearing["committee"])} &middot; {when}</p>',
            _official_link(hearing["source_url"], "Congressional hearing record"),
            "</article>",
        ]
    )


def _html_rule(district: str, rule: Mapping[str, Any], today: date) -> str:
    status, days_left = _window_status(rule, today)
    end = rule["comment_end"].isoformat()
    if status == "closed":
        clock = f"Comment window closed {end}."
    elif status == "upcoming":
        clock = f"Comment window opens {rule['comment_start'].isoformat()} and closes {end}."
    elif days_left == 0:
        clock = f"Comment window closes today ({end})."
    else:
        clock = f"Comment window open: {days_left} day{'' if days_left == 1 else 's'} left (closes {end})."
    return "\n".join(
        [
            f'<article class="item" id="{_e(_anchor(district, "rule", rule["id"]))}" data-status="{status}">',
            f"<h4>{_e(rule['title'])}</h4>",
            f'<p class="meta">{_e(rule["agency"])} &middot; FR Doc. {_e(rule["id"])}'
            f" &middot; Published {rule['published_on'].isoformat()}</p>",
            f"<p>{clock}</p>",
            _official_link(rule["source_url"], "Federal Register document"),
            "</article>",
        ]
    )


def _html_award(district: str, award: Mapping[str, Any]) -> str:
    lines = [
        f'<article class="item" id="{_e(_anchor(district, "award", award["id"]))}">',
        f"<h4>{_e(award['recipient'])}: {_money(award['amount'])}</h4>",
        f'<p class="meta">{_e(award["agency"])} &middot; Award {_e(award["id"])}'
        f" &middot; Action date {award['action_date'].isoformat()}</p>",
    ]
    if award["description"]:
        lines.append(f"<p>{_e(award['description'])}</p>")
    lines.extend([_official_link(award["source_url"], "USAspending award summary"), "</article>"])
    return "\n".join(lines)


def _html_group(heading: str, blocks: list[str]) -> str:
    return "\n".join([f"<h3>{heading}</h3>", "\n".join(blocks) or "<p>None in this snapshot.</p>"])


def _html_district(district: str, hearings, rules, awards, today: date) -> str:
    def mine(items):
        return [item for item in items if district in item["districts"]]

    return "\n".join(
        [
            f'<section id="district-{district.lower()}" aria-labelledby="heading-{district.lower()}">',
            f'<h2 id="heading-{district.lower()}">{district}: {DISTRICT_LABELS[district]}</h2>',
            _html_group("Committee hearings", [_html_hearing(district, h) for h in mine(hearings)]),
            _html_group("Comment windows", [_html_rule(district, r, today) for r in mine(rules)]),
            _html_group("Federal awards", [_html_award(district, a) for a in mine(awards)]),
            "</section>",
        ]
    )


def _render_html(generated_at, freshness, hearings, rules, awards) -> str:
    today = generated_at.date()
    nav = " &middot; ".join(f'<a href="#district-{d.lower()}">{d}</a>' for d in PILOT_DISTRICTS)
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">',
            f"<title>{_e(TITLE)}</title>",
            f'<link rel="alternate" type="application/atom+xml" href="feed.atom" title="{_e(TITLE)}">',
            f"<style>{_STYLE}</style>",
            "</head>",
            "<body>",
            "<header>",
            f"<h1>{_e(TITLE)}</h1>",
            "<p>Committee hearings, Federal Register comment windows and federal awards for "
            "the pilot Congressional districts, each linked to its official source.</p>",
            '<p>Subscribe: <a href="feed.atom">Atom</a> &middot; <a href="calendar.ics">Calendar (iCalendar)</a></p>',
            f"<nav>Districts: {nav}</nav>",
            "</header>",
            "<main>",
            '<section aria-label="Data freshness">',
            "\n".join(_html_banner(source, freshness[source]) for source in SOURCES),
            "</section>",
            "\n".join(_html_district(d, hearings, rules, awards, today) for d in PILOT_DISTRICTS),
            "</main>",
            "<footer>",
            f'<p class="meta">Generated <time datetime="{_iso(generated_at)}">{_human_time(generated_at)}</time>.'
            " Always consult the official source for the authoritative record.</p>",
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


def _render_ics(site_url: str, generated_at: datetime, hearings, rules) -> str:
    host = urlsplit(site_url).hostname
    stamp = f"DTSTAMP:{_ics_time(generated_at)}"
    content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight on Government//Federal Pilot Districts//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(TITLE)}",
    ]
    for hearing in hearings:
        content.extend(["BEGIN:VEVENT", f"UID:hearing-{hearing['id']}@{host}", stamp])
        content.append(f"DTSTART:{_ics_time(hearing['start'])}")
        if hearing["end"]:
            content.append(f"DTEND:{_ics_time(hearing['end'])}")
        content.append(f"SUMMARY:{_ics_text(hearing['title'])}")
        if hearing["location"]:
            content.append(f"LOCATION:{_ics_text(hearing['location'])}")
        description = f"{hearing['committee']}. Districts: {' '.join(hearing['districts'])}"
        content.extend(
            [
                f"DESCRIPTION:{_ics_text(description)}",
                f"URL:{hearing['source_url']}",
                "CATEGORIES:Hearing",
                "END:VEVENT",
            ]
        )
    today = generated_at.date()
    for rule in rules:
        if _window_status(rule, today)[0] == "closed":
            continue
        description = f"{rule['agency']}. Districts: {' '.join(rule['districts'])}"
        content.extend(
            [
                "BEGIN:VEVENT",
                f"UID:comment-deadline-{rule['id']}@{host}",
                stamp,
                f"DTSTART;VALUE=DATE:{rule['comment_end'].strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(rule['comment_end'] + timedelta(days=1)).strftime('%Y%m%d')}",
                f"SUMMARY:{_ics_text('Comments due: ' + rule['title'])}",
                f"DESCRIPTION:{_ics_text(description)}",
                f"URL:{rule['source_url']}",
                "CATEGORIES:Comment deadline",
                "END:VEVENT",
            ]
        )
    content.append("END:VCALENDAR")
    return "\r\n".join(part for line in content for part in _fold(line)) + "\r\n"


# --------------------------------------------------------------------------
# Atom


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _atom_entries(site_url: str, hearings, rules, awards) -> list[dict[str, Any]]:
    entries = []
    for hearing in hearings:
        entries.append(
            {
                "kind": "hearing",
                "item": hearing,
                "title": f"Hearing: {hearing['title']}",
                "updated": hearing["start"],
                "summary": f"{hearing['committee']}, {_human_time(hearing['start'])}",
            }
        )
    for rule in rules:
        entries.append(
            {
                "kind": "rule",
                "item": rule,
                "title": f"Comment window: {rule['title']}",
                "updated": _midnight(rule["published_on"]),
                "summary": f"{rule['agency']}. Comments close {rule['comment_end'].isoformat()}",
            }
        )
    for award in awards:
        entries.append(
            {
                "kind": "award",
                "item": award,
                "title": f"Award: {award['recipient']} {_money(award['amount'])}",
                "updated": _midnight(award["action_date"]),
                "summary": f"{award['agency']}. Action date {award['action_date'].isoformat()}",
            }
        )
    for entry in entries:
        item = entry["item"]
        entry["link"] = f"{site_url}index.html#{_anchor(item['districts'][0], entry['kind'], item['id'])}"
    entries.sort(key=lambda entry: (-entry["updated"].timestamp(), entry["kind"], entry["item"]["id"]))
    return entries


def _render_atom(site_url: str, generated_at: datetime, hearings, rules, awards) -> str:
    x = _e
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{x(TITLE)}</title>",
        f"<id>{x(site_url)}</id>",
        f'<link rel="alternate" type="text/html" href="{x(site_url)}index.html"/>',
        f'<link rel="self" type="application/atom+xml" href="{x(site_url)}feed.atom"/>',
        f"<updated>{_iso(generated_at)}</updated>",
        f"<author><name>{x(TITLE)}</name></author>",
    ]
    for entry in _atom_entries(site_url, hearings, rules, awards):
        item = entry["item"]
        lines.extend(
            [
                "<entry>",
                f"<title>{x(entry['title'])}</title>",
                f"<id>{x(site_url)}{entry['kind']}/{x(item['id'])}</id>",
                f'<link rel="alternate" type="text/html" href="{x(entry["link"])}"/>',
                f'<link rel="related" href="{x(item["source_url"])}"/>',
                f"<updated>{_iso(entry['updated'])}</updated>",
                f'<category term="{entry["kind"]}"/>',
                *(f'<category term="{district}"/>' for district in item["districts"]),
                f"<summary>{x(entry['summary'] + '. Official source: ' + item['source_url'])}</summary>",
                "</entry>",
            ]
        )
    lines.extend(["</feed>", ""])
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Entry point


def build_federal_districts_portal(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Render the federal pilot-district portal for ``snapshot``.

    Returns a mapping of each name in :data:`OUTPUT_FILES` to its text
    content. Raises :class:`TypeError` or :class:`ValueError` for an invalid
    snapshot.
    """
    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot: must be a mapping")
    generated_at = _timestamp(snapshot.get("generated_at"), "generated_at")
    site_url = _http_url(snapshot.get("site_url", DEFAULT_SITE_URL), "site_url")
    if not site_url.endswith("/"):
        site_url += "/"
    freshness = _freshness(snapshot.get("freshness"), generated_at)
    hearings = _items(snapshot.get("hearings"), "hearings", "id", _hearing)
    rules = _items(snapshot.get("rules"), "rules", "document_number", _rule)
    awards = _items(snapshot.get("awards"), "awards", "award_id", _award)
    hearings.sort(key=lambda h: (h["start"], h["id"]))
    rules.sort(key=lambda r: (r["comment_end"], r["id"]))
    awards.sort(key=lambda a: (-a["action_date"].toordinal(), a["id"]))
    return {
        "index.html": _render_html(generated_at, freshness, hearings, rules, awards),
        "calendar.ics": _render_ics(site_url, generated_at, hearings, rules),
        "feed.atom": _render_atom(site_url, generated_at, hearings, rules, awards),
    }
