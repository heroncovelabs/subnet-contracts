"""Tier comparison tables for the Public Record Accessibility Index.

:func:`build_accessibility_table` aggregates 5-D accessibility profiles (see
:mod:`subnet_contracts.accessibility_index`) across the three pilot tiers --
Local/County, State and Federal -- into a JSON-serialisable leaderboard. It
measures how well public *records* are published; it never scores people,
carries no personal names and makes no partisan judgement.

The table has two parts:

``tiers``
    One summary per tier, always in :data:`TIERS` order. Each dimension is
    pooled across the tier's jurisdictions (summed numerators over summed
    denominators) so larger record sets weigh proportionally.
``rows``
    One row per jurisdiction, grouped by tier. Within a tier, rows are ranked
    by overall score, highest first; ties share a rank (1, 1, 3) and are
    ordered by jurisdiction id. Jurisdictions with no measured dimension come
    last with ``rank=0`` because they cannot be ranked.

An overall score is the mean of the *measured* dimension ratios; unknown
dimensions stay ``None`` and are never scored as ``0``. Ratios are rounded to
:data:`RATIO_DIGITS` decimals so output is stable across platforms.
:func:`render_accessibility_json` and :func:`render_accessibility_markdown`
render a table deterministically.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from subnet_contracts.accessibility_index import (
    DIMENSIONS,
    METHODOLOGY_VERSION as INDEX_METHODOLOGY_VERSION,
    AccessibilityProfile,
)
from subnet_contracts.canonical_json import canonical_dumps
from subnet_contracts.sunlight.pilot_roster import TIERS

__all__ = [
    "METHODOLOGY_VERSION",
    "RATIO_DIGITS",
    "TIER_LABELS",
    "build_accessibility_table",
    "render_accessibility_json",
    "render_accessibility_markdown",
]

METHODOLOGY_VERSION = "sunlight.accessibility-leaderboard.v1"
RATIO_DIGITS = 4

TIER_LABELS = {"local": "Local/County", "state": "State", "federal": "Federal"}

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def _ratio(numerator: int, denominator: int) -> Optional[float]:
    return round(numerator / denominator, RATIO_DIGITS) if denominator else None


def _overall(ratios: Iterable[Optional[float]]) -> Optional[float]:
    measured = [ratio for ratio in ratios if ratio is not None]
    if not measured:
        return None
    return round(math.fsum(measured) / len(measured), RATIO_DIGITS)


def _jurisdiction_row(tier: str, profile: AccessibilityProfile) -> dict[str, Any]:
    dimensions = {
        name: _ratio(profile.dimension(name).numerator, profile.dimension(name).denominator)
        for name in DIMENSIONS
    }
    return {
        "rank": 0,
        "tier": tier,
        "jurisdiction_id": profile.jurisdiction_id,
        "jurisdiction_kind": profile.jurisdiction_kind,
        "dimensions": dimensions,
        "overall": _overall(dimensions.values()),
    }


def _rank_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    scored = sorted(
        (row for row in rows if row["overall"] is not None),
        key=lambda row: (-row["overall"], row["jurisdiction_id"]),
    )
    unscored = sorted(
        (row for row in rows if row["overall"] is None),
        key=lambda row: row["jurisdiction_id"],
    )
    for position, row in enumerate(scored, start=1):
        previous = scored[position - 2] if position > 1 else None
        if previous is not None and previous["overall"] == row["overall"]:
            row["rank"] = previous["rank"]
        else:
            row["rank"] = position
    return scored + unscored


def _tier_summary(tier: str, profiles: list[AccessibilityProfile]) -> dict[str, Any]:
    dimensions: dict[str, dict[str, Any]] = {}
    for name in DIMENSIONS:
        numerator = sum(profile.dimension(name).numerator for profile in profiles)
        denominator = sum(profile.dimension(name).denominator for profile in profiles)
        dimensions[name] = {
            "numerator": numerator,
            "denominator": denominator,
            "ratio": _ratio(numerator, denominator),
            "status": "measured" if denominator else "unknown",
        }
    return {
        "tier": tier,
        "label": TIER_LABELS[tier],
        "jurisdictions": len(profiles),
        "dimensions": dimensions,
        "overall": _overall(entry["ratio"] for entry in dimensions.values()),
    }


def build_accessibility_table(
    profiles_by_tier: Mapping[str, Iterable[AccessibilityProfile]],
) -> dict[str, Any]:
    """Aggregate accessibility profiles into a per-tier comparison table.

    ``profiles_by_tier`` maps tier names from :data:`TIERS` to profiles built
    by :func:`~subnet_contracts.accessibility_index.compute_accessibility_profile`.
    Absent tiers are reported with zero jurisdictions. Raises
    :class:`TypeError` for malformed input and :class:`ValueError` for unknown
    tiers, duplicate jurisdiction ids or profiles from another methodology.
    """
    if not isinstance(profiles_by_tier, Mapping):
        raise TypeError("profiles_by_tier must be a mapping of tier to profiles")

    grouped: dict[str, list[AccessibilityProfile]] = {tier: [] for tier in TIERS}
    seen: set[str] = set()
    for tier, profiles in profiles_by_tier.items():
        if tier not in grouped:
            raise ValueError(f"tier must be one of {', '.join(TIERS)}; got {tier!r}")
        if profiles is None or isinstance(profiles, (str, bytes, Mapping)):
            raise TypeError(f"profiles for tier {tier!r} must be an iterable of profiles")
        for profile in profiles:
            if not isinstance(profile, AccessibilityProfile):
                raise TypeError(f"tier {tier!r} contains a non-AccessibilityProfile entry")
            if profile.methodology_version != INDEX_METHODOLOGY_VERSION:
                raise ValueError(
                    f"profile {profile.jurisdiction_id!r} uses methodology "
                    f"{profile.methodology_version!r}, expected {INDEX_METHODOLOGY_VERSION!r}"
                )
            if profile.jurisdiction_id in seen:
                raise ValueError(f"duplicate jurisdiction_id {profile.jurisdiction_id!r}")
            seen.add(profile.jurisdiction_id)
            grouped[tier].append(profile)

    rows: list[dict[str, Any]] = []
    for tier in TIERS:
        rows.extend(_rank_rows([_jurisdiction_row(tier, p) for p in grouped[tier]]))
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "index_methodology_version": INDEX_METHODOLOGY_VERSION,
        "dimensions": list(DIMENSIONS),
        "tiers": [_tier_summary(tier, grouped[tier]) for tier in TIERS],
        "rows": rows,
    }


def render_accessibility_json(table: Mapping[str, Any]) -> str:
    """Return the table as canonical JSON (sorted keys, no extra whitespace)."""
    return canonical_dumps(table)


def _cell(value: Any) -> str:
    """Escape untrusted text for a single-line markdown table cell."""
    text = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def _percent(ratio: Optional[float]) -> str:
    return "unknown" if ratio is None else f"{ratio * 100:.2f}%"


def render_accessibility_markdown(table: Mapping[str, Any]) -> str:
    """Render the table as deterministic, escaped GitHub-style markdown."""
    dimensions = table["dimensions"]
    header = " | ".join(_cell(name) for name in dimensions)
    align = " | ".join("---:" for _ in dimensions)
    lines = [
        "# Public Record Accessibility Leaderboard",
        "",
        f"Methodology: {_cell(table['methodology_version'])}"
        f" (index {_cell(table['index_methodology_version'])})",
        "",
        "## Tier comparison",
        "",
        f"| Tier | Jurisdictions | {header} | Overall |",
        f"| --- | ---: | {align} | ---: |",
    ]
    for summary in table["tiers"]:
        scores = " | ".join(
            _percent(summary["dimensions"][name]["ratio"]) for name in dimensions
        )
        lines.append(
            f"| {_cell(summary['label'])} | {summary['jurisdictions']}"
            f" | {scores} | {_percent(summary['overall'])} |"
        )
    lines += ["", "## Jurisdictions", ""]
    if not table["rows"]:
        lines.append("No jurisdictions measured.")
        return "\n".join(lines) + "\n"
    lines += [
        f"| Tier | Rank | Jurisdiction | Kind | {header} | Overall |",
        f"| --- | ---: | --- | --- | {align} | ---: |",
    ]
    for row in table["rows"]:
        rank = str(row["rank"]) if row["rank"] else "unranked"
        scores = " | ".join(_percent(row["dimensions"][name]) for name in dimensions)
        lines.append(
            f"| {_cell(TIER_LABELS[row['tier']])} | {rank} | {_cell(row['jurisdiction_id'])}"
            f" | {_cell(row['jurisdiction_kind'])} | {scores} | {_percent(row['overall'])} |"
        )
    return "\n".join(lines) + "\n"
