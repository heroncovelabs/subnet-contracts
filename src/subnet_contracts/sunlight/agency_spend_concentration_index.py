"""Deterministic agency-level spend concentration across vendors.

The public entry point is :func:`computeAgencySpendConcentration`.  It groups
contract awards by agency, totals the spend per vendor and measures how
concentrated each agency's spend is using the Herfindahl-Hirschman Index (HHI)
and the share captured by the largest vendor.  Only the recorded figures are
measured; no judgement about any agency or vendor is made.

Awards
------
Each award is a mapping with:

* ``agency`` -- non-empty string naming the awarding agency;
* ``vendor`` -- non-empty string naming the recipient vendor;
* ``amount`` -- finite, non-negative real number (including
  :class:`~decimal.Decimal`); booleans are rejected.

Agency and vendor names are stripped of surrounding whitespace before grouping.

Metrics
-------
* ``hhi`` -- sum of squared vendor shares expressed in percent, on the
  conventional ``0``-``10000`` scale;
* ``top_vendor_share`` -- the largest vendor's share of agency spend, as a
  fraction in ``[0, 1]``;
* ``concentration_level`` -- ``"unconcentrated"`` (HHI below ``1500``),
  ``"moderately_concentrated"`` (``1500`` to ``2500`` inclusive) or
  ``"highly_concentrated"`` (above ``2500``).

When an agency's total spend is zero, every share-based metric is ``None``.
Totals use :func:`math.fsum`, so results do not depend on award order.  Records
are returned sorted by agency name and ties for the top vendor are broken by
vendor name.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from numbers import Real
from typing import Any, Iterable, Mapping

__all__ = ["AgencySpendConcentration", "computeAgencySpendConcentration"]

MODERATE_HHI = 1500.0
HIGH_HHI = 2500.0


@dataclass(frozen=True)
class AgencySpendConcentration:
    """Spend concentration metrics for one agency."""

    agency: str
    award_count: int
    vendor_count: int
    total_spend: float
    hhi: float | None
    top_vendor: str | None
    top_vendor_spend: float | None
    top_vendor_share: float | None
    concentration_level: str | None


def _parse_name(award: Mapping[str, Any], key: str, index: int) -> str:
    if key not in award:
        raise ValueError(f"awards[{index}] must include {key!r}")
    value = award[key]
    if not isinstance(value, str):
        raise TypeError(f"awards[{index}].{key} must be a string, got {type(value).__name__}")
    name = value.strip()
    if not name:
        raise ValueError(f"awards[{index}].{key} must not be empty")
    return name


def _parse_amount(award: Mapping[str, Any], index: int) -> float:
    if "amount" not in award:
        raise ValueError(f"awards[{index}] must include 'amount'")
    value = award["amount"]
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        raise TypeError(f"awards[{index}].amount must be a real number, got {type(value).__name__}")
    amount = float(value)
    if not math.isfinite(amount):
        raise ValueError(f"awards[{index}].amount must be finite: {value!r}")
    if amount < 0:
        raise ValueError(f"awards[{index}].amount must not be negative: {value!r}")
    return amount


def _classify(hhi: float) -> str:
    if hhi < MODERATE_HHI:
        return "unconcentrated"
    if hhi <= HIGH_HHI:
        return "moderately_concentrated"
    return "highly_concentrated"


def _summarize(agency: str, award_count: int, vendors: Mapping[str, list[float]]) -> AgencySpendConcentration:
    spend = {vendor: math.fsum(amounts) for vendor, amounts in vendors.items()}
    total = math.fsum(spend.values())
    if total == 0:
        return AgencySpendConcentration(
            agency=agency,
            award_count=award_count,
            vendor_count=len(spend),
            total_spend=0.0,
            hhi=None,
            top_vendor=None,
            top_vendor_spend=None,
            top_vendor_share=None,
            concentration_level=None,
        )

    top_vendor = min(spend, key=lambda vendor: (-spend[vendor], vendor))
    hhi = math.fsum((amount * 100 / total) ** 2 for amount in spend.values())
    return AgencySpendConcentration(
        agency=agency,
        award_count=award_count,
        vendor_count=len(spend),
        total_spend=total,
        hhi=hhi,
        top_vendor=top_vendor,
        top_vendor_spend=spend[top_vendor],
        top_vendor_share=spend[top_vendor] / total,
        concentration_level=_classify(hhi),
    )


def computeAgencySpendConcentration(awards: Iterable[Mapping[str, Any]]) -> list[AgencySpendConcentration]:
    """Return spend concentration records for every agency in ``awards``."""
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")

    agencies: dict[str, dict[str, list[float]]] = {}
    counts: dict[str, int] = {}
    for index, award in enumerate(awards):
        if not isinstance(award, Mapping):
            raise TypeError(f"awards[{index}] must be a mapping, got {type(award).__name__}")
        agency = _parse_name(award, "agency", index)
        vendor = _parse_name(award, "vendor", index)
        amount = _parse_amount(award, index)
        agencies.setdefault(agency, {}).setdefault(vendor, []).append(amount)
        counts[agency] = counts.get(agency, 0) + 1

    return [_summarize(agency, counts[agency], agencies[agency]) for agency in sorted(agencies)]
