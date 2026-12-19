"""RuleClock digest: a factual comment-deadline bulletin for Federal Register documents.

Proposed rules, interim final rules and notices are selected from a list of
:class:`RuleClockNotice` records, optionally narrowed to given agencies and
Code of Federal Regulations titles, and ranked by how soon their comment
period closes relative to an injected UTC clock (``now_iso``).

A Federal Register ``comments_close_on`` value is a calendar date; comments
are accepted until 11:59:59 PM US Eastern Time on that date, which is
converted to UTC with the US daylight saving rules in force since 2007.

The digest is rendered as Markdown and HTML. Both renderings state only
public-record metadata (titles, agencies, CFR titles, dates, docket IDs) and
link each document on federalregister.gov and each docket on regulations.gov.
"""
from __future__ import annotations

import html
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

__all__ = ["RuleClockNotice", "build_ruleclock_digest"]

FEDERAL_REGISTER_URL = "https://www.federalregister.gov/d/{document_number}"
REGULATIONS_GOV_DOCKET_URL = "https://www.regulations.gov/docket/{docket_id}"

URGENT_SECONDS = 2 * 86_400
CLOSING_SOON_SECONDS = 7 * 86_400

DOCUMENT_TYPE_LABELS = {
    "proposed_rule": "Proposed Rule",
    "interim_final_rule": "Interim Final Rule",
    "notice": "Notice",
}

# Urgency levels in bulletin order, with their section headings.
URGENCY_HEADINGS = {
    "urgent": "Comments close within 48 hours",
    "closing_soon": "Comments close within 7 days",
    "open": "Comment period open",
    "no_deadline": "No comment deadline listed",
    "closed": "Comment period closed",
}
_URGENCY_RANK = {level: rank for rank, level in enumerate(URGENCY_HEADINGS)}

_MARKDOWN_SPECIAL = "\\`*_[]<>#|"


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _text_tuple(values: Any, label: str) -> tuple[str, ...]:
    if isinstance(values, str) or not isinstance(values, Iterable):
        raise ValueError(f"{label}: must be an iterable of strings")
    return tuple(sorted({_text(value, f"{label}[{index}]") for index, value in enumerate(values)}))


def _cfr_title_tuple(values: Any, label: str) -> tuple[int, ...]:
    if isinstance(values, str) or not isinstance(values, Iterable):
        raise ValueError(f"{label}: must be an iterable of integers")
    titles = set()
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 50:
            raise ValueError(f"{label}: CFR titles must be integers from 1 to 50, got {value!r}")
        titles.add(value)
    return tuple(sorted(titles))


def _parse_date(value: Any, label: str) -> date:
    text = _text(value, label)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date (YYYY-MM-DD)") from None


