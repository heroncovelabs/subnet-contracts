"""Read-only compliance checker for municipal IT-modernization RFP milestones.

The public entry points are :class:`Milestone`, :class:`ComplianceRow` and
:func:`check_compliance`.  Given a collection of milestones recorded against a
municipal IT-modernization request for proposals, the checker classifies each
one and returns rows describing the recorded facts only.  It performs no I/O,
reads no clock, never mutates its inputs, and uses only the Python standard
library.

A milestone has a human-readable ``name``, a ``required`` collection naming
the submissions the vendor must deliver, a ``submitted`` collection naming the
submissions that were actually received, an integer ``due_day`` and an
optional integer ``completed_day`` (``None`` while the milestone is still
open).  Days are simple integer day offsets from the RFP start, so no calendar
arithmetic is involved.

Classification
--------------
A milestone is classified as one of:

``"compliant"``
    Every required submission is present in ``submitted`` and the milestone
    was completed on or before its due day (``completed_day <= due_day``).
    A milestone with no required submissions and no completion record is
    therefore compliant, since nothing required is missing.
``"late"``
    Every required submission is present and the milestone was completed
    after its due day (``completed_day > due_day``).  Missing a non-required
    submission never changes the status.
``"noncompliant"``
    At least one required submission is missing, or the milestone was not
    completed at all (``completed_day is None``) while it has required
    submissions.  A milestone with no required submissions that was never
    completed has met every requirement it carries and is compliant.

``slip_days`` is the number of days completion ran past the due day,
``max(0, completed_day - due_day)``.  An uncompleted milestone has no
completion day and therefore ``slip_days == 0``.

Rows
----
:func:`check_compliance` returns a list of :class:`ComplianceRow` objects
sorted by descending ``slip_days`` and then ascending ``name`` (plain code
point order).  Each row carries ``name``, ``status`` and ``slip_days``; it is
also JSON-compatible through ``to_dict()`` and supports field-based equality.

Validation
----------
``milestones`` must be an iterable of :class:`Milestone` objects; mappings are
accepted as a convenience and converted with :meth:`Milestone.from_dict`.
A mapping, string or bytes is rejected as the outer collection with
:class:`TypeError`.  ``name`` must be a non-empty string (surrounding and
repeated whitespace is collapsed) and names must be unique.  ``required`` and
``submitted`` must be iterables of non-empty strings (not a single string or
mapping).  ``due_day`` must be an ``int`` (not ``bool``); ``completed_day``
must be ``None`` or an ``int`` (not ``bool``).  Wrong types raise
:class:`TypeError`; empty names, duplicate names and missing required keys in
mappings raise :class:`ValueError`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "COMPLIANCE_STATUSES",
    "STATUS_COMPLIANT",
    "STATUS_LATE",
    "STATUS_NONCOMPLIANT",
    "ComplianceRow",
    "Milestone",
    "check_compliance",
]

STATUS_COMPLIANT = "compliant"
STATUS_LATE = "late"
STATUS_NONCOMPLIANT = "noncompliant"
COMPLIANCE_STATUSES: tuple[str, ...] = (
    STATUS_COMPLIANT,
    STATUS_LATE,
    STATUS_NONCOMPLIANT,
)


def _text(value: Any, label: str) -> str:
    """Validate a non-empty string, collapsing surrounding/repeated whitespace."""
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label} must be a non-empty string")
    return text


def _int(value: Any, label: str) -> int:
    """Validate an integer day offset (booleans are rejected)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an int, got {type(value).__name__}")
    return int(value)


def _submission_names(value: Any, label: str) -> frozenset[str]:
    """Normalize a collection of submission names into a frozenset of strings."""
    if isinstance(value, (str, bytes, bytearray, Mapping)):
        raise TypeError(f"{label} must be an iterable of submission names, not {type(value).__name__}")
    if not isinstance(value, Iterable):
        raise TypeError(f"{label} must be a collection of submission names, got {type(value).__name__}")
    names: list[str] = []
    for index, item in enumerate(value):
        names.append(_text(item, f"{label}[{index}]"))
    return frozenset(names)


def _sorted_names(value: Any, label: str) -> tuple[str, ...]:
    """Return a de-duplicated, sorted tuple of normalized submission names."""
    return tuple(sorted(_submission_names(value, label)))


