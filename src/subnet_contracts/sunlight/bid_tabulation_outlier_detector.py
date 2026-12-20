"""Detect outlier bid amounts in a bid tabulation.

The public entry points are :class:`BidOutlierFinding` and
:func:`detectBidTabulationOutliers`.  Given the bids submitted for one
solicitation, the detector computes the median bid amount and flags bids that
sit unusually far from it.  Only the recorded figures are measured; no
judgement about the jurisdiction, the bidders or any official is made.

Bids
----
``bids`` is an iterable of mappings, each with a required ``amount`` and
optional:

* ``bidder`` -- the bidder name, carried into findings;
* ``bid_id`` -- a unique identifier, carried into findings;
* ``responsive`` -- a bool (default ``True``); non-responsive bids are
  ignored entirely, both for the median and for flagging.

Amounts may be :class:`int`, :class:`decimal.Decimal` or strings such as
``"1250000"`` or ``"$1,250,000.00"``.  Floats and booleans are rejected
because their representation is inexact, and amounts must not be negative.

Thresholds
----------
``thresholds`` is ``None`` (all defaults) or a mapping with any of:

* ``max_deviation_pct`` (default ``50``) -- a bid is flagged with reason
  ``"deviation_pct"`` when ``|amount - median|`` strictly exceeds this
  percentage of the median.  Skipped when the median is zero.
* ``mad_multiplier`` (default ``3``) -- a bid is flagged with reason
  ``"mad"`` when ``|amount - median|`` strictly exceeds this multiple of the
  median absolute deviation (MAD).  Skipped when the MAD is zero.
* ``min_bids`` (default ``3``) -- the minimum number of responsive bids
  needed before any bid is assessed; with fewer, no findings are returned.

Amounts are non-negative, so a zero median implies a zero MAD and no bid is
flagged.  Either deviation rule can be disabled by passing ``None`` for it.
Unknown keys raise :class:`ValueError`.

Results
-------
:func:`detectBidTabulationOutliers` returns a tuple of
:class:`BidOutlierFinding` in input order.  Every comparison is made on exact
:class:`~decimal.Decimal` values under a fixed context, so the result never
depends on the caller's decimal context.  Money is reported as strings
quantized to cents and percentages to hundredths, both rounded half-up.
Inputs are never mutated.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = [
    "DEFAULT_MAD_MULTIPLIER",
    "DEFAULT_MAX_DEVIATION_PCT",
    "DEFAULT_MIN_BIDS",
    "BidOutlierFinding",
    "detectBidTabulationOutliers",
]

DEFAULT_MAX_DEVIATION_PCT = Decimal("50")
DEFAULT_MAD_MULTIPLIER = Decimal("3")
DEFAULT_MIN_BIDS = 3

REASON_DEVIATION_PCT = "deviation_pct"
REASON_MAD = "mad"

_ZERO = Decimal(0)
_TWO = Decimal(2)
_HUNDRED = Decimal(100)
_CENTS = Decimal("0.01")

# Medians, deviations and threshold products must be exact; unexpected
# rounding is an error rather than a silently wrong comparison.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Reported percentages may repeat, so they use a fixed finite precision.
_REPORT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

_THRESHOLD_KEYS = ("max_deviation_pct", "mad_multiplier", "min_bids")


@dataclass(frozen=True)
class BidOutlierFinding:
    """One responsive bid that deviates unusually far from the median bid.

    ``bid_index`` is the bid's 0-based position in the input.  ``direction``
    is ``"high"`` or ``"low"`` relative to the median.  ``deviation`` is the
    signed ``amount - median``; ``deviation_pct`` is that deviation as a
    percentage of the median and ``mad`` is the median absolute deviation of
    all responsive bids.  ``reasons`` lists the rules that flagged the bid,
    in a fixed order.
    """

    bid_index: int
    bid_id: str | None
    bidder: str | None
    amount: str
    median: str
    deviation: str
    deviation_pct: str
    mad: str
    direction: str
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "bid_index": self.bid_index,
            "bid_id": self.bid_id,
            "bidder": self.bidder,
            "amount": self.amount,
            "median": self.median,
            "deviation": self.deviation,
            "deviation_pct": self.deviation_pct,
            "mad": self.mad,
            "direction": self.direction,
            "reasons": list(self.reasons),
        }


def _parse_amount(value: Any, field: str) -> Decimal:
    """Parse an exact decimal amount; floats and booleans are rejected."""

    if isinstance(value, (bool, float)):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = "".join(value.replace(",", "").replace("$", "").split())
        with localcontext(_EXACT_CONTEXT):
            try:
                amount = Decimal(text)
            except InvalidOperation:
                raise ValueError(f"{field} is not a valid amount: {value!r}") from None
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return _ZERO if amount == 0 else amount


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string")
    return " ".join(str(value).split()) or None


def _money(amount: Decimal) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str(amount.quantize(_CENTS, rounding=ROUND_HALF_UP))


def _percent(part: Decimal, whole: Decimal) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str((part * _HUNDRED / whole).quantize(_CENTS, rounding=ROUND_HALF_UP))


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    with localcontext(_EXACT_CONTEXT):
        return (ordered[middle - 1] + ordered[middle]) / _TWO


def _parse_thresholds(thresholds: Any) -> tuple[Decimal | None, Decimal | None, int]:
    """Return ``(max_deviation_pct, mad_multiplier, min_bids)``."""

    if thresholds is None:
        thresholds = {}
    if not isinstance(thresholds, Mapping):
        raise TypeError("thresholds must be a mapping or None")
    unknown = sorted(str(key) for key in thresholds if key not in _THRESHOLD_KEYS)
    if unknown:
        raise ValueError(f"unknown threshold keys: {', '.join(unknown)}")

    limits: list[Decimal | None] = []
    for key, default in (
        ("max_deviation_pct", DEFAULT_MAX_DEVIATION_PCT),
        ("mad_multiplier", DEFAULT_MAD_MULTIPLIER),
    ):
        raw = thresholds.get(key, default)
        limit = None if raw is None else _parse_amount(raw, f"thresholds.{key}")
        if limit is not None and limit < 0:
            raise ValueError(f"thresholds.{key} must not be negative")
        limits.append(limit)

    min_bids = thresholds.get("min_bids", DEFAULT_MIN_BIDS)
    if isinstance(min_bids, bool) or not isinstance(min_bids, int):
        raise TypeError("thresholds.min_bids must be an integer")
    if min_bids < 1:
        raise ValueError("thresholds.min_bids must be at least 1")
    return limits[0], limits[1], min_bids


def _parse_bids(bids: Any) -> list[dict[str, Any]]:
    """Return the responsive bids, each tagged with its input index."""

    if isinstance(bids, (Mapping, str, bytes, bytearray)) or not isinstance(bids, Iterable):
        raise TypeError("bids must be an iterable of mappings")
    parsed = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(bids):
        if not isinstance(raw, Mapping):
            raise TypeError(f"bids[{index}] must be a mapping, got {type(raw).__name__}")
        if raw.get("amount") is None:
            raise ValueError(f"bids[{index}] must include 'amount'")
        amount = _parse_amount(raw["amount"], f"bids[{index}].amount")
        if amount < 0:
            raise ValueError(f"bids[{index}].amount must not be negative")
        responsive = raw.get("responsive", True)
        if not isinstance(responsive, bool):
            raise TypeError(f"bids[{index}].responsive must be a bool")
        bid_id = _optional_text(raw.get("bid_id"), f"bids[{index}].bid_id")
        if bid_id is not None:
            if bid_id in seen_ids:
                raise ValueError(f"bids[{index}]: duplicate bid_id {bid_id!r}")
            seen_ids.add(bid_id)
        bidder = _optional_text(raw.get("bidder"), f"bids[{index}].bidder")
        if responsive:
            parsed.append({"index": index, "bid_id": bid_id, "bidder": bidder, "amount": amount})
    return parsed


def detectBidTabulationOutliers(
    bids: Iterable[Mapping[str, Any]],
    thresholds: Mapping[str, Any] | None = None,
) -> tuple[BidOutlierFinding, ...]:
    """Return the responsive bids whose amounts are outliers around the median.

    ``bids`` is an iterable of bid mappings and ``thresholds`` an optional
    mapping of ``max_deviation_pct``, ``mad_multiplier`` and ``min_bids`` (see
    the module docstring).  A bid is flagged when it strictly exceeds either
    enabled deviation rule.  Returns a tuple of :class:`BidOutlierFinding`
    in input order (empty when nothing is flagged or there are fewer than
    ``min_bids`` responsive bids).
    """

    max_deviation_pct, mad_multiplier, min_bids = _parse_thresholds(thresholds)
    responsive = _parse_bids(bids)
    if len(responsive) < min_bids:
        return ()

    median = _median([bid["amount"] for bid in responsive])
    with localcontext(_EXACT_CONTEXT):
        deviations = [bid["amount"] - median for bid in responsive]
        mad = _median([abs(deviation) for deviation in deviations])
        # Compare |deviation| * 100 > pct * median rather than dividing, so
        # the decision is exact at the threshold.
        pct_limit = None if max_deviation_pct is None or median == 0 else max_deviation_pct * median
        mad_limit = None if mad_multiplier is None or mad == 0 else mad_multiplier * mad

    findings = []
    for bid, deviation in zip(responsive, deviations):
        with localcontext(_EXACT_CONTEXT):
            distance = abs(deviation)
            reasons = []
            if pct_limit is not None and distance * _HUNDRED > pct_limit:
                reasons.append(REASON_DEVIATION_PCT)
            if mad_limit is not None and distance > mad_limit:
                reasons.append(REASON_MAD)
        if not reasons:
            continue
        findings.append(
            BidOutlierFinding(
                bid_index=bid["index"],
                bid_id=bid["bid_id"],
                bidder=bid["bidder"],
                amount=_money(bid["amount"]),
                median=_money(median),
                deviation=_money(deviation),
                deviation_pct=_percent(deviation, median),
                mad=_money(mad),
                direction="high" if deviation > 0 else "low",
                reasons=tuple(reasons),
            )
        )
    return tuple(findings)
