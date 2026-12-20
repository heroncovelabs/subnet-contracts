"""Track bid protest outcomes and sustain rates by agency and fiscal year.

The public entry points are :class:`ProtestOutcome`,
:class:`ProtestOutcomeRecord` and :func:`trackBidProtestOutcomes`.  Given
resolved bid protests, the tracker groups them by ``(agency, fiscal_year)``
and reports how many were sustained, denied, dismissed or withdrawn together
with the sustain rate.  The wall clock is never read, so the result for a
given input is always the same.

Records
-------
``protests`` is an iterable (not a mapping, string or bytes) of mappings.
Each record has:

``protest_id``
    Non-empty string identifying the protest; unique across the input after
    internal whitespace is collapsed.
``agency``
    Non-empty string naming the procuring agency.  Internal whitespace is
    collapsed; grouping is otherwise exact.
``outcome``
    A :class:`ProtestOutcome` or one of the strings ``"sustained"``,
    ``"denied"``, ``"dismissed"`` or ``"withdrawn"`` (case-insensitive).
``fiscal_year``
    Integer fiscal year.  Optional when ``decision_date`` is given.
``decision_date``
    Optional :class:`datetime.date` or ``YYYY-MM-DD`` string.  When
    ``fiscal_year`` is absent it is derived from this date using the federal
    fiscal year, which starts on October 1 (2023-10-01 is in FY 2024).  When
    both are given they must agree.

Sustain rate
------------
Following the GAO convention, the sustain rate is the number of sustained
protests divided by the protests decided on the merits (sustained plus
denied), rounded to four decimals.  Dismissed and withdrawn protests are
counted but excluded from the denominator.  The rate is ``None`` when no
protest in the group was decided on the merits.

Validation
----------
Malformed input raises :class:`TypeError` for a wrong container or value type
and :class:`ValueError` for a missing field, blank text, unknown outcome,
invalid date, inconsistent fiscal year or duplicate ``protest_id``.  Inputs
are never mutated.  Only the Python standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any

__all__ = [
    "ProtestOutcome",
    "ProtestOutcomeRecord",
    "trackBidProtestOutcomes",
]

_FISCAL_YEAR_START_MONTH = 10


class ProtestOutcome(str, Enum):
    """Final disposition of a bid protest."""

    SUSTAINED = "sustained"
    DENIED = "denied"
    DISMISSED = "dismissed"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True)
class ProtestOutcomeRecord:
    """Outcome counts and sustain rate for one agency in one fiscal year."""

    agency: str
    fiscal_year: int
    sustained: int
    denied: int
    dismissed: int
    withdrawn: int
    total: int
    merits_decisions: int
    sustain_rate: float | None
    protest_ids: tuple[str, ...]


@dataclass(frozen=True)
class _Protest:
    protest_id: str
    agency: str
    outcome: ProtestOutcome
    fiscal_year: int


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label} must be a non-empty string")
    return text


def _date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        raise TypeError(f"{label} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{label} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{label} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _outcome(value: Any, label: str) -> ProtestOutcome:
    if isinstance(value, ProtestOutcome):
        return value
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string or ProtestOutcome, got {type(value).__name__}")
    try:
        return ProtestOutcome(value.strip().lower())
    except ValueError:
        raise ValueError(f"{label} is not a known protest outcome: {value!r}") from None


def _fiscal_year_of(day: date) -> int:
    return day.year + 1 if day.month >= _FISCAL_YEAR_START_MONTH else day.year


def _year(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an int, got {type(value).__name__}")
    if value < 1:
        raise ValueError(f"{label} must be positive")
    return value


def _fiscal_year(raw: Mapping[str, Any], label: str) -> int:
    year_value = raw.get("fiscal_year")
    date_value = raw.get("decision_date")
    if date_value is None:
        if year_value is None:
            raise ValueError(f"{label} is missing 'fiscal_year' or 'decision_date'")
        return _year(year_value, f"{label}.fiscal_year")

    derived = _fiscal_year_of(_date(date_value, f"{label}.decision_date"))
    if year_value is not None:
        year = _year(year_value, f"{label}.fiscal_year")
        if year != derived:
            raise ValueError(f"{label}.fiscal_year {year} does not match decision_date (FY {derived})")
    return derived


def _required(mapping: Mapping[str, Any], key: str, label: str) -> Any:
    if mapping.get(key) is None:
        raise ValueError(f"{label} is missing {key!r}")
    return mapping[key]


def _parse_protest(raw: Any, index: int) -> _Protest:
    label = f"protests[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping")
    return _Protest(
        protest_id=_text(_required(raw, "protest_id", label), f"{label}.protest_id"),
        agency=_text(_required(raw, "agency", label), f"{label}.agency"),
        outcome=_outcome(_required(raw, "outcome", label), f"{label}.outcome"),
        fiscal_year=_fiscal_year(raw, label),
    )


def _record(agency: str, fiscal_year: int, protests: list[_Protest]) -> ProtestOutcomeRecord:
    counts = {outcome: 0 for outcome in ProtestOutcome}
    for protest in protests:
        counts[protest.outcome] += 1
    sustained = counts[ProtestOutcome.SUSTAINED]
    merits = sustained + counts[ProtestOutcome.DENIED]
    return ProtestOutcomeRecord(
        agency=agency,
        fiscal_year=fiscal_year,
        sustained=sustained,
        denied=counts[ProtestOutcome.DENIED],
        dismissed=counts[ProtestOutcome.DISMISSED],
        withdrawn=counts[ProtestOutcome.WITHDRAWN],
        total=len(protests),
        merits_decisions=merits,
        sustain_rate=round(sustained / merits, 4) if merits else None,
        protest_ids=tuple(sorted(protest.protest_id for protest in protests)),
    )


def trackBidProtestOutcomes(protests: Iterable[Mapping[str, Any]]) -> list[ProtestOutcomeRecord]:
    """Group bid protests by agency and fiscal year and report sustain rates.

    Returns one :class:`ProtestOutcomeRecord` per ``(agency, fiscal_year)``
    pair present in the input, sorted by agency then fiscal year.  Raises
    :class:`TypeError` or :class:`ValueError` for malformed input.
    """
    if isinstance(protests, (Mapping, str, bytes, bytearray)) or not isinstance(protests, Iterable):
        raise TypeError("protests must be an iterable of mappings")

    groups: dict[tuple[str, int], list[_Protest]] = {}
    seen_ids: set[str] = set()
    for index, raw in enumerate(protests):
        protest = _parse_protest(raw, index)
        if protest.protest_id in seen_ids:
            raise ValueError(f"protests[{index}]: duplicate protest_id {protest.protest_id!r}")
        seen_ids.add(protest.protest_id)
        groups.setdefault((protest.agency, protest.fiscal_year), []).append(protest)

    return [_record(agency, year, groups[(agency, year)]) for agency, year in sorted(groups)]
