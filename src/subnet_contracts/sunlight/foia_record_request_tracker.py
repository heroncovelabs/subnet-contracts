"""Statutory response clocks for a batch of public-records requests.

The public entry point is :func:`evaluate_foia_deadlines`.  Each
:class:`PublicRecordRequest` names a regime, the date the request was received
and, when they happened, the dates the agency acknowledged it and made its
determination.  For every statutory clock of the regime the due date is
computed and compared with the recorded response or, while no response is
recorded, with ``today_iso``.  Only recorded dates are measured; no judgement
about the agency, the request or the requester is made.

Regimes
-------
``NY_FOIL``
    N.Y. Pub. Off. Law s. 89(3)(a): acknowledgment within 5 business days of
    receipt, and a grant or denial within 20 business days of the
    acknowledgment.  The determination clock is counted from the recorded
    acknowledgment, or from the acknowledgment due date while none is recorded.
``FEDERAL_FOIA``
    5 U.S.C. s. 552(a)(6)(A)(i): determination within 20 business days of
    receipt.

Counting
--------
The start day is never counted.  A period of N business days ends on the Nth
following day that is neither a Saturday, a Sunday nor one of the configured
``holidays``.  No holiday calendar is built in; callers pass the closures that
apply to the agency.  All dates are ``YYYY-MM-DD`` strings.

Clock statuses
--------------
``met``      response recorded on or before the due date.
``late``     response recorded after the due date.
``open``     no response recorded and ``today_iso`` is on or before the due date.
``overdue``  no response recorded and ``today_iso`` is after the due date.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

__all__ = ["PublicRecordRequest", "evaluate_foia_deadlines"]

STATUS_MET = "met"
STATUS_LATE = "late"
STATUS_OPEN = "open"
STATUS_OVERDUE = "overdue"

CLOCK_ACKNOWLEDGMENT = "acknowledgment"
CLOCK_DETERMINATION = "determination"

# Each clock: (name, business days, request field holding the response date).
_REGIMES: dict[str, dict[str, Any]] = {
    "NY_FOIL": {
        "citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "clocks": (
            (CLOCK_ACKNOWLEDGMENT, 5, "acknowledged_iso"),
            (CLOCK_DETERMINATION, 20, "determined_iso"),
        ),
    },
    "FEDERAL_FOIA": {
        "citation": "5 U.S.C. s. 552(a)(6)(A)(i)",
        "clocks": ((CLOCK_DETERMINATION, 20, "determined_iso"),),
    },
}


@dataclass(frozen=True)
class PublicRecordRequest:
    """A records request and the response dates recorded for it."""

    request_id: str
    regime: str
    received_iso: str
    acknowledged_iso: str | None = None
    determined_iso: str | None = None


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label}: must be a YYYY-MM-DD date string, got {value!r}")


def _is_business_day(day: date, holidays: frozenset[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def _add_business_days(start: date, days: int, holidays: frozenset[date]) -> date:
    current = start
    while days > 0:
        current += timedelta(days=1)
        if _is_business_day(current, holidays):
            days -= 1
    return current


def _business_days_after(start: date, end: date, holidays: frozenset[date]) -> int:
    """Business days strictly after ``start`` and up to ``end`` (0 if none)."""
    count = 0
    current = start + timedelta(days=1)
    while current <= end:
        if _is_business_day(current, holidays):
            count += 1
        current += timedelta(days=1)
    return count


def _evaluate_request(
    request: PublicRecordRequest, today: date, holidays: frozenset[date]
) -> dict[str, Any]:
    if not isinstance(request, PublicRecordRequest):
        raise ValueError("requests: every item must be a PublicRecordRequest")
    label = f"request {request.request_id!r}"
    regime = request.regime.strip().upper() if isinstance(request.regime, str) else None
    if regime not in _REGIMES:
        raise ValueError(f"{label}: unknown regime {request.regime!r}")
    received = _parse_date(request.received_iso, f"{label} received_iso")
    if received > today:
        raise ValueError(f"{label}: received_iso must not be after today_iso")

    clocks = []
    start = received
    for name, days, field in _REGIMES[regime]["clocks"]:
        raw = getattr(request, field)
        responded = None if raw is None else _parse_date(raw, f"{label} {field}")
        if responded is not None and not received <= responded <= today:
            raise ValueError(f"{label}: {field} must fall between received_iso and today_iso")
        due = _add_business_days(start, days, holidays)
        measured = today if responded is None else responded
        business_days_past_due = _business_days_after(due, measured, holidays)
        if responded is None:
            status = STATUS_OVERDUE if measured > due else STATUS_OPEN
        else:
            status = STATUS_LATE if measured > due else STATUS_MET
        clocks.append(
            {
                "clock": name,
                "business_days": days,
                "starts_from": start.isoformat(),
                "due_iso": due.isoformat(),
                "responded_iso": None if responded is None else responded.isoformat(),
                "status": status,
                "business_days_past_due": business_days_past_due,
            }
        )
        # A later clock runs from the earlier response, or its due date if none.
        start = due if responded is None else responded

    return {
        "request_id": request.request_id,
        "regime": regime,
        "citation": _REGIMES[regime]["citation"],
        "received_iso": received.isoformat(),
        "clocks": clocks,
        "overdue": any(clock["status"] == STATUS_OVERDUE for clock in clocks),
    }


def evaluate_foia_deadlines(
    requests: Iterable[PublicRecordRequest],
    *,
    today_iso: str,
    holidays: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Compute due dates and statuses for every statutory clock of ``requests``.

    Requests are reported in input order.  ``overdue_count`` is the number of
    requests with at least one ``overdue`` clock and ``overdue_by_clock`` counts
    overdue clocks by name.  Raises :class:`ValueError` for malformed dates,
    unknown regimes, duplicate request ids, receipts after ``today_iso`` and
    responses outside the period from receipt to ``today_iso``.
    """
    today = _parse_date(today_iso, "today_iso")
    if isinstance(holidays, str):
        raise ValueError("holidays: must be an iterable of YYYY-MM-DD strings")
    closed = frozenset(_parse_date(day, "holidays") for day in holidays or ())

    results = []
    seen: set[str] = set()
    for request in requests:
        result = _evaluate_request(request, today, closed)
        if result["request_id"] in seen:
            raise ValueError(f"request {result['request_id']!r}: duplicate request_id")
        seen.add(result["request_id"])
        results.append(result)

    overdue_by_clock = {CLOCK_ACKNOWLEDGMENT: 0, CLOCK_DETERMINATION: 0}
    for result in results:
        for clock in result["clocks"]:
            if clock["status"] == STATUS_OVERDUE:
                overdue_by_clock[clock["clock"]] += 1
    return {
        "today_iso": today.isoformat(),
        "requests": results,
        "overdue_count": sum(1 for result in results if result["overdue"]),
        "overdue_by_clock": overdue_by_clock,
    }
