"""Deterministic ContractTrail engine for USASpending.gov award payloads.

Awards and sub-awards are JSON objects as returned by the USASpending.gov
award detail and search endpoints. Each record is normalized into an
``AwardRecord`` holding exact ``Decimal`` dollar amounts, so comparisons never
depend on binary floating point. Callers who parse JSON with
``json.loads(..., parse_float=Decimal)`` keep the published digits exactly;
plain floats are converted through their shortest round-trip representation.

Only identifiers, amounts, dates and place-of-performance codes are kept.
Recipient and official names are intentionally discarded, so the trail
measures public spending records without describing individuals.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

__all__ = [
    "AwardRecord",
    "AwardChange",
    "normalize_award_record",
    "diff_award_records",
    "filter_award_records",
]

ChangeKind = Literal[
    "added",
    "removed",
    "modification",
    "obligation_changed",
    "ceiling_increased",
    "ceiling_decreased",
    "ceiling_changed",
]

_CENT = Decimal("0.01")
_AWARD_ID_KEYS = ("generated_internal_id", "award_id", "Award ID", "Prime Award ID")
_SUBAWARD_KEYS = ("subaward_number", "Sub-Award ID")
_OBLIGATION_KEYS = ("total_obligation", "Award Amount", "amount", "Sub-Award Amount")
_CEILING_KEYS = ("base_and_all_options_value",)
_DATE_KEYS = ("action_date", "sub_action_date", "Sub-Award Date")

@dataclass(frozen=True)
class AwardRecord:
    award_id: str
    subaward_number: str
    modification_number: str
    obligation: Decimal
    ceiling: Decimal | None
    action_date: str | None
    state_code: str | None
    county_code: str | None
    congressional_code: str | None

    @property
    def key(self) -> tuple[str, str]:
        return (self.award_id, self.subaward_number)

    @property
    def county(self) -> str | None:
        """County selector such as ``CA-037`` (state plus county FIPS code)."""
        if self.state_code is None or self.county_code is None:
            return None
        return f"{self.state_code}-{self.county_code}"

    @property
    def district(self) -> str | None:
        """Congressional district selector such as ``CA-12``."""
        if self.state_code is None or self.congressional_code is None:
            return None
        return f"{self.state_code}-{self.congressional_code}"

@dataclass(frozen=True)
class AwardChange:
    kind: ChangeKind
    award_id: str
    subaward_number: str
    before: Any
    after: Any
    delta: Decimal | None

def _pick(raw: Mapping, keys: tuple[str, ...], label: str) -> Any:
    """Return the single value supplied under any alias of a field."""
    values = [raw[key] for key in keys if raw.get(key) is not None]
    if any(value != values[0] for value in values[1:]):
        raise ValueError(f"{label}: aliases disagree")
    return values[0] if values else None

def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label}: must be a string or integer")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be empty")
    return text

def _amount(value: Any, label: str) -> Decimal:
    """Convert a JSON amount to whole cents without any rounding."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"{label}: must be a number or numeric string")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label}: must be finite")
        value = repr(value)
    try:
        amount = Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation:
        raise ValueError(f"{label}: is not a number") from None
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    cents = amount.quantize(_CENT)
    if cents != amount:
        raise ValueError(f"{label}: has fractional cents")
    return cents

def _code(value: Any, label: str, width: int) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.isdigit() or len(value) > width:
        raise ValueError(f"{label}: must be a numeric code of up to {width} digits")
    return value.zfill(width)

def _state(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) != 2 or not value.isalpha():
        raise ValueError("state_code: must be a two-letter postal code")
    return value.upper()

