"""Deterministic procurement bid-tabulation analysis.

The public entry point is :func:`analyze_bid_tabulation`.  It normalizes a
municipal or county RFP / invitation-to-bid tabulation record, measures the
submitted bids against the published engineer's estimate, and flags
sole-source or change-order amendments.  Only the recorded figures are
measured; no judgement about the jurisdiction, the bidders or any official is
made.

Amounts
-------
Amounts may be :class:`int`, :class:`decimal.Decimal` or strings such as
``"1250000"``, ``"$1,250,000.00"`` or ``"(5,000.00)"`` (accounting negative).
Floats are rejected because their binary representation is inexact.  All
arithmetic uses :class:`~decimal.Decimal`; currency values are reported as
strings quantized to cents and percentages as strings quantized to hundredths,
both rounded half-up.

Flags
-----
Flags are objective, rule-based labels reported in sorted order:

* ``"no_responsive_bids"`` -- no bid was marked responsive;
* ``"single_responsive_bid"`` -- exactly one responsive bid was received;
* ``"sole_source_procurement"`` -- the record's procurement method is sole source;
* ``"sole_source_amendment"`` -- at least one amendment is sole source;
* ``"change_order_amendment"`` -- at least one amendment is a change order;
* ``"change_orders_exceed_threshold"`` -- net change orders exceed
  ``change_order_threshold_pct`` percent of the award amount.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

__all__ = ["analyze_bid_tabulation"]

AMENDMENT_CHANGE_ORDER = "change_order"
AMENDMENT_SOLE_SOURCE = "sole_source"
AMENDMENT_OTHER = "other"

_AMENDMENT_ALIASES = {
    "change_order": AMENDMENT_CHANGE_ORDER,
    "co": AMENDMENT_CHANGE_ORDER,
    "contract_change_order": AMENDMENT_CHANGE_ORDER,
    "sole_source": AMENDMENT_SOLE_SOURCE,
    "single_source": AMENDMENT_SOLE_SOURCE,
    "sole_source_award": AMENDMENT_SOLE_SOURCE,
}

_CENTS = Decimal("0.01")
_HUNDRED = Decimal("100")


def _parse_amount(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "").replace(" ", "")
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1]
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{field} is not a valid amount: {value!r}") from None
        if negative:
            amount = -amount
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return amount


def _money(amount: Decimal) -> str:
    return str(amount.quantize(_CENTS, rounding=ROUND_HALF_UP))


def _percent(part: Decimal, whole: Decimal) -> str | None:
    if whole == 0:
        return None
    return str((part * _HUNDRED / whole).quantize(_CENTS, rounding=ROUND_HALF_UP))


def _normalize_label(value: Any) -> str:
    return "_".join(str(value).strip().lower().replace("-", " ").split())


def _normalize_amendment_type(value: Any) -> str:
    return _AMENDMENT_ALIASES.get(_normalize_label(value), AMENDMENT_OTHER)


def _require_sequence(value: Any, field: str) -> list[Any]:
    if isinstance(value, (Mapping, str, bytes, bytearray)) or not isinstance(value, Iterable):
        raise TypeError(f"{field} must be an iterable of mappings")
    items = list(value)
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise TypeError(f"{field}[{index}] must be a mapping")
    return items


def _normalize_bids(raw_bids: Any, estimate: Decimal) -> list[dict[str, Any]]:
    bids = []
    for index, raw in enumerate(_require_sequence(raw_bids, "bids")):
        if "bidder" not in raw or "amount" not in raw:
            raise ValueError(f"bids[{index}] must include 'bidder' and 'amount'")
        bidder = str(raw["bidder"]).strip()
        if not bidder:
            raise ValueError(f"bids[{index}] bidder must not be empty")
        responsive = raw.get("responsive", True)
        if not isinstance(responsive, bool):
            raise TypeError(f"bids[{index}] responsive must be a bool")
        amount = _parse_amount(raw["amount"], f"bids[{index}].amount")
        if amount < 0:
            raise ValueError(f"bids[{index}].amount must not be negative")
        bids.append({"bidder": bidder, "amount": amount, "responsive": responsive})

    # Stable ordering: amount ascending, ties broken by bidder then input order.
    bids.sort(key=lambda bid: (bid["amount"], bid["bidder"]))
    rank = 0
    for bid in bids:
        if bid["responsive"]:
            rank += 1
            bid["rank"] = rank
        else:
            bid["rank"] = None
        variance = bid["amount"] - estimate
        bid["variance_vs_estimate"] = _money(variance)
        bid["variance_vs_estimate_pct"] = _percent(variance, estimate)
    return bids


def _normalize_amendments(raw_amendments: Any) -> list[dict[str, Any]]:
    amendments = []
    for index, raw in enumerate(_require_sequence(raw_amendments, "amendments")):
        if "type" not in raw:
            raise ValueError(f"amendments[{index}] must include 'type'")
        amount = _parse_amount(raw.get("amount", 0), f"amendments[{index}].amount")
        amendment_id = raw.get("amendment_id")
        amendments.append(
            {
                "amendment_id": None if amendment_id is None else str(amendment_id),
                "type": _normalize_amendment_type(raw["type"]),
                "raw_type": str(raw["type"]),
                "amount": amount,
            }
        )
    return amendments


def analyze_bid_tabulation(
    record: Mapping[str, Any],
    *,
    change_order_threshold_pct: Any = 10,
) -> dict[str, Any]:
    """Normalize one bid tabulation and measure it against the estimate.

    ``record`` is a mapping with ``solicitation_id``, ``engineer_estimate``
    and ``bids`` (mappings with ``bidder``, ``amount`` and optional
    ``responsive``, default ``True``).  Optional keys are ``jurisdiction``,
    ``procurement_method``, ``award_amount`` (defaults to the lowest
    responsive bid) and ``amendments`` (mappings with ``type``, optional
    ``amount`` and ``amendment_id``).

    Spreads are measured over responsive bids only.  Percentages are relative
    to the engineer's estimate (or the award amount for change orders) and
    are ``None`` when that base is zero or unavailable.
    """
    if not isinstance(record, Mapping):
        raise TypeError("record must be a mapping")
    for key in ("solicitation_id", "engineer_estimate", "bids"):
        if key not in record:
            raise ValueError(f"record is missing {key!r}")

    threshold = _parse_amount(change_order_threshold_pct, "change_order_threshold_pct")
    if threshold < 0:
        raise ValueError("change_order_threshold_pct must not be negative")
    estimate = _parse_amount(record["engineer_estimate"], "engineer_estimate")
    if estimate < 0:
        raise ValueError("engineer_estimate must not be negative")

    bids = _normalize_bids(record["bids"], estimate)
    amendments = _normalize_amendments(record.get("amendments", ()))
    responsive = [bid for bid in bids if bid["responsive"]]

    low = responsive[0] if responsive else None
    high = responsive[-1] if responsive else None
    spread = high["amount"] - low["amount"] if low else None

    if record.get("award_amount") is not None:
        award = _parse_amount(record["award_amount"], "award_amount")
        if award < 0:
            raise ValueError("award_amount must not be negative")
    else:
        award = low["amount"] if low else None

    change_orders = [a for a in amendments if a["type"] == AMENDMENT_CHANGE_ORDER]
    change_order_total = sum((a["amount"] for a in change_orders), Decimal(0))
    change_order_pct = _percent(change_order_total, award) if award is not None else None
    exceeds_threshold = bool(award) and change_order_total * _HUNDRED > threshold * award

    flags = set()
    if not responsive:
        flags.add("no_responsive_bids")
    elif len(responsive) == 1:
        flags.add("single_responsive_bid")
    method = record.get("procurement_method")
    if method is not None and _normalize_amendment_type(method) == AMENDMENT_SOLE_SOURCE:
        flags.add("sole_source_procurement")
    if any(a["type"] == AMENDMENT_SOLE_SOURCE for a in amendments):
        flags.add("sole_source_amendment")
    if change_orders:
        flags.add("change_order_amendment")
    if exceeds_threshold:
        flags.add("change_orders_exceed_threshold")

    jurisdiction = record.get("jurisdiction")
    result = {
        "solicitation_id": str(record["solicitation_id"]),
        "jurisdiction": None if jurisdiction is None else str(jurisdiction).strip(),
        "engineer_estimate": _money(estimate),
        "bid_count": len(bids),
        "responsive_bid_count": len(responsive),
        "low_bidder": low["bidder"] if low else None,
        "low_bid": _money(low["amount"]) if low else None,
        "high_bid": _money(high["amount"]) if high else None,
        "low_bid_vs_estimate": low["variance_vs_estimate"] if low else None,
        "low_bid_vs_estimate_pct": low["variance_vs_estimate_pct"] if low else None,
        "bid_spread": _money(spread) if low else None,
        "bid_spread_pct_of_estimate": _percent(spread, estimate) if low else None,
        "award_amount": _money(award) if award is not None else None,
        "change_order_count": len(change_orders),
        "change_order_total": _money(change_order_total),
        "change_order_pct_of_award": change_order_pct,
        "change_order_threshold_pct": str(threshold),
        "bids": bids,
        "amendments": amendments,
        "flags": sorted(flags),
    }
    for entry in bids + amendments:
        entry["amount"] = _money(entry["amount"])
    return result
