"""Track grant compliance milestones against due dates and completion evidence.

The public entry points are :class:`MilestoneStatus` and
:func:`trackGrantComplianceMilestones`.  Given an explicit ``as_of`` date, the
tracker classifies every grant compliance milestone as one of:

``"missing"``
    No completion evidence exists yet and the due date is on or after
    ``as_of``.
``"late"``
    Completion evidence exists, but the completion date falls after the due
    date; or the milestone is still open and its due date falls before
    ``as_of``.
``"on_time"``
    Completion evidence exists and the completion date is on or before the
    due date.

A completed milestone is classified by its completion date, whatever the
current ``as_of`` date is.  An open milestone is "late" once ``as_of`` is past
its due date, and "missing" otherwise.  The result for a given set of
milestones and ``as_of`` is always the same; the wall clock is never read.

Records
-------
``milestones`` is an iterable (not a mapping, string or bytes) of mappings.
Each record has:

``milestone_id``
    Non-empty string identifying the milestone; unique across the input.
``grant_id``
    Optional non-empty string naming the grant the milestone belongs to.
    Defaults to ``"unassigned"`` in the summary.
``name``
    Non-empty string describing the milestone.
``due_date``
    Required :class:`datetime.date` or ``YYYY-MM-DD`` string; the date the
    milestone must be met.
``completed_date``
    Optional completion date (:class:`datetime.date` or ``YYYY-MM-DD``
    string).  May be omitted or ``None`` for an open milestone.
``evidence``
    Optional completion evidence.  Can be supplied as the ``evidence``,
    ``evidence_id`` or ``evidence_uri`` keys.  A string is normalized by
    collapsing whitespace; a list/tuple/set contributes its first non-blank
    nested item; a mapping contributes its first non-blank ``evidence_id``,
    ``evidence_uri``, ``uri``, ``id`` or ``text`` string value.  Evidence is
    present when at least one of the three keys yields a non-blank string.  A
    milestone with a ``completed_date`` but no evidence is treated as not
    completed (its status is derived as if it were open).

Summary
-------
The result is a dictionary with:

``as_of``
    ISO ``YYYY-MM-DD`` date the tracker evaluated against.
``milestone_count``
    Number of milestones supplied.
``status_counts``
    Count of each status in ``("on_time", "late", "missing")`` order.
``by_grant``
    Status counts grouped by ``grant_id``, in sorted ``grant_id`` order.
    Empty when no milestones were supplied.
``completed_count``
    Number of milestones with completion evidence and a completion date.
``missing_evidence_count``
    Number of completed milestones whose completion evidence is absent.
``overdue_count``
    Number of milestones whose due date is before ``as_of`` and that are not
    on time, i.e. late or missing.
``milestones``
    Normalized per-milestone status dictionaries, sorted by ``(grant_id,
    due_date, milestone_id)``.  Each has ``milestone_id``, ``grant_id``,
    ``name``, ``due_date`` (ISO string), ``completed`` (bool),
    ``completed_date`` (ISO string, ``None`` when open), ``evidence``
    (bool), ``days_late`` (int, ``0`` when on time or missing), ``status``,
    ``overdue`` (bool) and ``message`` (short recorded-facts description).

Validation
----------
Malformed input raises :class:`TypeError` for a wrong container or value type
and :class:`ValueError` for a missing field, blank text, invalid date or
duplicate ``milestone_id``.  Inputs are never mutated.  Only the Python
standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

__all__ = [
    "MILESTONE_STATUSES",
    "STATUS_LATE",
    "STATUS_MISSING",
    "STATUS_ON_TIME",
    "MilestoneStatus",
    "trackGrantComplianceMilestones",
]

STATUS_ON_TIME = "on_time"
STATUS_LATE = "late"
STATUS_MISSING = "missing"
MILESTONE_STATUSES: tuple[str, ...] = (STATUS_ON_TIME, STATUS_LATE, STATUS_MISSING)

_DEFAULT_GRANT = "unassigned"


@dataclass(frozen=True)
class MilestoneStatus:
    """Normalized status record for one grant compliance milestone.

    ``overdue`` is true when the milestone is flagged as a compliance risk as
    of the evaluation date: it is ``"late"`` (completed after its due date,
    or still open past its due date).
    """

    milestone_id: str
    grant_id: str
    name: str
    due_date: date
    status: str
    completed: bool
    completed_date: date | None = None
    evidence: bool = False
    days_late: int = 0
    overdue: bool = False
    message: str = ""

    def __str__(self) -> str:
        return f"{self.status}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary view of the status record."""
        return {
            "milestone_id": self.milestone_id,
            "grant_id": self.grant_id,
            "name": self.name,
            "due_date": self.due_date.isoformat(),
            "completed": self.completed,
            "completed_date": None if self.completed_date is None else self.completed_date.isoformat(),
            "evidence": self.evidence,
            "days_late": self.days_late,
            "status": self.status,
            "overdue": self.overdue,
            "message": self.message,
        }


@dataclass(frozen=True)
class _Milestone:
    milestone_id: str
    grant_id: str
    name: str
    due_date: date
    completed_date: date | None
    completed: bool
    evidence: bool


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


