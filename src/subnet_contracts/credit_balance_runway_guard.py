"""Credit balance runway guard for client USD/Gamma credit.

Warns agents before queuing waves whose combined quotes exceed the available
credit balance.  Public entry point: :func:`check_runway`.

Waves are a sequence of mappings ``{"wave_id": str, "quote": amount}`` (or
``(wave_id, amount)`` pairs).  Amounts may be ``Decimal``, ``int`` or decimal
strings; floats and bools are rejected.  Amounts must be finite and
non-negative.  All arithmetic is exact and inputs are never mutated.

Waves are evaluated in order against a running total.  Waves that fit are
``affordable``; the first wave pushing the combined total over the balance and
every wave after it are ``blocked``.  Output is deterministic.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

CURRENCIES = ("USD", "GAMMA")

__all__ = ["CURRENCIES", "RunwayError", "check_runway"]


class RunwayError(ValueError):
    """Raised for invalid balances, quotes or wave definitions."""


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise RunwayError(f"{label} must be an int, Decimal or decimal string")
    if isinstance(value, str):
        value = value.strip()
    elif not isinstance(value, (int, Decimal)):
        raise RunwayError(f"{label} must be an int, Decimal or decimal string")
    try:
        d = Decimal(value)
    except (InvalidOperation, ValueError):
        raise RunwayError(f"{label} is not a valid decimal") from None
    if not d.is_finite():
        raise RunwayError(f"{label} must be finite")
    if d < 0:
        raise RunwayError(f"{label} must be non-negative")
    return d


def _fmt(d: Decimal) -> str:
    return format(d, "f")


def _wave(item: Any, index: int) -> tuple[str, Decimal]:
    if isinstance(item, Mapping):
        if "quote" not in item:
            raise RunwayError(f"wave {index} is missing quote")
        wave_id = item.get("wave_id")
        quote = item["quote"]
    elif isinstance(item, (tuple, list)) and len(item) == 2:
        wave_id, quote = item
    else:
        raise RunwayError(f"wave {index} must be a mapping or (wave_id, quote) pair")
    if not isinstance(wave_id, str) or not wave_id:
        raise RunwayError(f"wave {index} wave_id must be a non-empty string")
    return wave_id, _amount(quote, f"wave {wave_id!r} quote")


def check_runway(
    balance: Any,
    waves: Sequence[Any],
    currency: str = "USD",
    low_balance_ratio: Any = "0.2",
) -> dict[str, Any]:
    """Check whether ``waves`` can be queued against ``balance``.

    Returns a dict with ``status`` (``ok``, ``low`` or ``insufficient``),
    ``currency``, ``balance``, ``total``, ``remaining``, ``shortfall``,
    ``affordable``, ``blocked`` (lists of wave ids) and ``warnings`` (strings).
    ``low`` means the waves fit but leave less than ``low_balance_ratio`` of
    the balance (ratio between 0 and 1 inclusive).
    """
    if not isinstance(currency, str) or currency.upper() not in CURRENCIES:
        raise RunwayError(f"currency must be one of {', '.join(CURRENCIES)}")
    currency = currency.upper()
    bal = _amount(balance, "balance")
    ratio = _amount(low_balance_ratio, "low_balance_ratio")
    if ratio > 1:
        raise RunwayError("low_balance_ratio must be between 0 and 1")
    if isinstance(waves, (str, bytes)) or not isinstance(waves, Sequence):
        raise RunwayError("waves must be a sequence")

    parsed = [_wave(w, i) for i, w in enumerate(waves)]
    seen: set[str] = set()
    for wave_id, _ in parsed:
        if wave_id in seen:
            raise RunwayError(f"duplicate wave_id {wave_id!r}")
        seen.add(wave_id)

    running = Decimal(0)
    affordable: list[str] = []
    blocked: list[str] = []
    first_over: str | None = None
    for wave_id, quote in parsed:
        running += quote
        if first_over is None and running <= bal:
            affordable.append(wave_id)
        else:
            if first_over is None:
                first_over = wave_id
            blocked.append(wave_id)

    total = running
    shortfall = max(total - bal, Decimal(0))
    remaining = max(bal - total, Decimal(0))
    warnings: list[str] = []
    if shortfall > 0:
        status = "insufficient"
        warnings.append(
            f"combined quotes {_fmt(total)} {currency} exceed available credit "
            f"{_fmt(bal)} {currency} by {_fmt(shortfall)} {currency}; "
            f"first wave over budget: {first_over}"
        )
    elif parsed and bal > 0 and remaining < bal * ratio:
        status = "low"
        warnings.append(
            f"queuing all waves leaves {_fmt(remaining)} {currency}, below "
            f"{_fmt(ratio * 100)}% of the balance"
        )
    else:
        status = "ok"

    return {
        "status": status,
        "currency": currency,
        "balance": _fmt(bal),
        "total": _fmt(total),
        "remaining": _fmt(remaining),
        "shortfall": _fmt(shortfall),
        "affordable": affordable,
        "blocked": blocked,
        "warnings": warnings,
    }
