"""Deterministic dispersion analysis of public procurement bid spreads.

The public entry point is :func:`analyzeProcurementBidSpread`.  It measures
how tightly the submitted bids for one solicitation cluster together and flags
spreads that are unusually narrow (possible bid coordination or cover bidding)
or unusually wide (possible scope confusion or an outlier bid) against
configurable thresholds.  Only the recorded figures are measured; no judgement
about any bidder or official is made.

Bids
----
Each bid is either a real number (including :class:`~decimal.Decimal`) or a
mapping with an ``amount`` key.  Amounts must be finite and non-negative;
booleans are rejected.

Thresholds
----------
``thresholds`` is ``None`` or a mapping with any of:

* ``narrow_cv`` -- coefficient of variation (population standard deviation
  divided by the mean) strictly below which the spread is flagged as narrow,
  default ``0.02``;
* ``wide_cv`` -- coefficient of variation strictly above which the spread is
  flagged as wide, default ``0.5``;
* ``min_bids`` -- minimum number of bids needed before the spread is
  assessed, default ``2`` (and never less than ``2``).

Flags
-----
Flags are reported in sorted order:

* ``"insufficient_bids"`` -- fewer than ``min_bids`` bids were submitted;
* ``"narrow_spread"`` -- the coefficient of variation is below ``narrow_cv``;
* ``"wide_spread"`` -- the coefficient of variation is above ``wide_cv``.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from decimal import Decimal
from numbers import Real
from typing import Any, Iterable, Mapping

__all__ = ["BidSpreadAnalysis", "analyzeProcurementBidSpread"]

DEFAULT_THRESHOLDS: dict[str, float] = {"narrow_cv": 0.02, "wide_cv": 0.5, "min_bids": 2}


@dataclass(frozen=True)
class BidSpreadAnalysis:
    """Dispersion statistics and flags for one set of bids.

    Statistics are ``None`` when there are no bids.  ``coefficient_of_variation``
    is ``None`` when the mean is zero and ``range_pct_of_low`` is ``None`` when
    the low bid is zero.
    """

    bid_count: int
    low_bid: float | None
    high_bid: float | None
    mean: float | None
    median: float | None
    spread: float | None
    std_dev: float | None
    coefficient_of_variation: float | None
    range_pct_of_low: float | None
    is_narrow: bool
    is_wide: bool
    flags: tuple[str, ...]


def _parse_amount(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        raise TypeError(f"{field} must be a real number, got {type(value).__name__}")
    amount = float(value)
    if not math.isfinite(amount):
        raise ValueError(f"{field} must be finite: {value!r}")
    if amount < 0:
        raise ValueError(f"{field} must not be negative: {value!r}")
    return amount


def _parse_bids(bids: Any) -> list[float]:
    if isinstance(bids, (Mapping, str, bytes, bytearray)) or not isinstance(bids, Iterable):
        raise TypeError("bids must be an iterable of amounts or mappings")
    amounts = []
    for index, bid in enumerate(bids):
        if isinstance(bid, Mapping):
            if "amount" not in bid:
                raise ValueError(f"bids[{index}] must include 'amount'")
            bid = bid["amount"]
        amounts.append(_parse_amount(bid, f"bids[{index}]"))
    return amounts


def _parse_thresholds(thresholds: Mapping[str, Any] | None) -> dict[str, float]:
    if thresholds is None:
        return dict(DEFAULT_THRESHOLDS)
    if not isinstance(thresholds, Mapping):
        raise TypeError("thresholds must be a mapping or None")
    unknown = sorted(set(thresholds) - set(DEFAULT_THRESHOLDS))
    if unknown:
        raise ValueError(f"unknown threshold keys: {unknown}")

    merged = {**DEFAULT_THRESHOLDS, **thresholds}
    narrow = _parse_amount(merged["narrow_cv"], "thresholds.narrow_cv")
    wide = _parse_amount(merged["wide_cv"], "thresholds.wide_cv")
    if narrow > wide:
        raise ValueError("thresholds.narrow_cv must not exceed thresholds.wide_cv")
    min_bids = merged["min_bids"]
    if isinstance(min_bids, bool) or not isinstance(min_bids, int):
        raise TypeError("thresholds.min_bids must be an int")
    return {"narrow_cv": narrow, "wide_cv": wide, "min_bids": max(min_bids, 2)}


def analyzeProcurementBidSpread(
    bids: Iterable[Any],
    thresholds: Mapping[str, Any] | None = None,
) -> BidSpreadAnalysis:
    """Compute dispersion statistics for ``bids`` and flag unusual spreads."""
    amounts = _parse_bids(bids)
    limits = _parse_thresholds(thresholds)

    if not amounts:
        return BidSpreadAnalysis(
            bid_count=0,
            low_bid=None,
            high_bid=None,
            mean=None,
            median=None,
            spread=None,
            std_dev=None,
            coefficient_of_variation=None,
            range_pct_of_low=None,
            is_narrow=False,
            is_wide=False,
            flags=("insufficient_bids",),
        )

    low, high = min(amounts), max(amounts)
    mean = statistics.fmean(amounts)
    std_dev = statistics.pstdev(amounts)
    spread = high - low
    cv = std_dev / mean if mean else None

    assessable = len(amounts) >= limits["min_bids"] and cv is not None
    is_narrow = assessable and cv < limits["narrow_cv"]
    is_wide = assessable and cv > limits["wide_cv"]

    flags = set()
    if len(amounts) < limits["min_bids"]:
        flags.add("insufficient_bids")
    if is_narrow:
        flags.add("narrow_spread")
    if is_wide:
        flags.add("wide_spread")

    return BidSpreadAnalysis(
        bid_count=len(amounts),
        low_bid=low,
        high_bid=high,
        mean=mean,
        median=statistics.median(amounts),
        spread=spread,
        std_dev=std_dev,
        coefficient_of_variation=cv,
        range_pct_of_low=spread * 100 / low if low else None,
        is_narrow=is_narrow,
        is_wide=is_wide,
        flags=tuple(sorted(flags)),
    )
