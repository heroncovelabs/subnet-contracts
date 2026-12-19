"""Deterministic FOIA response-deadline tracking for a batch of requests.

The public entry point is :func:`track_foia_deadlines`.  Each request is a
:class:`FoiaDeadline` (or a mapping with the same keys) naming a receipt
date and, optionally, the date on which the agency gave a permissible
extension notice.  For every request the statutory response deadline is
computed by counting business days from the receipt date, the effect of a
permissible extension notice is applied, and the request is classified
against an injected ``as_of`` date.

Statutory clock
---------------
5 U.S.C. s. 552(a)(6)(A)(i) sets the baseline response period at 20 working
days after receipt.  "Working day" here means a day that is neither a Saturday,
a Sunday nor a federal holiday (5 U.S.C. s. 6103).  The day of receipt is never
counted: the period ends on the 20th following working day.

Permissible extension notice
----------------------------
5 U.S.C. s. 552(a)(6)(B)(i) allows the agency to extend the period when it
notifies the requester of unusual circumstances.  The single permitted
extension adds 10 working days to the deadline.  An extension notice is
recognised only when it is recorded (``extension_notice``) and is given no
later than the unextended deadline; a notice given after the deadline has
passed is not permissible and does not move the deadline.  A notice dated
before receipt raises :class:`ValueError`, as does any malformed date.

Status
------
``"overdue"``   ``as_of`` is after the effective deadline.
``"due"``       ``as_of`` is on the effective deadline.
``"pending"``   ``as_of`` is before the effective deadline.

The status table
----------------
:func:`track_foia_deadlines` returns a :class:`FoiaStatusTable` holding the
evaluated :class:`FoiaDeadline` records sorted by effective deadline (soonest
first), then by request id, together with a rendered plain-text table.  The
``rendered`` attribute of the result is that table.

Counting and validation
-----------------------
All dates may be :class:`datetime.date` values or ``YYYY-MM-DD`` strings and
are reported as ``YYYY-MM-DD`` strings.  Federal holidays are computed per
year; a holiday that falls on a Sunday is observed the following Monday and
one that falls on a Saturday is observed the preceding Friday, attributed to
the year in which it is observed.  Request ids must be unique; duplicate ids
and malformed dates raise :class:`ValueError`.

Only the Python standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Iterator

__all__ = [
    "STATUTORY_RESPONSE_DAYS",
    "EXTENSION_DAYS",
    "STATUS_PENDING",
    "STATUS_DUE",
    "STATUS_OVERDUE",
    "FoiaDeadline",
    "FoiaStatusTable",
    "track_foia_deadlines",
]

# 5 U.S.C. s. 552(a)(6)(A)(i): 20 working days.
STATUTORY_RESPONSE_DAYS = 20
# 5 U.S.C. s. 552(a)(6)(B)(i): one 10 working-day extension.
EXTENSION_DAYS = 10

STATUS_PENDING = "pending"
STATUS_DUE = "due"
STATUS_OVERDUE = "overdue"

_MON, _THU = 0, 3
_SAT, _SUN = 5, 6

_TABLE_HEADER = (
    "REQUEST_ID",
    "RECEIVED",
    "DEADLINE",
    "EXTENSION",
    "DAYS_LEFT",
    "STATUS",
)


# --------------------------------------------------------------------------
# Federal holiday calendar (5 U.S.C. s. 6103)
# --------------------------------------------------------------------------


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    next_month = date(year + month // 12, month % 12 + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _fixed(year: int, month: int, day: int) -> date:
    return date(year, month, day)


def _federal_rules(year: int) -> tuple[date, ...]:
    """Unobserved federal holidays falling in ``year``."""
    return (
        _fixed(year, 1, 1),  # New Year's Day
        _nth_weekday(year, 1, _MON, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, _MON, 3),  # Washington's Birthday
        _last_weekday(year, 5, _MON),  # Memorial Day
        _fixed(year, 6, 19),  # Juneteenth National Independence Day
        _fixed(year, 7, 4),  # Independence Day
        _nth_weekday(year, 9, _MON, 1),  # Labor Day
        _nth_weekday(year, 10, _MON, 2),  # Columbus Day
        _fixed(year, 11, 11),  # Veterans Day
        _nth_weekday(year, 11, _THU, 4),  # Thanksgiving Day
        _fixed(year, 12, 25),  # Christmas Day
    )


@lru_cache(maxsize=None)
def _observed_holidays(year: int) -> frozenset[date]:
    """Federal holidays observed in ``year``.

    A holiday on a Sunday is observed the following Monday; on a Saturday it
    is observed the preceding Friday.  An observed day that would fall outside
    ``year`` is not included here (it is attributed to its own year when that
    year's rule generates it).
    """
    observed: set[date] = set()
    for candidate_year in (year - 1, year, year + 1):
        for actual in _federal_rules(candidate_year):
            weekday = actual.weekday()
            if weekday == _SUN:
                observed_day = actual + timedelta(days=1)
            elif weekday == _SAT:
                observed_day = actual - timedelta(days=1)
            else:
                observed_day = actual
            if observed_day.year == year:
                observed.add(observed_day)
    return frozenset(observed)


def _is_business_day(day: date) -> bool:
    return day.weekday() < 5 and day not in _observed_holidays(day.year)


def _add_business_days(start: date, days: int) -> date:
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if _is_business_day(current):
            remaining -= 1
    return current


# --------------------------------------------------------------------------
# Date parsing and normalisation
# --------------------------------------------------------------------------


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        raise ValueError(f"{label}: must be a date, not a datetime, got {value!r}")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label}: must be a YYYY-MM-DD date string, got {value!r}")


def _optional_date(value: Any, label: str) -> date | None:
    if value is None:
        return None
    return _parse_date(value, label)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string, got {value!r}")
    return " ".join(value.split())


@dataclass(frozen=True)
class FoiaDeadline:
    """One FOIA request and the response deadline derived from its receipt.

    ``received`` is the date the agency received the request (a
    :class:`datetime.date` or ``YYYY-MM-DD`` string).  ``request_id``
    identifies the request and must be non-empty and unique within a batch.
    ``extension_notice`` is the optional date the agency gave an extension
    notice; it must not be before ``received``.  A notice on or before the
    unextended deadline is permissible and adds 10 working days; a later
    notice is recorded but leaves the deadline unchanged.
    """

    request_id: str
    received: date
    extension_notice: date | None = None

    def __post_init__(self) -> None:
        request_id = _text(self.request_id, "request_id")
        received = _parse_date(self.received, "received")
        notice = _optional_date(self.extension_notice, "extension_notice")
        if notice is not None and notice < received:
            raise ValueError("extension_notice: must not be before received")
        object.__setattr__(self, "request_id", request_id)
        object.__setattr__(self, "received", received)
        object.__setattr__(self, "extension_notice", notice)

    @property
    def unextended_deadline(self) -> date:
        """The baseline deadline, 20 working days after receipt."""
        return _add_business_days(self.received, STATUTORY_RESPONSE_DAYS)

    @property
    def effective_deadline(self) -> date:
        """The deadline after any permissible extension notice."""
        if self.extension_permitted:
            return _add_business_days(self.received, STATUTORY_RESPONSE_DAYS + EXTENSION_DAYS)
        return self.unextended_deadline

    @property
    def extension_permitted(self) -> bool:
        """Whether the recorded extension notice is permissible."""
        notice = self.extension_notice
        return notice is not None and notice <= self.unextended_deadline

    def status(self, as_of: date | str) -> str:
        """Classify the request against ``as_of`` (a date or ISO string)."""
        deadline = self.effective_deadline
        moment = _parse_date(as_of, "as_of")
        if moment > deadline:
            return STATUS_OVERDUE
        if moment == deadline:
            return STATUS_DUE
        return STATUS_PENDING


@dataclass(frozen=True)
class FoiaStatusTable:
    """The sorted status table produced by :func:`track_foia_deadlines`.

    ``deadlines`` are the evaluated :class:`FoiaDeadline` records, sorted by
    effective deadline then request id.  ``rendered`` is the plain-text table,
    and ``rows`` the per-request rows (same order) that back it.  Iterating
    the table yields its ``rows``.
    """

    as_of: date
    deadlines: tuple[FoiaDeadline, ...]
    rows: tuple[dict[str, Any], ...]

    @property
    def rendered(self) -> str:
        """The status table rendered as plain text, sorted rows first."""
        return _render_table(self.rows)

    @property
    def table(self) -> str:
        """Alias for :attr:`rendered`."""
        return self.rendered

    def __str__(self) -> str:
        return self.rendered

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, Any]:
        return self.rows[index]

    @property
    def overdue_count(self) -> int:
        return sum(1 for row in self.rows if row["status"] == STATUS_OVERDUE)

    def to_dict(self) -> dict[str, Any]:
        """Return the table as a JSON-compatible dictionary."""
        return {
            "as_of": self.as_of.isoformat(),
            "overdue_count": self.overdue_count,
            "rows": [dict(row) for row in self.rows],
            "table": self.rendered,
        }


def _normalize_request(item: Any) -> FoiaDeadline:
    if isinstance(item, FoiaDeadline):
        return item
    if not isinstance(item, Mapping):
        raise ValueError("requests: every item must be a FoiaDeadline or mapping")
    unknown = set(item) - {"request_id", "received", "extension_notice"}
    if unknown:
        raise ValueError(f"requests: unknown keys {sorted(unknown)}")
    if "request_id" not in item:
        raise ValueError("requests: each mapping needs a request_id")
    if "received" not in item:
        raise ValueError("requests: each mapping needs a received date")
    return FoiaDeadline(
        request_id=item["request_id"],
        received=item["received"],
        extension_notice=item.get("extension_notice"),
    )


def _render_table(rows: tuple[dict[str, Any], ...]) -> str:
    lines = [_TABLE_HEADER]
    for row in rows:
        lines.append(
            (
                row["request_id"],
                row["received"],
                row["deadline"],
                row["extension_notice"] or "-",
                str(row["business_days_remaining"]),
                row["status"],
            )
        )
    widths = [max(len(line[column]) for line in lines) for column in range(len(_TABLE_HEADER))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip()
        for line in lines
    )


def _business_days_between(start: date, end: date) -> int:
    """Signed business days from ``start`` to ``end`` (0 when equal)."""
    if end == start:
        return 0
    sign = 1 if end > start else -1
    earlier, later = (start, end) if sign > 0 else (end, start)
    count = 0
    current = earlier
    while current < later:
        current += timedelta(days=1)
        if _is_business_day(current):
            count += 1
    return sign * count


def track_foia_deadlines(
    requests: Iterable[FoiaDeadline | Mapping[str, Any]],
    *,
    as_of: date | str,
) -> FoiaStatusTable:
    """Compute statutory FOIA deadlines and classify each request at ``as_of``.

    Returns a :class:`FoiaStatusTable` whose ``deadlines`` are sorted by
    effective deadline (soonest first) then request id, whose ``rows`` carry
    the per-request fields, and whose ``rendered`` is the plain-text table.

    ``business_days_remaining`` is the number of working days from ``as_of``
    to the effective deadline: positive while it has not passed, ``0`` on the
    deadline itself, and negative once overdue.

    Raises :class:`ValueError` for malformed dates, non-``FoiaDeadline``
    items, unknown mapping keys, an extension notice before receipt and
    duplicate request ids.
    """
    if isinstance(requests, (str, bytes, Mapping)):
        raise ValueError("requests: must be an iterable of FoiaDeadline items")
    today = _parse_date(as_of, "as_of")

    seen: set[str] = set()
    deadlines: list[FoiaDeadline] = []
    for item in requests:
        deadline = _normalize_request(item)
        if deadline.request_id in seen:
            raise ValueError(f"requests: duplicate request_id {deadline.request_id!r}")
        seen.add(deadline.request_id)
        deadlines.append(deadline)

    deadlines.sort(key=lambda entry: (entry.effective_deadline, entry.request_id))

    rows = []
    for deadline in deadlines:
        effective = deadline.effective_deadline
        rows.append(
            {
                "request_id": deadline.request_id,
                "received": deadline.received.isoformat(),
                "deadline": effective.isoformat(),
                "extension_notice": (
                    None
                    if deadline.extension_notice is None
                    else deadline.extension_notice.isoformat()
                ),
                "extension_permitted": deadline.extension_permitted,
                "status": deadline.status(today),
                "business_days_remaining": _business_days_between(today, effective),
            }
        )

    return FoiaStatusTable(
        as_of=today,
        deadlines=tuple(deadlines),
        rows=tuple(rows),
    )
