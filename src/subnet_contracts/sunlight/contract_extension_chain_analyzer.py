"""Analyze the chain of modifications and extensions on a single award.

The public entry points are :class:`ExtensionChainRecord` and
:func:`analyzeExtensionChains`.  Given the base award and its public
modifications, the analyzer walks the modifications once, in chain order,
and reports for each step the running period of performance and contract
value, together with their cumulative growth over the base award.

The analyzer measures the recorded figures only.  It reports objective,
rule-based facts and makes no judgement about the jurisdiction, the vendor
or any official.

Input
-----
``modifications`` is an iterable of mappings describing one award.  Exactly
one entry must be the base award, marked with ``type == "base"``; it
requires ``start_date``, ``end_date`` (``end_date`` on or after
``start_date``) and a non-negative ``amount`` (the original value).  Every
other entry is a modification with a required ``effective_date`` and
optional:

* ``amount`` -- the signed value change (default ``0``);
* ``end_date`` -- the new period-of-performance end date set by the
  modification (default: unchanged);
* ``modification_number`` -- a non-negative integer used to order
  modifications sharing an effective date;
* ``type`` -- free-text label carried into the record (default
  ``"modification"``).

Every entry requires a unique ``modification_id``.  ``award_id`` is
optional, but when entries carry it they must all name the same award.

Chain order
-----------
Modifications are ordered by ``(effective_date, modification_number,
input_index)``; modifications without a number sort after numbered ones on
the same date.  A modification is an *extension* when its ``end_date`` is
later than the period-of-performance end in force before it.  A
modification that moves the end date earlier shortens the period
(``days_added`` is negative).  ``consecutive_extensions`` counts the
unbroken run of extensions ending at the record (``0`` for non-extensions),
so serial extensions are visible at a glance.

Amounts and percentages
-----------------------
Amounts may be :class:`int`, :class:`decimal.Decimal` or strings such as
``"1250000"``, ``"$1,250,000.00"`` or ``"(5,000.00)"`` (accounting negative).
Floats and booleans are rejected because their representation is inexact.
Arithmetic uses :class:`~decimal.Decimal` in fixed contexts, independent of
the caller's decimal context.  Money is reported as strings quantized to
cents and percentages as strings quantized to hundredths, both rounded
half-up.  A growth percentage is ``None`` when its base (original value or
original duration) is zero.

Validation
----------
Malformed input raises :class:`TypeError` (wrong type) or :class:`ValueError`
(invalid value, missing or duplicate base, missing required fields,
duplicate modification identifiers, mixed award identifiers).  Inputs are
never mutated and the result is deterministic.  An empty input returns an
empty tuple.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    InvalidOperation,
    MAX_EMAX,
    MIN_EMIN,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = [
    "ExtensionChainRecord",
    "analyzeExtensionChains",
]

_BASE_TYPE = "base"
_DEFAULT_TYPE = "modification"
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_QUANTUM = Decimal("0.01")

# A fixed, generous context keeps parsing, sums and divisions deterministic
# regardless of the caller's decimal context.
_CONTEXT = Context(
    prec=60,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)


@dataclass(frozen=True)
class ExtensionChainRecord:
    """One modification in an award's chain, with cumulative growth.

    ``position`` is the 1-based place of the modification in chain order.
    Dates are ISO ``YYYY-MM-DD`` strings.  ``end_date`` and
    ``duration_days`` describe the period of performance in force after the
    modification; ``days_added`` is this modification's change to the end
    date and ``cumulative_days_added`` the total change since the base
    award.  ``value_change``, ``cumulative_value_change`` and
    ``contract_value`` are money strings; ``duration_growth_pct`` and
    ``value_growth_pct`` express the cumulative change as a percentage of
    the base award, or ``None`` when that base is zero.
    """

    award_id: str | None
    modification_id: str
    modification_type: str
    position: int
    effective_date: str
    is_extension: bool
    consecutive_extensions: int
    extension_count: int
    previous_end_date: str
    end_date: str
    days_added: int
    cumulative_days_added: int
    duration_days: int
    duration_growth_pct: str | None
    value_change: str
    cumulative_value_change: str
    contract_value: str
    value_growth_pct: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_amount(value: Any, field: str) -> Decimal:
    """Parse an exact money amount; floats and booleans are rejected."""

    if isinstance(value, (bool, float)):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = "".join(value.replace(",", "").replace("$", "").split())
        negative = len(text) > 2 and text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1]
        try:
            with localcontext(_CONTEXT):
                amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{field} is not a valid amount: {value!r}") from None
        if negative:
            amount = -amount
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return amount


def _parse_date(value: Any, field: str) -> date:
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


def _parse_identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _parse_type(value: Any, field: str) -> str:
    if value is None:
        return _DEFAULT_TYPE
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    return " ".join(value.split()).lower() or _DEFAULT_TYPE


def _parse_number(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an integer")
    if value < 0:
        raise ValueError(f"{field} must not be negative")
    return value


def _require(raw: Mapping[str, Any], name: str, label: str) -> Any:
    if raw.get(name) is None:
        raise ValueError(f"{label} must include {name!r}")
    return raw[name]


def _money(amount: Decimal) -> str:
    with localcontext(_CONTEXT):
        return str((amount + _ZERO).quantize(_QUANTUM, rounding=ROUND_HALF_UP))


def _percent(part: Decimal, whole: Decimal) -> str | None:
    if whole == 0:
        return None
    with localcontext(_CONTEXT):
        return str((part * _HUNDRED / whole + _ZERO).quantize(_QUANTUM, rounding=ROUND_HALF_UP))


def _parse_entry(raw: Any, index: int) -> dict[str, Any]:
    label = f"modifications[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping, got {type(raw).__name__}")
    entry_type = _parse_type(raw.get("type"), f"{label}.type")
    award_id = raw.get("award_id")
    entry: dict[str, Any] = {
        "index": index,
        "type": entry_type,
        "modification_id": _parse_identifier(
            _require(raw, "modification_id", label), f"{label}.modification_id"
        ),
        "award_id": None if award_id is None else _parse_identifier(award_id, f"{label}.award_id"),
    }
    if entry_type == _BASE_TYPE:
        entry["start_date"] = _parse_date(_require(raw, "start_date", label), f"{label}.start_date")
        entry["end_date"] = _parse_date(_require(raw, "end_date", label), f"{label}.end_date")
        entry["amount"] = _parse_amount(_require(raw, "amount", label), f"{label}.amount")
        if entry["end_date"] < entry["start_date"]:
            raise ValueError(f"{label}.end_date must not be before start_date")
        if entry["amount"] < 0:
            raise ValueError(f"{label}.amount must not be negative")
        return entry
    entry["effective_date"] = _parse_date(
        _require(raw, "effective_date", label), f"{label}.effective_date"
    )
    amount = raw.get("amount")
    entry["amount"] = _ZERO if amount is None else _parse_amount(amount, f"{label}.amount")
    end_date = raw.get("end_date")
    entry["end_date"] = None if end_date is None else _parse_date(end_date, f"{label}.end_date")
    entry["number"] = _parse_number(
        raw.get("modification_number"), f"{label}.modification_number"
    )
    return entry


def _chain_key(entry: Mapping[str, Any]) -> tuple[Any, ...]:
    number = entry["number"]
    return (
        entry["effective_date"],
        number is None,
        number if number is not None else 0,
        entry["index"],
    )


def analyzeExtensionChains(
    modifications: Iterable[Mapping[str, Any]],
) -> tuple[ExtensionChainRecord, ...]:
    """Return one :class:`ExtensionChainRecord` per modification, in chain order.

    ``modifications`` holds the base award (``type == "base"``) and its
    modifications for a single award (see the module docstring).  Returns an
    empty tuple for empty input or a base award without modifications.
    """

    if isinstance(modifications, (Mapping, str, bytes, bytearray)) or not isinstance(
        modifications, Iterable
    ):
        raise TypeError("modifications must be an iterable of mappings")
    entries = [_parse_entry(raw, index) for index, raw in enumerate(modifications)]
    if not entries:
        return ()

    seen_ids: set[str] = set()
    for entry in entries:
        if entry["modification_id"] in seen_ids:
            raise ValueError(f"duplicate modification_id {entry['modification_id']!r}")
        seen_ids.add(entry["modification_id"])
    award_ids = {entry["award_id"] for entry in entries if entry["award_id"] is not None}
    if len(award_ids) > 1:
        raise ValueError(f"modifications span multiple awards: {sorted(award_ids)}")
    award_id = award_ids.pop() if award_ids else None

    bases = [entry for entry in entries if entry["type"] == _BASE_TYPE]
    if len(bases) != 1:
        raise ValueError(f"expected exactly one base award entry, found {len(bases)}")
    base = bases[0]
    chain = sorted((entry for entry in entries if entry is not base), key=_chain_key)

    start = base["start_date"]
    base_end = base["end_date"]
    base_duration = Decimal((base_end - start).days)
    original = base["amount"]

    records: list[ExtensionChainRecord] = []
    current_end = base_end
    cumulative_value = _ZERO
    consecutive = 0
    extension_count = 0
    for position, entry in enumerate(chain, start=1):
        previous_end = current_end
        if entry["end_date"] is not None:
            current_end = entry["end_date"]
        is_extension = current_end > previous_end
        if is_extension:
            consecutive += 1
            extension_count += 1
        else:
            consecutive = 0
        cumulative_days = (current_end - base_end).days
        with localcontext(_CONTEXT):
            cumulative_value = cumulative_value + entry["amount"]
            contract_value = original + cumulative_value
        records.append(
            ExtensionChainRecord(
                award_id=award_id,
                modification_id=entry["modification_id"],
                modification_type=entry["type"],
                position=position,
                effective_date=entry["effective_date"].isoformat(),
                is_extension=is_extension,
                consecutive_extensions=consecutive,
                extension_count=extension_count,
                previous_end_date=previous_end.isoformat(),
                end_date=current_end.isoformat(),
                days_added=(current_end - previous_end).days,
                cumulative_days_added=cumulative_days,
                duration_days=(current_end - start).days,
                duration_growth_pct=_percent(Decimal(cumulative_days), base_duration),
                value_change=_money(entry["amount"]),
                cumulative_value_change=_money(cumulative_value),
                contract_value=_money(contract_value),
                value_growth_pct=_percent(cumulative_value, original),
            )
        )
    return tuple(records)
