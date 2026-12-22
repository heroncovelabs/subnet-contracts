"""Deterministic plain-text explanations of municipal budget variances.

:func:`explain_budget_variances` compares adopted and actual amounts for each
budget line and reports the lines whose variance meets a materiality cutoff.
The text only restates figures and line notes; it never infers causes.  Only the
Python standard library is used and all arithmetic uses
:class:`decimal.Decimal`.

Input
-----
Each line is a :class:`BudgetVariance` or a mapping with the same field names::

    {
        "name": "Road maintenance",
        "kind": "expenditure",          # or "revenue"
        "adopted": "250000.00",
        "actual": "281500.00",
        "notes": ["Two emergency culvert repairs"],   # optional; str or sequence
    }

Amounts are :class:`~decimal.Decimal`, ``int`` or decimal strings with at most
two decimal places.  Floats and booleans are rejected.  ``materiality`` is a
non-negative dollar amount of the same types.

Rules
-----
* Dollar variance is ``actual - adopted``.
* Percent variance is the dollar variance over ``abs(adopted)``, rounded half up
  to two places; it is undefined when the adopted amount is zero.
* Revenue above budget and expenditure below budget are favorable; the reverse
  is unfavorable; equal amounts are on budget.
* A line is material when its variance is non-zero and its absolute value is at
  least ``materiality``.
* Material lines are listed by absolute variance (largest first), then by name
  and kind, so the output does not depend on input order.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation, Overflow, localcontext
from typing import Any

__all__ = ["BudgetVariance", "explain_budget_variances"]

KINDS = ("revenue", "expenditure")

_CENT = Decimal("0.01")
_HUNDRED = Decimal(100)
_LIMIT = Decimal("1e18")
# Ample for exact cent arithmetic below _LIMIT, independent of the caller's context.
_CONTEXT = Context(prec=60, rounding=ROUND_HALF_UP, traps=[InvalidOperation, Overflow])


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    with localcontext(_CONTEXT):
        try:
            amount = Decimal(value)
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal amount") from None
        if not amount.is_finite():
            raise ValueError(f"{label}: must be finite")
        if amount.copy_abs() >= _LIMIT:
            raise ValueError(f"{label}: magnitude must be below 1e18")
        cents = amount.quantize(_CENT)
        if cents != amount:
            raise ValueError(f"{label}: must not have more than two decimal places")
    # Canonicalize signed zero so equal amounts always render the same way.
    return cents.copy_abs() if cents == 0 else cents


def _clean(value: Any, label: str) -> str:
    """Return ``value`` as one line with no control or format characters."""
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    spaced = " ".join(value.split())
    return " ".join("".join(char for char in spaced if char.isprintable()).split())


def _notes(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = (value,)
    elif not isinstance(value, Sequence) or isinstance(value, (bytes, bytearray)):
        raise TypeError("notes: must be a string or a sequence of strings")
    cleaned = (_clean(note, "notes") for note in value)
    # Drop blanks and repeats while keeping the order in which notes were given.
    return tuple(dict.fromkeys(note for note in cleaned if note))


@dataclass(frozen=True)
class BudgetVariance:
    """One budget line with its adopted and actual amounts."""

    name: str
    kind: str
    adopted: Decimal
    actual: Decimal
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        name = _clean(self.name, "name")
        if not name:
            raise ValueError("name: must not be blank")
        if self.kind not in KINDS:
            raise ValueError(f"kind: must be one of {', '.join(KINDS)}; got {self.kind!r}")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "adopted", _amount(self.adopted, "adopted"))
        object.__setattr__(self, "actual", _amount(self.actual, "actual"))
        object.__setattr__(self, "notes", _notes(self.notes))

    @property
    def dollar_variance(self) -> Decimal:
        """Signed ``actual - adopted``."""
        with localcontext(_CONTEXT):
            return self.actual - self.adopted

    @property
    def percent_variance(self) -> Decimal | None:
        """Signed percentage of ``abs(adopted)``; ``None`` if adopted is zero."""
        if self.adopted == 0:
            return None
        with localcontext(_CONTEXT):
            percent = self.dollar_variance * _HUNDRED / abs(self.adopted)
            return percent.quantize(_CENT)

    @property
    def direction(self) -> str:
        """``"favorable"``, ``"unfavorable"`` or ``"on budget"``."""
        delta = self.dollar_variance
        if delta == 0:
            return "on budget"
        return "favorable" if (delta > 0) == (self.kind == "revenue") else "unfavorable"


def _line(value: Any, label: str) -> BudgetVariance:
    if isinstance(value, BudgetVariance):
        return value
    if not isinstance(value, Mapping):
        raise TypeError(f"{label}: must be a BudgetVariance or a mapping")
    for field in ("name", "kind", "adopted", "actual"):
        if field not in value:
            raise ValueError(f"{label}: missing {field}")
    try:
        return BudgetVariance(
            value["name"],
            value["kind"],
            value["adopted"],
            value["actual"],
            value.get("notes"),
        )
    except (TypeError, ValueError) as error:
        raise type(error)(f"{label}.{error}") from None


def _money(amount: Decimal) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}${amount.copy_abs():,.2f}"


def _percent(line: BudgetVariance) -> str:
    percent = line.percent_variance
    if percent is None:
        return "percent not defined for a zero adopted amount"
    sign = "+" if line.dollar_variance > 0 else "-"
    if percent == 0:
        return f"{sign}<0.01%"
    return f"{sign}{percent.copy_abs():,.2f}%"


def _describe(line: BudgetVariance) -> list[str]:
    delta = line.dollar_variance
    position = "over" if delta > 0 else "under"
    sign = "+" if delta > 0 else ""
    return [
        f"{line.name} ({line.kind}): {line.direction}",
        f"  Adopted {_money(line.adopted)}; actual {_money(line.actual)}.",
        f"  Variance {sign}{_money(delta)} ({_percent(line)}), {position} the adopted amount.",
        f"  Drivers: {' | '.join(line.notes) if line.notes else 'no line notes provided'}",
    ]


def explain_budget_variances(lines: Any, *, materiality: Any) -> str:
    """Explain the material variances between adopted and actual budget lines.

    Returns newline-terminated plain text.  Raises ``TypeError`` for wrongly
    typed input and ``ValueError`` for missing or invalid values, a negative
    ``materiality`` or two lines with the same name and kind.
    """
    cutoff = _amount(materiality, "materiality")
    if cutoff < 0:
        raise ValueError("materiality: must not be negative")
    if isinstance(lines, (str, bytes, bytearray, Mapping)) or not isinstance(lines, Sequence):
        raise TypeError("lines: must be a sequence of budget lines")

    seen: set[tuple[str, str]] = set()
    material: list[BudgetVariance] = []
    for index, raw in enumerate(lines):
        line = _line(raw, f"lines[{index}]")
        key = (line.name, line.kind)
        if key in seen:
            raise ValueError(f"lines[{index}]: duplicate {line.kind} line {line.name!r}")
        seen.add(key)
        delta = line.dollar_variance
        if delta != 0 and delta.copy_abs() >= cutoff:
            material.append(line)
    material.sort(key=lambda item: (item.dollar_variance.copy_abs().copy_negate(), item.name, item.kind))

    favorable = sum(1 for item in material if item.direction == "favorable")
    text = [
        "Budget variance explanation",
        f"Materiality cutoff: {_money(cutoff)}",
        f"Lines reviewed: {len(seen)}; material: {len(material)} "
        f"({favorable} favorable, {len(material) - favorable} unfavorable); "
        f"not material or on budget: {len(seen) - len(material)}",
    ]
    if not material:
        text += ["", "No material variances."]
    for item in material:
        text += ["", *_describe(item)]
    return "\n".join(text) + "\n"