def _parse_now(value: Any) -> datetime:
    text = _text(value, "now_iso")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("now_iso: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("now_iso: must include a UTC offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_instant(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7, weeks=n - 1)


def _eastern_close_instant(close_date: date) -> datetime:
    """Return 11:59:59 PM US Eastern Time on ``close_date`` as a UTC instant."""
    dst_start = _nth_sunday(close_date.year, 3, 2)
    dst_end = _nth_sunday(close_date.year, 11, 1)
    offset_hours = 4 if dst_start <= close_date < dst_end else 5
    local_end = datetime(
        close_date.year, close_date.month, close_date.day, 23, 59, 59, tzinfo=timezone.utc
    )
    return local_end + timedelta(hours=offset_hours)


@dataclass(frozen=True)
class RuleClockNotice:
    """One Federal Register document as published.

    ``document_type`` is ``"proposed_rule"``, ``"interim_final_rule"``,
    ``"notice"`` or any other Federal Register type (such as ``"rule"``),
    which the digest leaves out. Human-readable labels like
    ``"Interim Final Rule"`` are accepted and normalised.
    """

    document_number: str
    title: str
    document_type: str
    agencies: tuple[str, ...]
    publication_date: str
    comments_close_on: str | None = None
    cfr_titles: tuple[int, ...] = ()
    docket_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        document_type = _text(self.document_type, "document_type").lower()
        normalized = {
            "document_number": _text(self.document_number, "document_number"),
            "title": _text(self.title, "title"),
            "document_type": "_".join(document_type.replace("-", " ").split()),
            "agencies": _text_tuple(self.agencies, "agencies"),
            "publication_date": _parse_date(self.publication_date, "publication_date").isoformat(),
            "comments_close_on": None
            if self.comments_close_on is None
            else _parse_date(self.comments_close_on, "comments_close_on").isoformat(),
            "cfr_titles": _cfr_title_tuple(self.cfr_titles, "cfr_titles"),
            "docket_ids": _text_tuple(self.docket_ids, "docket_ids"),
        }
        if not normalized["agencies"]:
            raise ValueError("agencies: at least one agency is required")
        for name, value in normalized.items():
            object.__setattr__(self, name, value)


def _urgency(seconds_remaining: int | None) -> str:
    if seconds_remaining is None:
        return "no_deadline"
    if seconds_remaining < 0:
        return "closed"
    if seconds_remaining <= URGENT_SECONDS:
        return "urgent"
    if seconds_remaining <= CLOSING_SOON_SECONDS:
        return "closing_soon"
    return "open"


def _entry(notice: RuleClockNotice, now: datetime) -> dict[str, Any]:
    close_utc = None
    remaining = None
    if notice.comments_close_on is not None:
        close = _eastern_close_instant(date.fromisoformat(notice.comments_close_on))
        close_utc = _format_instant(close)
        remaining = int((close - now).total_seconds())
    return {
        "document_number": notice.document_number,
        "title": notice.title,
        "document_type": notice.document_type,
        "document_type_label": DOCUMENT_TYPE_LABELS[notice.document_type],
        "agencies": list(notice.agencies),
        "cfr_titles": list(notice.cfr_titles),
        "publication_date": notice.publication_date,
        "comments_close_on": notice.comments_close_on,
        "comment_close_utc": close_utc,
        "seconds_remaining": remaining,
        "urgency": _urgency(remaining),
        "federal_register_url": FEDERAL_REGISTER_URL.format(
            document_number=quote(notice.document_number, safe="")
        ),
        "dockets": [
            {
                "docket_id": docket_id,
                "url": REGULATIONS_GOV_DOCKET_URL.format(docket_id=quote(docket_id, safe="")),
            }
            for docket_id in notice.docket_ids
        ],
    }


def _sort_key(entry: dict[str, Any]) -> tuple[int, str, str]:
    return (
        _URGENCY_RANK[entry["urgency"]],
        entry["comment_close_utc"] or "",
        entry["document_number"],
    )


def _remaining_text(seconds: int) -> str:
    days, rest = divmod(seconds, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    return f"{days}d {hours}h {minutes}m remaining"


def _deadline_text(entry: dict[str, Any]) -> str:
    if entry["comments_close_on"] is None:
        return "No comment deadline listed"
    text = (
        f"Comments close {entry['comments_close_on']} 11:59:59 PM ET "
        f"({entry['comment_close_utc']})"
    )
    if entry["urgency"] == "closed":
        return f"{text}; comment period closed"
    return f"{text}; {_remaining_text(entry['seconds_remaining'])}"


def _details_text(entry: dict[str, Any]) -> str:
    parts = [
        entry["document_type_label"],
        f"FR Doc. {entry['document_number']}",
        f"published {entry['publication_date']}",
        "Agencies: " + "; ".join(entry["agencies"]),
    ]
    if entry["cfr_titles"]:
        parts.append("CFR titles: " + ", ".join(str(title) for title in entry["cfr_titles"]))
    return " | ".join(parts)


def _md(text: str) -> str:
    return "".join(f"\\{char}" if char in _MARKDOWN_SPECIAL else char for char in text)


def _summary_text(entries: list[dict[str, Any]], counts: dict[str, int]) -> str:
    noun = "document" if len(entries) == 1 else "documents"
    breakdown = ", ".join(
        f"{counts[level]} {URGENCY_HEADINGS[level].lower()}" for level in URGENCY_HEADINGS if counts[level]
    )
    return f"{len(entries)} {noun}" + (f": {breakdown}." if breakdown else ".")


def _render_markdown(entries: list[dict[str, Any]], counts: dict[str, int], generated_at: str) -> str:
    lines = ["# RuleClock bulletin", "", f"Generated {generated_at}. {_summary_text(entries, counts)}"]
    if not entries:
        lines += ["", "No matching documents."]
    for level, heading in URGENCY_HEADINGS.items():
        section = [entry for entry in entries if entry["urgency"] == level]
        if not section:
            continue
        lines += ["", f"## {heading}", ""]
        for entry in section:
            lines.append(f"- [{_md(entry['title'])}]({entry['federal_register_url']})")
            lines.append(f"  - {_md(_details_text(entry))}")
            lines.append(f"  - {_md(_deadline_text(entry))}")
            if entry["dockets"]:
                links = ", ".join(
                    f"[{_md(docket['docket_id'])}]({docket['url']})" for docket in entry["dockets"]
                )
                lines.append(f"  - Regulations.gov docket: {links}")
    return "\n".join(lines) + "\n"


def _render_html(entries: list[dict[str, Any]], counts: dict[str, int], generated_at: str) -> str:
    esc = html.escape
    parts = [
        '<section class="ruleclock-bulletin">',
        "<h1>RuleClock bulletin</h1>",
        f"<p>Generated {esc(generated_at)}. {esc(_summary_text(entries, counts))}</p>",
    ]
    if not entries:
        parts.append("<p>No matching documents.</p>")
    for level, heading in URGENCY_HEADINGS.items():
        section = [entry for entry in entries if entry["urgency"] == level]
        if not section:
            continue
        parts += [f"<h2>{esc(heading)}</h2>", f'<ul class="ruleclock-{level}">']
        for entry in section:
            item = [
                f'<li><a href="{esc(entry["federal_register_url"])}">{esc(entry["title"])}</a>',
                f"<p>{esc(_details_text(entry))}</p>",
                f"<p>{esc(_deadline_text(entry))}</p>",
            ]
            if entry["dockets"]:
                links = ", ".join(
                    f'<a href="{esc(docket["url"])}">{esc(docket["docket_id"])}</a>'
                    for docket in entry["dockets"]
                )
                item.append(f"<p>Regulations.gov docket: {links}</p>")
            parts.append("".join(item) + "</li>")
        parts.append("</ul>")
    parts.append("</section>")
    return "\n".join(parts) + "\n"


def build_ruleclock_digest(
    notices: Iterable[RuleClockNotice],
    *,
    now_iso: str,
    agencies: Iterable[str] | None = None,
    cfr_titles: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Build the RuleClock bulletin for ``notices`` as of ``now_iso``.

    Only proposed rules, interim final rules and notices are included. When
    given, ``agencies`` (case-insensitive names) and ``cfr_titles`` each keep
    documents that match at least one listed value; both filters must pass.
    Entries are ordered by urgency, then comment close time, then document
    number. Duplicate document numbers are rejected.
    """
    now = _parse_now(now_iso)
    agency_filter = None if agencies is None else {
        name.lower() for name in _text_tuple(agencies, "agencies")
    }
    title_filter = None if cfr_titles is None else set(_cfr_title_tuple(cfr_titles, "cfr_titles"))

    entries = []
    seen: set[str] = set()
    for notice in notices:
        if not isinstance(notice, RuleClockNotice):
            raise ValueError(f"notices: expected RuleClockNotice, got {type(notice).__name__}")
        if notice.document_number in seen:
            raise ValueError(f"notices: duplicate document_number {notice.document_number!r}")
        seen.add(notice.document_number)
        if notice.document_type not in DOCUMENT_TYPE_LABELS:
            continue
        if agency_filter is not None and not agency_filter & {a.lower() for a in notice.agencies}:
            continue
        if title_filter is not None and not title_filter & set(notice.cfr_titles):
            continue
        entries.append(_entry(notice, now))
    entries.sort(key=_sort_key)

    counts = {level: 0 for level in URGENCY_HEADINGS}
    for entry in entries:
        counts[entry["urgency"]] += 1
    generated_at = _format_instant(now)
    return {
        "generated_at": generated_at,
        "entries": entries,
        "counts": counts,
        "markdown": _render_markdown(entries, counts, generated_at),
        "html": _render_html(entries, counts, generated_at),
    }