@dataclass(frozen=True)
class Milestone:
    """One municipal IT-modernization RFP milestone.

    ``required`` and ``submitted`` are stored as sorted, de-duplicated tuples
    of submission names so that two milestones naming the same submissions in
    different orders compare equal.  ``completed_day`` is ``None`` until the
    milestone is completed.
    """

    name: str
    required: Iterable[str] = field(default_factory=tuple)
    submitted: Iterable[str] = field(default_factory=tuple)
    due_day: int = 0
    completed_day: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _text(self.name, "name"))
        object.__setattr__(self, "required", _sorted_names(self.required, "required"))
        object.__setattr__(self, "submitted", _sorted_names(self.submitted, "submitted"))
        object.__setattr__(self, "due_day", _int(self.due_day, "due_day"))
        if self.completed_day is not None:
            object.__setattr__(self, "completed_day", _int(self.completed_day, "completed_day"))

    @property
    def missing(self) -> tuple[str, ...]:
        """Required submissions that have not been submitted, sorted by name."""
        return tuple(sorted(set(self.required) - set(self.submitted)))

    @property
    def submissions_complete(self) -> bool:
        """True when every required submission is present in ``submitted``."""
        return set(self.required) <= set(self.submitted)

    @classmethod
    def from_dict(cls, mapping: Mapping[str, Any]) -> "Milestone":
        """Build a milestone from a mapping with the same field names."""
        if not isinstance(mapping, Mapping):
            raise TypeError(f"milestone must be a mapping, got {type(mapping).__name__}")
        for key in ("name", "required", "submitted", "due_day"):
            if key not in mapping:
                raise ValueError(f"milestone is missing {key!r}")
        completed = mapping.get("completed_day")
        return cls(
            name=mapping["name"],
            required=mapping["required"],
            submitted=mapping["submitted"],
            due_day=mapping["due_day"],
            completed_day=completed,
        )


@dataclass(frozen=True)
class ComplianceRow:
    """Read-only compliance result for one milestone."""

    name: str
    status: str
    slip_days: int

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary view of the row."""
        return {"name": self.name, "status": self.status, "slip_days": self.slip_days}

    def as_dict(self) -> dict[str, Any]:
        """Alias for :meth:`to_dict`."""
        return self.to_dict()

    def to_json(self) -> str:
        """Return the deterministic JSON encoding of :meth:`to_dict`."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))


def _as_milestone(item: Any, index: int) -> Milestone:
    label = f"milestones[{index}]"
    if isinstance(item, Milestone):
        return item
    if isinstance(item, Mapping):
        try:
            return Milestone.from_dict(item)
        except (TypeError, ValueError) as exc:
            raise type(exc)(f"{label}: {exc}") from None
    raise TypeError(f"{label} must be a Milestone or mapping, got {type(item).__name__}")


def _milestones(value: Any) -> list[Milestone]:
    if isinstance(value, (Mapping, str, bytes, bytearray)):
        raise TypeError(f"milestones must be an iterable of Milestone, not {type(value).__name__}")
    if isinstance(value, Iterable):
        raw_items = list(value)
    else:
        raise TypeError(f"milestones must be an iterable of Milestone, got {type(value).__name__}")
    milestones = [_as_milestone(item, index) for index, item in enumerate(raw_items)]
    seen: set[str] = set()
    for milestone in milestones:
        if milestone.name in seen:
            raise ValueError(f"duplicate milestone name {milestone.name!r}")
        seen.add(milestone.name)
    return milestones


def _status_for(milestone: Milestone) -> str:
    if not milestone.submissions_complete:
        return STATUS_NONCOMPLIANT
    if milestone.completed_day is None:
        # Nothing required is missing; an uncompleted milestone can only be
        # compliant when it had no required submissions at all.
        return STATUS_COMPLIANT if not milestone.required else STATUS_NONCOMPLIANT
    if milestone.completed_day <= milestone.due_day:
        return STATUS_COMPLIANT
    return STATUS_LATE


def check_compliance(milestones: Iterable[Milestone]) -> list[ComplianceRow]:
    """Classify every milestone and return compliance rows in report order.

    Rows are sorted by descending ``slip_days`` and then ascending ``name``.
    The input is never mutated.  Malformed input raises :class:`TypeError` or
    :class:`ValueError` as documented in the module docstring.
    """
    parsed = _milestones(milestones)
    rows: list[ComplianceRow] = []
    for milestone in parsed:
        status = _status_for(milestone)
        slip_days = 0
        if milestone.completed_day is not None:
            slip_days = max(0, milestone.completed_day - milestone.due_day)
        rows.append(ComplianceRow(name=milestone.name, status=status, slip_days=slip_days))
    rows.sort(key=lambda row: (-row.slip_days, row.name))
    return rows
