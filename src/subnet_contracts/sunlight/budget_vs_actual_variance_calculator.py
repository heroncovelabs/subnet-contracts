"""Deterministic budget-versus-actual variance per line item.

:func:`calculateBudgetActualVariance` compares the budgeted and actual
amounts recorded for each public budget line item and reports the variance
amount, the variance as a percentage of the budget and a percent band
classifying its size.  Only the recorded amounts are compared; no judgement
about any person or policy choice is made.

Only the Python standard library is used.  Money arithmetic is exact
:class:`decimal.Decimal` arithmetic in an explicit local context, and
percentages are quantized to two decimal places with ``ROUND_HALF_UP``, so
results never depend on the caller's Decimal context and inputs are never
mutated.

Input
-----
``lineItems`` is an iterable (not a mapping, string or bytes) of mappings
with:

``line_item`` (required; aliases ``line_item_id``, ``id``, ``code``)
    Non-blank string or ``int`` (not ``bool``) identifying the line.  Each
    identifier may appear only once.
``budget`` (required; aliases ``budgeted``, ``budget_amount``)
    Non-negative :class:`~decimal.Decimal`, ``int`` (not ``bool``) or
    decimal string such as ``"1250000.00"`` or ``"$1,250,000"``.
``actual`` (required; aliases ``actual_amount``, ``spent``)
    The recorded actual amount, accepting the same forms as ``budget``.

Floats, booleans, non-finite values, malformed or blank strings and negative
amounts are rejected.  Unknown keys are ignored.

Variance and bands
------------------
For every line item::

    variance     = actual - budget
    variance_pct = variance / budget * 100   (rounded to 0.01, half up)

A positive variance is spending over budget.  ``variance_pct`` is ``None``
when the budget is zero.  The band is chosen from the absolute rounded
percentage:

=================  ==========================================
``on_budget``      variance is exactly zero
``minor``          0 < abs(variance_pct) <= 5
``moderate``       5 < abs(variance_pct) <= 10
``significant``    10 < abs(variance_pct) <= 25
``severe``         abs(variance_pct) > 25
``unbudgeted``     budget is zero and actual is not
=================  ==========================================

Records are returned as a tuple in input order.  Malformed input raises
:class:`TypeError` for a wrong container or value type and
:class:`ValueError` for a missing field, blank text, negative amount or
duplicated line item.
"""
from __future__ import annotations

from collections.abc import Mapping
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
    "BAND_MINOR",
    "BAND_MODERATE",
    "BAND_ON_BUDGET",
    "BAND_SEVERE",
    "BAND_SIGNIFICANT",
    "BAND_UNBUDGETED",
    "VARIANCE_BANDS",
    "BudgetVarianceRecord",
    "calculateBudgetActualVariance",
]

BAND_ON_BUDGET = "on_budget"
BAND_MINOR = "minor"
BAND_MODERATE = "moderate"
BAND_SIGNIFICANT = "significant"
BAND_SEVERE = "severe"
BAND_UNBUDGETED = "unbudgeted"
VARIANCE_BANDS: tuple[str, ...] = (
    BAND_ON_BUDGET,
    BAND_MINOR,
    BAND_MODERATE,
    BAND_SIGNIFICANT,
    BAND_SEVERE,
    BAND_UNBUDGETED,
)

# Upper bounds (inclusive) of the absolute percentage for each sized band.
_BAND_LIMITS: tuple[tuple[Decimal, str], ...] = (
    (Decimal(5), BAND_MINOR),
    (Decimal(10), BAND_MODERATE),
    (Decimal(25), BAND_SIGNIFICANT),
)

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_PERCENT_QUANTUM = Decimal("0.01")

# Money subtraction must be exact; unexpected rounding is an error.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Percentages may repeat, so a fixed precision keeps them deterministic.
_PERCENT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)
# Quantizing needs room for every integer digit of very large percentages.
_QUANTIZE_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

_ID_FIELDS = ("line_item", "line_item_id", "id", "code")
_BUDGET_FIELDS = ("budget", "budgeted", "budget_amount")
_ACTUAL_FIELDS = ("actual", "actual_amount", "spent")


