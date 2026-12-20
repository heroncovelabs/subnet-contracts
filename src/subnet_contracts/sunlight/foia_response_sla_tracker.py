"""Track FOIA request response timelines against statutory SLAs.

The public entry points are :class:`FoiaSlaRecord` and
:func:`trackFoiaResponseSla`.  Given an explicit ``asOf`` date, the tracker
computes each request's statutory response due date and classifies it as one
of:

``"on_time"``
    Answered on or before the due date, or still open with more than the
    at-risk threshold of business days remaining.
``"at_risk"``
    Still open, not yet past the due date, with at most the at-risk threshold
    of business days remaining.
``"breached"``
    Answered after the due date, or still open after the due date.

The wall clock is never read, so a given input and ``asOf`` always yield the
same records.

Statutory clock
---------------
The response period is counted in business days (Monday to Friday, excluding
any dates listed in the request's ``holidays``).  The day of receipt is never
counted: the due date is the ``sla_business_days + extension_business_days``
th business day after ``received_date``.  The default period is the federal
FOIA baseline of 20 working days (5 U.S.C. s. 552(a)(6)(A)(i)); a recorded
unusual-circumstances extension (5 U.S.C. s. 552(a)(6)(B)(i)) is given as
``extension_business_days``.

Records
-------
``requests`` is an iterable (not a mapping, string or bytes) of mappings.
Each request has:

``request_id``
    Non-empty string, unique across the input.
``received_date``
    Required :class:`datetime.date` or ``YYYY-MM-DD`` string, on or before
    ``asOf``.
``responded_date``
    Optional date of the final response, on or after ``received_date`` and on
    or before ``asOf``.  Omitted or ``None`` while the request is open.
``agency``
    Optional non-empty string naming the responding agency.
``sla_business_days``
    Optional positive integer statutory period (default
    :data:`DEFAULT_SLA_BUSINESS_DAYS`).
``extension_business_days``
    Optional non-negative integer extension (default ``0``).
``at_risk_business_days``
    Optional non-negative integer at-risk threshold (default
    :data:`DEFAULT_AT_RISK_BUSINESS_DAYS`).
``holidays``
    Optional iterable of dates that are not business days.

Validation
----------
Malformed input raises :class:`TypeError` for a wrong container or value type
and :class:`ValueError` for a missing field, blank text, invalid date, out of
range integer, inconsistent dates or duplicate ``request_id``.  Inputs are
never mutated.  Only the Python standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

__all__ = [
    "DEFAULT_AT_RISK_BUSINESS_DAYS",
    "DEFAULT_SLA_BUSINESS_DAYS",
    "SLA_STATUSES",
    "STATUS_AT_RISK",
    "STATUS_BREACHED",
    "STATUS_ON_TIME",
    "FoiaSlaRecord",
    "trackFoiaResponseSla",
]

# 5 U.S.C. s. 552(a)(6)(A)(i): 20 working days.
DEFAULT_SLA_BUSINESS_DAYS = 20
DEFAULT_AT_RISK_BUSINESS_DAYS = 5

STATUS_ON_TIME = "on_time"
STATUS_AT_RISK = "at_risk"
STATUS_BREACHED = "breached"
SLA_STATUSES: tuple[str, ...] = (STATUS_ON_TIME, STATUS_AT_RISK, STATUS_BREACHED)


@dataclass(frozen=True)
class FoiaSlaRecord:
    """SLA evaluation of one FOIA request as of the tracker's ``asOf`` date.

    ``business_days_elapsed`` counts business days after receipt up to the
    response date (or ``asOf`` while open).  ``business_days_remaining`` is
    the allowed period minus the elapsed days and is negative once more
    business days have elapsed than allowed.  ``days_overdue`` is the number
    of calendar days past the due date (``0`` unless breached).
    """

    request_id: str
    agency: str | None
    received_date: date
    due_date: date
    responded_date: date | None
    allowed_business_days: int
    business_days_elapsed: int
    business_days_remaining: int
    days_overdue: int
    status: str

    @property
    def responded(self) -> bool:
        """``True`` when a final response date is recorded."""
        return self.responded_date is not None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary view of the record."""
        return {
            "request_id": self.request_id,
            "agency": self.agency,
            "received_date": self.received_date.isoformat(),
            "due_date": self.due_date.isoformat(),
            "responded_date": None if self.responded_date is None else self.responded_date.isoformat(),
            "responded": self.responded,
            "allowed_business_days": self.allowed_business_days,
            "business_days_elapsed": self.business_days_elapsed,
            "business_days_remaining": self.business_days_remaining,
            "days_overdue": self.days_overdue,
            "status": self.status,
        }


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


