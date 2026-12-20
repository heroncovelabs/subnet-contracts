"""Track municipal audit findings through open, in-progress and closed states.

The public entry points are :class:`AuditFindingStatus` and
:func:`trackMunicipalAuditFindingClosure`.  Given an explicit ``asOf`` date,
the tracker reports how many audit findings are closed, the closure rate
overall and per department, the time taken to close findings, and how long
unresolved findings have been outstanding.  The wall clock is never read, so
the result for a given input and ``asOf`` is always the same.

Records
-------
``findings`` is an iterable (not a mapping, string or bytes) of mappings.
Each record has:

``finding_id``
    Non-empty string identifying the finding; unique across the input.
``status``
    An :class:`AuditFindingStatus` or one of the strings ``"open"``,
    ``"in_progress"`` or ``"closed"``.  Strings are case-insensitive and
    ``"in-progress"`` / ``"in progress"`` are accepted.
``opened_date``
    Required :class:`datetime.date` or ``YYYY-MM-DD`` string; the date the
    finding was issued.  Must not be later than ``asOf``.
``closed_date``
    Required for a closed finding and forbidden otherwise.  Must fall
    between ``opened_date`` and ``asOf`` inclusive.
``department``
    Optional non-empty string naming the responsible department.  Defaults
    to ``"unassigned"``.

Summary
-------
The result is a dictionary with:

``as_of``
    ISO ``YYYY-MM-DD`` date the tracker evaluated against.
``finding_count``
    Number of findings supplied.
``status_counts``
    Count of each status in ``("open", "in_progress", "closed")`` order.
``closure_rate``
    Closed findings divided by all findings, rounded to four decimals;
    ``None`` when no findings were supplied.
``average_days_to_close``
    Mean of ``closed_date - opened_date`` in days over closed findings,
    rounded to two decimals; ``None`` when nothing is closed.
``oldest_unresolved_days``
    Largest age in days among open and in-progress findings; ``None`` when
    every finding is closed.
``aging_buckets``
    Count of open and in-progress findings per age bucket, in
    :data:`AGING_BUCKETS` order (``"0-30"``, ``"31-60"``, ``"61-90"``,
    ``"91+"`` days since ``opened_date``).
``by_department``
    Per-department ``finding_count``, ``status_counts`` and ``closure_rate``
    in sorted department order.
``findings``
    Normalized per-finding dictionaries sorted by ``(department,
    opened_date, finding_id)``.  Each has ``finding_id``, ``department``,
    ``status``, ``opened_date`` and ``closed_date`` (ISO strings, the latter
    ``None`` while unresolved), ``age_days`` (days open: up to
    ``closed_date`` when closed, otherwise up to ``asOf``),
    ``days_to_close`` (``None`` while unresolved) and ``aging_bucket``
    (``None`` when closed).

Validation
----------
Malformed input raises :class:`TypeError` for a wrong container or value type
and :class:`ValueError` for a missing field, blank text, unknown status,
invalid or inconsistent dates, or a duplicate ``finding_id``.  Inputs are
never mutated.  Only the Python standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any

__all__ = [
    "AGING_BUCKETS",
    "AuditFindingStatus",
    "trackMunicipalAuditFindingClosure",
]

_DEFAULT_DEPARTMENT = "unassigned"

# (label, inclusive upper bound in days); ``None`` marks the open-ended bucket.
_AGING_LIMITS: tuple[tuple[str, int | None], ...] = (
    ("0-30", 30),
    ("31-60", 60),
    ("61-90", 90),
    ("91+", None),
)
AGING_BUCKETS: tuple[str, ...] = tuple(label for label, _ in _AGING_LIMITS)


class AuditFindingStatus(str, Enum):
    """Lifecycle state of a municipal audit finding."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    CLOSED = "closed"


@dataclass(frozen=True)
class _Finding:
    finding_id: str
    department: str
    status: AuditFindingStatus
    opened_date: date
    closed_date: date | None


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


def _status(value: Any, label: str) -> AuditFindingStatus:
    if isinstance(value, AuditFindingStatus):
        return value
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string or AuditFindingStatus, got {type(value).__name__}")
    key = "_".join(value.strip().lower().replace("-", " ").split())
    try:
        return AuditFindingStatus(key)
    except ValueError:
        raise ValueError(f"{label} is not a known audit finding status: {value!r}") from None


def _required(mapping: Mapping[str, Any], key: str, label: str) -> Any:
    if mapping.get(key) is None:
        raise ValueError(f"{label} is missing {key!r}")
    return mapping[key]


