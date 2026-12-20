"""Trace pass-through subcontracting from prime awards to subcontractor payments.

The public entry points are :class:`PassThroughTrace` and
:func:`traceSubcontractorPassThrough`.  Each award is a mapping describing a
prime contract award:

* ``award_id`` (required) -- the unique identifier of the prime award;
* ``prime`` (required) -- the identifier of the prime contractor;
* ``amount`` (required) -- the non-negative award amount.

Each subaward is a mapping describing a payment under a prime award:

* ``award_id`` (required) -- the prime award the payment is made under;
* ``subcontractor`` (required) -- the subcontractor receiving the payment;
* ``amount`` (required) -- the non-negative payment amount.

Amounts are :class:`int`, :class:`~decimal.Decimal` or strings such as
``"1250000"`` or ``"$1,250,000.00"``; floats and booleans are rejected as
inexact.  Identifiers are whitespace-normalized strings.

One :class:`PassThroughTrace` is returned per award, ordered by ``award_id``.
It reports the award amount, the amount passed through to subcontractors, the
amount retained by the prime (negative when subawards exceed the award, which
is also flagged by ``over_allocated``) and the pass-through ratio (passed
through divided by the award amount).  Each trace lists its subcontractors with
their totals and their ratio of the award, ordered by amount descending, then
identifier.

Money is reported as strings quantized to cents and ratios as strings
quantized to four decimal places, both rounded half-up; totals are summed
exactly before rounding.  A zero award amount yields a ``"0.0000"`` ratio.
Duplicate award identifiers, subawards that reference an unknown award and
subawards paid to the award's own prime raise :class:`ValueError`; other
malformed input raises :class:`TypeError` or :class:`ValueError`.  Inputs are
never mutated and the result is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation, localcontext
from typing import Any

__all__ = [
    "PassThroughTrace",
    "SubcontractorFlow",
    "traceSubcontractorPassThrough",
]

_ZERO = Decimal(0)
_MONEY_QUANTUM = Decimal("0.01")
_RATIO_QUANTUM = Decimal("0.0001")
# A fixed context keeps results independent of the caller's decimal context.
_CONTEXT = Context(prec=60, rounding=ROUND_HALF_UP, traps=[InvalidOperation])


@dataclass(frozen=True)
class SubcontractorFlow:
    """Payments one prime award passed through to one subcontractor."""

    subcontractor: str
    amount: str
    ratio: str
    subaward_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "subcontractor": self.subcontractor,
            "amount": self.amount,
            "ratio": self.ratio,
            "subaward_count": self.subaward_count,
        }


@dataclass(frozen=True)
class PassThroughTrace:
    """Pass-through totals and subcontractor breakdown for one prime award."""

    award_id: str
    prime: str
    award_amount: str
    pass_through_amount: str
    retained_amount: str
    pass_through_ratio: str
    over_allocated: bool
    subaward_count: int
    subcontractors: tuple[SubcontractorFlow, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "award_id": self.award_id,
            "prime": self.prime,
            "award_amount": self.award_amount,
            "pass_through_amount": self.pass_through_amount,
            "retained_amount": self.retained_amount,
            "pass_through_ratio": self.pass_through_ratio,
            "over_allocated": self.over_allocated,
            "subaward_count": self.subaward_count,
            "subcontractors": [flow.to_dict() for flow in self.subcontractors],
        }


def _parse_amount(value: Any, field: str) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (int, Decimal, str)):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, str):
        text = "".join(value.replace(",", "").replace("$", "").split())
        try:
            with localcontext(_CONTEXT):
                amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{field} is not a valid amount: {value!r}") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    if amount < 0:
        raise ValueError(f"{field} must not be negative: {value!r}")
    return amount


def _parse_identifier(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _records(records: Any, name: str, fields: tuple[str, ...]) -> Iterable[tuple[str, Mapping[str, Any]]]:
    if isinstance(records, (Mapping, str, bytes)) or not isinstance(records, Iterable):
        raise TypeError(f"{name} must be an iterable of mappings")
    for index, raw in enumerate(records):
        label = f"{name}[{index}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label} must be a mapping, got {type(raw).__name__}")
        for field in fields:
            if raw.get(field) is None:
                raise ValueError(f"{label} must include {field!r}")
        yield label, raw


def _money(amount: Decimal) -> str:
    with localcontext(_CONTEXT):
        return str(amount.quantize(_MONEY_QUANTUM))


def _ratio(part: Decimal, whole: Decimal) -> str:
    if whole == 0:
        return "0.0000"
    with localcontext(_CONTEXT):
        return str((part / whole).quantize(_RATIO_QUANTUM))


def traceSubcontractorPassThrough(
    awards: Iterable[Mapping[str, Any]],
    subawards: Iterable[Mapping[str, Any]],
) -> tuple[PassThroughTrace, ...]:
    """Trace ``subawards`` back to their prime ``awards`` and report ratios.

    See the module docstring for the record fields and reporting rules.
    """

    primes: dict[str, str] = {}
    award_amounts: dict[str, Decimal] = {}
    for label, raw in _records(awards, "awards", ("award_id", "prime", "amount")):
        award_id = _parse_identifier(raw["award_id"], f"{label}.award_id")
        if award_id in primes:
            raise ValueError(f"{label}: duplicate award_id {award_id!r}")
        primes[award_id] = _parse_identifier(raw["prime"], f"{label}.prime")
        award_amounts[award_id] = _parse_amount(raw["amount"], f"{label}.amount")

    flows: dict[str, dict[str, list[Decimal]]] = {award_id: {} for award_id in primes}
    for label, raw in _records(subawards, "subawards", ("award_id", "subcontractor", "amount")):
        award_id = _parse_identifier(raw["award_id"], f"{label}.award_id")
        if award_id not in primes:
            raise ValueError(f"{label}: unknown award_id {award_id!r}")
        subcontractor = _parse_identifier(raw["subcontractor"], f"{label}.subcontractor")
        if subcontractor == primes[award_id]:
            raise ValueError(f"{label}: subcontractor must differ from the award's prime")
        amount = _parse_amount(raw["amount"], f"{label}.amount")
        flows[award_id].setdefault(subcontractor, []).append(amount)

    traces: list[PassThroughTrace] = []
    for award_id in sorted(primes):
        award_amount = award_amounts[award_id]
        with localcontext(_CONTEXT):
            sub_totals = {sub: sum(amounts, _ZERO) for sub, amounts in flows[award_id].items()}
            pass_through = sum(sub_totals.values(), _ZERO)
            retained = award_amount - pass_through
        ordered = sorted(sub_totals, key=lambda sub: (-sub_totals[sub], sub))
        traces.append(
            PassThroughTrace(
                award_id=award_id,
                prime=primes[award_id],
                award_amount=_money(award_amount),
                pass_through_amount=_money(pass_through),
                retained_amount=_money(retained),
                pass_through_ratio=_ratio(pass_through, award_amount),
                over_allocated=pass_through > award_amount,
                subaward_count=sum(len(amounts) for amounts in flows[award_id].values()),
                subcontractors=tuple(
                    SubcontractorFlow(
                        subcontractor=sub,
                        amount=_money(sub_totals[sub]),
                        ratio=_ratio(sub_totals[sub], award_amount),
                        subaward_count=len(flows[award_id][sub]),
                    )
                    for sub in ordered
                ),
            )
        )
    return tuple(traces)
