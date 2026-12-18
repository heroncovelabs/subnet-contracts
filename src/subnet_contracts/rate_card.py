"""Deterministic tiered pricing schedules with exact Decimal quotes.

The public entry points are :func:`validate_rate_card` and
:func:`quote_rate_card`.

Card shape
----------
A rate card is a mapping with a ``tiers`` mapping and an optional
``currency`` string::

    {
        "currency": "USD",
        "tiers": {
            "standard": [
                {"min_units": 0, "max_units": 100, "unit_price": "0.10"},
                {"min_units": 100, "max_units": None, "unit_price": "0.08"},
            ],
        },
    }

Each tier name is a non-empty string mapped to a non-empty sequence of volume
bands.  A band covers the half-open unit range ``[min_units, max_units)``;
``max_units`` may be omitted or ``None`` for an unbounded band.  Unit counts
are non-negative integers (bools are rejected).  ``unit_price`` may be a
:class:`decimal.Decimal`, an ``int`` or a decimal string; floats are rejected
because their binary representation is not exact.  Prices must be finite and
non-negative.

Within a tier, bands (in any input order) must start at zero, must not overlap,
must leave no gaps, and only the final band may be unbounded.

Quotes use graduated pricing: every unit is charged at the price of the band
it falls into.  All arithmetic is exact; inputs are never mutated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = ["quote_rate_card", "validate_rate_card"]

# Large enough that multiplying and summing finite Decimals never rounds; the
# Inexact trap turns any unexpected rounding into an error instead of a
# silently wrong quote.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)


def _validate_units(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return value


def _validate_price(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            price = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        price = Decimal(value)
    if not price.is_finite():
        raise ValueError(f"{label}: must be finite")
    if price < 0:
        raise ValueError(f"{label}: must be >= 0")
    # Fold -0 into +0 while keeping the declared scale.
    return price.copy_abs()


def _validate_band(band: Any, label: str) -> dict:
    if not isinstance(band, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    for key in ("min_units", "unit_price"):
        if key not in band:
            raise ValueError(f"{label}: missing {key}")
    min_units = _validate_units(band["min_units"], f"{label}.min_units")
    max_units = band.get("max_units")
    if max_units is not None:
        max_units = _validate_units(max_units, f"{label}.max_units")
        if max_units <= min_units:
            raise ValueError(f"{label}: max_units must be greater than min_units")
    return {
        "min_units": min_units,
        "max_units": max_units,
        "unit_price": _validate_price(band["unit_price"], f"{label}.unit_price"),
    }


def _validate_tier(name: Any, bands: Any) -> list:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("tiers: tier names must be non-empty strings")
    label = f"tiers[{name!r}]"
    if isinstance(bands, (str, bytes, bytearray, Mapping)) or not isinstance(
        bands, Sequence
    ):
        raise TypeError(f"{label}: must be a sequence of bands")
    if not bands:
        raise ValueError(f"{label}: must contain at least one band")

    normalized = sorted(
        (_validate_band(band, f"{label}[{index}]") for index, band in enumerate(bands)),
        key=lambda band: band["min_units"],
    )
    expected_start = 0
    for band in normalized:
        if expected_start is None:
            raise ValueError(f"{label}: only the last band may be unbounded")
        if band["min_units"] < expected_start:
            raise ValueError(
                f"{label}: band starting at {band['min_units']} overlaps "
                "the previous band"
            )
        if band["min_units"] > expected_start:
            raise ValueError(
                f"{label}: gap before band starting at {band['min_units']}"
            )
        expected_start = band["max_units"]
    return normalized


def validate_rate_card(card: Any) -> dict:
    """Validate *card* and return a normalized copy.

    The result has exactly ``currency`` (a string or ``None``) and ``tiers``
    keys.  ``tiers`` maps each tier name, in sorted order, to its bands sorted
    by ``min_units``; every band has ``min_units``, ``max_units`` (``None`` when
    unbounded) and a :class:`decimal.Decimal` ``unit_price``.  Raises
    ``TypeError`` or ``ValueError`` describing the first problem found.
    """

    if not isinstance(card, Mapping):
        raise TypeError("card: must be a mapping")
    currency = card.get("currency")
    if currency is not None and (not isinstance(currency, str) or not currency.strip()):
        raise ValueError("currency: must be a non-empty string when provided")
    tiers = card.get("tiers")
    if not isinstance(tiers, Mapping):
        raise TypeError("tiers: must be a mapping of tier name to bands")
    if not tiers:
        raise ValueError("tiers: must contain at least one tier")

    for name in tiers:
        if not isinstance(name, str):
            raise ValueError("tiers: tier names must be non-empty strings")
    return {
        "currency": currency,
        "tiers": {name: _validate_tier(name, tiers[name]) for name in sorted(tiers)},
    }


def quote_rate_card(card: Any, *, units: int, tier: str = "standard") -> dict:
    """Quote *units* against *tier* of *card* using graduated band pricing.

    Returns ``tier``, ``units``, ``currency``, ``lines`` and ``total``.  Each
    line describes a band that contributed units, with ``min_units``,
    ``max_units``, ``units``, ``unit_price`` and ``amount``; ``total`` is the
    exact :class:`decimal.Decimal` sum of line amounts (``Decimal("0")`` for
    zero units).  Raises ``ValueError`` for an unknown tier or when *units*
    exceeds the tier's bounded coverage.
    """

    normalized = validate_rate_card(card)
    units = _validate_units(units, "units")
    if tier not in normalized["tiers"]:
        raise ValueError(f"tier: unknown tier {tier!r}")
    bands = normalized["tiers"][tier]
    last_max = bands[-1]["max_units"]
    if last_max is not None and units > last_max:
        raise ValueError(f"units: {units} exceeds the tier maximum of {last_max}")

    lines = []
    total = Decimal(0)
    with localcontext(_EXACT_CONTEXT):
        for band in bands:
            if units <= band["min_units"]:
                break
            upper = units if band["max_units"] is None else min(units, band["max_units"])
            band_units = upper - band["min_units"]
            amount = band["unit_price"] * band_units
            total += amount
            lines.append(
                {
                    "min_units": band["min_units"],
                    "max_units": band["max_units"],
                    "units": band_units,
                    "unit_price": band["unit_price"],
                    "amount": amount,
                }
            )
    return {
        "tier": tier,
        "units": units,
        "currency": normalized["currency"],
        "lines": lines,
        "total": total,
    }
