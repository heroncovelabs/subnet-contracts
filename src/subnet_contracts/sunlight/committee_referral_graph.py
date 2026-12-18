"""Deterministic bill referral timelines across legislative committees (Sunlight on Government).

The public entry point is :func:`build_referral_timeline`.  It reads recorded
committee actions for one or more bills (state or federal), traces the path
each bill took through committees, measures the days it spent in each one and
flags bills that are stalled in committee or were re-referred.  Only recorded
actions and dates are measured; no judgement about a bill, a committee or any
individual is made.

Each event is a :class:`ReferralEvent` (or a mapping with the same keys)::

    {"bill_id": "US-HR-1200",
     "committee": "US House Ways and Means",
     "action": "referred",
     "date": "2026-02-03"}

Committee names are used verbatim as identifiers, so callers should include
the jurisdiction and chamber (for example ``"NY Senate Finance"``) when one
input mixes legislatures.

Actions
-------
``referred``
    The bill enters ``committee``.  Concurrent referrals (one bill held by
    several committees at once) are allowed.
``rereferred``
    Every committee currently holding the bill releases it, and the bill
    enters ``committee``.
``reported`` / ``discharged`` / ``withdrawn``
    ``committee`` releases the bill.  The committee must currently hold it.

Measurement
-----------
A stay lasts ``end - start`` calendar days; a stay with no recorded exit is
open and is measured up to ``as_of``.  A stay is a *re-referral* when it
starts after the bill's first referral date, or when it returns the bill to a
committee that already released it.  A bill is *stalled* when an open stay has
lasted at least ``stall_threshold_days``.

Events are ordered by date; events on the same date keep their input order.
Dates may be :class:`datetime.date` values or ``YYYY-MM-DD`` strings and are
reported as ``YYYY-MM-DD`` strings.  Only the Python standard library is used
and every result is JSON-compatible via ``to_dict()``.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

__all__ = [
    "ReferralEvent",
    "CommitteeStay",
    "BillReferralTimeline",
    "REFERRAL_ACTIONS",
    "EXIT_ACTIONS",
    "DEFAULT_STALL_THRESHOLD_DAYS",
    "build_referral_timeline",
]

DEFAULT_STALL_THRESHOLD_DAYS = 60

_ENTRY_ACTIONS = ("referred", "rereferred")
EXIT_ACTIONS = ("reported", "discharged", "withdrawn")
REFERRAL_ACTIONS = _ENTRY_ACTIONS + EXIT_ACTIONS


@dataclass(frozen=True)
class ReferralEvent:
    """One recorded committee action on a bill."""

    bill_id: str
    committee: str
    action: str
    date: date

    def to_dict(self) -> dict[str, Any]:
        return {
            "bill_id": self.bill_id,
            "committee": self.committee,
            "action": self.action,
            "date": self.date.isoformat(),
        }


@dataclass(frozen=True)
class CommitteeStay:
    """One continuous period during which a committee held a bill.

    ``exit_action`` and ``end`` are ``None`` while the stay is open.
    """

    committee: str
    start: date
    end: date | None
    exit_action: str | None
    days: int
    re_referral: bool

    @property
    def is_open(self) -> bool:
        return self.end is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "committee": self.committee,
            "start": self.start.isoformat(),
            "end": None if self.end is None else self.end.isoformat(),
            "exit_action": self.exit_action,
            "days": self.days,
            "open": self.is_open,
            "re_referral": self.re_referral,
        }


@dataclass(frozen=True)
class BillReferralTimeline:
    """The committee path of one bill and the flags derived from it.

    ``path`` lists committees in referral order (repeats included);
    ``transitions`` pairs each committee with the next one on the path;
    ``days_by_committee`` sums the days of every stay per committee.
    """

    bill_id: str
    stays: tuple[CommitteeStay, ...]
    path: tuple[str, ...]
    transitions: tuple[tuple[str, str], ...]
    days_by_committee: dict[str, int]
    re_referral_count: int
    stalled_committees: tuple[str, ...]

    @property
    def re_referred(self) -> bool:
        return self.re_referral_count > 0

    @property
    def stalled(self) -> bool:
        return bool(self.stalled_committees)

    @property
    def open_committees(self) -> tuple[str, ...]:
        return tuple(stay.committee for stay in self.stays if stay.is_open)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bill_id": self.bill_id,
            "stays": [stay.to_dict() for stay in self.stays],
            "path": list(self.path),
            "transitions": [list(pair) for pair in self.transitions],
            "days_by_committee": dict(self.days_by_committee),
            "open_committees": list(self.open_committees),
            "re_referral_count": self.re_referral_count,
            "re_referred": self.re_referred,
            "stalled_committees": list(self.stalled_committees),
            "stalled": self.stalled,
        }


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{label}: expected YYYY-MM-DD, got {value!r}") from None
    raise TypeError(f"{label}: must be a date or a YYYY-MM-DD string")


def _require_name(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    if not value.strip():
        raise ValueError(f"{label}: must not be blank")
    return value


def _coerce_event(value: Any, index: int) -> ReferralEvent:
    where = f"events[{index}]"
    if isinstance(value, ReferralEvent):
        fields = value.to_dict()
        fields["date"] = value.date
    elif isinstance(value, Mapping):
        missing = [
            key
            for key in ("bill_id", "committee", "action", "date")
            if key not in value
        ]
        if missing:
            raise ValueError(f"{where}: missing {', '.join(missing)}")
        fields = value
    else:
        raise TypeError(f"{where}: must be a ReferralEvent or a mapping")
    action = _require_name(fields["action"], f"{where}.action")
    if action not in REFERRAL_ACTIONS:
        raise ValueError(
            f"{where}.action: must be one of {list(REFERRAL_ACTIONS)}, got {action!r}"
        )
    return ReferralEvent(
        bill_id=_require_name(fields["bill_id"], f"{where}.bill_id"),
        committee=_require_name(fields["committee"], f"{where}.committee"),
        action=action,
        date=_parse_date(fields["date"], f"{where}.date"),
    )


def _trace_bill(
    bill_id: str,
    events: list[ReferralEvent],
    as_of: date,
    stall_threshold_days: int,
) -> BillReferralTimeline:
    # Each stay is [committee, start, end, exit_action, re_referral].
    stays: list[list[Any]] = []
    open_index: dict[str, int] = {}
    released: set[str] = set()
    first_referral = events[0].date

    def close(committee: str, when: date, action: str) -> None:
        stay = stays[open_index.pop(committee)]
        stay[2], stay[3] = when, action
        released.add(committee)

    for event in events:
        committee = event.committee
        if event.action in EXIT_ACTIONS:
            if committee not in open_index:
                raise ValueError(
                    f"{bill_id}: {event.action} by {committee!r} on "
                    f"{event.date.isoformat()} without an open referral"
                )
            close(committee, event.date, event.action)
            continue
        if event.action == "rereferred":
            for held in sorted(open_index, key=open_index.get):
                close(held, event.date, "rereferred")
        elif committee in open_index:
            raise ValueError(
                f"{bill_id}: referred to {committee!r} on "
                f"{event.date.isoformat()} while already held there"
            )
        re_referral = event.date > first_referral or committee in released
        open_index[committee] = len(stays)
        stays.append([committee, event.date, None, None, re_referral])

    built = tuple(
        CommitteeStay(
            committee=committee,
            start=start,
            end=end,
            exit_action=exit_action,
            days=((as_of if end is None else end) - start).days,
            re_referral=re_referral,
        )
        for committee, start, end, exit_action, re_referral in stays
    )
    path = tuple(stay.committee for stay in built)
    days_by_committee: dict[str, int] = {}
    for stay in built:
        days_by_committee[stay.committee] = (
            days_by_committee.get(stay.committee, 0) + stay.days
        )
    return BillReferralTimeline(
        bill_id=bill_id,
        stays=built,
        path=path,
        transitions=tuple(zip(path, path[1:])),
        days_by_committee=days_by_committee,
        re_referral_count=sum(stay.re_referral for stay in built),
        stalled_committees=tuple(
            stay.committee
            for stay in built
            if stay.is_open and stay.days >= stall_threshold_days
        ),
    )


def build_referral_timeline(
    events: Iterable[ReferralEvent | Mapping[str, Any]],
    *,
    as_of: date | str,
    stall_threshold_days: int = DEFAULT_STALL_THRESHOLD_DAYS,
) -> tuple[BillReferralTimeline, ...]:
    """Trace committee referral paths for every bill in ``events``.

    Returns one timeline per bill, ordered by ``bill_id``.  Raises
    ``ValueError`` when ``as_of`` precedes a recorded event, when a bill's first
    action is not a referral, when a committee releases a bill it does not
    hold, when a bill is referred to a committee already holding it, or for
    blank fields, unknown actions and malformed dates; ``TypeError`` for
    malformed entries.
    """
    if isinstance(events, (str, bytes, Mapping)):
        raise TypeError("events: must be a sequence of referral events")
    if isinstance(stall_threshold_days, bool) or not isinstance(
        stall_threshold_days, int
    ):
        raise TypeError("stall_threshold_days: must be an integer")
    if stall_threshold_days < 1:
        raise ValueError("stall_threshold_days: must be at least 1")
    cutoff = _parse_date(as_of, "as_of")

    by_bill: dict[str, list[ReferralEvent]] = {}
    for index, value in enumerate(events):
        event = _coerce_event(value, index)
        if event.date > cutoff:
            raise ValueError(
                f"events[{index}].date: {event.date.isoformat()} is after "
                f"as_of {cutoff.isoformat()}"
            )
        by_bill.setdefault(event.bill_id, []).append(event)

    timelines = []
    for bill_id in sorted(by_bill):
        ordered = sorted(by_bill[bill_id], key=lambda event: event.date)
        if ordered[0].action != "referred":
            raise ValueError(f"{bill_id}: first recorded action must be 'referred'")
        timelines.append(_trace_bill(bill_id, ordered, cutoff, stall_threshold_days))
    return tuple(timelines)