def _evidence_text(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = " ".join(value.split())
        return text or None
    if isinstance(value, Mapping):
        for key in ("evidence_id", "evidence_uri", "uri", "id", "text"):
            inner = value.get(key)
            if isinstance(inner, str) and inner.strip():
                return " ".join(inner.split())
        return None
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            if item is None or isinstance(item, (str, Mapping, list, tuple, set, frozenset)):
                found = _evidence_text(item, label)
                if found is not None:
                    return found
                continue
            raise TypeError(f"{label} must be a string, mapping, list or None")
        return None
    raise TypeError(f"{label} must be a string, mapping, list or None")


def _parse_milestone(raw: Any, index: int) -> _Milestone:
    label = f"milestones[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping")

    milestone_id = _text(_required(raw, "milestone_id", label), f"{label}.milestone_id")
    grant_value = raw.get("grant_id")
    grant_id = _DEFAULT_GRANT if grant_value is None else _text(grant_value, f"{label}.grant_id")
    name = _text(_required(raw, "name", label), f"{label}.name")
    due = _date(_required(raw, "due_date", label), f"{label}.due_date")

    completed_value = raw.get("completed_date")
    completed_date = None if completed_value is None else _date(completed_value, f"{label}.completed_date")

    evidence = False
    for key in ("evidence", "evidence_id", "evidence_uri"):
        if evidence:
            break
        if key in raw and _evidence_text(raw[key], f"{label}.{key}") is not None:
            evidence = True

    return _Milestone(
        milestone_id=milestone_id,
        grant_id=grant_id,
        name=name,
        due_date=due,
        completed_date=completed_date,
        completed=completed_date is not None and evidence,
        evidence=evidence,
    )


def _status_for(milestone: _Milestone, as_of: date) -> MilestoneStatus:
    due_day = milestone.due_date.isoformat()
    if milestone.completed and milestone.completed_date is not None:
        completion_day = milestone.completed_date.isoformat()
        if milestone.completed_date <= milestone.due_date:
            return MilestoneStatus(
                milestone_id=milestone.milestone_id,
                grant_id=milestone.grant_id,
                name=milestone.name,
                due_date=milestone.due_date,
                status=STATUS_ON_TIME,
                completed=True,
                completed_date=milestone.completed_date,
                evidence=True,
                days_late=0,
                overdue=False,
                message=f"milestone {milestone.milestone_id!r} completed {completion_day} on or before due date {due_day}",
            )
        days_late = (milestone.completed_date - milestone.due_date).days
        return MilestoneStatus(
            milestone_id=milestone.milestone_id,
            grant_id=milestone.grant_id,
            name=milestone.name,
            due_date=milestone.due_date,
            status=STATUS_LATE,
            completed=True,
            completed_date=milestone.completed_date,
            evidence=True,
            days_late=days_late,
            overdue=True,
            message=(
                f"milestone {milestone.milestone_id!r} completed {completion_day}, "
                f"{days_late} day(s) after due date {due_day}"
            ),
        )

    if milestone.due_date < as_of:
        days_late = (as_of - milestone.due_date).days
        return MilestoneStatus(
            milestone_id=milestone.milestone_id,
            grant_id=milestone.grant_id,
            name=milestone.name,
            due_date=milestone.due_date,
            status=STATUS_LATE,
            completed=False,
            completed_date=None,
            evidence=milestone.evidence,
            days_late=days_late,
            overdue=True,
            message=(
                f"milestone {milestone.milestone_id!r} is {days_late} day(s) past due date {due_day} "
                f"as of {as_of.isoformat()} with no completion evidence"
            ),
        )

    return MilestoneStatus(
        milestone_id=milestone.milestone_id,
        grant_id=milestone.grant_id,
        name=milestone.name,
        due_date=milestone.due_date,
        status=STATUS_MISSING,
        completed=False,
        completed_date=None,
        evidence=milestone.evidence,
        days_late=0,
        overdue=False,
        message=f"milestone {milestone.milestone_id!r} is due {due_day} and has no completion evidence",
    )


def trackGrantComplianceMilestones(
    milestones: Iterable[Mapping[str, Any]],
    as_of: Any,
) -> dict[str, Any]:
    """Classify grant compliance milestones relative to ``as_of``.

    Returns a deterministic summary dictionary as documented in the module
    docstring.  ``as_of`` (a date or ``YYYY-MM-DD`` string) is required.
    Raises :class:`TypeError` or :class:`ValueError` for malformed input and
    :class:`ValueError` for a duplicate ``milestone_id``.
    """
    as_of_date = _date(as_of, "as_of")
    raw_records = _iterable_items(milestones, "milestones")

    parsed: list[_Milestone] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_records):
        milestone = _parse_milestone(raw, index)
        if milestone.milestone_id in seen_ids:
            raise ValueError(f"milestones[{index}]: duplicate milestone_id {milestone.milestone_id!r}")
        seen_ids.add(milestone.milestone_id)
        parsed.append(milestone)

    statuses = [_status_for(milestone, as_of_date) for milestone in parsed]
    statuses.sort(key=lambda item: (item.grant_id, item.due_date, item.milestone_id))

    status_counts = {status: 0 for status in MILESTONE_STATUSES}
    by_grant: dict[str, dict[str, int]] = {}
    completed_count = 0
    overdue_count = 0

    for status in statuses:
        status_counts[status.status] += 1
        grant_counts = by_grant.setdefault(status.grant_id, {name: 0 for name in MILESTONE_STATUSES})
        grant_counts[status.status] += 1
        if status.completed:
            completed_count += 1
        if status.overdue:
            overdue_count += 1

    missing_evidence_count = sum(
        1 for milestone in parsed if milestone.completed_date is not None and not milestone.evidence
    )
    by_grant = {grant_id: by_grant[grant_id] for grant_id in sorted(by_grant)}

    return {
        "as_of": as_of_date.isoformat(),
        "milestone_count": len(statuses),
        "status_counts": status_counts,
        "by_grant": by_grant,
        "completed_count": completed_count,
        "missing_evidence_count": missing_evidence_count,
        "overdue_count": overdue_count,
        "milestones": [status.to_dict() for status in statuses],
    }
