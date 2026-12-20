"""Deterministic fiscal-year rollover of public budget lines and encumbrances.

A municipal, county or school-district budget closes one fiscal year and
carries its line items into the next.  Each line has an appropriation
(``appropriated``) and an amount already committed by contract or purchase
order (``encumbered``).  At rollover the engine measures two balances::

    unspent          = appropriated - encumbered
    over_encumbered  = encumbered - appropriated

An unspent balance is appropriation that lags commitments; an over-encumbered
line has commitments that exceed what the governing body appropriated.  Both
are reported as factual balances so the next year's carry-over can be
audited.  Only the Python standard library is used and all money arithmetic is
exact :class:`decimal.Decimal` arithmetic carried out in an explicit local
context; the module never mutates its inputs and never consults the caller's
decimal context.

Fiscal years
------------
``from_year`` and ``to_year`` are **calendar end years**: the ``int`` year in
which each fiscal year closes.  A county closing on ``2026-06-30`` uses
``from_year=2026`` and rolls into ``to_year=2027``.  Years must be positive
``int`` values (not ``bool``) and ``to_year`` must be greater than
``from_year``.  When ``to_year - from_year`` exceeds one, the carry-over is
scaled by ``to_year - from_year`` so that two extra years carry two years'
worth of unspent balance.

Budget line input
-----------------
:func:`track_fiscal_year_rollover` accepts an iterable of :class:`BudgetLine`
instances or of mappings with the same field names::

    [
        {"line_id": "police-patrol", "description": "Police patrol",
         "appropriated": "1250000.00", "encumbered": "1100000.00"},
        {"line_id": 2900, "appropriated": 42000, "encumbered": "45500"},
    ]

A line is identified by the first of ``line_id``, ``code`` or ``id`` present
on the mapping and that identity must be unique within the year.  Identities
may be a non-blank string or an ``int`` (not ``bool``); surrounding whitespace
is trimmed and the identity is reported as a string.  ``description`` is an
optional string (defaults to ``None``) and is whitespace-normalised.
``category`` is an optional non-blank string such as ``"capital"`` or
``"operating"``.  ``appropriated`` and ``encumbered`` accept a
:class:`~decimal.Decimal`, an ``int`` (not ``bool``) or a decimal string;
floats, booleans, non-finite values and malformed strings are rejected.
``encumbered`` defaults to zero when omitted.  Amounts are not rounded and
negative values are kept exact.

Line status
-----------
Every line is classified from its exact balance::

    "unspent"           unspent > 0
    "over_encumbered"   unspent < 0
    "fully_encumbered"  unspent == 0

Output
------
``track_fiscal_year_rollover`` returns a frozen :class:`RolloverReport` whose
``lines`` are :class:`RolloverLine` entries sorted by line identity.  Each
entry reports the original amounts, the exact ``unspent`` and
``over_encumbered`` balances (as non-negative magnitudes, exactly one of which
is greater than zero unless the line is fully encumbered), the signed
``balance`` (``appropriated - encumbered``), the ``status`` and the
``carry_over`` amount rolling into ``to_year``.

``carry_over_basis`` selects how much of an unspent balance rolls forward:
``"unspent"`` (the default: the positive unspent balance, zero for every
other line), ``"unspent_excluding_capital"`` (the same but zero for lines
whose ``category`` is ``"capital"``) or ``"none"`` (no line carries anything
forward; this is the basis used for over-encumbered lines as well).  The
carry-over is prorated as ``unspent * (to_year - from_year)``.

``flags`` lists the identity of every unspent and over-encumbered line, in
sorted order, while fully encumbered lines are omitted.  ``next_year_balance``
per line is the unspent balance left after the carry-over.  Inputs are never
mutated.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import (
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
    "CARRY_OVER_BASES",
    "LINE_STATUSES",
    "BudgetLine",
    "RolloverLine",
    "RolloverReport",
    "track_fiscal_year_rollover",
]

STATUS_UNSPENT = "unspent"
STATUS_OVER_ENCUMBERED = "over_encumbered"
STATUS_FULLY_ENCUMBERED = "fully_encumbered"
LINE_STATUSES: tuple[str, ...] = (
    STATUS_UNSPENT,
    STATUS_OVER_ENCUMBERED,
    STATUS_FULLY_ENCUMBERED,
)

CARRY_OVER_UNSPENT = "unspent"
CARRY_OVER_EXCLUDING_CAPITAL = "unspent_excluding_capital"
CARRY_OVER_NONE = "none"
CARRY_OVER_BASES: tuple[str, ...] = (
    CARRY_OVER_UNSPENT,
    CARRY_OVER_EXCLUDING_CAPITAL,
    CARRY_OVER_NONE,
)
CAPITAL_CATEGORY = "capital"

ZERO = Decimal(0)

# Money arithmetic must be exact even for large, mixed-scale amounts.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)


# --- input normalization ----------------------------------------------------


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _description(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string or None")
    text = " ".join(value.split())
    return text or None


def _category(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = " ".join(value.split()).lower()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label}: must not be blank")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label}: {value!r} is not a decimal amount") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    # Canonicalize signed zero so equal balances always render identically.
    return ZERO if amount == 0 else amount


def _fiscal_year(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer fiscal year")
    if value <= 0:
        raise ValueError(f"{label}: must be positive")
    return value


def _carry_over_basis(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("carry_over_basis: must be a string")
    basis = value.strip().lower()
    if basis not in CARRY_OVER_BASES:
        raise ValueError(
            f"carry_over_basis: unknown basis {value!r}; expected one of "
            + ", ".join(CARRY_OVER_BASES)
        )
    return basis


# --- public data model ------------------------------------------------------


@dataclass(frozen=True)
class BudgetLine:
    """One budget line as appropriated and encumbered for a single year.

    ``appropriated`` is the amount the governing body set aside for the line
    and ``encumbered`` is the amount already committed against it, defaulting
    to zero.  ``line_id`` is a non-blank string or an ``int`` (not ``bool``)
    and ``category`` an optional non-blank label such as ``"capital"``.
    """

    line_id: str | int
    appropriated: Decimal
    encumbered: Decimal = ZERO
    description: str | None = None
    category: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "line_id", _identifier(self.line_id, "line_id"))
        object.__setattr__(
            self, "appropriated", _amount(self.appropriated, "appropriated")
        )
        object.__setattr__(self, "encumbered", _amount(self.encumbered, "encumbered"))
        object.__setattr__(
            self, "description", _description(self.description, "description")
        )
        if self.category is not None:
            object.__setattr__(self, "category", _category(self.category, "category"))

    def _balance(self) -> Decimal:
        with localcontext(_EXACT_CONTEXT):
            return self.appropriated - self.encumbered

    @property
    def unspent(self) -> Decimal:
        """``appropriated - encumbered`` when positive, otherwise zero."""
        balance = self._balance()
        return balance if balance > 0 else ZERO

    @property
    def over_encumbered(self) -> Decimal:
        """``encumbered - appropriated`` when positive, otherwise zero."""
        balance = self._balance()
        return -balance if balance < 0 else ZERO

    def classify(self) -> str:
        """Return ``"unspent"``, ``"over_encumbered"`` or ``"fully_encumbered"``."""
        balance = self._balance()
        if balance > 0:
            return STATUS_UNSPENT
        if balance < 0:
            return STATUS_OVER_ENCUMBERED
        return STATUS_FULLY_ENCUMBERED

    @property
    def status(self) -> str:
        """Synonym of :meth:`classify`."""
        return self.classify()


@dataclass(frozen=True)
class RolloverLine:
    """The rollover of one budget line from ``from_year`` into ``to_year``."""

    line_id: str
    description: str | None
    category: str | None
    appropriated: Decimal
    encumbered: Decimal
    unspent: Decimal
    over_encumbered: Decimal
    balance: Decimal
    status: str
    carry_over: Decimal

    @property
    def is_unspent(self) -> bool:
        return self.status == STATUS_UNSPENT

    @property
    def is_over_encumbered(self) -> bool:
        return self.status == STATUS_OVER_ENCUMBERED

    @property
    def is_fully_encumbered(self) -> bool:
        return self.status == STATUS_FULLY_ENCUMBERED

    @property
    def flagged(self) -> bool:
        """True for unspent and over-encumbered lines."""
        return self.status != STATUS_FULLY_ENCUMBERED

    @property
    def carry_over_for(self) -> Decimal:
        """The amount rolling into ``to_year`` (alias of ``carry_over``)."""
        return self.carry_over

    @property
    def next_year_balance(self) -> Decimal:
        """Unspent less carried forward: the balance left at year end."""
        with localcontext(_EXACT_CONTEXT):
            return self.unspent - self.carry_over


@dataclass(frozen=True)
class RolloverReport:
    """The result of :func:`track_fiscal_year_rollover`."""

    from_year: int
    to_year: int
    carry_over_basis: str
    lines: tuple[RolloverLine, ...]
    total_appropriated: Decimal
    total_encumbered: Decimal
    total_unspent: Decimal
    total_over_encumbered: Decimal
    total_balance: Decimal
    total_carry_over: Decimal

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def unspent(self) -> Decimal:
        """Total unspent balance across all lines (alias of total_unspent)."""
        return self.total_unspent

    @property
    def over_encumbered(self) -> Decimal:
        """Total over-encumbered balance across all lines."""
        return self.total_over_encumbered

    @property
    def carry_over(self) -> Decimal:
        """Total amount carried into ``to_year``."""
        return self.total_carry_over

    @property
    def unspent_lines(self) -> tuple[RolloverLine, ...]:
        return tuple(line for line in self.lines if line.status == STATUS_UNSPENT)

    @property
    def over_encumbered_lines(self) -> tuple[RolloverLine, ...]:
        return tuple(
            line for line in self.lines if line.status == STATUS_OVER_ENCUMBERED
        )

    @property
    def fully_encumbered_lines(self) -> tuple[RolloverLine, ...]:
        return tuple(
            line for line in self.lines if line.status == STATUS_FULLY_ENCUMBERED
        )

    @property
    def flags(self) -> tuple[str, ...]:
        """Identities of unspent and over-encumbered lines, in sorted order."""
        return tuple(line.line_id for line in self.lines if line.flagged)

    @property
    def unspent_ids(self) -> tuple[str, ...]:
        return tuple(line.line_id for line in self.unspent_lines)

    @property
    def over_encumbered_ids(self) -> tuple[str, ...]:
        return tuple(line.line_id for line in self.over_encumbered_lines)


# --- engine -----------------------------------------------------------------

_LINE_ID_FIELDS = ("line_id", "code", "id")
_ENCUMBERED_FIELDS = ("encumbered", "encumbrance", "encumbered_amount")


def _coerce_line(index: int, raw: Any) -> BudgetLine:
    label = f"lines[{index}]"
    if isinstance(raw, BudgetLine):
        return raw
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label}: must be a BudgetLine or a mapping")
    key = next((name for name in _LINE_ID_FIELDS if name in raw), None)
    if key is None:
        raise ValueError(f"{label}: missing line_id")
    if "appropriated" not in raw:
        raise ValueError(f"{label}: missing appropriated")
    encumbered_key = next((name for name in _ENCUMBERED_FIELDS if name in raw), None)
    return BudgetLine(
        line_id=raw[key],
        appropriated=raw["appropriated"],
        encumbered=ZERO if encumbered_key is None else raw[encumbered_key],
        description=raw.get("description"),
        category=raw.get("category"),
    )


def _carry_over_for(
    line: BudgetLine,
    status: str,
    unspent: Decimal,
    basis: str,
    years: int,
) -> Decimal:
    if status != STATUS_UNSPENT or basis == CARRY_OVER_NONE:
        return ZERO
    if basis == CARRY_OVER_EXCLUDING_CAPITAL and line.category == CAPITAL_CATEGORY:
        return ZERO
    with localcontext(_EXACT_CONTEXT):
        return unspent * years


def track_fiscal_year_rollover(
    lines: Iterable[BudgetLine | Mapping[str, Any]],
    *,
    from_year: int,
    to_year: int,
    carry_over_basis: str = CARRY_OVER_UNSPENT,
) -> RolloverReport:
    """Roll ``lines`` from ``from_year`` into ``to_year``.

    ``lines`` is an iterable of :class:`BudgetLine` instances or equivalent
    mappings; it may be empty.  ``from_year`` and ``to_year`` are positive
    integer calendar end years with ``to_year > from_year``.
    ``carry_over_basis`` is one of :data:`CARRY_OVER_BASES`.  See the module
    docstring for the balances, statuses and output shape.
    """
    from_year = _fiscal_year(from_year, "from_year")
    to_year = _fiscal_year(to_year, "to_year")
    if to_year <= from_year:
        raise ValueError("to_year: must be greater than from_year")
    basis = _carry_over_basis(carry_over_basis)
    years = to_year - from_year

    if isinstance(lines, (str, bytes, bytearray, Mapping)):
        raise TypeError("lines: must be an iterable of BudgetLine or mappings")
    try:
        iterator = iter(lines)
    except TypeError:
        raise TypeError("lines: must be an iterable of BudgetLine or mappings") from None

    parsed: dict[str, BudgetLine] = {}
    for index, raw in enumerate(iterator):
        line = _coerce_line(index, raw)
        if line.line_id in parsed:
            raise ValueError(f"lines[{index}]: duplicate line_id {line.line_id!r}")
        parsed[line.line_id] = line

    rollover_lines: list[RolloverLine] = []
    total_appropriated = ZERO
    total_encumbered = ZERO
    total_unspent = ZERO
    total_over = ZERO
    total_balance = ZERO
    total_carry = ZERO
    with localcontext(_EXACT_CONTEXT):
        for line_id in sorted(parsed):
            line = parsed[line_id]
            balance = line.appropriated - line.encumbered
            if balance > 0:
                status = STATUS_UNSPENT
                unspent = balance
                over = ZERO
            elif balance < 0:
                status = STATUS_OVER_ENCUMBERED
                unspent = ZERO
                over = -balance
            else:
                status = STATUS_FULLY_ENCUMBERED
                unspent = ZERO
                over = ZERO
            carry = _carry_over_for(line, status, unspent, basis, years)
            rollover_lines.append(
                RolloverLine(
                    line_id=line_id,
                    description=line.description,
                    category=line.category,
                    appropriated=line.appropriated,
                    encumbered=line.encumbered,
                    unspent=unspent,
                    over_encumbered=over,
                    balance=balance,
                    status=status,
                    carry_over=carry,
                )
            )
            total_appropriated += line.appropriated
            total_encumbered += line.encumbered
            total_unspent += unspent
            total_over += over
            total_balance += balance
            total_carry += carry

    return RolloverReport(
        from_year=from_year,
        to_year=to_year,
        carry_over_basis=basis,
        lines=tuple(rollover_lines),
        total_appropriated=total_appropriated,
        total_encumbered=total_encumbered,
        total_unspent=total_unspent,
        total_over_encumbered=total_over,
        total_balance=total_balance,
        total_carry_over=total_carry,
    )
