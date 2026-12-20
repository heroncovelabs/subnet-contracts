"""Analyze the lag between a grant award and its disbursements.

The public entry points are :class:`GrantLagSummary` and
:func:`analyzeGrantDisbursementLag`.  Given an injected grant ledger, the
analyzer measures, for every disbursement, the whole number of days between
the grant's award date and the disbursement date, then summarizes those lags
per disbursement phase.

The analyzer measures the recorded dates only.  It reports objective,
rule-based figures and makes no judgement about the grantor, the grantee or
any official.  It never reads the machine clock.

Grants
------
Each grant is a mapping with:

* ``grant_id`` -- a string or integer identifier, unique within the ledger;
* ``award_date`` -- an ISO ``YYYY-MM-DD`` string or :class:`~datetime.date`;
* ``disbursements`` -- an optional sequence of disbursement mappings
  (a missing or ``None`` value means no disbursements yet).

Each disbursement is a mapping with a required ``disbursement_date`` (alias:
``date``), on or after the award date, and optional:

* ``phase`` -- a free-text phase label such as ``"advance"`` or ``"final"``;
  missing or ``None`` falls back to :data:`DEFAULT_PHASE`;
* ``disbursement_id`` (alias: ``id``) -- must be unique within its grant, so a
  duplicated ledger row cannot skew the summary.

Options
-------
``options`` is ``None`` or a mapping with the optional key
``lateThresholdDays`` (a non-negative integer, default
:data:`DEFAULT_LATE_THRESHOLD_DAYS`).  A disbursement whose lag strictly
exceeds the threshold counts as late.  Unknown option keys are rejected.

Output
------
``analyzeGrantDisbursementLag`` returns a tuple of :class:`GrantLagSummary`,
one per phase, sorted by phase label.  Mean and median lags are decimal
strings quantized to hundredths, rounded half-up.  Malformed input raises
:class:`TypeError` (wrong type) or :class:`ValueError` (invalid value,
duplicate identifier, disbursement before its award).  Inputs are never
mutated and the result is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

__all__ = [
    "DEFAULT_LATE_THRESHOLD_DAYS",
    "DEFAULT_PHASE",
    "GrantLagSummary",
    "analyzeGrantDisbursementLag",
]

DEFAULT_LATE_THRESHOLD_DAYS = 90
DEFAULT_PHASE = "unphased"

_DAYS_QUANTUM = Decimal("0.01")
_DISBURSEMENT_ID_FIELDS = ("disbursement_id", "id")
_DISBURSEMENT_DATE_FIELDS = ("disbursement_date", "date")
_OPTION_KEYS = frozenset({"lateThresholdDays"})


@dataclass(frozen=True)
class GrantLagSummary:
    """Award-to-disbursement lag figures for one disbursement phase.

    ``grant_count`` is the number of distinct grants with at least one
    disbursement in the phase and ``disbursement_count`` the number of
    disbursements.  Lags are whole days from award to disbursement;
    ``mean_lag_days`` and ``median_lag_days`` are decimal strings with two
    places.  ``late_count`` counts disbursements whose lag exceeds
    ``late_threshold_days``.
    """

    phase: str
    grant_count: int
    disbursement_count: int
    min_lag_days: int
    max_lag_days: int
    mean_lag_days: str
    median_lag_days: str
    late_count: int
    late_threshold_days: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "grant_count": self.grant_count,
            "disbursement_count": self.disbursement_count,
            "min_lag_days": self.min_lag_days,
            "max_lag_days": self.max_lag_days,
            "mean_lag_days": self.mean_lag_days,
            "median_lag_days": self.median_lag_days,
            "late_count": self.late_count,
            "late_threshold_days": self.late_threshold_days,
        }


def _clean_identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{field} must not contain control characters")
    return text


def _clean_phase(value: Any, field: str) -> str:
    if value is None:
        return DEFAULT_PHASE
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _first_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping:
            return name, mapping[name]
    return None, None


def _parse_date(value: Any, field: str) -> date:
    if value is None:
        raise ValueError(f"{field} is required")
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


def _late_threshold(options: Mapping[str, Any] | None) -> int:
    if options is None:
        return DEFAULT_LATE_THRESHOLD_DAYS
    if not isinstance(options, Mapping):
        raise TypeError("options must be a mapping or None")
    unknown = sorted(str(key) for key in options if key not in _OPTION_KEYS)
    if unknown:
        raise ValueError(f"options has unknown keys: {', '.join(unknown)}")
    threshold = options.get("lateThresholdDays", DEFAULT_LATE_THRESHOLD_DAYS)
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise TypeError("options.lateThresholdDays must be an integer")
    if threshold < 0:
        raise ValueError("options.lateThresholdDays must not be negative")
    return threshold


def _days(value: Decimal) -> str:
    return str(value.quantize(_DAYS_QUANTUM, rounding=ROUND_HALF_UP))


def _median(lags: list[int]) -> Decimal:
    ordered = sorted(lags)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return Decimal(ordered[middle])
    return Decimal(ordered[middle - 1] + ordered[middle]) / 2


def analyzeGrantDisbursementLag(
    grants: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[GrantLagSummary, ...]:
    """Return one :class:`GrantLagSummary` per disbursement phase.

    ``grants`` is an iterable of grant mappings and ``options`` an optional
    mapping (see the module docstring).  Summaries are sorted by phase; a
    ledger without disbursements yields an empty tuple.
    """

    if isinstance(grants, (Mapping, str, bytes, bytearray)) or not isinstance(grants, Iterable):
        raise TypeError("grants must be an iterable of mappings")
    threshold = _late_threshold(options)

    lags: dict[str, list[int]] = {}
    grants_by_phase: dict[str, set[str]] = {}
    seen_grants: set[str] = set()
    for index, raw in enumerate(grants):
        label = f"grants[{index}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label} must be a mapping, got {type(raw).__name__}")
        if raw.get("grant_id") is None:
            raise ValueError(f"{label} must include 'grant_id'")
        grant_id = _clean_identifier(raw["grant_id"], f"{label}.grant_id")
        if grant_id in seen_grants:
            raise ValueError(f"{label}: duplicate grant_id {grant_id!r}")
        seen_grants.add(grant_id)
        award_date = _parse_date(raw.get("award_date"), f"{label}.award_date")

        disbursements = raw.get("disbursements")
        if disbursements is None:
            continue
        if isinstance(disbursements, (Mapping, str, bytes, bytearray)) or not isinstance(
            disbursements, Iterable
        ):
            raise TypeError(f"{label}.disbursements must be an iterable of mappings")

        seen_ids: set[str] = set()
        for position, entry in enumerate(disbursements):
            entry_label = f"{label}.disbursements[{position}]"
            if not isinstance(entry, Mapping):
                raise TypeError(f"{entry_label} must be a mapping, got {type(entry).__name__}")

            id_field, id_value = _first_present(entry, _DISBURSEMENT_ID_FIELDS)
            if id_field is not None and id_value is not None:
                disbursement_id = _clean_identifier(id_value, f"{entry_label}.{id_field}")
                if disbursement_id in seen_ids:
                    raise ValueError(
                        f"{entry_label}: duplicate disbursement_id {disbursement_id!r} "
                        f"for grant {grant_id!r}"
                    )
                seen_ids.add(disbursement_id)

            date_field, date_value = _first_present(entry, _DISBURSEMENT_DATE_FIELDS)
            paid_on = _parse_date(date_value, f"{entry_label}.{date_field or 'disbursement_date'}")
            lag = (paid_on - award_date).days
            if lag < 0:
                raise ValueError(f"{entry_label}: disbursement precedes award_date for grant {grant_id!r}")

            phase = _clean_phase(entry.get("phase"), f"{entry_label}.phase")
            lags.setdefault(phase, []).append(lag)
            grants_by_phase.setdefault(phase, set()).add(grant_id)

    summaries = []
    for phase in sorted(lags):
        phase_lags = lags[phase]
        summaries.append(
            GrantLagSummary(
                phase=phase,
                grant_count=len(grants_by_phase[phase]),
                disbursement_count=len(phase_lags),
                min_lag_days=min(phase_lags),
                max_lag_days=max(phase_lags),
                mean_lag_days=_days(Decimal(sum(phase_lags)) / len(phase_lags)),
                median_lag_days=_days(_median(phase_lags)),
                late_count=sum(1 for lag in phase_lags if lag > threshold),
                late_threshold_days=threshold,
            )
        )
    return tuple(summaries)
