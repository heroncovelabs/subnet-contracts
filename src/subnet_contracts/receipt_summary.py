"""Deterministic aggregate summaries of subnet contract receipts.

The public entry point is :func:`summarize_contract_receipts`.

Receipt shape
-------------
Each receipt is a mapping with a required ``status`` and an optional
``settled_usd``::

    {"status": "accepted", "settled_usd": "1.25"}

``status`` is a non-empty string; surrounding whitespace is stripped and it is
compared case-insensitively.  A receipt is *accepted* when its status is
``"accepted"``.  ``settled_usd`` may be omitted or ``None`` for unsettled
receipts; otherwise it is a :class:`decimal.Decimal`, an ``int`` or a decimal
string that is finite and non-negative.  Floats are rejected because their
binary representation is not exact.

Every other key (model names, hotkeys, prompts, private metadata, ...) is
ignored and never copied into the summary: the result only holds aggregate
counts and amounts.  Inputs are never mutated and the output depends only on
the multiset of receipts, not on their order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = ["ACCEPTED_STATUS", "summarize_contract_receipts"]

ACCEPTED_STATUS = "accepted"

# Acceptance rate is a ratio of counts and may not terminate (1/3), so it is
# rounded half-even to this fixed scale.  Every other amount is exact.
_RATE_QUANTUM = Decimal("0.0001")

# Large enough that summing finite Decimals never rounds; the Inexact trap
# turns any unexpected rounding into an error instead of a wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)


def _validate_status(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    status = value.strip().lower()
    if not status:
        raise ValueError(f"{label}: must be non-empty")
    return status


def _validate_amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must be >= 0")
    # Fold -0 into +0 while keeping the declared scale.
    return amount.copy_abs()


def _median(ordered: list[Decimal]) -> Decimal:
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _p95(ordered: list[Decimal]) -> Decimal:
    # Nearest-rank percentile: the smallest value with at least 95% of the
    # samples at or below it, i.e. rank ceil(0.95 * n) computed in integers.
    rank = -(-95 * len(ordered) // 100)
    return ordered[rank - 1]


def summarize_contract_receipts(receipts: Iterable[Mapping[str, Any]]) -> dict:
    """Summarize *receipts* into deterministic aggregate statistics.

    Returns a dict with exactly these keys:

    - ``receipt_count``: number of receipts.
    - ``status_counts``: normalized status to count, sorted by status.
    - ``accepted_count``: receipts whose status is ``"accepted"``.
    - ``acceptance_rate``: ``accepted_count / receipt_count`` as a Decimal
      rounded half-even to four places, or ``None`` with no receipts.
    - ``settled_count``: receipts carrying a ``settled_usd`` amount.
    - ``settled_total_usd``: exact Decimal sum of those amounts (``0`` when
      there are none).
    - ``median_settlement_usd``: exact median amount, averaging the two middle
      values for an even count, or ``None`` when nothing settled.
    - ``p95_settlement_usd``: nearest-rank 95th percentile amount, or ``None``
      when nothing settled.

    Raises ``TypeError`` or ``ValueError`` describing the first invalid
    receipt found.
    """
    if isinstance(receipts, (str, bytes, bytearray, Mapping)) or not isinstance(
        receipts, Iterable
    ):
        raise TypeError("receipts: must be an iterable of mappings")

    status_counts: dict[str, int] = {}
    amounts: list[Decimal] = []
    for index, receipt in enumerate(receipts):
        label = f"receipts[{index}]"
        if not isinstance(receipt, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        if "status" not in receipt:
            raise ValueError(f"{label}: missing status")
        status = _validate_status(receipt["status"], f"{label}.status")
        status_counts[status] = status_counts.get(status, 0) + 1
        settled = receipt.get("settled_usd")
        if settled is not None:
            amounts.append(_validate_amount(settled, f"{label}.settled_usd"))

    receipt_count = sum(status_counts.values())
    accepted_count = status_counts.get(ACCEPTED_STATUS, 0)
    # Break ties between equal values of different scale (1.0 vs 1.00) so the
    # reported median and p95 never depend on input order.
    amounts.sort(key=lambda amount: (amount, amount.as_tuple().exponent))

    with localcontext(_EXACT_CONTEXT):
        settled_total = sum(amounts, Decimal(0))
        median = _median(amounts) if amounts else None

    acceptance_rate = None
    if receipt_count:
        acceptance_rate = (Decimal(accepted_count) / Decimal(receipt_count)).quantize(
            _RATE_QUANTUM, rounding=ROUND_HALF_EVEN
        )

    return {
        "receipt_count": receipt_count,
        "status_counts": dict(sorted(status_counts.items())),
        "accepted_count": accepted_count,
        "acceptance_rate": acceptance_rate,
        "settled_count": len(amounts),
        "settled_total_usd": settled_total,
        "median_settlement_usd": median,
        "p95_settlement_usd": _p95(amounts) if amounts else None,
    }