def _action_date(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("action_date: must be an ISO date string")
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        raise ValueError("action_date: must be an ISO date string") from None

def normalize_award_record(raw: Mapping) -> AwardRecord:
    """Normalize one USASpending.gov award or sub-award JSON object."""
    if isinstance(raw, AwardRecord):
        return raw
    if not isinstance(raw, Mapping):
        raise TypeError("record: must be a JSON object")
    award_id = _pick(raw, _AWARD_ID_KEYS, "award_id")
    if award_id is None:
        raise ValueError("award_id: is required")
    subaward = _pick(raw, _SUBAWARD_KEYS, "subaward_number")
    obligation = _pick(raw, _OBLIGATION_KEYS, "obligation")
    if obligation is None:
        raise ValueError("obligation: is required")
    ceiling = _pick(raw, _CEILING_KEYS, "ceiling")
    modification = raw.get("modification_number")

    place = raw.get("place_of_performance") or {}
    if not isinstance(place, Mapping):
        raise ValueError("place_of_performance: must be an object")

    ceiling_amount = None if ceiling is None else _amount(ceiling, "ceiling")
    if ceiling_amount is not None and ceiling_amount < 0:
        raise ValueError("ceiling: must not be negative")
    return AwardRecord(
        award_id=_identifier(award_id, "award_id"),
        subaward_number=(
            "" if subaward is None else _identifier(subaward, "subaward_number")
        ),
        modification_number=(
            "0" if modification is None
            else _identifier(modification, "modification_number")
        ),
        obligation=_amount(obligation, "obligation"),
        ceiling=ceiling_amount,
        action_date=_action_date(_pick(raw, _DATE_KEYS, "action_date")),
        state_code=_state(place.get("state_code")),
        county_code=_code(place.get("county_code"), "county_code", 3),
        congressional_code=_code(
            place.get("congressional_code"), "congressional_code", 2
        ),
    )

def _index(records: Iterable[Mapping | AwardRecord], label: str) -> dict:
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError(f"{label}: must be an iterable of records")
    indexed: dict[tuple[str, str], AwardRecord] = {}
    for raw in records:
        record = normalize_award_record(raw)
        if record.key in indexed:
            raise ValueError(f"{label}: duplicate award {record.key!r}")
        indexed[record.key] = record
    return indexed

def _compare(old: AwardRecord, new: AwardRecord) -> list[AwardChange]:
    ids = (new.award_id, new.subaward_number)
    changes = []
    if old.modification_number != new.modification_number:
        changes.append(AwardChange(
            "modification", *ids,
            old.modification_number, new.modification_number, None,
        ))
    if old.obligation != new.obligation:
        changes.append(AwardChange(
            "obligation_changed", *ids,
            old.obligation, new.obligation, new.obligation - old.obligation,
        ))
    if old.ceiling != new.ceiling:
        if old.ceiling is None or new.ceiling is None:
            kind, delta = "ceiling_changed", None
        else:
            delta = new.ceiling - old.ceiling
            kind = "ceiling_increased" if delta > 0 else "ceiling_decreased"
        changes.append(AwardChange(kind, *ids, old.ceiling, new.ceiling, delta))
    return changes

def diff_award_records(
    before: Iterable[Mapping | AwardRecord],
    after: Iterable[Mapping | AwardRecord],
) -> list[AwardChange]:
    """Return changes between two snapshots in a deterministic order.

    Records are matched by award ID and sub-award number. Added and removed
    records carry the whole ``AwardRecord``; other changes carry field values,
    with ``delta`` set to ``after - before`` for amount changes.
    """
    old = _index(before, "before")
    new = _index(after, "after")
    changes: list[AwardChange] = []
    for key in sorted(old.keys() | new.keys()):
        if key not in new:
            changes.append(AwardChange("removed", *key, old[key], None, None))
        elif key not in old:
            changes.append(AwardChange("added", *key, None, new[key], None))
        else:
            changes.extend(_compare(old[key], new[key]))
    return changes

def _selectors(values: Iterable[str], label: str, width: int | None) -> frozenset:
    if isinstance(values, str):
        raise TypeError(f"{label}: must be an iterable of strings")
    result = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError(f"{label}: selectors must be strings")
        state, _, code = value.strip().partition("-")
        state = _state(state)
        if state is None or (width is None) != (code == ""):
            raise ValueError(f"{label}: invalid selector {value!r}")
        result.add(state if width is None else f"{state}-{_code(code, label, width)}")
    return frozenset(result)

def filter_award_records(
    records: Iterable[Mapping | AwardRecord],
    *,
    states: Iterable[str] = (),
    counties: Iterable[str] = (),
    districts: Iterable[str] = (),
) -> list[AwardRecord]:
    """Keep records whose place of performance matches any pilot selector.

    Selectors are ``CA`` for states, ``CA-037`` for counties (county FIPS
    code) and ``CA-12`` for congressional districts. At least one selector is
    required. Input order is preserved.
    """
    state_set = _selectors(states, "states", None)
    county_set = _selectors(counties, "counties", 3)
    district_set = _selectors(districts, "districts", 2)
    if not (state_set or county_set or district_set):
        raise ValueError("filter: at least one pilot selector is required")
    selected = []
    for raw in records:
        record = normalize_award_record(raw)
        if (
            record.state_code in state_set
            or record.county in county_set
            or record.district in district_set
        ):
            selected.append(record)
    return selected
