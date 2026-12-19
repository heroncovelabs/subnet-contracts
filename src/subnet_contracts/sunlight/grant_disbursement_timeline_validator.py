"""Validate a grant disbursement timeline against a grant agreement.

The public entry points are :class:`DisbursementViolation` and
:func:`validate_grant_disbursement_timeline`.  A grant agreement lists the
*phases* the award passes through, in order, and records the *award ceiling*
the cumulative disbursements may not exceed and the *performance period* in
which money may move.  A timeline is the list of disbursement records booked
against the award; the validator reports each rule the timeline breaks as an
ordered list of :class:`DisbursementViolation` values.

Only recorded figures are measured.  Recipient names are never read, kept or
judged, and the implementation uses only the Python standard library with
exact :class:`decimal.Decimal` money arithmetic.

Grant agreement
---------------
``grant`` is a mapping with:

``grant_id``
    Non-empty string identifying the agreement.
``award_ceiling``
    Non-negative money amount: :class:`~decimal.Decimal`, ``int`` or numeric
    string (``"$1,250.50"`` is accepted).  Floats are rejected because they
    cannot represent cents exactly.  The cumulative disbursed amount may not
    exceed this ceiling.
``period_start`` / ``period_end``
    The performance period as :class:`datetime.date` values or ``YYYY-MM-DD``
    strings.  Both ends are inclusive and ``period_end`` may not precede
    ``period_start``.
``phases``
    Non-empty sequence of phase mappings, listed in the order they must
    occur.  Each phase has:

    ``name``
        Non-empty string, unique within the agreement.
    ``milestone``
        Optional non-empty string naming the expected evidence for the phase.
        When omitted the phase name is the milestone name.
    ``start_date`` / ``end_date``
        Optional dates (:class:`datetime.date` or ``YYYY-MM-DD`` strings)
        bounding the phase.  ``end_date`` may not precede ``start_date``.

Disbursements
-------------
``disbursements`` is an iterable (not a mapping, string or bytes) of
mappings, listed in the order they occurred.  Each record has:

``disbursement_id``
    Non-empty string identifying the record; compared and reported verbatim.
``phase``
    Name of the phase the disbursement belongs to; it must name a phase of
    the agreement (an unknown phase raises :class:`ValueError`).
``date``
    Disbursement date as :class:`datetime.date` or ``YYYY-MM-DD`` string.
    It must fall within the performance period inclusive.
``amount``
    Positive money amount (:class:`~decimal.Decimal`, ``int`` or numeric
    string; floats are rejected).  Amounts are summed exactly.
``milestone``
    Optional milestone record documenting the phase.  It is either a string
    naming the milestone or a mapping with ``name`` (or ``milestone``),
    optional ``phase``, optional ``status`` and optional ``completed``.  A
    pending status (``"pending"``, ``"not_started"``, ``"outstanding"``) or
    ``completed=False`` marks the milestone as not yet satisfied;
    ``"completed"``/``"met"``/``"satisfied"`` among others mark it satisfied.
    A milestone is satisfied when its name matches the phase's milestone name
    (or the phase name), its ``phase`` (when given) matches the phase, and it
    is not pending.  When the record omits both ``status`` and ``completed``
    it is taken as satisfied.

Violations
----------
Each rule appends at most one :class:`DisbursementViolation` per offending
disbursement (or once per missing phase) with these fields:

``code``
    Stable machine-readable rule name, from :data:`VIOLATION_CODES`:

    * ``"out_of_period"`` -- the disbursement date is outside the
      performance period.
    * ``"phase_order"`` -- a disbursement does not occur after the phase
      already reached.  The record names a phase earlier than the latest
      phase reached, or the record names a later phase while an earlier
      phase has not been reached yet (a skipped phase).
    * ``"award_ceiling_exceeded"`` -- the running total of disbursements
      exceeds the award ceiling.
    * ``"missing_milestone"`` -- the disbursement carries no satisfied
      milestone for its phase; a disbursement that names no milestone is
      therefore reported, while a satisfied milestone recorded anywhere in
      the timeline covers its phase.
    * ``"missing_phase"`` -- a phase scheduled after the latest phase reached
      has no disbursement at all.  Every phase before the latest phase
      reached is expected to have had at least one disbursement.

``message``
    Short human-readable description naming only recorded facts.
``disbursement_id``
    The offending record's id, or ``None`` for a missing phase.
``phase``
    The phase name involved, or ``None``.
``date``
    ISO ``YYYY-MM-DD`` string of the offending date, or ``None``.
``amount``
    Fixed-point decimal string of the disbursement amount (not the overage),
    or ``None`` for a missing phase.

The returned list is ordered deterministically.  Violations follow the input
order of the disbursements, and each disbursement's own violations follow the
order of :data:`VIOLATION_CODES`.  Missing phases are appended afterwards in
agreement phase order.  A timeline with no violations returns ``[]``.  The
same grant and disbursements always produce equal, equally ordered lists.

Validation errors
-----------------
Malformed input raises :class:`TypeError` for a wrong container or value type
and :class:`ValueError` for a missing field, blank text, invalid date or
amount, duplicate phase name or unknown phase.  The whole input is validated
before any violation is computed, and inputs are never mutated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "VIOLATION_CODES",
    "DisbursementViolation",
    "validate_grant_disbursement_timeline",
]

OUT_OF_PERIOD = "out_of_period"
PHASE_ORDER = "phase_order"
AWARD_CEILING_EXCEEDED = "award_ceiling_exceeded"
MISSING_MILESTONE = "missing_milestone"
MISSING_PHASE = "missing_phase"
VIOLATION_CODES: tuple[str, ...] = (
    OUT_OF_PERIOD,
    PHASE_ORDER,
    AWARD_CEILING_EXCEEDED,
    MISSING_MILESTONE,
    MISSING_PHASE,
)
_CODE_ORDER = {code: position for position, code in enumerate(VIOLATION_CODES)}

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")
_PENDING_STATUSES = frozenset({"pending", "not_started", "unstarted", "outstanding"})
_COMPLETE_STATUSES = frozenset({"complete", "completed", "done", "met", "satisfied", "received"})


@dataclass(frozen=True)
class DisbursementViolation:
    """One rule broken by a grant disbursement timeline."""

    code: str
    message: str
    disbursement_id: str | None = None
    phase: str | None = None
    date: str | None = None
    amount: str | None = None

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass(frozen=True)
class _Phase:
    position: int
    name: str
    milestone: str
    start_date: date | None
    end_date: date | None


@dataclass(frozen=True)
class _Disbursement:
    disbursement_id: str
    phase: str
    date: date
    amount: Decimal
    milestone: Mapping[str, Any] | str | None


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


def _amount(value: Any, label: str, *, positive: bool) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label} must be a Decimal, int or string, not {type(value).__name__}")
    if isinstance(value, str):
        text = value.strip().replace(",", "").removeprefix("$").strip()
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label} is not a number: {value!r}") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label} must be finite")
    if amount != amount.quantize(_CENT):
        raise ValueError(f"{label} must be a whole number of cents")
    amount = amount.quantize(_CENT)
    if positive and amount <= _ZERO:
        raise ValueError(f"{label} must be positive")
    if not positive and amount < _ZERO:
        raise ValueError(f"{label} must not be negative")
    return amount


def _format_amount(amount: Decimal) -> str:
    """Fixed-point, cent-quantized decimal string without exponent notation."""
    return format(amount.quantize(_CENT), "f")


def _iterable_items(value: Any, label: str) -> list[Any]:
    if isinstance(value, (Mapping, str, bytes, bytearray)):
        raise TypeError(f"{label} must be an iterable of mappings")
    if isinstance(value, Sequence):
        return list(value)
    if isinstance(value, Iterable):
        return list(value)
    raise TypeError(f"{label} must be an iterable of mappings")


def _required(mapping: Mapping[str, Any], key: str, label: str) -> Any:
    if key not in mapping:
        raise ValueError(f"{label} is missing {key!r}")
    return mapping[key]


def _optional_date(mapping: Mapping[str, Any], key: str, label: str) -> date | None:
    value = mapping.get(key)
    if value is None:
        return None
    return _date(value, f"{label}.{key}")


def _parse_phases(raw: Any) -> tuple[_Phase, ...]:
    items = _iterable_items(raw, "grant['phases']")
    if not items:
        raise ValueError("grant['phases'] must list at least one phase")
    phases: list[_Phase] = []
    seen: set[str] = set()
    for position, item in enumerate(items):
        label = f"grant['phases'][{position}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{label} must be a mapping")
        name = _text(_required(item, "name", label), f"{label}.name")
        if name in seen:
            raise ValueError(f"{label}.name duplicates the phase {name!r}")
        seen.add(name)
        milestone_value = item.get("milestone")
        milestone = name if milestone_value is None else _text(milestone_value, f"{label}.milestone")
        start = _optional_date(item, "start_date", label)
        end = _optional_date(item, "end_date", label)
        if start is not None and end is not None and end < start:
            raise ValueError(f"{label}: end_date precedes start_date")
        phases.append(_Phase(position, name, milestone, start, end))
    return tuple(phases)


def _parse_grant(raw: Any) -> tuple[date, date, Decimal, tuple[_Phase, ...]]:
    if not isinstance(raw, Mapping):
        raise TypeError("grant must be a mapping")
    _text(_required(raw, "grant_id", "grant"), "grant['grant_id']")
    ceiling = _amount(_required(raw, "award_ceiling", "grant"), "grant['award_ceiling']", positive=False)
    start = _date(_required(raw, "period_start", "grant"), "grant['period_start']")
    end = _date(_required(raw, "period_end", "grant"), "grant['period_end']")
    if end < start:
        raise ValueError("grant: period_end precedes period_start")
    phases = _parse_phases(_required(raw, "phases", "grant"))
    return start, end, ceiling, phases


def _parse_disbursement(raw: Any, index: int) -> _Disbursement:
    if not isinstance(raw, Mapping):
        raise TypeError(f"disbursements[{index}] must be a mapping")
    label = f"disbursements[{index}]"
    disbursement_id = _text(_required(raw, "disbursement_id", label), f"{label}.disbursement_id")
    phase = _text(_required(raw, "phase", label), f"{label}.phase")
    when = _date(_required(raw, "date", label), f"{label}.date")
    amount = _amount(_required(raw, "amount", label), f"{label}.amount", positive=True)
    milestone = raw.get("milestone")
    if milestone is not None and not isinstance(milestone, (Mapping, str)):
        raise TypeError(f"{label}.milestone must be a mapping or string")
    return _Disbursement(disbursement_id, phase, when, amount, milestone)


def _normalize_status(value: str) -> str:
    return "_".join(value.strip().lower().replace("-", " ").split())


def _milestone_name(record: Mapping[str, Any] | str) -> tuple[str | None, str | None]:
    """Return the ``(name, phase)`` text carried by a milestone record."""
    if isinstance(record, str):
        text = " ".join(record.split())
        return (text or None), None
    name = None
    for key in ("name", "milestone", "milestone_name", "milestone_id"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            name = " ".join(value.split())
            break
    phase = record.get("phase")
    phase_text = " ".join(phase.split()) if isinstance(phase, str) and phase.strip() else None
    return name, phase_text


def _milestone_satisfied(record: Mapping[str, Any] | str | None, phase: _Phase) -> bool:
    """Whether ``record`` satisfies the ``phase`` milestone."""
    if record is None:
        return False
    name, named_phase = _milestone_name(record)
    if name is None:
        if named_phase != phase.name:
            return False
    elif name != phase.milestone and name != phase.name:
        return False
    if named_phase is not None and named_phase != phase.name and named_phase != phase.milestone:
        return False
    if isinstance(record, Mapping):
        status = record.get("status")
        if isinstance(status, str):
            normalized = _normalize_status(status)
            if normalized in _PENDING_STATUSES:
                return False
            if normalized in _COMPLETE_STATUSES:
                return True
        if record.get("completed") is False:
            return False
    return True


def validate_grant_disbursement_timeline(grant: Any, disbursements: Any) -> list[DisbursementViolation]:
    """Validate ``disbursements`` against the grant agreement ``grant``.

    Returns an ordered (possibly empty) list of :class:`DisbursementViolation`
    instances as described in the module docstring.  Raises :class:`TypeError`
    or :class:`ValueError` for malformed input and for an unknown phase.
    Neither argument is mutated.
    """
    period_start, period_end, ceiling, phases = _parse_grant(grant)
    by_name = {phase.name: phase for phase in phases}

    raw_records = _iterable_items(disbursements, "disbursements")
    records = [_parse_disbursement(raw, index) for index, raw in enumerate(raw_records)]

    for record in records:
        if record.phase not in by_name:
            raise ValueError(f"disbursement {record.disbursement_id!r}: unknown phase {record.phase!r}")

    satisfied_phases = {
        record.phase
        for record in records
        if _milestone_satisfied(record.milestone, by_name[record.phase])
    }
    reported_missing: set[str] = set()

    violations: list[DisbursementViolation] = []
    cumulative = _ZERO
    latest_reached: _Phase | None = None
    reached: set[str] = set()

    for record in records:
        phase = by_name[record.phase]
        day = record.date.isoformat()
        amount_text = _format_amount(record.amount)
        found: list[DisbursementViolation] = []

        def report(code: str, message: str) -> None:
            found.append(
                DisbursementViolation(
                    code=code,
                    message=message,
                    disbursement_id=record.disbursement_id,
                    phase=phase.name,
                    date=day,
                    amount=amount_text,
                )
            )

        if record.date < period_start or record.date > period_end:
            report(
                OUT_OF_PERIOD,
                f"date {day} falls outside the performance period "
                f"{period_start.isoformat()} to {period_end.isoformat()}",
            )

        reached.add(phase.name)
        if latest_reached is None or phase.position > latest_reached.position:
            for earlier in phases[: phase.position]:
                if earlier.name in reached:
                    continue
                report(
                    PHASE_ORDER,
                    f"phase {phase.name!r} skips the earlier phase {earlier.name!r}",
                )
                break
            latest_reached = phase
        elif phase.position < latest_reached.position:
            report(
                PHASE_ORDER,
                f"phase {phase.name!r} occurs after the later phase {latest_reached.name!r} was reached",
            )

        cumulative += record.amount
        if cumulative > ceiling:
            report(
                AWARD_CEILING_EXCEEDED,
                f"cumulative disbursed {_format_amount(cumulative)} exceeds "
                f"award ceiling {_format_amount(ceiling)}",
            )

        if phase.name not in satisfied_phases:
            reported_missing.add(phase.name)
            report(
                MISSING_MILESTONE,
                f"phase {phase.name!r} is missing its milestone {phase.milestone!r}",
            )

        found.sort(key=lambda violation: _CODE_ORDER[violation.code])
        violations.extend(found)

    if latest_reached is not None:
        for phase in phases[: latest_reached.position + 1]:
            if phase.name in reached or phase.name in reported_missing:
                continue
            reported_missing.add(phase.name)
            violations.append(
                DisbursementViolation(
                    code=MISSING_PHASE,
                    message=f"phase {phase.name!r} has no disbursement",
                    disbursement_id=None,
                    phase=phase.name,
                    date=None,
                    amount=None,
                )
            )
    return violations
