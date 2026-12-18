"""Plain-text and HTML subscriber email digests (Sunlight on Government).

The renderer summarizes two kinds of public-record activity for a subscriber:

- agenda changes, one mapping per agenda::

      {"agenda_id": "CC-2026-12-21", "meeting_date": "2026-12-21",
       "official_url": "https://records.example.gov/agenda/123",
       "added": ["2026-101"], "removed": [], "modified": ["2026-090"],
       "reordered": []}

- comment deadlines, one mapping per document::

      {"document_id": "EPA-HQ-OW-2026-0101-0001", "close_date": "2026-12-19",
       "official_url": "https://www.regulations.gov/commenton/..."}

Output is strictly counts, IDs, dates and official URLs. Any other fields in
the input (titles, summaries, notes) are ignored and never rendered, so the
digest carries no commentary. ``official_url`` is optional but must be an
``https://`` URL when given. The digest date is always an argument and every
collection is sorted, so rendering is deterministic. Only the Python standard
library is used.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

__all__ = ["EmailDigest", "render_email_digest"]

DEFAULT_WINDOW_DAYS = 7

CHANGE_KINDS = ("added", "removed", "modified", "reordered")


@dataclass(frozen=True)
class EmailDigest:
    """A rendered digest: subject line, plain-text body and HTML body."""

    subject: str
    text: str
    html: str


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    if any(not char.isprintable() for char in value):
        raise ValueError(f"{label}: must not contain control characters")
    return value.strip()


def _id_list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list of IDs")
    return sorted({_text(item, f"{label}[{index}]") for index, item in enumerate(value)})


def _https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    url = _text(value, label)
    if not url.lower().startswith("https://") or len(url) <= len("https://") or " " in url:
        raise ValueError(f"{label}: must be an https:// URL")
    return url


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        raise ValueError(f"{label}: must be a date, not a datetime")
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _records(value: Any, label: str) -> list[Mapping[str, Any]]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be an iterable of objects")
    records = list(value)
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"{label}[{index}]: must be an object")
    return records


def _dedupe(entries: list[dict[str, Any]], key: str, label: str) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for entry in entries:
        existing = unique.get(entry[key])
        if existing is not None and existing != entry:
            raise ValueError(f"{label}: conflicting records for {entry[key]}")
        unique[entry[key]] = entry
    return list(unique.values())


def _normalize_agenda(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "agenda_id": _text(record.get("agenda_id"), f"{label}.agenda_id"),
        "meeting_date": _parse_date(record.get("meeting_date"), f"{label}.meeting_date"),
        "official_url": _https_url(record.get("official_url"), f"{label}.official_url"),
        **{kind: _id_list(record.get(kind), f"{label}.{kind}") for kind in CHANGE_KINDS},
    }


def _normalize_deadline(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    return {
        "document_id": _text(record.get("document_id"), f"{label}.document_id"),
        "close_date": _parse_date(record.get("close_date"), f"{label}.close_date"),
        "official_url": _https_url(record.get("official_url"), f"{label}.official_url"),
    }


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _days_left(days: int) -> str:
    return "closes today" if days == 0 else f"{_plural(days, 'day')} left"


def _render_text(
    digest_date: date,
    window_days: int,
    agendas: list[dict[str, Any]],
    totals: dict[str, int],
    deadlines: list[dict[str, Any]],
    excluded: int,
) -> str:
    lines = [f"Sunlight digest for {digest_date.isoformat()}", ""]
    change_count = sum(totals.values())
    breakdown = ", ".join(f"{kind} {totals[kind]}" for kind in CHANGE_KINDS)
    lines.append(
        f"Agenda changes: {_plural(change_count, 'change')} across "
        f"{_plural(len(agendas), 'agenda')} ({breakdown})"
    )
    for agenda in agendas:
        lines.append("")
        lines.append(
            f"- Agenda {agenda['agenda_id']} (meeting {agenda['meeting_date'].isoformat()})"
        )
        for kind in CHANGE_KINDS:
            if agenda[kind]:
                lines.append(
                    f"  {kind.capitalize()} ({len(agenda[kind])}): {', '.join(agenda[kind])}"
                )
        lines.append(f"  Official URL: {agenda['official_url'] or 'not published'}")
    lines.append("")
    lines.append(
        f"Comment deadlines within {_plural(window_days, 'day')}: {len(deadlines)}"
        f" ({excluded} outside window)"
    )
    for deadline in deadlines:
        lines.append("")
        lines.append(
            f"- {deadline['document_id']}: closes {deadline['close_date'].isoformat()}"
            f" ({_days_left(deadline['days_remaining'])})"
        )
        lines.append(f"  Official URL: {deadline['official_url'] or 'not published'}")
    return "\n".join(lines) + "\n"


def _html_link(url: str | None) -> str:
    if url is None:
        return "not published"
    escaped = html.escape(url, quote=True)
    return f'<a href="{escaped}">{escaped}</a>'


def _render_html(
    digest_date: date,
    window_days: int,
    agendas: list[dict[str, Any]],
    totals: dict[str, int],
    deadlines: list[dict[str, Any]],
    excluded: int,
) -> str:
    esc = html.escape
    title = f"Sunlight digest for {digest_date.isoformat()}"
    change_count = sum(totals.values())
    breakdown = ", ".join(f"{kind} {totals[kind]}" for kind in CHANGE_KINDS)
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        '<head><meta charset="utf-8"><title>' + esc(title) + "</title></head>",
        "<body>",
        f"<h1>{esc(title)}</h1>",
        "<h2>Agenda changes</h2>",
        f"<p>{_plural(change_count, 'change')} across "
        f"{_plural(len(agendas), 'agenda')} ({breakdown})</p>",
    ]
    if agendas:
        parts.append("<ul>")
        for agenda in agendas:
            parts.append(
                f"<li><strong>{esc(agenda['agenda_id'])}</strong>"
                f" (meeting {agenda['meeting_date'].isoformat()})<ul>"
            )
            for kind in CHANGE_KINDS:
                if agenda[kind]:
                    ids = ", ".join(esc(item) for item in agenda[kind])
                    parts.append(f"<li>{kind.capitalize()} ({len(agenda[kind])}): {ids}</li>")
            parts.append(f"<li>Official URL: {_html_link(agenda['official_url'])}</li>")
            parts.append("</ul></li>")
        parts.append("</ul>")
    parts.append("<h2>Comment deadlines</h2>")
    parts.append(
        f"<p>{len(deadlines)} within {_plural(window_days, 'day')}"
        f" ({excluded} outside window)</p>"
    )
    if deadlines:
        parts.append("<ul>")
        for deadline in deadlines:
            parts.append(
                f"<li><strong>{esc(deadline['document_id'])}</strong>:"
                f" closes {deadline['close_date'].isoformat()}"
                f" ({_days_left(deadline['days_remaining'])})"
                f" &mdash; {_html_link(deadline['official_url'])}</li>"
            )
        parts.append("</ul>")
    parts.extend(["</body>", "</html>"])
    return "\n".join(parts) + "\n"


def render_email_digest(
    agenda_changes: Iterable[Mapping[str, Any]],
    comment_deadlines: Iterable[Mapping[str, Any]],
    digest_date: date | str,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> EmailDigest:
    """Render the subscriber digest for ``digest_date``.

    Agendas without any change are omitted. A deadline is listed while
    ``0 <= days_remaining <= window_days``; closed or more distant deadlines
    are only counted as "outside window". Agendas are sorted by meeting date
    then ID, deadlines by close date then ID, and change IDs alphabetically.
    Identical repeated records collapse to one; repeated IDs with conflicting
    content raise ``ValueError``.
    """
    if isinstance(window_days, bool) or not isinstance(window_days, int):
        raise ValueError("window_days: must be an integer")
    if window_days < 0:
        raise ValueError("window_days: must not be negative")
    today = _parse_date(digest_date, "digest_date")

    agendas = _dedupe(
        [
            _normalize_agenda(record, f"agenda_changes[{index}]")
            for index, record in enumerate(_records(agenda_changes, "agenda_changes"))
        ],
        "agenda_id",
        "agenda_changes",
    )
    agendas = sorted(
        (agenda for agenda in agendas if any(agenda[kind] for kind in CHANGE_KINDS)),
        key=lambda agenda: (agenda["meeting_date"], agenda["agenda_id"]),
    )
    totals = {kind: sum(len(agenda[kind]) for agenda in agendas) for kind in CHANGE_KINDS}

    deadlines = []
    excluded = 0
    for deadline in _dedupe(
        [
            _normalize_deadline(record, f"comment_deadlines[{index}]")
            for index, record in enumerate(_records(comment_deadlines, "comment_deadlines"))
        ],
        "document_id",
        "comment_deadlines",
    ):
        days = (deadline["close_date"] - today).days
        if 0 <= days <= window_days:
            deadlines.append({**deadline, "days_remaining": days})
        else:
            excluded += 1
    deadlines.sort(key=lambda deadline: (deadline["close_date"], deadline["document_id"]))

    subject = (
        f"Sunlight digest {today.isoformat()}: "
        f"{_plural(sum(totals.values()), 'agenda change')}, "
        f"{_plural(len(deadlines), 'comment deadline')}"
    )
    args = (today, window_days, agendas, totals, deadlines, excluded)
    return EmailDigest(subject=subject, text=_render_text(*args), html=_render_html(*args))
