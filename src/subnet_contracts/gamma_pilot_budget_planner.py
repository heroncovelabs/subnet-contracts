"""Deterministic Gamma pilot budget planner for public repo Graded batches.

The public entry point is :func:`plan_pilot_budget`.  It partitions a fixed
pilot budget (in whole cents of USD) across the ``small``, ``medium`` and
``large`` public repo Graded batch tiers using integer weights and the
largest-remainder method, so the tier allocations always sum exactly to the
budget.  Ties are broken by tier order (small, medium, large).  Each tier's
allocation is then split evenly across its Graded batches, again without
losing a cent.

Budgets may be an ``int`` (whole USD) or a :class:`decimal.Decimal` / decimal
string in whole cents; floats and bools are rejected.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

__all__ = ["DEFAULT_WEIGHTS", "TIERS", "plan_pilot_budget"]

TIERS = ("small", "medium", "large")

DEFAULT_WEIGHTS = {"small": 20, "medium": 30, "large": 50}

_DEFAULT_BATCHES = {"small": 1, "medium": 1, "large": 1}


def _budget_to_cents(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError("total_budget_usd: must be a Decimal, int or decimal string")
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise ValueError("total_budget_usd: not a valid decimal amount") from None
    if not amount.is_finite():
        raise ValueError("total_budget_usd: must be finite")
    if amount < 0:
        raise ValueError("total_budget_usd: must be non-negative")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise ValueError("total_budget_usd: must be in whole cents")
    return int(cents)


def _int_mapping(
    values: Mapping[str, Any] | None,
    default: Mapping[str, int],
    label: str,
    minimum: int,
) -> dict[str, int]:
    if values is None:
        return dict(default)
    if not isinstance(values, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    unknown = sorted(str(k) for k in values if k not in TIERS)
    if unknown:
        raise ValueError(f"{label}: unknown tiers {unknown}")
    missing = [t for t in TIERS if t not in values]
    if missing:
        raise ValueError(f"{label}: missing tiers {missing}")
    out = {}
    for tier in TIERS:
        v = values[tier]
        if isinstance(v, bool) or not isinstance(v, int):
            raise TypeError(f"{label}.{tier}: must be an int")
        if v < minimum:
            raise ValueError(f"{label}.{tier}: must be >= {minimum}")
        out[tier] = v
    return out


def _cents_to_usd(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2).quantize(Decimal("0.01"))


def plan_pilot_budget(
    total_budget_usd: Any,
    weights: Mapping[str, int] | None = None,
    batch_counts: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Partition ``total_budget_usd`` across small/medium/large Graded batches.

    ``weights`` are non-negative integers per tier (at least one positive);
    ``batch_counts`` are positive integers per tier (default one batch each).
    """
    total = _budget_to_cents(total_budget_usd)
    w = _int_mapping(weights, DEFAULT_WEIGHTS, "weights", 0)
    counts = _int_mapping(batch_counts, _DEFAULT_BATCHES, "batch_counts", 1)
    weight_sum = sum(w.values())
    if weight_sum <= 0:
        raise ValueError("weights: at least one weight must be positive")

    shares = {t: total * w[t] // weight_sum for t in TIERS}
    remainders = {t: total * w[t] % weight_sum for t in TIERS}
    leftover = total - sum(shares.values())
    order = sorted(TIERS, key=lambda t: (-remainders[t], TIERS.index(t)))
    for tier in order[:leftover]:
        shares[tier] += 1

    tiers: dict[str, Any] = {}
    for tier in TIERS:
        n = counts[tier]
        base, extra = divmod(shares[tier], n)
        per_batch = [base + (1 if i < extra else 0) for i in range(n)]
        tiers[tier] = {
            "weight": w[tier],
            "batch_count": n,
            "allocation_usd": _cents_to_usd(shares[tier]),
            "batch_allocations_usd": [_cents_to_usd(c) for c in per_batch],
        }
    return {
        "total_budget_usd": _cents_to_usd(total),
        "tiers": tiers,
        "allocated_usd": _cents_to_usd(sum(shares.values())),
    }