def _int(value: Any, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{label} must be >= {minimum}, got {value}")
    return value


def _holidays(value: Any, label: str) -> frozenset[date]:
    if value is None:
        return frozenset()
    if isinstance(value, (Mapping, str, bytes, bytearray)) or not isinstance(value, Iterable):
        raise TypeError(f"{label} must be an iterable of dates")
    return frozenset(_date(item, f"{label}[{index}]") for index, item in enumerate(value))


def _is_business_day(day: date, holidays: frozenset[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def _add_business_days(start: date, days: int, holidays: frozenset[date]) -> date:
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if _is_business_day(current, holidays):
            remaining -= 1
    return current


def _business_days_after(start: date, end: date, holidays: frozenset[date]) -> int:
    """Business days in the half-open range ``(start, end]``."""
    return sum(
        1
        for offset in range(1, (end - start).days + 1)
        if _is_business_day(start + timedelta(days=offset), holidays)
    )


def _evaluate(raw: Any, index: int, as_of: date) -> FoiaSlaRecord:
    label = f"requests[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping")
    for key in ("request_id", "received_date"):
        if key not in raw:
            raise ValueError(f"{label} is missing {key!r}")

    request_id = _text(raw["request_id"], f"{label}.request_id")
    agency_value = raw.get("agency")
    agency = None if agency_value is None else _text(agency_value, f"{label}.agency")
    received = _date(raw["received_date"], f"{label}.received_date")
    responded_value = raw.get("responded_date")
    responded = None if responded_value is None else _date(responded_value, f"{label}.responded_date")
    sla_days = _int(raw.get("sla_business_days", DEFAULT_SLA_BUSINESS_DAYS), f"{label}.sla_business_days", 1)
    extension_days = _int(raw.get("extension_business_days", 0), f"{label}.extension_business_days", 0)
    at_risk_days = _int(
        raw.get("at_risk_business_days", DEFAULT_AT_RISK_BUSINESS_DAYS), f"{label}.at_risk_business_days", 0
    )
    holidays = _holidays(raw.get("holidays"), f"{label}.holidays")

    if received > as_of:
        raise ValueError(f"{label}.received_date is later than asOf")
    if responded is not None:
        if responded < received:
            raise ValueError(f"{label}.responded_date is earlier than received_date")
        if responded > as_of:
            raise ValueError(f"{label}.responded_date is later than asOf")

    allowed = sla_days + extension_days
    due = _add_business_days(received, allowed, holidays)
    end = as_of if responded is None else responded
    elapsed = _business_days_after(received, end, holidays)
    remaining = allowed - elapsed

    if end > due:
        status = STATUS_BREACHED
    elif responded is None and remaining <= at_risk_days:
        status = STATUS_AT_RISK
    else:
        status = STATUS_ON_TIME

    return FoiaSlaRecord(
        request_id=request_id,
        agency=agency,
        received_date=received,
        due_date=due,
        responded_date=responded,
        allowed_business_days=allowed,
        business_days_elapsed=elapsed,
        business_days_remaining=remaining,
        days_overdue=max((end - due).days, 0),
        status=status,
    )


def trackFoiaResponseSla(requests: Iterable[Mapping[str, Any]], asOf: Any) -> list[FoiaSlaRecord]:
    """Evaluate FOIA requests against their statutory response SLA at ``asOf``.

    ``asOf`` (a date or ``YYYY-MM-DD`` string) is required.  Returns one
    :class:`FoiaSlaRecord` per request, sorted by ``(due_date, request_id)``.
    Raises :class:`TypeError` or :class:`ValueError` for malformed input as
    described in the module docstring.
    """
    as_of = _date(asOf, "asOf")
    if isinstance(requests, (Mapping, str, bytes, bytearray)) or not isinstance(requests, Iterable):
        raise TypeError("requests must be an iterable of mappings")

    records: list[FoiaSlaRecord] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(requests):
        record = _evaluate(raw, index, as_of)
        if record.request_id in seen_ids:
            raise ValueError(f"requests[{index}]: duplicate request_id {record.request_id!r}")
        seen_ids.add(record.request_id)
        records.append(record)

    records.sort(key=lambda record: (record.due_date, record.request_id))
    return records