def _parse_finding(raw: Any, index: int, as_of: date) -> _Finding:
    label = f"findings[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping")

    finding_id = _text(_required(raw, "finding_id", label), f"{label}.finding_id")
    status = _status(_required(raw, "status", label), f"{label}.status")
    opened = _date(_required(raw, "opened_date", label), f"{label}.opened_date")
    department_value = raw.get("department")
    department = (
        _DEFAULT_DEPARTMENT if department_value is None else _text(department_value, f"{label}.department")
    )

    if opened > as_of:
        raise ValueError(f"{label}.opened_date is later than asOf")

    closed_value = raw.get("closed_date")
    closed: date | None = None
    if status is AuditFindingStatus.CLOSED:
        closed = _date(_required(raw, "closed_date", label), f"{label}.closed_date")
        if closed < opened:
            raise ValueError(f"{label}.closed_date is earlier than opened_date")
        if closed > as_of:
            raise ValueError(f"{label}.closed_date is later than asOf")
    elif closed_value is not None:
        raise ValueError(f"{label}.closed_date is only allowed for a closed finding")

    return _Finding(
        finding_id=finding_id,
        department=department,
        status=status,
        opened_date=opened,
        closed_date=closed,
    )


def _aging_bucket(age_days: int) -> str:
    for label, limit in _AGING_LIMITS:
        if limit is None or age_days <= limit:
            return label
    raise AssertionError("unreachable: the last aging bucket is open-ended")  # pragma: no cover


def _closure_rate(closed: int, total: int) -> float | None:
    return None if total == 0 else round(closed / total, 4)


def _empty_counts() -> dict[str, int]:
    return {status.value: 0 for status in AuditFindingStatus}


def _row(finding: _Finding, as_of: date) -> dict[str, Any]:
    if finding.closed_date is not None:
        days_to_close: int | None = (finding.closed_date - finding.opened_date).days
        age_days = days_to_close
        bucket = None
    else:
        days_to_close = None
        age_days = (as_of - finding.opened_date).days
        bucket = _aging_bucket(age_days)
    return {
        "finding_id": finding.finding_id,
        "department": finding.department,
        "status": finding.status.value,
        "opened_date": finding.opened_date.isoformat(),
        "closed_date": None if finding.closed_date is None else finding.closed_date.isoformat(),
        "age_days": age_days,
        "days_to_close": days_to_close,
        "aging_bucket": bucket,
    }


def trackMunicipalAuditFindingClosure(
    findings: Iterable[Mapping[str, Any]],
    asOf: date | str,
) -> dict[str, Any]:
    """Summarize audit finding closure rates and aging relative to ``asOf``.

    Returns a deterministic summary dictionary as documented in the module
    docstring.  ``asOf`` (a date or ``YYYY-MM-DD`` string) is required.
    Raises :class:`TypeError` or :class:`ValueError` for malformed input.
    """
    as_of = _date(asOf, "asOf")
    if isinstance(findings, (Mapping, str, bytes, bytearray)) or not isinstance(findings, Iterable):
        raise TypeError("findings must be an iterable of mappings")

    parsed: list[_Finding] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(findings):
        finding = _parse_finding(raw, index, as_of)
        if finding.finding_id in seen_ids:
            raise ValueError(f"findings[{index}]: duplicate finding_id {finding.finding_id!r}")
        seen_ids.add(finding.finding_id)
        parsed.append(finding)

    parsed.sort(key=lambda item: (item.department, item.opened_date, item.finding_id))
    rows = [_row(finding, as_of) for finding in parsed]

    status_counts = _empty_counts()
    aging_buckets = {label: 0 for label in AGING_BUCKETS}
    department_counts: dict[str, dict[str, int]] = {}
    for row in rows:
        status_counts[row["status"]] += 1
        department_counts.setdefault(row["department"], _empty_counts())[row["status"]] += 1
        if row["aging_bucket"] is not None:
            aging_buckets[row["aging_bucket"]] += 1

    close_days = [row["days_to_close"] for row in rows if row["days_to_close"] is not None]
    unresolved_ages = [row["age_days"] for row in rows if row["days_to_close"] is None]
    closed_key = AuditFindingStatus.CLOSED.value

    by_department: dict[str, dict[str, Any]] = {}
    for department in sorted(department_counts):
        counts = department_counts[department]
        total = sum(counts.values())
        by_department[department] = {
            "finding_count": total,
            "status_counts": counts,
            "closure_rate": _closure_rate(counts[closed_key], total),
        }

    return {
        "as_of": as_of.isoformat(),
        "finding_count": len(rows),
        "status_counts": status_counts,
        "closure_rate": _closure_rate(status_counts[closed_key], len(rows)),
        "average_days_to_close": round(sum(close_days) / len(close_days), 2) if close_days else None,
        "oldest_unresolved_days": max(unresolved_ages) if unresolved_ages else None,
        "aging_buckets": aging_buckets,
        "by_department": by_department,
        "findings": rows,
    }
