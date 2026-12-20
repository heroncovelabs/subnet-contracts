"""Detect price creep in a public change-order sequence.

The public entry points are :class:`PriceCreepFinding` and
:func:`detectChangeOrderPriceCreep`.  Given the original contract amount and
an ordered sequence of public change orders, the detector walks the sequence
once, accumulating each order's amount, and decides whether the cumulative
growth over the original contract amount exceeds the configured creep
threshold.

The detector measures the recorded figures only.  It reports objective,
rule-based findings and makes no judgement about the jurisdiction, the
vendor or any official.

Original contract
-----------------
``contract`` may be a direct amount (a :class:`~decimal.Decimal`, ``int`` or
decimal string such as ``"$1,250,000.00"``) or a mapping with an amount
field, preferring ``original_amount`` and then
``original_contract_amount``, ``amount``, ``award_amount`` and
``contract_amount``.  A mapping may also carry optional ``contract_id`` and
``title`` (or ``description``) metadata, which are carried into findings.
When several amount fields are present they must all be equal, otherwise
:class:`ValueError` is raised.  The original amount must be strictly
positive: with a zero baseline there is no meaningful growth percentage.

Change orders
-------------
``orders`` is an ordered iterable of mappings, each with a required
``amount`` (signed, possibly zero) and optional:

* ``change_order_id`` (aliases: ``order_id``, ``id``);
* ``order_number`` (alias: ``sequence``) -- a 1-based integer position used
  to put the sequence in order when it is supplied, otherwise input order is
  kept;
* ``effective_date`` / ``date`` -- an ISO ``YYYY-MM-DD`` date used only to
  break ties when positions repeat.

Orders are ordered by ``(position, effective_date, input_index)``: orders
carrying a position come first, in position order; orders without one keep
their input order.  When every order carries a position, the positions must
be a permutation of ``1..N``.

Amounts
-------
Amounts may be :class:`int`, :class:`decimal.Decimal` or strings such as
``"1250000"``, ``"$1,250,000.00"`` or ``"(5,000.00)"`` (accounting negative).
Floats and booleans are rejected because their representation is
inexact.  All arithmetic uses :class:`~decimal.Decimal` with a fixed context,
so the result never depends on the caller's decimal context.  Money is
reported as strings quantized to cents and percentages as strings quantized
to hundredths, both rounded half-up.  The creep decision itself is made on
the exact unrounded totals.

Flagging
--------
For each order the detector records the running cumulative change-order
total and the resulting contract value (original plus cumulative total), and
compares the cumulative total with ``threshold`` percent of the original
amount::

    limit = original_amount * threshold / 100
    flagged when cumulative_amount > limit

An order is therefore flagged only when cumulative growth *strictly exceeds*
``threshold`` (default ``10``); an order exactly at the threshold is not
flagged.  Negative or deductive orders lower the running total, so they
cannot cross the threshold themselves; a sequence of individually small
orders that together push cumulative growth past the threshold flags the
order that crosses it.  ``detectChangeOrderPriceCreep`` returns the tuple of
:class:`PriceCreepFinding` objects for the flagged orders, in sequence
order.

Validation
----------
Malformed input raises :class:`TypeError` (wrong type) or :class:`ValueError`
(invalid value, non-positive original amount, negative threshold, missing
required fields, duplicate change-order identifiers, non-permutation
positions).  Inputs are never mutated and the result is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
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
    "DEFAULT_THRESHOLD_PCT",
    "PriceCreepFinding",
    "detectChangeOrderPriceCreep",
]

DEFAULT_THRESHOLD_PCT = Decimal("10")

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_CENTS = Decimal("0.01")
_RATE_QUANTUM = Decimal("0.01")

# Money addition and subtraction must be exact even for large, mixed-scale
# amounts; unexpected rounding is an error rather than a silently wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Reporting quantizes money to cents with half-up rounding; inputs may carry
# finer sub-cent precision, so inexact rounding is expected here.
_REPORT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)
# Percentages may repeat, so they are not trapped as inexact.  A fixed
# precision keeps results deterministic regardless of the caller's context.
_PERCENT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

_CONTRACT_AMOUNT_FIELDS = (
    "original_amount",
    "original_contract_amount",
    "amount",
    "award_amount",
    "contract_amount",
)
_TITLE_FIELDS = ("title", "description")
_ORDER_ID_FIELDS = ("change_order_id", "order_id", "id")
_ORDER_POSITION_FIELDS = ("order_number", "sequence")
_ORDER_DATE_FIELDS = ("effective_date", "date")


@dataclass(frozen=True)
class PriceCreepFinding:
    """One change order whose cumulative growth exceeds the creep threshold.

    ``change_order_id`` is the supplied identifier, or ``None`` when the order
    carried none; ``order_number`` (1-based in sequence order) always
    identifies the order.  Amounts and rates are decimal strings: money is
    quantized to cents and percentages to hundredths, both rounded half-up.
    ``cumulative_amount`` is the running change-order total through this
    order (``growth_pct`` is that cumulative total as a percentage of
    ``original_amount``) and ``contract_value`` is ``original_amount`` plus
    that total.  ``cumulative_pct`` is the same cumulative percentage of the
    original amount as ``growth_pct``, kept for callers that name the
    measure either way.
    """

    contract_id: str | None
    contract_title: str | None
    change_order_id: str | None
    order_number: int
    amount: str
    cumulative_amount: str
    contract_value: str
    original_amount: str
    cumulative_pct: str
    growth_pct: str
    threshold_pct: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "contract_title": self.contract_title,
            "change_order_id": self.change_order_id,
            "order_number": self.order_number,
            "amount": self.amount,
            "cumulative_amount": self.cumulative_amount,
            "contract_value": self.contract_value,
            "original_amount": self.original_amount,
            "cumulative_pct": self.cumulative_pct,
            "growth_pct": self.growth_pct,
            "threshold_pct": self.threshold_pct,
        }


def _parse_amount(value: Any, field: str) -> Decimal:
    """Parse an exact money amount; floats and booleans are rejected."""

    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "")
        text = "".join(text.split())
        if not text:
            raise ValueError(f"{field} is not a valid amount: {value!r}")
        negative = False
        if text.startswith("(") and text.endswith(")"):
            negative = True
            text = text[1:-1]
        # Parsing a noisy string (for example "1" * 30) can round under the
        # caller's context; the exact context keeps string amounts literal.
        with localcontext(_EXACT_CONTEXT):
            try:
                amount = Decimal(text)
                if negative:
                    amount = -amount
            except InvalidOperation:
                raise ValueError(f"{field} is not a valid amount: {value!r}") from None
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return _ZERO if amount == 0 else amount


def _money(amount: Decimal) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str(amount.quantize(_CENTS, rounding=ROUND_HALF_UP))


def _percent(part: Decimal, whole: Decimal) -> str:
    """``part`` as a percentage of ``whole``, rounded to two decimals half-up."""

    with localcontext(_PERCENT_CONTEXT):
        return str((part * _HUNDRED / whole).quantize(_RATE_QUANTUM, rounding=ROUND_HALF_UP))


def _format_threshold(threshold: Decimal) -> str:
    """Render a threshold percentage as a plain decimal string."""

    if threshold == 0:
        return "0"
    with localcontext(_REPORT_CONTEXT):
        return format(threshold.normalize(), "f")


def _clean_identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{field} must not contain control characters")
    return text


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    return " ".join(value.split()) or None


def _first_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping:
            return name, mapping[name]
    return None, None


def _parse_date(value: Any, field: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{field} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{field} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _parse_position(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an integer")
    if value < 1:
        raise ValueError(f"{field} must be at least 1")
    return value


def _parse_contract(contract: Any) -> tuple[Decimal, str | None, str | None]:
    """Return ``(original_amount, contract_id, contract_title)``."""

    if isinstance(contract, Mapping):
        for key in contract:
            if not isinstance(key, str):
                raise TypeError(f"contract keys must be strings, got {type(key).__name__}")
        amounts: list[tuple[str, Decimal]] = []
        for field in _CONTRACT_AMOUNT_FIELDS:
            if field not in contract:
                continue
            if contract[field] is None:
                raise ValueError(f"contract.{field} must not be null")
            amounts.append((field, _parse_amount(contract[field], f"contract.{field}")))
        if not amounts:
            raise ValueError(
                "contract must include an original amount field: "
                + ", ".join(_CONTRACT_AMOUNT_FIELDS)
            )
        original = amounts[0][1]
        for field, amount in amounts[1:]:
            if amount != original:
                raise ValueError(
                    f"contract.{field} conflicts with contract.{amounts[0][0]}: "
                    "different original amounts"
                )
        contract_id = None
        if contract.get("contract_id") is not None:
            contract_id = _clean_identifier(contract["contract_id"], "contract.contract_id")
        title_name, title_value = _first_present(contract, _TITLE_FIELDS)
        title = None if title_name is None else _optional_text(title_value, f"contract.{title_name}")
    else:
        original = _parse_amount(contract, "contract")
        contract_id = None
        title = None
    if original <= 0:
        raise ValueError("contract original amount must be positive")
    return original, contract_id, title


def _parse_order(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"orders[{index}] must be a mapping, got {type(raw).__name__}")
    for key in raw:
        if not isinstance(key, str):
            raise TypeError(f"orders[{index}] keys must be strings, got {type(key).__name__}")
    if "amount" not in raw or raw["amount"] is None:
        raise ValueError(f"orders[{index}] must include 'amount'")
    amount = _parse_amount(raw["amount"], f"orders[{index}].amount")
    id_field, id_value = _first_present(raw, _ORDER_ID_FIELDS)
    change_order_id = (
        None
        if id_field is None or id_value is None
        else _clean_identifier(id_value, f"orders[{index}].{id_field}")
    )
    if change_order_id is not None:
        if change_order_id in seen_ids:
            raise ValueError(f"orders[{index}]: duplicate change_order_id {change_order_id!r}")
        seen_ids.add(change_order_id)
    position_field, position_value = _first_present(raw, _ORDER_POSITION_FIELDS)
    position = (
        None
        if position_field is None
        else _parse_position(position_value, f"orders[{index}].{position_field}")
    )
    date_field, date_value = _first_present(raw, _ORDER_DATE_FIELDS)
    effective_date = (
        None
        if date_field is None
        else _parse_date(date_value, f"orders[{index}].{date_field}")
    )
    return {
        "change_order_id": change_order_id,
        "amount": amount,
        "position": position,
        "effective_date": effective_date,
        "input_index": index,
    }


def _sequence_key(order: Mapping[str, Any]) -> tuple[Any, ...]:
    position = order["position"]
    effective_date = order["effective_date"]
    return (
        position is None,
        position if position is not None else 0,
        effective_date is None,
        effective_date or date.min,
        order["input_index"],
    )


def detectChangeOrderPriceCreep(
    contract: Any,
    orders: Iterable[Mapping[str, Any]],
    threshold: Any = DEFAULT_THRESHOLD_PCT,
) -> tuple[PriceCreepFinding, ...]:
    """Return the change orders that push cumulative growth past ``threshold``.

    ``contract`` is the original contract amount or a mapping carrying it (see
    the module docstring).  ``orders`` is the ordered sequence of public
    change-order mappings, each with a signed ``amount`` and optional
    ``change_order_id``, ``order_number`` and ``effective_date``.
    ``threshold`` is the maximum cumulative growth percentage allowed before
    an order is flagged; it defaults to ``10`` (ten percent) and may be any
    non-negative decimal value.

    Returns a tuple of :class:`PriceCreepFinding` (empty when no order crosses
    the threshold), in sequence order.
    """

    original, contract_id, contract_title = _parse_contract(contract)

    threshold_amount = _parse_amount(threshold, "threshold")
    if threshold_amount < 0:
        raise ValueError("threshold must not be negative")
    # Compare cumulative * 100 > threshold * original rather than dividing,
    # so fractional thresholds (for example 2.5 or 1/3) compare exactly at
    # the threshold's stored precision.
    with localcontext(_EXACT_CONTEXT):
        threshold_scaled = threshold_amount * original

    if isinstance(orders, (Mapping, str, bytes, bytearray)) or not isinstance(orders, Iterable):
        raise TypeError("orders must be an iterable of mappings")
    seen_ids: set[str] = set()
    parsed = [_parse_order(raw, index, seen_ids) for index, raw in enumerate(orders)]

    positioned = [order for order in parsed if order["position"] is not None]
    if positioned:
        positions = [order["position"] for order in positioned]
        if len(positioned) == len(parsed) and sorted(positions) != list(range(1, len(parsed) + 1)):
            raise ValueError(
                f"change order positions must be a permutation of 1..{len(parsed)}"
            )
        parsed.sort(key=_sequence_key)

    threshold_text = _format_threshold(threshold_amount)
    findings: list[PriceCreepFinding] = []
    cumulative = _ZERO
    for sequence_number, order in enumerate(parsed, start=1):
        with localcontext(_EXACT_CONTEXT):
            cumulative = cumulative + order["amount"]
            contract_value = original + cumulative
            exceeds = cumulative > 0 and cumulative * _HUNDRED > threshold_scaled
        if not exceeds:
            continue
        findings.append(
            PriceCreepFinding(
                contract_id=contract_id,
                contract_title=contract_title,
                change_order_id=order["change_order_id"],
                order_number=sequence_number,
                amount=_money(order["amount"]),
                cumulative_amount=_money(cumulative),
                contract_value=_money(contract_value),
                original_amount=_money(original),
                cumulative_pct=_percent(cumulative, original),
                growth_pct=_percent(cumulative, original),
                threshold_pct=threshold_text,
            )
        )
    return tuple(findings)
