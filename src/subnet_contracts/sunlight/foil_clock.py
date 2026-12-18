"""Deterministic statutory response deadlines for public-records requests.

The public entry points are :func:`compute_records_deadline` and
:func:`evaluate_records_timeliness`.  They compute the dates by which a
custodian must answer a records request under the statute of a supported
jurisdiction, and compare recorded response dates against them.  Only the
recorded dates are measured; no judgement about the agency, the request or the
requester is made.

Jurisdictions
-------------
``NY_FOIL``
    N.Y. Pub. Off. Law s. 89(3)(a): grant, deny or acknowledge within 5
    business days of receipt.
``SC_FOIA``
    S.C. Code s. 30-4-30(C): determination within 10 business days of
    receipt, or 20 business days for records more than 24 months old.
``FL_SUNSHINE``
    Fla. Stat. s. 119.07(1)(c): prompt acknowledgment and good-faith response;
    the statute sets no fixed number of days, so no deadline is computed.
``WY_PRA``
    Wyo. Stat. s. 16-4-202(d): acknowledge within 7 business days and respond
    within 30 calendar days of receipt.
``FEDERAL_FOIA``
    5 U.S.C. s. 552(a)(6)(A)(i) and (B)(i): determination within 20 working
    days of receipt, extended by 10 working days in unusual circumstances.

Counting
--------
The day of receipt is never counted.  A business-day period ends on the Nth
day after receipt that is neither a Saturday, a Sunday nor a holiday of the
jurisdiction's calendar.  A calendar-day period ends N days after receipt; if
that day is not a business day the deadline moves to the next business day.
Holidays falling on a Sunday are observed on the following Monday; the federal
calendar also observes Saturday holidays on the preceding Friday.  Callers may
add one-off closures (for example a proclaimed office closure) through
``extra_holidays``.

Dates may be :class:`datetime.date` values or ``YYYY-MM-DD`` strings and are
reported as ``YYYY-MM-DD`` strings.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Callable, Iterable

__all__ = ["compute_records_deadline", "evaluate_records_timeliness"]

STATUS_TIMELY = "timely"
STATUS_LATE = "late"
STATUS_PENDING = "pending"
STATUS_OVERDUE = "overdue"
STATUS_NO_DEADLINE = "no_statutory_deadline"

_MON, _TUE, _THU = 0, 1, 3


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    next_month = date(year + month // 12, month % 12 + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _fixed(month: int, day: int, since: int = 1) -> Callable[[int], date | None]:
    return lambda year: date(year, month, day) if year >= since else None


def _nth(month: int, weekday: int, n: int) -> Callable[[int], date]:
    return lambda year: _nth_weekday(year, month, weekday, n)


def _last(month: int, weekday: int) -> Callable[[int], date]:
    return lambda year: _last_weekday(year, month, weekday)


def _day_after_thanksgiving(year: int) -> date:
    return _nth_weekday(year, 11, _THU, 4) + timedelta(days=1)


def _general_election_day(year: int) -> date:
    # First Tuesday after the first Monday in November.
    second = date(year, 11, 2)
    return second + timedelta(days=(_TUE - second.weekday()) % 7)


_NEW_YEAR = ("New Year's Day", _fixed(1, 1))
_MLK = ("Martin Luther King Jr. Day", _nth(1, _MON, 3))
_WASHINGTON = ("Washington's Birthday", _nth(2, _MON, 3))
_MEMORIAL = ("Memorial Day", _last(5, _MON))
_INDEPENDENCE = ("Independence Day", _fixed(7, 4))
_LABOR = ("Labor Day", _nth(9, _MON, 1))
_COLUMBUS = ("Columbus Day", _nth(10, _MON, 2))
_VETERANS = ("Veterans Day", _fixed(11, 11))
_THANKSGIVING = ("Thanksgiving Day", _nth(11, _THU, 4))
_CHRISTMAS = ("Christmas Day", _fixed(12, 25))

# Each calendar: (holiday rules, observe Saturday holidays on Friday).
_CALENDARS: dict[str, tuple[tuple[tuple[str, Callable[[int], date | None]], ...], bool]] = {
    # 5 U.S.C. s. 6103.
    "federal": (
        (
            _NEW_YEAR, _MLK, _WASHINGTON, _MEMORIAL,
            ("Juneteenth National Independence Day", _fixed(6, 19, since=2021)),
            _INDEPENDENCE, _LABOR, _COLUMBUS, _VETERANS, _THANKSGIVING, _CHRISTMAS,
        ),
        True,
    ),
    # N.Y. Gen. Constr. Law s. 24.
    "new_york": (
        (
            _NEW_YEAR, _MLK,
            ("Lincoln's Birthday", _fixed(2, 12)),
            _WASHINGTON, _MEMORIAL,
            ("Juneteenth", _fixed(6, 19, since=2020)),
            _INDEPENDENCE, _LABOR, _COLUMBUS,
            ("General Election Day", _general_election_day),
            _VETERANS, _THANKSGIVING, _CHRISTMAS,
        ),
        False,
    ),
    # S.C. Code s. 53-5-10.
    "south_carolina": (
        (
            _NEW_YEAR, _MLK, _WASHINGTON,
            ("Confederate Memorial Day", _fixed(5, 10)),
            _MEMORIAL, _INDEPENDENCE, _LABOR, _VETERANS, _THANKSGIVING,
            ("Day after Thanksgiving", _day_after_thanksgiving),
            ("Christmas Eve", _fixed(12, 24)),
            _CHRISTMAS,
            ("Day after Christmas", _fixed(12, 26)),
        ),
        False,
    ),
    # Wyo. Stat. s. 8-4-101.
    "wyoming": (
        (
            _NEW_YEAR,
            ("Martin Luther King Jr./Wyoming Equality Day", _nth(1, _MON, 3)),
            ("Presidents' Day", _nth(2, _MON, 3)),
            _MEMORIAL, _INDEPENDENCE, _LABOR, _VETERANS, _THANKSGIVING, _CHRISTMAS,
        ),
        False,
    ),
}

# Each milestone: (name, number of days, "business" or "calendar").
_JURISDICTIONS: dict[str, dict[str, Any]] = {
    "NY_FOIL": {
        "law": "New York Freedom of Information Law",
        "citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "calendar": "new_york",
        "milestones": (("respond_or_acknowledge", 5, "business"),),
    },
    "SC_FOIA": {
        "law": "South Carolina Freedom of Information Act",
        "citation": "S.C. Code s. 30-4-30(C)",
        "calendar": "south_carolina",
        "milestones": (("determination", 10, "business"),),
    },
    "FL_SUNSHINE": {
        "law": "Florida Public Records Law (Sunshine Law)",
        "citation": "Fla. Stat. s. 119.07(1)(c)",
        "calendar": None,
        "milestones": (),
        "standard": "prompt acknowledgment and good-faith response; no fixed statutory period",
    },
    "WY_PRA": {
        "law": "Wyoming Public Records Act",
        "citation": "Wyo. Stat. s. 16-4-202(d)",
        "calendar": "wyoming",
        "milestones": (("acknowledge", 7, "business"), ("respond", 30, "calendar")),
    },
    "FEDERAL_FOIA": {
        "law": "Freedom of Information Act",
        "citation": "5 U.S.C. s. 552(a)(6)",
        "calendar": "federal",
        "milestones": (("determination", 20, "business"),),
    },
}

_SC_AGED_RECORDS_DAYS = 20
_FOIA_UNUSUAL_EXTENSION_DAYS = 10


@lru_cache(maxsize=None)
def _holidays_for_year(calendar: str, year: int) -> tuple[tuple[date, str], ...]:
    """Observed holidays of ``calendar`` that fall in ``year``."""
    rules, observe_saturday = _CALENDARS[calendar]
    observed = []
    for source_year in (year - 1, year, year + 1):
        for name, rule in rules:
            actual = rule(source_year)
            if actual is None:
                continue
            if actual.weekday() == 6:
                actual += timedelta(days=1)
            elif actual.weekday() == 5 and observe_saturday:
                actual -= timedelta(days=1)
            if actual.year == year:
                observed.append((actual, name))
    return tuple(sorted(observed))


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        raise ValueError(f"{label}: must be a date, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label}: must be a YYYY-MM-DD date")


def _jurisdiction(code: Any) -> tuple[str, dict[str, Any]]:
    key = code.strip().upper() if isinstance(code, str) else None
    if key not in _JURISDICTIONS:
        raise ValueError(f"jurisdiction: unknown jurisdiction {code!r}")
    return key, _JURISDICTIONS[key]


class _BusinessCalendar:
    def __init__(self, calendar: str, extra_holidays: Iterable[Any]) -> None:
        if isinstance(extra_holidays, (str, date)):
            raise ValueError("extra_holidays: must be an iterable of dates")
        self._calendar = calendar
        self._extra = {_parse_date(day, "extra_holidays") for day in extra_holidays}

    def holiday_name(self, day: date) -> str | None:
        for observed, name in _holidays_for_year(self._calendar, day.year):
            if observed == day:
                return name
        return "Additional closure" if day in self._extra else None

    def is_business_day(self, day: date) -> bool:
        return day.weekday() < 5 and self.holiday_name(day) is None

    def add_business_days(self, start: date, days: int) -> date:
        current = start
        while days > 0:
            current += timedelta(days=1)
            if self.is_business_day(current):
                days -= 1
        return current

    def add_calendar_days(self, start: date, days: int) -> date:
        current = start + timedelta(days=days)
        while not self.is_business_day(current):
            current += timedelta(days=1)
        return current

    def holidays_between(self, start: date, end: date) -> list[dict[str, str]]:
        """Weekday holidays strictly after ``start`` and up to ``end``."""
        found = []
        current = start + timedelta(days=1)
        while current <= end:
            name = self.holiday_name(current)
            if name is not None and current.weekday() < 5:
                found.append({"date": current.isoformat(), "name": name})
            current += timedelta(days=1)
        return found


def compute_records_deadline(
    jurisdiction: str,
    received_on: date | str,
    *,
    records_older_than_24_months: bool = False,
    unusual_circumstances: bool = False,
    extra_holidays: Iterable[date | str] = (),
) -> dict[str, Any]:
    """Compute the statutory response deadlines for a records request.

    ``records_older_than_24_months`` applies only to ``SC_FOIA`` and
    ``unusual_circumstances`` only to ``FEDERAL_FOIA``; setting either for
    another jurisdiction raises :class:`ValueError`.  The result lists one
    entry per statutory milestone, in statutory order, plus the weekday
    holidays skipped while counting.  ``FL_SUNSHINE`` has no milestones.
    """
    key, spec = _jurisdiction(jurisdiction)
    received = _parse_date(received_on, "received_on")
    if records_older_than_24_months and key != "SC_FOIA":
        raise ValueError("records_older_than_24_months: applies only to SC_FOIA")
    if unusual_circumstances and key != "FEDERAL_FOIA":
        raise ValueError("unusual_circumstances: applies only to FEDERAL_FOIA")

    milestones = []
    holidays: list[dict[str, str]] = []
    if spec["calendar"] is not None:
        calendar = _BusinessCalendar(spec["calendar"], extra_holidays)
        for name, days, day_type in spec["milestones"]:
            if records_older_than_24_months:
                days = _SC_AGED_RECORDS_DAYS
            if unusual_circumstances:
                days += _FOIA_UNUSUAL_EXTENSION_DAYS
            if day_type == "business":
                due = calendar.add_business_days(received, days)
            else:
                due = calendar.add_calendar_days(received, days)
            milestones.append(
                {"milestone": name, "days": days, "day_type": day_type, "due_on": due.isoformat()}
            )
        last_due = max(date.fromisoformat(item["due_on"]) for item in milestones)
        holidays = calendar.holidays_between(received, last_due)

    return {
        "jurisdiction": key,
        "law": spec["law"],
        "citation": spec["citation"],
        "received_on": received.isoformat(),
        "has_statutory_deadline": bool(milestones),
        "standard": spec.get("standard"),
        "deadlines": milestones,
        "holidays_skipped": holidays,
    }


def evaluate_records_timeliness(
    jurisdiction: str,
    received_on: date | str,
    *,
    responded_on: date | str | None = None,
    as_of: date | str | None = None,
    milestone: str | None = None,
    records_older_than_24_months: bool = False,
    unusual_circumstances: bool = False,
    extra_holidays: Iterable[date | str] = (),
) -> dict[str, Any]:
    """Classify a response (or its absence) against a statutory deadline.

    ``milestone`` selects which deadline to measure; by default the last
    statutory milestone is used.  When ``responded_on`` is given the status is
    ``"timely"`` (on or before the due date) or ``"late"``.  Otherwise
    ``as_of`` is required and the status is ``"pending"`` (on or before the
    due date) or ``"overdue"``.  ``FL_SUNSHINE`` always yields
    ``"no_statutory_deadline"`` with the elapsed days still reported.
    ``days_past_due`` counts calendar days after the due date (0 when not
    past due).
    """
    deadline = compute_records_deadline(
        jurisdiction,
        received_on,
        records_older_than_24_months=records_older_than_24_months,
        unusual_circumstances=unusual_circumstances,
        extra_holidays=extra_holidays,
    )
    received = date.fromisoformat(deadline["received_on"])
    if responded_on is not None:
        measured = _parse_date(responded_on, "responded_on")
        label = "responded_on"
    elif as_of is not None:
        measured = _parse_date(as_of, "as_of")
        label = "as_of"
    else:
        raise ValueError("as_of: required when responded_on is not given")
    if measured < received:
        raise ValueError(f"{label}: must not be before received_on")

    selected = None
    if deadline["has_statutory_deadline"]:
        by_name = {item["milestone"]: item for item in deadline["deadlines"]}
        if milestone is None:
            selected = deadline["deadlines"][-1]
        elif milestone in by_name:
            selected = by_name[milestone]
        else:
            raise ValueError(
                f"milestone: {milestone!r} is not one of {sorted(by_name)} for {deadline['jurisdiction']}"
            )
    elif milestone is not None:
        raise ValueError(f"milestone: {deadline['jurisdiction']} has no statutory milestones")

    days_past_due = 0
    if selected is None:
        status = STATUS_NO_DEADLINE
    else:
        due = date.fromisoformat(selected["due_on"])
        days_past_due = max((measured - due).days, 0)
        if responded_on is not None:
            status = STATUS_LATE if days_past_due else STATUS_TIMELY
        else:
            status = STATUS_OVERDUE if days_past_due else STATUS_PENDING

    return {
        "jurisdiction": deadline["jurisdiction"],
        "citation": deadline["citation"],
        "received_on": deadline["received_on"],
        "responded_on": measured.isoformat() if responded_on is not None else None,
        "as_of": measured.isoformat() if responded_on is None else None,
        "milestone": None if selected is None else selected["milestone"],
        "due_on": None if selected is None else selected["due_on"],
        "status": status,
        "elapsed_calendar_days": (measured - received).days,
        "days_past_due": days_past_due,
    }
