"""Deterministic schedule-slippage tracking for public capital projects.

:class:`ProjectMilestone` is one planned-versus-actual milestone of a capital
project, for example the scheduled and actual dates of a groundbreaking, bond
sale, construction completion or closeout.  Dates may be given as
:class:`datetime.date` values or ``YYYY-MM-DD`` strings, so the tracker never
depends on the machine clock.  Relative to the explicit ``as_of`` date a
milestone is classified as:

``"on_time"``
    completed on or before its planned date, or still upcoming (recorded
    without an actual date on or before ``as_of``);
``"slipped"``
    not completed and past its planned date, i.e. ``planned_date`` precedes
    ``as_of`` with no actual date recorded;
``"completed_late"``
    completed strictly after its planned date.

A milestone whose recorded ``actual_date`` is later than ``as_of`` is
rejected: results only reflect milestones completed by the reference date.

:func:`track_capital_project_delays` normalizes a sequence of milestones into
:class:`ProjectMilestone` instances, computes the whole-day slip
``actual_date - planned_date`` for completed milestones, the days remaining
until the planned date, and each milestone's status.  It renders the rows as
a fixed-width plain-text table sorted by project, planned date, milestone
name and identifier.

Only the Python standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

__all__ = [
    "MILESTONE_STATUSES",
    "STATUS_COMPLETED_LATE",
    "STATUS_ON_TIME",
    "STATUS_SLIPPED",
    "ProjectMilestone",
    "render_delay_table",
    "track_capital_project_delays",
]

STATUS_ON_TIME = "on_time"
STATUS_SLIPPED = "slipped"
STATUS_COMPLETED_LATE = "completed_late"
MILESTONE_STATUSES: tuple[str, ...] = (
    STATUS_ON_TIME,
    STATUS_SLIPPED,
    STATUS_COMPLETED_LATE,
)

_TABLE_HEADERS: tuple[str, ...] = (
    "PROJECT_ID",
    "MILESTONE",
    "PLANNED_DATE",
    "ACTUAL_DATE",
    "SLIP_DAYS",
    "STATUS",
)


def _label(value: Any, label: str) -> str:
    """Normalize free-text such as a project name to one line."""
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}: must be a non-empty string")
    return text


def _optional_date(value: Any, label: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{label}: must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label}: must be a YYYY-MM-DD date, got {value!r}")
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: must be a YYYY-MM-DD date, got {value!r}") from None
    raise TypeError(f"{label}: must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _required_date(value: Any, label: str) -> date:
    if value is None:
        raise ValueError(f"{label}: is required")
    parsed = _optional_date(value, label)
    if parsed is None:  # pragma: no cover - ``None`` was handled above.
        raise ValueError(f"{label}: is required")
    return parsed


@dataclass(frozen=True)
class ProjectMilestone:
    """One dated step of a capital project.

    ``project_id``, ``name`` and the optional ``id`` are single-line strings
    and ``planned_date`` / ``actual_date`` are normalized to
    :class:`datetime.date` instances (``actual_date`` is ``None`` while the
    milestone is outstanding).  ``id`` is an optional key that must be unique
    across the input given to :func:`track_capital_project_delays`.
    """

    project_id: str
    name: str
    planned_date: date
    actual_date: date | None = None
    id: str | None = None
    project_name: str | None = field(default=None)

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_id", _label(self.project_id, "project_id"))
        object.__setattr__(self, "name", _label(self.name, "name"))
        object.__setattr__(
            self, "planned_date", _required_date(self.planned_date, "planned_date")
        )
        object.__setattr__(
            self, "actual_date", _optional_date(self.actual_date, "actual_date")
        )
        if self.id is not None:
            object.__setattr__(self, "id", _label(self.id, "id"))
        if self.project_name is not None:
            object.__setattr__(self, "project_name", _label(self.project_name, "project_name"))

    @property
    def is_completed(self) -> bool:
        """``True`` when an actual (completion) date is recorded."""
        return self.actual_date is not None

    def days_slipped(self) -> int | None:
        """Whole days between the planned and actual dates.

        Positive values mean the milestone finished late, zero on time and
        negative early.  ``None`` while no actual date is recorded.
        """
        if self.actual_date is None:
            return None
        return (self.actual_date - self.planned_date).days

    def status(self, as_of: date) -> str:
        """Classify the milestone relative to the explicit reference date."""
        if isinstance(as_of, datetime) or not isinstance(as_of, date):
            raise TypeError("as_of: must be a datetime.date")
        if self.actual_date is not None:
            if self.actual_date > self.planned_date:
                return STATUS_COMPLETED_LATE
            return STATUS_ON_TIME
        if self.planned_date < as_of:
            return STATUS_SLIPPED
        return STATUS_ON_TIME

    @classmethod
    def from_mapping(cls, milestone: Mapping[str, Any], index: int = 0) -> "ProjectMilestone":
        """Build a milestone from a mapping with the dataclass field names."""
        if not isinstance(milestone, Mapping):
            raise TypeError(f"milestone {index}: must be a mapping")
        for key in ("project_id", "name", "planned_date"):
            if key not in milestone:
                raise ValueError(f"milestone {index}: missing {key!r}")
        return cls(
            project_id=milestone["project_id"],
            name=milestone["name"],
            planned_date=milestone["planned_date"],
            actual_date=milestone.get("actual_date"),
            id=milestone.get("id"),
            project_name=milestone.get("project_name"),
        )


def _normalize_milestone(milestone: Any, index: int) -> ProjectMilestone:
    if isinstance(milestone, ProjectMilestone):
        return milestone
    if isinstance(milestone, Mapping):
        return ProjectMilestone.from_mapping(milestone, index)
    raise TypeError(f"milestone {index}: must be a ProjectMilestone or mapping")


def _row(milestone: ProjectMilestone, as_of: date) -> dict[str, Any]:
    return {
        "project_id": milestone.project_id,
        "project_name": milestone.project_name,
        "id": milestone.id,
        "name": milestone.name,
        "planned_date": milestone.planned_date,
        "actual_date": milestone.actual_date,
        "slip_days": milestone.days_slipped(),
        "days_since_planned": (as_of - milestone.planned_date).days,
        "status": milestone.status(as_of),
    }


def _iso(day: Any) -> str:
    return day.isoformat() if isinstance(day, date) else str(day)


def render_delay_table(rows: Iterable[Mapping[str, Any]]) -> str:
    """Render normalized delay rows as a fixed-width plain-text table.

    Each row is rendered as one line with ``PROJECT_ID``, ``MILESTONE``,
    ``PLANNED_DATE``, ``ACTUAL_DATE``, ``SLIP_DAYS`` and ``STATUS`` columns;
    an outstanding milestone shows ``-`` for its actual date and slip.
    """
    lines = [_TABLE_HEADERS]
    for row in rows:
        slip = row["slip_days"]
        lines.append(
            (
                str(row["project_id"]),
                str(row["name"]),
                _iso(row["planned_date"]),
                "-" if row["actual_date"] is None else _iso(row["actual_date"]),
                "-" if slip is None else str(slip),
                str(row["status"]),
            )
        )
    widths = [max(len(line[column]) for line in lines) for column in range(len(_TABLE_HEADERS))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip()
        for line in lines
    )


def track_capital_project_delays(
    projects: Iterable[ProjectMilestone | Mapping[str, Any]],
    *,
    as_of: date | str,
) -> dict[str, Any]:
    """Track planned-versus-actual milestone slippage as of ``as_of``.

    ``projects`` is an iterable of :class:`ProjectMilestone` instances or
    mappings with the same field names.  ``as_of`` (a date or ``YYYY-MM-DD``
    string) is required so results never depend on the current clock.
    Returns a dictionary with the normalized ``as_of`` string,
    ``milestone_count``, per-status ``counts`` (every status in
    :data:`MILESTONE_STATUSES`), ``rows`` sorted by project id, planned date,
    milestone name and milestone id, and ``table``, a plain-text fixed-width
    rendering of those rows.  Each row carries ``project_id``,
    ``project_name``, ``id``, ``name``, ``planned_date`` and ``actual_date``
    (:class:`datetime.date` values, the latter ``None`` while outstanding),
    ``slip_days`` (``actual_date`` minus ``planned_date`` in days, ``None``
    while outstanding), ``days_since_planned`` (``as_of`` minus
    ``planned_date`` in days) and ``status``.  The ``table`` renders dates as
    ``YYYY-MM-DD``.

    Raises :class:`TypeError` or :class:`ValueError` for malformed input,
    :class:`ValueError` for a duplicate milestone ``id``, and
    :class:`ValueError` when an ``actual_date`` is later than ``as_of``.
    """
    if isinstance(projects, (str, bytes, bytearray, Mapping)):
        raise TypeError("projects: must be an iterable of ProjectMilestone or mappings")
    reference = _required_date(as_of, "as_of")

    milestones: list[ProjectMilestone] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(projects):
        milestone = _normalize_milestone(item, index)
        if milestone.actual_date is not None and milestone.actual_date > reference:
            raise ValueError(f"milestone {index}: actual_date is later than as_of")
        if milestone.id is not None:
            if milestone.id in seen_ids:
                raise ValueError(f"milestone {index}: duplicate id {milestone.id!r}")
            seen_ids.add(milestone.id)
        milestones.append(milestone)

    milestones.sort(
        key=lambda m: (
            m.project_id,
            m.planned_date,
            m.name,
            m.id is None,
            m.id or "",
            m.project_name is None,
            m.project_name or "",
            m.actual_date is None,
            m.actual_date or date.min,
        )
    )
    rows = [_row(milestone, reference) for milestone in milestones]

    counts = {status: 0 for status in MILESTONE_STATUSES}
    for row in rows:
        counts[row["status"]] += 1

    return {
        "as_of": reference.isoformat(),
        "milestone_count": len(rows),
        "counts": counts,
        "rows": rows,
        "table": render_delay_table(rows),
    }
