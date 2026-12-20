"""Read-only FOIA backlog aging and statutory-deadline tracker.

Days are integers on a shared day counter.  Open requests age to ``as_of_day``;
closed requests age to their ``closed_day``.  A request is overdue when it is
open and its age exceeds ``statutory_days``.  Inputs are never mutated.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Tuple

__all__ = ["FoiaRequest", "BacklogRow", "BacklogSummary", "summarize_backlog"]


@dataclass(frozen=True)
class FoiaRequest:
    request_id: str
    received_day: int
    statutory_days: int = 20
    closed_day: Optional[int] = None


@dataclass(frozen=True)
class BacklogRow:
    request_id: str
    age_days: int
    overdue: bool
    closed: bool


@dataclass(frozen=True)
class BacklogSummary:
    open_count: int
    overdue_count: int
    oldest_open_age_days: Optional[int]
    rows: Tuple[BacklogRow, ...]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def summarize_backlog(requests: Iterable[FoiaRequest], as_of_day: int) -> BacklogSummary:
    """Summarise ``requests`` as of ``as_of_day``.

    Raises TypeError for wrong types and ValueError for inconsistent days,
    negative statutory periods, blank or duplicate ids.
    """
    if not _is_int(as_of_day):
        raise TypeError("as_of_day must be an int")
    if isinstance(requests, (str, bytes)):
        raise TypeError("requests must be an iterable of FoiaRequest")
    rows = []
    seen = set()
    open_count = 0
    overdue_count = 0
    oldest = None
    for req in requests:
        if not isinstance(req, FoiaRequest):
            raise TypeError("each request must be a FoiaRequest")
        if not isinstance(req.request_id, str):
            raise TypeError("request_id must be a string")
        if not req.request_id.strip():
            raise ValueError("request_id must be non-empty")
        if req.request_id in seen:
            raise ValueError(f"duplicate request_id: {req.request_id}")
        seen.add(req.request_id)
        if not _is_int(req.received_day):
            raise TypeError("received_day must be an int")
        if not _is_int(req.statutory_days):
            raise TypeError("statutory_days must be an int")
        if req.statutory_days < 0:
            raise ValueError("statutory_days must be non-negative")
        if req.closed_day is not None:
            if not _is_int(req.closed_day):
                raise TypeError("closed_day must be an int or None")
            if req.closed_day < req.received_day:
                raise ValueError("closed_day precedes received_day")
        if req.received_day > as_of_day:
            raise ValueError("received_day is after as_of_day")
        is_closed = req.closed_day is not None
        end = req.closed_day if is_closed else as_of_day
        age = end - req.received_day
        overdue = (not is_closed) and age > req.statutory_days
        if not is_closed:
            open_count += 1
            overdue_count += overdue
            if oldest is None or age > oldest:
                oldest = age
        rows.append(BacklogRow(req.request_id, age, overdue, is_closed))
    rows.sort(key=lambda r: (-r.age_days, r.request_id))
    return BacklogSummary(open_count, overdue_count, oldest, tuple(rows))
