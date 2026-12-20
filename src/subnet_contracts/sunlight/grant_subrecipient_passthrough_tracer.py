"""Trace grant pass-through disbursements from primary recipients to sub-recipients.

The public entry points are :class:`PassthroughTrace` and
:func:`traceGrantSubrecipientPassthrough`.  Each disbursement is a mapping
describing grant funds spent by a primary recipient:

* ``primary_recipient`` (required) -- the identifier of the primary recipient;
* ``amount`` (required) -- a non-negative amount as an :class:`int`,
  :class:`~decimal.Decimal` or string such as ``"1250000"`` or
  ``"$1,250,000.00"``; floats and booleans are rejected as inexact;
* ``subrecipient`` (optional) -- the sub-recipient the funds pass through to.
  When absent or ``None`` the funds are retained by the primary recipient.

The trace reports, overall and per primary recipient, the total disbursed,
the amount passed through to sub-recipients, the amount retained and the
pass-through share (passed-through amount as a percentage of the total).  Each
primary recipient also lists its sub-recipients with their totals and their
share of that primary recipient's disbursements.

Money is reported as strings quantized to cents and percentages as strings
quantized to hundredths, both rounded half-up; totals are summed exactly
before rounding.  A zero total yields a ``"0.00"`` share.  Primary recipients
are ordered by identifier; sub-recipients by amount descending, then
identifier.  Malformed input raises :class:`TypeError` or :class:`ValueError`;
inputs are never mutated and the result is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation, localcontext
from typing import Any

__all__ = [
    "PassthroughTrace",
    "PrimaryPassthrough",
    "SubrecipientFlow",
    "traceGrantSubrecipientPassthrough",
]

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_QUANTUM = Decimal("0.01")
# A fixed context keeps results independent of the caller's decimal context.
_CONTEXT = Context(prec=60, rounding=ROUND_HALF_UP, traps=[InvalidOperation])


@dataclass(frozen=True)
class SubrecipientFlow:
    """Funds one primary recipient passed through to one sub-recipient."""

    subrecipient: str
    amount: str
    share_pct: str
    disbursement_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "subrecipient": self.subrecipient,
            "amount": self.amount,
            "share_pct": self.share_pct,
            "disbursement_count": self.disbursement_count,
        }


@dataclass(frozen=True)
class PrimaryPassthrough:
    """Disbursement totals and pass-through share for one primary recipient."""

    primary_recipient: str
    total_amount: str
    passthrough_amount: str
    retained_amount: str
    passthrough_share_pct: str
    subrecipients: tuple[SubrecipientFlow, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "primary_recipient": self.primary_recipient,
            "total_amount": self.total_amount,
            "passthrough_amount": self.passthrough_amount,
            "retained_amount": self.retained_amount,
            "passthrough_share_pct": self.passthrough_share_pct,
            "subrecipients": [flow.to_dict() for flow in self.subrecipients],
        }


@dataclass(frozen=True)
class PassthroughTrace:
    """Overall pass-through totals plus the per-primary-recipient breakdown."""

    total_amount: str
    passthrough_amount: str
    retained_amount: str
    passthrough_share_pct: str
    disbursement_count: int
    primaries: tuple[PrimaryPassthrough, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_amount": self.total_amount,
            "passthrough_amount": self.passthrough_amount,
            "retained_amount": self.retained_amount,
            "passthrough_share_pct": self.passthrough_share_pct,
            "disbursement_count": self.disbursement_count,
            "primaries": [primary.to_dict() for primary in self.primaries],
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


def _money(amount: Decimal) -> str:
    with localcontext(_CONTEXT):
        return str(amount.quantize(_QUANTUM))


def _percent(part: Decimal, whole: Decimal) -> str:
    if whole == 0:
        return "0.00"
    with localcontext(_CONTEXT):
        return str((part * _HUNDRED / whole).quantize(_QUANTUM))


def traceGrantSubrecipientPassthrough(
    disbursements: Iterable[Mapping[str, Any]],
) -> PassthroughTrace:
    """Trace ``disbursements`` from primary recipients to sub-recipients.

    See the module docstring for the disbursement fields and reporting rules.
    """

    if isinstance(disbursements, (Mapping, str, bytes)) or not isinstance(disbursements, Iterable):
        raise TypeError("disbursements must be an iterable of mappings")

    retained: dict[str, Decimal] = {}
    flows: dict[str, dict[str, list[Decimal]]] = {}
    count = 0
    for index, raw in enumerate(disbursements):
        if not isinstance(raw, Mapping):
            raise TypeError(f"disbursements[{index}] must be a mapping, got {type(raw).__name__}")
        for field in ("primary_recipient", "amount"):
            if raw.get(field) is None:
                raise ValueError(f"disbursements[{index}] must include {field!r}")
        primary = _parse_identifier(raw["primary_recipient"], f"disbursements[{index}].primary_recipient")
        amount = _parse_amount(raw["amount"], f"disbursements[{index}].amount")
        retained.setdefault(primary, _ZERO)
        primary_flows = flows.setdefault(primary, {})
        count += 1
        if raw.get("subrecipient") is None:
            with localcontext(_CONTEXT):
                retained[primary] += amount
            continue
        subrecipient = _parse_identifier(raw["subrecipient"], f"disbursements[{index}].subrecipient")
        if subrecipient == primary:
            raise ValueError(
                f"disbursements[{index}]: subrecipient must differ from primary_recipient"
            )
        primary_flows.setdefault(subrecipient, []).append(amount)

    primaries: list[PrimaryPassthrough] = []
    overall_total = _ZERO
    overall_passthrough = _ZERO
    for primary in sorted(retained):
        with localcontext(_CONTEXT):
            sub_totals = {sub: sum(amounts, _ZERO) for sub, amounts in flows[primary].items()}
            passthrough = sum(sub_totals.values(), _ZERO)
            total = passthrough + retained[primary]
            overall_total += total
            overall_passthrough += passthrough
        ordered = sorted(sub_totals, key=lambda sub: (-sub_totals[sub], sub))
        primaries.append(
            PrimaryPassthrough(
                primary_recipient=primary,
                total_amount=_money(total),
                passthrough_amount=_money(passthrough),
                retained_amount=_money(retained[primary]),
                passthrough_share_pct=_percent(passthrough, total),
                subrecipients=tuple(
                    SubrecipientFlow(
                        subrecipient=sub,
                        amount=_money(sub_totals[sub]),
                        share_pct=_percent(sub_totals[sub], total),
                        disbursement_count=len(flows[primary][sub]),
                    )
                    for sub in ordered
                ),
            )
        )

    with localcontext(_CONTEXT):
        overall_retained = overall_total - overall_passthrough
    return PassthroughTrace(
        total_amount=_money(overall_total),
        passthrough_amount=_money(overall_passthrough),
        retained_amount=_money(overall_retained),
        passthrough_share_pct=_percent(overall_passthrough, overall_total),
        disbursement_count=count,
        primaries=tuple(primaries),
    )
