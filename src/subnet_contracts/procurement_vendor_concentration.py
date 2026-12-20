"""Read-only vendor-concentration and renewal-chain analysis for open procurement awards."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

__all__ = ["Award", "ConcentrationReport", "analyze_concentration"]

_HIGH = Decimal(50)
_MODERATE = Decimal(25)
_CENT = Decimal("0.01")


@dataclass(frozen=True)
class Award:
    vendor_id: str
    agency: str
    amount_gamma: float | int | Decimal
    renewal_of: str | None = None
    award_id: str | None = None


@dataclass(frozen=True)
class ConcentrationReport:
    total_gamma: Decimal
    top_vendor: str | None
    top_share_pct: float
    concentration: str
    renewal_chains: int


def _amount(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise TypeError("amount_gamma must be a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("amount_gamma must be finite")
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("amount_gamma must be finite")
    if amount < 0:
        raise ValueError("amount_gamma must not be negative")
    return amount


def analyze_concentration(awards: Iterable[Award]) -> ConcentrationReport:
    """Summarise vendor concentration and renewal chains without mutating input."""
    totals: dict[str, Decimal] = {}
    total = Decimal(0)
    chains = 0
    for award in list(awards):
        if not isinstance(award, Award):
            raise TypeError("awards must contain Award instances")
        if not isinstance(award.vendor_id, str) or not award.vendor_id:
            raise ValueError("vendor_id must be a non-empty string")
        amount = _amount(award.amount_gamma)
        totals[award.vendor_id] = totals.get(award.vendor_id, Decimal(0)) + amount
        total += amount
        ref = award.renewal_of
        if ref is not None:
            if not isinstance(ref, str):
                raise TypeError("renewal_of must be a string or None")
            if ref and ref != award.award_id:
                chains += 1

    if total == 0:
        return ConcentrationReport(total, None, 0.0, "low", chains)

    top_vendor = min(totals, key=lambda v: (-totals[v], v))
    share = totals[top_vendor] * 100 / total
    if share >= _HIGH:
        level = "high"
    elif share >= _MODERATE:
        level = "moderate"
    else:
        level = "low"
    pct = float(share.quantize(_CENT, rounding=ROUND_HALF_UP))
    return ConcentrationReport(total, top_vendor, pct, level, chains)
