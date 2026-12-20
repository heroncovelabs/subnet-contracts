"""Open-budget allocation compliance summaries for Gamma-denominated spend.

The public surface is :class:`Allocation`, :class:`ComplianceRow` and
:func:`summarize_compliance`.  Only the Python standard library is used and
every Gamma amount is handled as an exact :class:`decimal.Decimal`; binary
floats are converted through ``Decimal(str(value))``.

Amounts (``budget_gamma``, ``spent_gamma``) accept a ``Decimal``, an ``int``
(but not ``bool``), a finite ``float`` or a decimal string.  An amount that
is negative, non-finite or not parseable as a decimal raises ``ValueError``;
a value of an unsupported type raises ``TypeError``.

For each allocation:

* ``remaining_gamma`` is ``budget_gamma - spent_gamma`` quantised to two
  decimal places.
* ``utilization`` is ``spent_gamma / budget_gamma`` quantised to four
  decimal places, or ``0`` when the budget is zero.
* ``compliant`` is true when the allocation stays within budget
  (``spent_gamma <= budget_gamma``), its utilisation is at most
  ``max_utilization`` and, for non-recurring allocations, the spend stays
  within the budget.  A zero budget is compliant only when it has no spend.

Both rounding steps use ``ROUND_HALF_EVEN``.  Rows are returned sorted by
``account_id``; accounts that share an id keep their input order.  The
``max_utilization`` threshold (inclusive) must be non-negative.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
)
from typing import Any

__all__ = [
    "Allocation",
    "ComplianceRow",
    "DEFAULT_MAX_UTILIZATION",
    "GAMMA_PLACES",
    "UTILIZATION_PLACES",
    "summarize_compliance",
]

GAMMA_PLACES = 2
UTILIZATION_PLACES = 4
DEFAULT_MAX_UTILIZATION = Decimal("0.9")

_GAMMA_QUANTUM = Decimal(1).scaleb(-GAMMA_PLACES)
_UTILIZATION_QUANTUM = Decimal(1).scaleb(-UTILIZATION_PLACES)
_ZERO = Decimal(0)

# The ratio is computed in the default-precision context (``prec=28``),
# which keeps intermediate results bounded even for extreme exponents, and
# the subsequent quantise runs in a context with enough digits for large
# amounts and a fixed rounding mode.  All Decimal work uses private contexts
# so a caller replacing the thread-local decimal context cannot change the
# results.
_DEFAULT_CONTEXT = Context()
_QUANTIZE_CONTEXT = Context(
    prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN, rounding=ROUND_HALF_EVEN
)


@dataclass(frozen=True)
class Allocation:
    """One account's open-budget allocation in Gamma.

    ``recurring`` marks budgets that renew each period; ``recurring=False``
    marks a bounded, non-recurring allocation whose spend must stay within
    the budget.  It defaults to ``True``; a string passed as ``recurring``
    is read as ``"true"`` or ``"false"`` (case-insensitive).  Values are
    normalised to :class:`decimal.Decimal` (or ``bool`` for ``recurring``)
    and validated on construction: negative, non-finite or malformed amounts
    raise ``ValueError``, unsupported types raise ``TypeError``, and
    ``account_id`` must be a non-empty string.
    """

    account_id: str
    budget_gamma: Decimal
    spent_gamma: Decimal
    recurring: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "account_id", _validate_account_id(self.account_id))
        budget = _to_decimal(self.budget_gamma, "budget_gamma")
        if budget < 0:
            raise ValueError("budget_gamma: must be >= 0")
        spent = _to_decimal(self.spent_gamma, "spent_gamma")
        if spent < 0:
            raise ValueError("spent_gamma: must be >= 0")
        object.__setattr__(self, "budget_gamma", budget)
        object.__setattr__(self, "spent_gamma", spent)
        object.__setattr__(self, "recurring", _to_bool(self.recurring, "recurring"))


@dataclass(frozen=True)
class ComplianceRow:
    """Compliance summary for a single allocation.

    ``remaining_gamma`` always carries two decimal places and ``utilization``
    always carries four for a budgeted account.  A zero budget yields
    ``utilization`` of exactly ``Decimal("0")`` (no fractional places), so
    the trailing-zero scale of a row is not re-normalised during equality
    checks; compare amounts numerically with ``==``.
    """

    account_id: str
    remaining_gamma: Decimal
    utilization: Decimal
    compliant: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "account_id", _validate_account_id(self.account_id))
        object.__setattr__(
            self,
            "remaining_gamma",
            _to_decimal(self.remaining_gamma, "remaining_gamma"),
        )
        object.__setattr__(
            self,
            "utilization",
            _to_decimal(self.utilization, "utilization"),
        )
        object.__setattr__(self, "compliant", _to_bool(self.compliant, "compliant"))


def _validate_account_id(account_id: Any) -> str:
    if not isinstance(account_id, str) or not account_id:
        raise ValueError("account_id must be a non-empty string")
    return account_id


def _to_decimal(value: Any, label: str) -> Decimal:
    """Return ``value`` as a finite Decimal converted without binary drift."""
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float, str)):
        raise TypeError(
            f"{label}: must be a Decimal, int, float or decimal string"
        )
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    return amount


def _to_bool(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        raise ValueError(f"{label}: must be a bool")
    raise TypeError(f"{label}: must be a bool")


def _quantize(value: Decimal, quantum: Decimal, label: str) -> Decimal:
    context = _QUANTIZE_CONTEXT.copy()
    try:
        result = value.quantize(quantum, context=context)
    except InvalidOperation:
        raise ValueError(f"{label}: amount is out of range") from None
    if result == 0:
        # Fold negative zero into a zero that keeps the quantised scale.
        return _ZERO.quantize(quantum, context=context)
    return result


def _subtract(left: Decimal, right: Decimal) -> Decimal:
    context = _QUANTIZE_CONTEXT.copy()
    try:
        difference = context.subtract(left, right)
    except (InvalidOperation, Overflow):
        raise ValueError("amounts are out of range") from None
    if not difference.is_finite():
        raise ValueError("amounts are too large to summarise")
    return difference


def _divide(numerator: Decimal, denominator: Decimal) -> Decimal:
    context = _DEFAULT_CONTEXT.copy()
    try:
        quotient = context.divide(numerator, denominator)
    except (DivisionByZero, InvalidOperation, Overflow):
        raise ValueError("amounts are out of range for utilisation") from None
    if not quotient.is_finite():
        raise ValueError("amounts are out of range for utilisation")
    return quotient


def summarize_compliance(
    allocations: Iterable[Allocation],
    max_utilization: Any = DEFAULT_MAX_UTILIZATION,
) -> list[ComplianceRow]:
    """Summarise allocation compliance, sorted by ``account_id``.

    ``allocations`` is any iterable of :class:`Allocation` objects (or
    ``(account_id, budget_gamma, spent_gamma, recurring)`` tuples).
    ``max_utilization`` is the inclusive upper bound on utilisation, given as
    a ``Decimal``, ``int``, finite ``float`` or decimal string.

    Fields of an ``Allocation`` are validated when it is constructed.
    ``max_utilization`` is validated here, raising ``ValueError`` when it is
    negative or non-finite and ``TypeError`` for unsupported types.  Rows are
    sorted by ``account_id``; accounts with equal ids keep their input order.
    """
    limit = _to_decimal(max_utilization, "max_utilization")
    if limit < 0:
        raise ValueError("max_utilization: must be >= 0")

    rows: list[tuple[str, int, ComplianceRow]] = []
    for index, raw in enumerate(allocations):
        if isinstance(raw, Allocation):
            allocation = raw
        elif isinstance(raw, tuple) and len(raw) == 4:
            allocation = Allocation(*raw)
        else:
            raise TypeError("allocation must be an Allocation or a 4-tuple")
        budget = allocation.budget_gamma
        spent = allocation.spent_gamma
        if budget < 0:
            raise ValueError("budget_gamma: must be >= 0")
        if spent < 0:
            raise ValueError("spent_gamma: must be >= 0")

        remaining = _quantize(
            _subtract(budget, spent), _GAMMA_QUANTUM, "remaining_gamma"
        )
        if budget.is_zero():
            utilization = _ZERO
        else:
            utilization = _quantize(
                _divide(spent, budget), _UTILIZATION_QUANTUM, "utilization"
            )

        # Remaining within budget is required for recurring allocations too,
        # and the explicit non-recurring rule keeps bounded spend in check.
        within_budget = spent <= budget
        at_or_below_limit = utilization <= limit
        non_recurring_within_budget = allocation.recurring or within_budget
        compliant = within_budget and at_or_below_limit and non_recurring_within_budget

        rows.append(
            (
                allocation.account_id,
                index,
                ComplianceRow(
                    account_id=allocation.account_id,
                    remaining_gamma=remaining,
                    utilization=utilization,
                    compliant=compliant,
                ),
            )
        )

    rows.sort(key=lambda row: (row[0], row[1]))
    return [row for _, _, row in rows]