@dataclass(frozen=True)
class BudgetVarianceRecord:
    """The budget-versus-actual variance of one line item.

    ``variance`` is ``actual - budget`` (positive when over budget) and
    ``variance_pct`` that difference as a percentage of ``budget`` rounded
    to two decimal places (``None`` when the budget is zero).  ``band`` is
    one of :data:`VARIANCE_BANDS`.
    """

    line_item: str
    budget: Decimal
    actual: Decimal
    variance: Decimal
    variance_pct: Decimal | None
    band: str

    @property
    def over_budget(self) -> bool:
        """True when the actual amount exceeded the budget."""
        return self.variance > 0

    @property
    def under_budget(self) -> bool:
        """True when the actual amount was below the budget."""
        return self.variance < 0

    def to_dict(self) -> dict[str, Any]:
        """Return a dictionary view of the record."""
        return {
            "line_item": self.line_item,
            "budget": self.budget,
            "actual": self.actual,
            "variance": self.variance,
            "variance_pct": self.variance_pct,
            "band": self.band,
        }


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = "".join(value.split()).replace(",", "").replace("$", "")
        if not text:
            raise ValueError(f"{label}: must not be blank")
        with localcontext(_EXACT_CONTEXT):
            try:
                amount = Decimal(text)
            except InvalidOperation:
                raise ValueError(
                    f"{label}: {value!r} is not a valid decimal amount"
                ) from None
    else:
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must not be negative")
    # Canonicalize signed zero so equal amounts always render identically.
    return _ZERO if amount == 0 else amount


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _field(raw: Mapping[str, Any], fields: tuple[str, ...], label: str) -> tuple[Any, str]:
    """Return the value of the first present alias and its error label."""
    for name in fields:
        if name in raw:
            return raw[name], f"{label}.{name}"
    raise ValueError(f"{label}: missing {fields[0]}")


def _percentage(budget: Decimal, variance: Decimal) -> Decimal | None:
    if budget == 0:
        return None
    with localcontext(_PERCENT_CONTEXT):
        ratio = variance / budget * _HUNDRED
    pct = ratio.quantize(
        _PERCENT_QUANTUM, rounding=ROUND_HALF_UP, context=_QUANTIZE_CONTEXT
    )
    # A tiny negative variance may round to -0.00; report it as 0.00.
    return pct.copy_abs() if pct == 0 else pct


def _band(variance: Decimal, variance_pct: Decimal | None) -> str:
    if variance == 0:
        return BAND_ON_BUDGET
    if variance_pct is None:
        return BAND_UNBUDGETED
    magnitude = variance_pct.copy_abs()
    for limit, band in _BAND_LIMITS:
        if magnitude <= limit:
            return band
    return BAND_SEVERE


def calculateBudgetActualVariance(lineItems: Any) -> tuple[BudgetVarianceRecord, ...]:
    """Calculate budget-versus-actual variance for every line item.

    Returns one :class:`BudgetVarianceRecord` per input line item, in input
    order.  See the module docstring for the input fields and band rules.
    """
    if isinstance(lineItems, (str, bytes, bytearray, Mapping)):
        raise TypeError("lineItems: must be an iterable of line item mappings")
    try:
        iterator = iter(lineItems)
    except TypeError:
        raise TypeError("lineItems: must be an iterable of line item mappings") from None

    records: list[BudgetVarianceRecord] = []
    seen: set[str] = set()
    for index, raw in enumerate(iterator):
        label = f"lineItems[{index}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        line_item = _identifier(*_field(raw, _ID_FIELDS, label))
        if line_item in seen:
            raise ValueError(f"{label}: duplicate line_item {line_item!r}")
        seen.add(line_item)
        budget = _amount(*_field(raw, _BUDGET_FIELDS, label))
        actual = _amount(*_field(raw, _ACTUAL_FIELDS, label))
        with localcontext(_EXACT_CONTEXT):
            variance = actual - budget
        variance_pct = _percentage(budget, variance)
        records.append(
            BudgetVarianceRecord(
                line_item=line_item,
                budget=budget,
                actual=actual,
                variance=variance,
                variance_pct=variance_pct,
                band=_band(variance, variance_pct),
            )
        )
    return tuple(records)
