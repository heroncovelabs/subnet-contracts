"""Weekly Markdown and HTML rollup of public-record updates (Sunlight on Government).

:func:`render_weekly_rollup` summarizes one week of public-record updates
across every jurisdiction in the locked pilot roster
(:data:`~subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`). Each
update is one mapping::

    {"jurisdiction_id": "ny-town-tuxedo", "record_id": "TB-2026-12-14",
     "updated_on": "2026-12-15",
     "official_url": "https://records.example.gov/minutes/2026-12-14"}

The rollup is strictly counts, dates, record IDs and official links. Any other
fields (titles, summaries, notes) are ignored and never rendered, so the
rollup carries no commentary, no personal names and no partisan judgement.
``official_url`` is optional but must be an ``https://`` URL when given.

Every roster jurisdiction appears in every rollup, grouped by tier in roster
order, so a quiet week is reported as ``0`` rather than omitted. Updates dated
outside the seven-day week are only counted. The week start is always an
argument and all collections are sorted, so rendering is deterministic. Only
the Python standard library is used.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS, TIERS, get_jurisdiction

__all__ = ["TIER_LABELS", "WEEK_DAYS", "WeeklyRollup", "render_weekly_rollup"]

WEEK_DAYS = 7

TIER_LABELS = {"local": "Local/County", "state": "State", "federal": "Federal"}

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#()!])")
_URL_FORBIDDEN = re.compile(r"[\s<>\"'\\]")


@dataclass(frozen=True)
class WeeklyRollup:
    """A rendered rollup: title, Markdown body and HTML body."""

    title: str
    markdown: str
    html: str


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    if any(not char.isprintable() for char in value):
        raise ValueError(f"{label}: must not contain control characters")
    return value.strip()


def _https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    url = _text(value, label)
    if (
        not url.lower().startswith("https://")
        or len(url) <= len("https://")
        or _URL_FORBIDDEN.search(url)
    ):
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


def _normalize_update(record: Any, label: str) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        raise ValueError(f"{label}: must be an object")
    jurisdiction_id = _text(record.get("jurisdiction_id"), f"{label}.jurisdiction_id")
    try:
        get_jurisdiction(jurisdiction_id)
    except KeyError:
        raise ValueError(
            f"{label}.jurisdiction_id: not a pilot jurisdiction: {jurisdiction_id!r}"
        ) from None
    return {
        "jurisdiction_id": jurisdiction_id,
        "record_id": _text(record.get("record_id"), f"{label}.record_id"),
        "updated_on": _parse_date(record.get("updated_on"), f"{label}.updated_on"),
        "official_url": _https_url(record.get("official_url"), f"{label}.official_url"),
    }


def _collect(updates: Any) -> list[dict[str, Any]]:
    if isinstance(updates, (str, bytes, Mapping)) or not isinstance(updates, Iterable):
        raise ValueError("updates: must be an iterable of objects")
    unique: dict[tuple[str, str, date], dict[str, Any]] = {}
    for index, record in enumerate(updates):
        entry = _normalize_update(record, f"updates[{index}]")
        key = (entry["jurisdiction_id"], entry["record_id"], entry["updated_on"])
        existing = unique.get(key)
        if existing is not None and existing != entry:
            raise ValueError(
                f"updates[{index}]: conflicting records for {entry['record_id']}"
                f" on {entry['updated_on'].isoformat()}"
            )
        unique[key] = entry
    return sorted(
        unique.values(),
        key=lambda entry: (entry["updated_on"], entry["record_id"], entry["official_url"] or ""),
    )


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _md(value: str) -> str:
    return _MARKDOWN_SPECIAL.sub(r"\\\1", value)


def _md_url(url: str) -> str:
    return url.replace("(", "%28").replace(")", "%29")


def _summary(totals: dict[str, Any]) -> str:
    return (
        f"{_plural(totals['updates'], 'public-record update')} across "
        f"{totals['active']} of {_plural(totals['jurisdictions'], 'pilot jurisdiction')}; "
        f"{totals['quiet']} with no updates; "
        f"{totals['outside']} outside this week."
    )


def _render_markdown(title: str, rows: list[dict[str, Any]], totals: dict[str, Any]) -> str:
    lines = [f"# {title}", "", _summary(totals)]
    for tier in TIERS:
        lines.extend(["", f"## {TIER_LABELS[tier]}", ""])
        lines.append("| Jurisdiction | Updates | Latest update |")
        lines.append("| --- | ---: | --- |")
        tier_rows = [row for row in rows if row["tier"] == tier]
        for row in tier_rows:
            latest = row["latest"].isoformat() if row["latest"] else "none"
            lines.append(f"| {_md(row['name'])} | {row['count']} | {latest} |")
        for row in tier_rows:
            if not row["updates"]:
                continue
            lines.extend(["", f"### {_md(row['name'])}", ""])
            for entry in row["updates"]:
                record_id = _md(entry["record_id"])
                link = (
                    f"[{record_id}]({_md_url(entry['official_url'])})"
                    if entry["official_url"]
                    else f"{record_id} (link not published)"
                )
                lines.append(f"- {entry['updated_on'].isoformat()}: {link}")
    return "\n".join(lines) + "\n"


def _render_html(title: str, rows: list[dict[str, Any]], totals: dict[str, Any]) -> str:
    esc = html.escape
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        '<head><meta charset="utf-8"><title>' + esc(title) + "</title></head>",
        "<body>",
        f"<h1>{esc(title)}</h1>",
        f"<p>{esc(_summary(totals))}</p>",
    ]
    for tier in TIERS:
        parts.append(f"<h2>{esc(TIER_LABELS[tier])}</h2>")
        parts.append(
            "<table><thead><tr><th>Jurisdiction</th><th>Updates</th>"
            "<th>Latest update</th><th>Records</th></tr></thead><tbody>"
        )
        for row in rows:
            if row["tier"] != tier:
                continue
            latest = row["latest"].isoformat() if row["latest"] else "none"
            records = []
            for entry in row["updates"]:
                record_id = esc(entry["record_id"])
                if entry["official_url"]:
                    url = esc(entry["official_url"], quote=True)
                    record_id = f'<a href="{url}">{record_id}</a>'
                records.append(f"{entry['updated_on'].isoformat()}: {record_id}")
            parts.append(
                f"<tr><td>{esc(row['name'])}</td><td>{row['count']}</td>"
                f"<td>{latest}</td><td>{'<br>'.join(records) or 'none'}</td></tr>"
            )
        parts.append("</tbody></table>")
    parts.extend(["</body>", "</html>"])
    return "\n".join(parts) + "\n"


def render_weekly_rollup(
    updates: Iterable[Mapping[str, Any]],
    week_start: date | str,
) -> WeeklyRollup:
    """Render the weekly rollup for the seven days beginning ``week_start``.

    Updates dated ``week_start`` through ``week_start + 6 days`` are counted
    and listed under their jurisdiction, sorted by date then record ID; other
    updates are only counted as "outside this week". Identical repeated
    updates collapse to one; the same jurisdiction, record ID and date with a
    conflicting URL raises :class:`ValueError`, as does any malformed update
    or a jurisdiction id that is not on the pilot roster.
    """
    start = _parse_date(week_start, "week_start")
    end = start + timedelta(days=WEEK_DAYS - 1)
    entries = _collect(updates)
    in_week = [entry for entry in entries if start <= entry["updated_on"] <= end]

    rows = []
    for jurisdiction in PILOT_JURISDICTIONS:
        listed = [e for e in in_week if e["jurisdiction_id"] == jurisdiction.jurisdiction_id]
        rows.append(
            {
                "tier": jurisdiction.tier,
                "name": jurisdiction.name,
                "count": len(listed),
                "latest": listed[-1]["updated_on"] if listed else None,
                "updates": listed,
            }
        )
    active = sum(1 for row in rows if row["count"])
    totals = {
        "updates": len(in_week),
        "jurisdictions": len(rows),
        "active": active,
        "quiet": len(rows) - active,
        "outside": len(entries) - len(in_week),
    }
    title = f"Sunlight weekly rollup: {start.isoformat()} to {end.isoformat()}"
    return WeeklyRollup(
        title=title,
        markdown=_render_markdown(title, rows, totals),
        html=_render_html(title, rows, totals),
    )
