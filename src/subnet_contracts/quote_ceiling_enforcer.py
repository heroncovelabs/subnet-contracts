"""Client-side quote ceiling enforcer for prepared Graded quotes.

Compares a prepared Graded quote against a caller-supplied max-spend cap and
returns a structured, deterministic decision: ``accept``, ``split`` or
``reject``. Standard library only; inputs are never mutated and no clock,
network or randomness is used.

Quote shape (mapping):

* ``quote_id``: non-empty string.
* ``total``: total price (int, str or Decimal; floats and bools rejected).
* ``line_items`` (optional): sequence of mappings with ``item_id`` (non-empty
  string, unique) and ``amount`` (non-negative). When present the amounts must
  sum exactly to ``total``.

Decision rules:

* ``total <= cap`` -> ``accept``.
* Over the cap with line items -> items are taken in the given order while
  they fit under the cap (an item that does not fit is deferred and later
  smaller items may still fit). If at least one item with a positive amount
  fits, the result is ``split`` with ``accepted_items`` and ``deferred_items``.
* Otherwise -> ``reject``.

Malformed input raises :class:`TypeError` or :class:`ValueError`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

ACCEPT = "accept"
SPLIT = "split"
REJECT = "reject"


@dataclass(frozen=True)
class QuoteDecision:
    """Structured outcome of a ceiling check."""

    decision: str
    quote_id: str
    cap: Decimal
    total: Decimal
    accepted_total: Decimal
    deferred_total: Decimal
    overage: Decimal
    accepted_items: tuple[str, ...]
    deferred_items: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "quote_id": self.quote_id,
            "cap": str(self.cap),
            "total": str(self.total),
            "accepted_total": str(self.accepted_total),
            "deferred_total": str(self.deferred_total),
            "overage": str(self.overage),
            "accepted_items": list(self.accepted_items),
            "deferred_items": list(self.deferred_items),
            "reason": self.reason,
        }


def _to_amount(value: Any, name: str) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (int, str, Decimal)):
        raise TypeError(f"{name} must be an int, str or Decimal")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{name} is not a valid number") from None
    if not amount.is_finite():
        raise ValueError(f"{name} must be finite")
    if amount < 0:
        raise ValueError(f"{name} must be non-negative")
    return amount


def _parse_items(items: Any) -> list[tuple[str, Decimal]]:
    if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
        raise TypeError("line_items must be a sequence")
    parsed: list[tuple[str, Decimal]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise TypeError("each line item must be a mapping")
        item_id = item.get("item_id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError("line item item_id must be a non-empty string")
        if item_id in seen:
            raise ValueError(f"duplicate item_id: {item_id}")
        seen.add(item_id)
        parsed.append((item_id, _to_amount(item.get("amount"), "line item amount")))
    return parsed


def enforce_quote_ceiling(quote: Mapping[str, Any], max_spend: Any) -> QuoteDecision:
    """Compare a prepared Graded quote with a max-spend cap."""
    if not isinstance(quote, Mapping):
        raise TypeError("quote must be a mapping")
    quote_id = quote.get("quote_id")
    if not isinstance(quote_id, str) or not quote_id:
        raise ValueError("quote_id must be a non-empty string")
    cap = _to_amount(max_spend, "max_spend")
    total = _to_amount(quote.get("total"), "total")

    items: list[tuple[str, Decimal]] | None = None
    if quote.get("line_items") is not None:
        items = _parse_items(quote["line_items"])
        if sum((a for _, a in items), Decimal(0)) != total:
            raise ValueError("line item amounts must sum to total")

    zero = Decimal(0)
    if total <= cap:
        return QuoteDecision(
            ACCEPT, quote_id, cap, total, total, zero, zero,
            tuple(i for i, _ in items) if items else (), (),
            "total is within the max-spend cap",
        )

    overage = total - cap
    if items:
        remaining = cap
        accepted: list[str] = []
        deferred: list[str] = []
        accepted_total = zero
        for item_id, amount in items:
            if amount > 0 and amount <= remaining:
                accepted.append(item_id)
                accepted_total += amount
                remaining -= amount
            else:
                deferred.append(item_id)
        if accepted:
            return QuoteDecision(
                SPLIT, quote_id, cap, total, accepted_total,
                total - accepted_total, overage,
                tuple(accepted), tuple(deferred),
                "total exceeds the cap; a subset of line items fits",
            )

    return QuoteDecision(
        REJECT, quote_id, cap, total, zero, total, overage, (),
        tuple(i for i, _ in items) if items else (),
        "total exceeds the cap and no line item fits"
        if items else "total exceeds the cap and the quote cannot be split",
    )
