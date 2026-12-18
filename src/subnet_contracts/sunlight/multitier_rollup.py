"""Daily multi-tier briefing for the Sunlight on Government pilot roster.

:func:`build_multitier_briefing` rolls per-jurisdiction reports up into one
briefing across the three pilot tiers:

``local``
    Local/County bodies (villages, towns, counties, community boards and city
    councils).
``state``
    New York, South Carolina, Florida and Wyoming.
``federal``
    Congressional districts NY-18, NY-01, NY-12, SC-01 and WY-AL.

Each report is a mapping with:

- ``jurisdiction_id``: a roster id from
  :data:`~subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`
  (the nationwide record feeds are not part of this rollup);
- ``diff_counts``: optional mapping of diff category (for example
  ``"agenda"`` or ``"budget"``) to a non-negative integer count of record
  changes detected since the previous snapshot;
- ``comment_deadlines``: optional list of public-comment windows, each with
  ``record_id``, ``title``, ``comment_deadline`` (ISO 8601 timestamp with a
  UTC offset) and an optional ``https://`` ``comment_url``.

Only those fields are read, so the briefing carries public-record counts,
titles and links only: no personal names and no commentary. The clock is
always an argument and every collection is emitted in a fixed order, so the
same inputs produce byte-identical JSON and markdown.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from subnet_contracts.canonical_json import canonical_dumps
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS, TIERS

__all__ = ["build_multitier_briefing"]

METHODOLOGY_VERSION = "sunlight.multitier-rollup.v1"

TIER_LABELS = {"local": "Local/County", "state": "State", "federal": "Federal"}

_COVERED = tuple(j for j in PILOT_JURISDICTIONS if j.kind != "record_feed")
_COVERED_IDS = {j.jurisdiction_id: j for j in _COVERED}
_ROSTER_ORDER = {j.jurisdiction_id: index for index, j in enumerate(_COVERED)}

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label}: must be an integer")
    if value < 0:
        raise ValueError(f"{label}: must be non-negative")
    return value


def _https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    url = _text(value, label)
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        raise ValueError(f"{label}: must be an https:// URL")
    return url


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
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_instant(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _diff_counts(value: Any, label: str) -> dict[str, int]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    counts: dict[str, int] = {}
    for raw_category, raw_count in value.items():
        category = _text(raw_category, f"{label} key").lower()
        if category in counts:
            raise ValueError(f"{label}: duplicate category {category!r}")
        counts[category] = _count(raw_count, f"{label}.{category}")
    return dict(sorted(counts.items()))


def _deadlines(value: Any, label: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list of objects")
    deadlines: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(value):
        where = f"{label}[{index}]"
        if not isinstance(item, Mapping):
            raise ValueError(f"{where}: must be an object")
        deadline = {
            "record_id": _text(item.get("record_id"), f"{where}.record_id"),
            "title": _text(item.get("title"), f"{where}.title"),
            "close": _parse_instant(item.get("comment_deadline"), f"{where}.comment_deadline"),
            "comment_url": _https_url(item.get("comment_url"), f"{where}.comment_url"),
        }
        previous = deadlines.get(deadline["record_id"])
        if previous is not None and previous != deadline:
            raise ValueError(f"{label}: conflicting entries for {deadline['record_id']!r}")
        deadlines[deadline["record_id"]] = deadline
    return list(deadlines.values())


def _normalize_reports(reports: Any) -> dict[str, dict[str, Any]]:
    if isinstance(reports, (str, bytes, Mapping)) or not isinstance(reports, Iterable):
        raise ValueError("reports: must be an iterable of report objects")
    normalized: dict[str, dict[str, Any]] = {}
    for index, report in enumerate(reports):
        if not isinstance(report, Mapping):
            raise ValueError(f"reports[{index}]: must be an object")
        jurisdiction_id = _text(report.get("jurisdiction_id"), f"reports[{index}].jurisdiction_id")
        if jurisdiction_id not in _COVERED_IDS:
            raise ValueError(f"reports[{index}]: unknown jurisdiction_id {jurisdiction_id!r}")
        if jurisdiction_id in normalized:
            raise ValueError(f"reports: duplicate jurisdiction_id {jurisdiction_id!r}")
        normalized[jurisdiction_id] = {
            "diff_counts": _diff_counts(report.get("diff_counts"), f"{jurisdiction_id}.diff_counts"),
            "deadlines": _deadlines(
                report.get("comment_deadlines"), f"{jurisdiction_id}.comment_deadlines"
            ),
        }
    return normalized


def _sum_categories(rows: Iterable[Mapping[str, int]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for counts in rows:
        for category, count in counts.items():
            totals[category] = totals.get(category, 0) + count
    return dict(sorted(totals.items()))


def _cell(value: Any) -> str:
    """Escape untrusted text for a single-line markdown table cell."""
    text = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def _render_markdown(briefing: Mapping[str, Any]) -> str:
    totals = briefing["totals"]
    lines = [
        f"# Sunlight Multi-Tier Briefing {_cell(briefing['briefing_date'])}",
        "",
        f"Reference time: {_cell(briefing['reference_utc'])}",
        f"Methodology: {_cell(briefing['methodology_version'])}",
        "",
        f"- Civic diffs: {totals['diff_count']}",
        f"- Open comment deadlines: {totals['open_comment_deadlines']}",
        f"- Closed comment deadlines excluded: {totals['closed_comment_deadlines']}",
        f"- Jurisdictions reporting: {totals['jurisdictions_reporting']}"
        f" of {totals['jurisdictions']}",
        "",
        "## Tier rollup",
        "",
        "| Tier | Reporting | Civic diffs | Open comment deadlines |",
        "| --- | ---: | ---: | ---: |",
    ]
    for tier in briefing["tiers"]:
        lines.append(
            f"| {_cell(tier['label'])} | {tier['jurisdictions_reporting']}"
            f" of {len(tier['jurisdictions'])} | {tier['diff_count']}"
            f" | {tier['open_comment_deadlines']} |"
        )
    lines += [
        "",
        "## Jurisdictions",
        "",
        "| Tier | Jurisdiction | Reported | Civic diffs | Open comment deadlines |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for tier in briefing["tiers"]:
        for row in tier["jurisdictions"]:
            lines.append(
                f"| {_cell(tier['label'])} | {_cell(row['name'])}"
                f" | {'yes' if row['reported'] else 'no'} | {row['diff_count']}"
                f" | {row['open_comment_deadlines']} |"
            )
    lines += ["", "## Open comment deadlines", ""]
    if not briefing["open_comment_deadlines"]:
        lines.append("No open comment deadlines.")
        return "\n".join(lines) + "\n"
    lines += [
        "| Closes (UTC) | Tier | Jurisdiction | Record | Title | Comment URL |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in briefing["open_comment_deadlines"]:
        url = "none" if entry["comment_url"] is None else _cell(entry["comment_url"])
        lines.append(
            f"| {_cell(entry['comment_close_utc'])} | {_cell(TIER_LABELS[entry['tier']])}"
            f" | {_cell(entry['jurisdiction_id'])} | {_cell(entry['record_id'])}"
            f" | {_cell(entry['title'])} | {url} |"
        )
    return "\n".join(lines) + "\n"


def build_multitier_briefing(
    reports: Iterable[Mapping[str, Any]],
    reference_utc: datetime | str,
) -> dict[str, Any]:
    """Roll per-jurisdiction reports up into one daily briefing.

    Returns ``{"briefing": ..., "json": ..., "markdown": ...}`` where
    ``briefing`` is the structured rollup, ``json`` its canonical JSON text and
    ``markdown`` an escaped markdown digest of the same data. Every covered
    jurisdiction appears in roster order; one without a report is listed with
    ``reported: false`` and zero counts. A comment window is open while its
    deadline is at or after ``reference_utc``; open windows are sorted by
    deadline, then roster order, then record id. Unknown or duplicate
    jurisdiction ids, malformed counts and conflicting repeated deadlines
    raise ``ValueError``.
    """
    reference = _parse_instant(reference_utc, "reference_utc")
    normalized = _normalize_reports(reports)

    open_deadlines: list[dict[str, Any]] = []
    closed = 0
    tiers = []
    for tier in TIERS:
        rows = []
        for jurisdiction in (j for j in _COVERED if j.tier == tier):
            report = normalized.get(jurisdiction.jurisdiction_id)
            diff_counts = report["diff_counts"] if report else {}
            open_count = 0
            for deadline in report["deadlines"] if report else []:
                remaining = int((deadline["close"] - reference).total_seconds())
                if remaining < 0:
                    closed += 1
                    continue
                open_count += 1
                open_deadlines.append(
                    {
                        "tier": tier,
                        "jurisdiction_id": jurisdiction.jurisdiction_id,
                        "record_id": deadline["record_id"],
                        "title": deadline["title"],
                        "comment_close_utc": _format_instant(deadline["close"]),
                        "seconds_remaining": remaining,
                        "comment_url": deadline["comment_url"],
                    }
                )
            rows.append(
                {
                    "jurisdiction_id": jurisdiction.jurisdiction_id,
                    "name": jurisdiction.name,
                    "kind": jurisdiction.kind,
                    "state": jurisdiction.state,
                    "reported": report is not None,
                    "diff_counts": diff_counts,
                    "diff_count": sum(diff_counts.values()),
                    "open_comment_deadlines": open_count,
                }
            )
        tiers.append(
            {
                "tier": tier,
                "label": TIER_LABELS[tier],
                "jurisdictions_reporting": sum(1 for row in rows if row["reported"]),
                "diff_counts": _sum_categories(row["diff_counts"] for row in rows),
                "diff_count": sum(row["diff_count"] for row in rows),
                "open_comment_deadlines": sum(row["open_comment_deadlines"] for row in rows),
                "jurisdictions": rows,
            }
        )
    open_deadlines.sort(
        key=lambda e: (
            e["seconds_remaining"],
            _ROSTER_ORDER[e["jurisdiction_id"]],
            e["record_id"],
        )
    )

    briefing = {
        "methodology_version": METHODOLOGY_VERSION,
        "briefing_date": reference.date().isoformat(),
        "reference_utc": _format_instant(reference),
        "totals": {
            "jurisdictions": len(_COVERED),
            "jurisdictions_reporting": len(normalized),
            "diff_counts": _sum_categories(tier["diff_counts"] for tier in tiers),
            "diff_count": sum(tier["diff_count"] for tier in tiers),
            "open_comment_deadlines": len(open_deadlines),
            "closed_comment_deadlines": closed,
        },
        "tiers": tiers,
        "open_comment_deadlines": open_deadlines,
    }
    return {
        "briefing": briefing,
        "json": canonical_dumps(briefing),
        "markdown": _render_markdown(briefing),
    }
