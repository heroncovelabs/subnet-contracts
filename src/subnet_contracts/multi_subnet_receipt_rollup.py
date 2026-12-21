"""Cross-partner rollup of accepted Graded receipts.

The public entry point is :func:`rollup_accepted_receipts`.

Receipt shape
-------------
Each receipt is a mapping::

    {"partner_id": "alpha", "status": "accepted", "passed": True,
     "wall_seconds": "12.5"}

* ``partner_id``: non-empty string naming the partner (public repo or private
  repo owner).  Raw IDs are never copied to the output; partners are relabelled
  ``partner-01``, ``partner-02``, ... in sorted raw-ID order.
* ``status``: compared case-insensitively after stripping whitespace; only
  ``"accepted"`` Graded receipts are counted, all others are skipped.
* ``passed``: bool Graded outcome (required for accepted receipts).
* ``wall_seconds``: Decimal, int or decimal string, finite and >= 0 (floats
  and bools are rejected).  Required for accepted receipts.

Other keys are ignored.  Inputs are not mutated and the result does not depend
on input order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

__all__ = ["ACCEPTED_STATUS", "rollup_accepted_receipts"]

ACCEPTED_STATUS = "accepted"
_RATE_QUANTUM = Decimal("0.0001")


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        number = Decimal(value)
    if not number.is_finite():
        raise ValueError(f"{label}: must be finite")
    if number < 0:
        raise ValueError(f"{label}: must be >= 0")
    return number.copy_abs()


def _median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values, key=lambda v: (v, v.as_tuple().exponent))
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _stats(passes: int, times: list[Decimal]) -> dict:
    count = len(times)
    rate = None
    if count:
        rate = (Decimal(passes) / Decimal(count)).quantize(
            _RATE_QUANTUM, rounding=ROUND_HALF_EVEN
        )
    return {
        "completed_count": count,
        "passed_count": passes,
        "pass_rate": rate,
        "median_wall_seconds": _median(times),
    }


def rollup_accepted_receipts(receipts: Iterable[Mapping[str, Any]]) -> dict:
    """Roll accepted Graded receipts up across partners.

    Returns ``{"partner_count", "overall", "partners"}`` where ``overall`` and
    each ``partners`` entry (keyed by neutral ID, in order) hold
    ``completed_count``, ``passed_count``, ``pass_rate`` (Decimal, four places,
    half-even, or ``None``) and ``median_wall_seconds`` (exact Decimal or
    ``None``).  A partner whose receipts were all non-accepted still appears
    with zero counts.  Raises ``TypeError``/``ValueError`` for the first
    invalid receipt.
    """
    if isinstance(receipts, (str, bytes, bytearray, Mapping)) or not isinstance(
        receipts, Iterable
    ):
        raise TypeError("receipts: must be an iterable of mappings")

    data: dict[str, list[tuple[bool, Decimal]]] = {}
    for index, receipt in enumerate(receipts):
        label = f"receipts[{index}]"
        if not isinstance(receipt, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        partner = receipt.get("partner_id")
        if not isinstance(partner, str):
            raise TypeError(f"{label}.partner_id: must be a string")
        partner = partner.strip()
        if not partner:
            raise ValueError(f"{label}.partner_id: must be non-empty")
        status = receipt.get("status")
        if not isinstance(status, str):
            raise TypeError(f"{label}.status: must be a string")
        rows = data.setdefault(partner, [])
        if status.strip().lower() != ACCEPTED_STATUS:
            continue
        passed = receipt.get("passed")
        if not isinstance(passed, bool):
            raise TypeError(f"{label}.passed: must be a bool")
        wall = _amount(receipt.get("wall_seconds"), f"{label}.wall_seconds")
        rows.append((passed, wall))

    width = max(2, len(str(len(data))))
    partners: dict[str, dict] = {}
    all_times: list[Decimal] = []
    all_passes = 0
    for number, raw in enumerate(sorted(data), start=1):
        rows = data[raw]
        times = [w for _, w in rows]
        passes = sum(1 for p, _ in rows if p)
        partners[f"partner-{number:0{width}d}"] = _stats(passes, times)
        all_times.extend(times)
        all_passes += passes

    return {
        "partner_count": len(partners),
        "overall": _stats(all_passes, all_times),
        "partners": partners,
    }
