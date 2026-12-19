"""Weekly resident digests (Markdown/email and HTML) for one jurisdiction.

A digest covers the seven days starting at ``DigestInput.week_start`` and has
four sections, each built from caller-supplied public-record mappings:

- upcoming meetings (``body``, ``starts_at``, optional ``location``,
  ``remote_url``) whose start falls inside the week (by its local date);
- new agenda items (``item_id``, ``title``, ``body``, ``meeting_date``);
- recorded votes (``item_id``, ``body``, ``vote_date``, ``result`` and
  optional ``yes``/``no``/``abstain``/``absent`` tallies);
- public-comment deadlines (``title``, ``closes_at``, optional
  ``comment_url``) closing inside the week and not before ``generated_at``.

Every record must carry ``source_url`` (the exact official ``https://`` page it
came from) and ``retrieved_at`` (an ISO 8601 timestamp with offset), and both
are cited next to the entry. Only the listed fields are rendered; any other
input (summaries, notes, opinions) is ignored, so the digest carries no
commentary. The clock is part of the input and every section is sorted, so
output is deterministic. Only the Python standard library is used.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

__all__ = ["DigestInput", "compose_resident_digest_md", "compose_resident_digest_html"]

WEEK = timedelta(days=7)

TALLY_FIELDS = ("yes", "no", "abstain", "absent")

_MARKDOWN_SPECIAL = set("\\`*_[]<>|~")


@dataclass(frozen=True)
class DigestInput:
    """Raw inputs for one weekly digest of one subscribed jurisdiction."""

    jurisdiction: str
    week_start: date
    generated_at: datetime
    meetings: Iterable[Mapping[str, Any]] = field(default_factory=tuple)
    agenda_items: Iterable[Mapping[str, Any]] = field(default_factory=tuple)
    votes: Iterable[Mapping[str, Any]] = field(default_factory=tuple)
    comment_deadlines: Iterable[Mapping[str, Any]] = field(default_factory=tuple)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    if any(not char.isprintable() for char in value):
        raise ValueError(f"{label}: must not contain control characters")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    url = _text(value, label)
    if (
        not url.lower().startswith("https://")
        or len(url) <= len("https://")
        or any(char in url for char in ' <>"')
    ):
        raise ValueError(f"{label}: must be an https:// URL")
    return url


def _required_url(value: Any, label: str) -> str:
    if value is None:
        raise ValueError(f"{label}: is required")
    return _https_url(value, label)


def _parse_instant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = _text(value, label)
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        raise ValueError(f"{label}: must be a date, not a datetime")
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _count(value: Any, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: must be a non-negative integer")
    return value


def _records(value: Any, label: str) -> list[Mapping[str, Any]]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be an iterable of objects")
    records = list(value)
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"{label}[{index}]: must be an object")
    return records


def _provenance(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "source_url": _required_url(record.get("source_url"), f"{label}.source_url"),
        "retrieved_at": _parse_instant(record.get("retrieved_at"), f"{label}.retrieved_at"),
    }


def _meeting(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "body": _text(record.get("body"), f"{label}.body"),
        "starts_at": _parse_instant(record.get("starts_at"), f"{label}.starts_at"),
        "location": _optional_text(record.get("location"), f"{label}.location"),
        "remote_url": _https_url(record.get("remote_url"), f"{label}.remote_url"),
        **_provenance(record, label),
    }


def _agenda_item(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "item_id": _text(record.get("item_id"), f"{label}.item_id"),
        "title": _text(record.get("title"), f"{label}.title"),
        "body": _text(record.get("body"), f"{label}.body"),
        "meeting_date": _parse_date(record.get("meeting_date"), f"{label}.meeting_date"),
        **_provenance(record, label),
    }


def _vote(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "item_id": _text(record.get("item_id"), f"{label}.item_id"),
        "body": _text(record.get("body"), f"{label}.body"),
        "vote_date": _parse_date(record.get("vote_date"), f"{label}.vote_date"),
        "result": _text(record.get("result"), f"{label}.result"),
        "tallies": {
            name: _count(record.get(name), f"{label}.{name}") for name in TALLY_FIELDS
        },
        **_provenance(record, label),
    }


def _deadline(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "title": _text(record.get("title"), f"{label}.title"),
        "closes_at": _parse_instant(record.get("closes_at"), f"{label}.closes_at"),
        "comment_url": _https_url(record.get("comment_url"), f"{label}.comment_url"),
        **_provenance(record, label),
    }


def _normalize(data: DigestInput) -> dict[str, Any]:
    if not isinstance(data, DigestInput):
        raise TypeError("data: must be a DigestInput")
    week_start = _parse_date(data.week_start, "week_start")
    generated_at = _parse_instant(data.generated_at, "generated_at")
    week_end = week_start + WEEK

    def in_week(moment: datetime) -> bool:
        # Compare the local calendar date so evening events are not shifted by UTC.
        return week_start <= moment.date() < week_end

    def build(value: Any, label: str, normalize: Any) -> list[dict[str, Any]]:
        return [
            normalize(record, f"{label}[{index}]")
            for index, record in enumerate(_records(value, label))
        ]

    meetings = [
        meeting
        for meeting in build(data.meetings, "meetings", _meeting)
        if in_week(meeting["starts_at"])
    ]
    deadlines = [
        deadline
        for deadline in build(data.comment_deadlines, "comment_deadlines", _deadline)
        if in_week(deadline["closes_at"]) and deadline["closes_at"] >= generated_at
    ]
    agenda_items = build(data.agenda_items, "agenda_items", _agenda_item)
    votes = build(data.votes, "votes", _vote)

    meetings.sort(key=lambda m: (m["starts_at"], m["body"], m["source_url"]))
    agenda_items.sort(key=lambda a: (a["meeting_date"], a["body"], a["item_id"]))
    votes.sort(key=lambda v: (v["vote_date"], v["body"], v["item_id"]))
    deadlines.sort(key=lambda d: (d["closes_at"], d["title"], d["source_url"]))

    return {
        "jurisdiction": _text(data.jurisdiction, "jurisdiction"),
        "week_start": week_start,
        "week_end": week_end - timedelta(days=1),
        "generated_at": generated_at,
        "sections": [
            ("Upcoming meetings", meetings, _meeting_lines),
            ("New agenda items", agenda_items, _agenda_lines),
            ("Recorded votes", votes, _vote_lines),
            ("Public-comment deadlines closing this week", deadlines, _deadline_lines),
        ],
    }


def _format_instant(moment: datetime) -> str:
    offset = moment.strftime("%z")
    zone = "UTC" if offset == "+0000" else f"UTC{offset[:3]}:{offset[3:]}"
    return f"{moment.strftime('%a %Y-%m-%d %H:%M')} {zone}"


def _format_date(day: date) -> str:
    return day.strftime("%a %Y-%m-%d")


# Each line builder returns (label, value, is_url) rows shared by both renderers.


def _source_rows(entry: Mapping[str, Any]) -> list[tuple[str, str, bool]]:
    return [
        ("Source", entry["source_url"], True),
        ("Source retrieved", _format_instant(entry["retrieved_at"]), False),
    ]


def _meeting_lines(entry: Mapping[str, Any]) -> tuple[str, list[tuple[str, str, bool]]]:
    rows = [("When", _format_instant(entry["starts_at"]), False)]
    if entry["location"] is not None:
        rows.append(("Location", entry["location"], False))
    if entry["remote_url"] is not None:
        rows.append(("Remote access", entry["remote_url"], True))
    return entry["body"], rows + _source_rows(entry)


def _agenda_lines(entry: Mapping[str, Any]) -> tuple[str, list[tuple[str, str, bool]]]:
    rows = [
        ("Body", entry["body"], False),
        ("Meeting date", _format_date(entry["meeting_date"]), False),
    ]
    return f"{entry['item_id']}: {entry['title']}", rows + _source_rows(entry)


def _vote_lines(entry: Mapping[str, Any]) -> tuple[str, list[tuple[str, str, bool]]]:
    rows = [
        ("Body", entry["body"], False),
        ("Vote date", _format_date(entry["vote_date"]), False),
        ("Result", entry["result"], False),
    ]
    tallies = [
        f"{name.capitalize()} {count}"
        for name, count in entry["tallies"].items()
        if count is not None
    ]
    if tallies:
        rows.append(("Tally", ", ".join(tallies), False))
    return entry["item_id"], rows + _source_rows(entry)


def _deadline_lines(entry: Mapping[str, Any]) -> tuple[str, list[tuple[str, str, bool]]]:
    rows = [("Comments close", _format_instant(entry["closes_at"]), False)]
    if entry["comment_url"] is not None:
        rows.append(("Submit comments", entry["comment_url"], True))
    return entry["title"], rows + _source_rows(entry)


def _heading(digest: Mapping[str, Any]) -> tuple[str, str]:
    title = f"Weekly public-record digest: {digest['jurisdiction']}"
    period = (
        f"Week of {_format_date(digest['week_start'])} to "
        f"{_format_date(digest['week_end'])}. "
        f"Generated {_format_instant(digest['generated_at'])}."
    )
    return title, period


def _md_escape(text: str) -> str:
    return "".join(f"\\{char}" if char in _MARKDOWN_SPECIAL else char for char in text)


def compose_resident_digest_md(data: DigestInput) -> str:
    """Render the weekly digest as Markdown suitable for a plain-text email."""
    digest = _normalize(data)
    title, period = _heading(digest)
    lines = [f"# {_md_escape(title)}", "", _md_escape(period)]
    for heading, entries, describe in digest["sections"]:
        lines += ["", f"## {heading} ({len(entries)})", ""]
        if not entries:
            lines.append("None recorded for this period.")
            continue
        for entry in entries:
            name, rows = describe(entry)
            lines.append(f"- **{_md_escape(name)}**")
            for label, value, is_url in rows:
                shown = f"<{value}>" if is_url else _md_escape(value)
                lines.append(f"  - {label}: {shown}")
    return "\n".join(lines) + "\n"


def compose_resident_digest_html(data: DigestInput) -> str:
    """Render the weekly digest as a self-contained HTML fragment."""
    digest = _normalize(data)
    title, period = _heading(digest)
    parts = [
        '<article class="resident-digest">',
        f"<h1>{html.escape(title)}</h1>",
        f"<p>{html.escape(period)}</p>",
    ]
    for heading, entries, describe in digest["sections"]:
        parts.append(f"<h2>{html.escape(heading)} ({len(entries)})</h2>")
        if not entries:
            parts.append("<p>None recorded for this period.</p>")
            continue
        parts.append("<ul>")
        for entry in entries:
            name, rows = describe(entry)
            parts.append(f"<li><strong>{html.escape(name)}</strong><ul>")
            for label, value, is_url in rows:
                escaped = html.escape(value)
                shown = f'<a href="{escaped}">{escaped}</a>' if is_url else escaped
                parts.append(f"<li>{html.escape(label)}: {shown}</li>")
            parts.append("</ul></li>")
        parts.append("</ul>")
    parts.append("</article>")
    return "\n".join(parts) + "\n"
