"""Track cumulative cost overruns across contract modifications.

The public entry points are :class:`OverrunRecord` and
:func:`trackModificationOverruns`.  The original contract amounts come from an
injected ledger; each modification's signed cost change is accumulated per
contract and compared with an overrun threshold.  Only the recorded figures
are measured; no judgement about any vendor or official is made.

Modifications
-------------
Each modification is a mapping with:

* ``contract_id`` -- non-empty string or integer identifier that must appear
  in the ledger;
* ``amount`` -- signed cost change as an :class:`int`,
  :class:`~decimal.Decimal` or numeric string; floats and booleans are
  rejected because their representation is inexact;
* ``date`` -- :class:`~datetime.date` or ISO ``YYYY-MM-DD`` string;
* ``modification_id`` -- optional identifier, defaulting to the
  modification's position in the input as a string.  Identifiers must be
  unique within a contract.

Options
-------
``options`` is a mapping with:

* ``ledger`` -- required mapping of contract identifier to the original
  contract amount, which must be strictly positive;
* ``threshold_pct`` -- non-negative overrun percentage allowed before a
  breach, default ``10``.

Tracking
--------
Per contract, modifications are ordered by ``(date, input position)`` and the
running total of their amounts is the cumulative overrun.  A modification is
in breach when the cumulative overrun strictly exceeds ``threshold_pct``
percent of the original amount; deductive modifications lower the running
total and can bring a contract back under the threshold.  One record is
returned per modification, sorted by contract identifier and then sequence.
Inputs are never mutated and the result is deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

__all__ = ["DEFAULT_THRESHOLD_PCT", "OverrunRecord", "trackModificationOverruns"]

DEFAULT_THRESHOLD_PCT = Decimal("10")
_OPTION_KEYS = frozenset({"ledger", "threshold_pct"})
_HUNDRED = Decimal(100)
_PCT_QUANTUM = Decimal("0.01")


@dataclass(frozen=True)
class OverrunRecord:
    """The cumulative overrun of a contract after one modification.

    ``sequence`` is the 1-based position of the modification within its
    contract.  ``cumulative_overrun`` is the running total of modification
    amounts through this one, ``revised_amount`` is ``original_amount`` plus
    that total and ``overrun_pct`` is the total as a percentage of
    ``original_amount``, rounded half-up to hundredths.  ``breached`` is true
    when the exact cumulative overrun strictly exceeds ``threshold_pct``.
    """

    contract_id: str
    modification_id: str
    sequence: int
    modified_on: date
    amount: Decimal
    original_amount: Decimal
    cumulative_overrun: Decimal
    revised_amount: Decimal
    overrun_pct: Decimal
    threshold_pct: Decimal
    breached: bool


@dataclass(frozen=True)
class _Modification:
    contract_id: str
    modification_id: str
    amount: Decimal
    modified_on: date
    index: int


def _parse_amount(value: Any, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{field} must be numeric: {value!r}") from None
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return amount


def _parse_identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or int")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _parse_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        raise TypeError(f"{field} must be a date or ISO string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} must be an ISO date: {value!r}") from None
    raise TypeError(f"{field} must be a date or ISO string, got {type(value).__name__}")


def _parse_options(options: Any) -> tuple[dict[str, Decimal], Decimal]:
    if not isinstance(options, Mapping):
        raise TypeError("options must be a mapping")
    unknown = sorted(set(options) - _OPTION_KEYS, key=str)
    if unknown:
        raise ValueError(f"unknown option keys: {unknown}")
    if "ledger" not in options:
        raise ValueError("options must include 'ledger'")

    ledger = options["ledger"]
    if not isinstance(ledger, Mapping):
        raise TypeError("options.ledger must be a mapping")
    originals: dict[str, Decimal] = {}
    for key, value in ledger.items():
        contract_id = _parse_identifier(key, "options.ledger key")
        if contract_id in originals:
            raise ValueError(f"options.ledger has duplicate contract {contract_id!r}")
        original = _parse_amount(value, f"options.ledger[{contract_id!r}]")
        if original <= 0:
            raise ValueError(f"options.ledger[{contract_id!r}] must be positive")
        originals[contract_id] = original

    threshold = _parse_amount(
        options.get("threshold_pct", DEFAULT_THRESHOLD_PCT), "options.threshold_pct"
    )
    if threshold < 0:
        raise ValueError("options.threshold_pct must not be negative")
    return originals, threshold


def _parse_modification(index: int, raw: Any, ledger: Mapping[str, Decimal]) -> _Modification:
    if not isinstance(raw, Mapping):
        raise TypeError(f"modifications[{index}] must be a mapping")
    for key in ("contract_id", "amount", "date"):
        if key not in raw:
            raise ValueError(f"modifications[{index}] must include {key!r}")

    contract_id = _parse_identifier(raw["contract_id"], f"modifications[{index}].contract_id")
    if contract_id not in ledger:
        raise ValueError(f"modifications[{index}]: contract {contract_id!r} is not in the ledger")
    return _Modification(
        contract_id=contract_id,
        modification_id=_parse_identifier(
            raw.get("modification_id", index), f"modifications[{index}].modification_id"
        ),
        amount=_parse_amount(raw["amount"], f"modifications[{index}].amount"),
        modified_on=_parse_date(raw["date"], f"modifications[{index}].date"),
        index=index,
    )


def _track_contract(
    modifications: list[_Modification], original: Decimal, threshold: Decimal
) -> list[OverrunRecord]:
    records = []
    cumulative = Decimal(0)
    for sequence, modification in enumerate(modifications, start=1):
        cumulative += modification.amount
        overrun_pct = (cumulative * _HUNDRED / original).quantize(
            _PCT_QUANTUM, rounding=ROUND_HALF_UP
        )
        records.append(
            OverrunRecord(
                contract_id=modification.contract_id,
                modification_id=modification.modification_id,
                sequence=sequence,
                modified_on=modification.modified_on,
                amount=modification.amount,
                original_amount=original,
                cumulative_overrun=cumulative,
                revised_amount=original + cumulative,
                overrun_pct=overrun_pct,
                threshold_pct=threshold,
                # Compare without dividing so the breach decision is exact.
                breached=cumulative * _HUNDRED > threshold * original,
            )
        )
    return records


def trackModificationOverruns(
    modifications: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any],
) -> list[OverrunRecord]:
    """Return one :class:`OverrunRecord` per modification, flagging breaches."""
    ledger, threshold = _parse_options(options)
    if isinstance(modifications, (Mapping, str, bytes, bytearray)) or not isinstance(
        modifications, Iterable
    ):
        raise TypeError("modifications must be an iterable of mappings")
    parsed = [_parse_modification(index, raw, ledger) for index, raw in enumerate(modifications)]

    by_contract: dict[str, list[_Modification]] = {}
    for modification in parsed:
        group = by_contract.setdefault(modification.contract_id, [])
        if any(other.modification_id == modification.modification_id for other in group):
            raise ValueError(
                f"modifications[{modification.index}]: duplicate modification_id "
                f"{modification.modification_id!r} for contract {modification.contract_id!r}"
            )
        group.append(modification)

    records = []
    for contract_id in sorted(by_contract):
        ordered = sorted(by_contract[contract_id], key=lambda m: (m.modified_on, m.index))
        records.extend(_track_contract(ordered, ledger[contract_id], threshold))
    return records
