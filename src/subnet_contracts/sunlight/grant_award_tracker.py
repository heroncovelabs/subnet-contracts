"""Deterministic federal/state grant award totals for Sunlight on Government.

The public entry point is :func:`summarize_regional_grants`.  It normalizes
municipal grant award records onto the five pilot counties/districts listed in
:data:`PILOT_REGIONS`, totals the awarded amounts exactly with
:class:`decimal.Decimal`, and classifies every award's period of performance
against an explicit ``as_of`` date.  Only the recorded award fields are
measured; records carry no personal names and no judgement is made about any
recipient or awarding agency.

Records
-------
Each record is a mapping with:

``award_id``
    Non-empty string, unique across the input.
``region``
    A region id from :data:`PILOT_REGIONS` or a recognized name such as
    ``"Orange County, NY"`` or ``"New York County"`` (case, punctuation and
    spacing are ignored).
``level``
    ``"federal"`` or ``"state"`` (case-insensitive).
``amount``
    Non-negative whole-cent amount as a :class:`~decimal.Decimal`, ``int`` or
    numeric string (``"$1,250.50"`` is accepted).  Floats are rejected because
    they cannot represent cents exactly.
``period_start`` / ``period_end``
    Period of performance as :class:`datetime.date` values or ``YYYY-MM-DD``
    strings; both ends are inclusive and ``period_end`` may not precede
    ``period_start``.

Period status
-------------
Relative to ``as_of``, an award is ``"upcoming"`` before its start date,
``"active"`` from its start through its end date inclusive, and
``"completed"`` after its end date.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Iterable, Mapping

__all__ = [
    "FUNDING_LEVELS",
    "PERIOD_STATUSES",
    "PILOT_REGIONS",
    "Region",
    "summarize_regional_grants",
]

FUNDING_LEVELS: tuple[str, ...] = ("federal", "state")

STATUS_UPCOMING = "upcoming"
STATUS_ACTIVE = "active"
STATUS_COMPLETED = "completed"
PERIOD_STATUSES: tuple[str, ...] = (STATUS_UPCOMING, STATUS_ACTIVE, STATUS_COMPLETED)

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Region:
    """One pilot county or district that grant awards are normalized onto."""

    region_id: str
    name: str
    state: str
    aliases: tuple[str, ...]


PILOT_REGIONS: tuple[Region, ...] = (
    Region("ny-county-orange", "Orange County", "NY", ("orange county ny", "orange ny")),
    Region("ny-county-suffolk", "Suffolk County", "NY", ("suffolk county ny", "suffolk ny")),
    Region(
        "ny-borough-manhattan",
        "Manhattan (New York County)",
        "NY",
        ("manhattan", "manhattan ny", "new york county", "new york county ny"),
    ),
    Region("sc-county-beaufort", "Beaufort County", "SC", ("beaufort county sc", "beaufort sc")),
    Region("wy-county-teton", "Teton County", "WY", ("teton county wy", "teton wy")),
)


def _region_key(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


_REGION_LOOKUP: Mapping[str, Region] = MappingProxyType(
    {
        _region_key(key): region
        for region in PILOT_REGIONS
        for key in (region.region_id, *region.aliases)
    }
)


def _parse_region(value: Any, index: int) -> Region:
    if not isinstance(value, str):
        raise TypeError(f"record {index}: region must be a string")
    try:
        return _REGION_LOOKUP[_region_key(value)]
    except KeyError:
        raise ValueError(f"record {index}: region is not a pilot region: {value!r}") from None


def _parse_level(value: Any, index: int) -> str:
    if not isinstance(value, str):
        raise TypeError(f"record {index}: level must be a string")
    level = value.strip().lower()
    if level not in FUNDING_LEVELS:
        raise ValueError(f"record {index}: level must be one of {', '.join(FUNDING_LEVELS)}")
    return level


def _parse_amount(value: Any, index: int) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"record {index}: amount must be a Decimal, int or string, not {type(value).__name__}")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "").removeprefix("$")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"record {index}: amount is not a number: {value!r}") from None
    else:
        raise TypeError(f"record {index}: amount must be a Decimal, int or string, not {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"record {index}: amount must be finite")
    if amount < 0:
        raise ValueError(f"record {index}: amount must not be negative")
    if amount != amount.quantize(_CENT):
        raise ValueError(f"record {index}: amount must be a whole number of cents")
    return amount.quantize(_CENT)


def _parse_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        raise TypeError(f"{field} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{field} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _period_status(start: date, end: date, as_of: date) -> str:
    if as_of < start:
        return STATUS_UPCOMING
    if as_of > end:
        return STATUS_COMPLETED
    return STATUS_ACTIVE


def _normalize_award(record: Any, index: int, as_of: date) -> tuple[Region, dict[str, Any]]:
    if not isinstance(record, Mapping):
        raise TypeError(f"record {index} must be a mapping")
    for key in ("award_id", "region", "level", "amount", "period_start", "period_end"):
        if key not in record:
            raise ValueError(f"record {index} is missing {key!r}")
    award_id = record["award_id"]
    if not isinstance(award_id, str) or not award_id.strip():
        raise ValueError(f"record {index}: award_id must be a non-empty string")

    region = _parse_region(record["region"], index)
    start = _parse_date(record["period_start"], f"record {index}: period_start")
    end = _parse_date(record["period_end"], f"record {index}: period_end")
    if end < start:
        raise ValueError(f"record {index}: period_end precedes period_start")

    return region, {
        "award_id": award_id.strip(),
        "region_id": region.region_id,
        "level": _parse_level(record["level"], index),
        "amount": _parse_amount(record["amount"], index),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "performance_days": (end - start).days + 1,
        "status": _period_status(start, end, as_of),
    }


def _empty_region_summary(region: Region) -> dict[str, Any]:
    return {
        "name": region.name,
        "state": region.state,
        "award_count": 0,
        "total_amount": _ZERO,
        "by_level": {level: _ZERO for level in FUNDING_LEVELS},
        "by_status": {status: 0 for status in PERIOD_STATUSES},
        "active_amount": _ZERO,
        "earliest_start": None,
        "latest_end": None,
    }


def summarize_regional_grants(
    records: Iterable[Mapping[str, Any]],
    *,
    as_of: Any,
) -> dict[str, Any]:
    """Normalize grant award records and total them by pilot region.

    ``as_of`` (a date or ``YYYY-MM-DD`` string) is required so results never
    depend on the current clock.  Returns a dictionary with ``as_of``,
    ``award_count``, ``total_amount``, ``by_level``, ``regions`` (every pilot
    region keyed by id, in :data:`PILOT_REGIONS` order, including regions with
    no awards) and ``awards`` (normalized records sorted by region order, then
    ``period_start`` and ``award_id``).  All amounts are exact
    :class:`~decimal.Decimal` values quantized to cents.

    Raises :class:`TypeError` or :class:`ValueError` for malformed input and
    :class:`ValueError` for a duplicate ``award_id``.
    """
    if isinstance(records, (Mapping, str, bytes, bytearray)):
        raise TypeError("records must be an iterable of mappings")
    as_of_date = _parse_date(as_of, "as_of")

    region_order = {region.region_id: position for position, region in enumerate(PILOT_REGIONS)}
    regions = {region.region_id: _empty_region_summary(region) for region in PILOT_REGIONS}
    awards = []
    seen_ids: set[str] = set()

    for index, record in enumerate(records):
        region, award = _normalize_award(record, index, as_of_date)
        if award["award_id"] in seen_ids:
            raise ValueError(f"record {index}: duplicate award_id {award['award_id']!r}")
        seen_ids.add(award["award_id"])
        awards.append(award)

        summary = regions[region.region_id]
        summary["award_count"] += 1
        summary["total_amount"] += award["amount"]
        summary["by_level"][award["level"]] += award["amount"]
        summary["by_status"][award["status"]] += 1
        if award["status"] == STATUS_ACTIVE:
            summary["active_amount"] += award["amount"]
        if summary["earliest_start"] is None or award["period_start"] < summary["earliest_start"]:
            summary["earliest_start"] = award["period_start"]
        if summary["latest_end"] is None or award["period_end"] > summary["latest_end"]:
            summary["latest_end"] = award["period_end"]

    awards.sort(key=lambda a: (region_order[a["region_id"]], a["period_start"], a["award_id"]))

    return {
        "as_of": as_of_date.isoformat(),
        "award_count": len(awards),
        "total_amount": sum((a["amount"] for a in awards), _ZERO),
        "by_level": {
            level: sum((s["by_level"][level] for s in regions.values()), _ZERO)
            for level in FUNDING_LEVELS
        },
        "regions": regions,
        "awards": awards,
    }
