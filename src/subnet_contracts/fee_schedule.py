"""Exact Decimal fee breakdowns for USD settlements.

The public entry point is :func:`compute_fee_breakdown`.

Amounts (``gross_usd`` and ``acceptance_fee_usd``) may be a
:class:`decimal.Decimal`, an ``int`` or a decimal string; floats and bools are
rejected because their value is not an exact amount of money.  Amounts must be
finite, non-negative and expressed in whole cents (trailing zeros beyond the
cent, such as ``"1.500"``, are accepted).

The platform fee is ``gross_usd * platform_fee_bps / 10_000`` rounded to the
cent with ``ROUND_HALF_EVEN`` (banker's rounding), so ties do not drift
systematically in either direction across many settlements.  That is the only
rounding step: every other line is exact, and ``net_usd + total_fee_usd``
always equals ``gross_usd``.
"""

from __future__ import annotations

from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    InvalidOperation,
    Overflow,
)
from typing import Any

__all__ = ["BPS_DENOMINATOR", "compute_fee_breakdown"]

BPS_DENOMINATOR = 10_000

_CENT = Decimal("0.01")

# Large enough that multiplying and summing finite Decimals never rounds, so
# the explicit quantize below is the only place rounding can happen.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)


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
    cents = amount.quantize(_CENT, context=_EXACT_CONTEXT)
    if cents != amount:
        raise ValueError(f"{label}: must be a whole number of cents")
    # Fold -0 into +0.
    return cents.copy_abs()


def _validate_bps(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("platform_fee_bps: must be an integer")
    if not 0 <= value <= BPS_DENOMINATOR:
        raise ValueError(f"platform_fee_bps: must be between 0 and {BPS_DENOMINATOR}")
    return value


def compute_fee_breakdown(
    gross_usd: Any,
    *,
    platform_fee_bps: int = 550,
    acceptance_fee_usd: Any = Decimal("0"),
) -> dict:
    """Split ``gross_usd`` into fee and net lines.

    Returns a new dict with ``gross_usd``, ``platform_fee_bps``,
    ``platform_fee_usd``, ``acceptance_fee_usd``, ``total_fee_usd`` and
    ``net_usd``; every amount is a Decimal with exactly two decimal places.

    Raises ``TypeError`` or ``ValueError`` for invalid inputs, and
    ``ValueError`` when the fees exceed the gross amount.
    """
    gross = _validate_amount(gross_usd, "gross_usd")
    bps = _validate_bps(platform_fee_bps)
    acceptance_fee = _validate_amount(acceptance_fee_usd, "acceptance_fee_usd")

    raw_platform_fee = _EXACT_CONTEXT.divide(
        _EXACT_CONTEXT.multiply(gross, bps), BPS_DENOMINATOR
    )
    platform_fee = raw_platform_fee.quantize(
        _CENT, rounding=ROUND_HALF_EVEN, context=_EXACT_CONTEXT
    )
    total_fee = _EXACT_CONTEXT.add(platform_fee, acceptance_fee)
    if total_fee > gross:
        raise ValueError(
            f"fees {total_fee} exceed gross_usd {gross}; net would be negative"
        )
    net = _EXACT_CONTEXT.subtract(gross, total_fee)

    return {
        "gross_usd": gross,
        "platform_fee_bps": bps,
        "platform_fee_usd": platform_fee,
        "acceptance_fee_usd": acceptance_fee,
        "total_fee_usd": total_fee,
        "net_usd": net,
    }
