"""Rolling hourly and daily client spend-cap enforcer.

A :class:`SpendCapWindow` tracks client spend for public repo and private repo
tasks.  Each task first places a *quoted hold*; the hold counts against both
the rolling hourly and rolling daily caps until it is either *settled* (the
hold is replaced by the final Graded amount) or *released* (the hold is
dropped).  Entries stay in a window based on the instant the hold was quoted.

Amounts are non-negative integers (minor currency units; ``bool`` rejected).
Timestamps are Unix seconds (``int`` or ``float``; ``bool`` rejected) supplied
by the caller; the wall clock is never read, so behaviour is deterministic.
Timestamps must not move backwards between calls.

Errors: wrong types raise :class:`TypeError`; bad values, duplicate or unknown
task ids, and clock regressions raise :class:`ValueError`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Union

Number = Union[int, float]

HOUR_SECONDS = 3600
DAY_SECONDS = 86400

PUBLIC_REPO = "public repo"
PRIVATE_REPO = "private repo"
REPO_KINDS = (PUBLIC_REPO, PRIVATE_REPO)

STATE_HELD = "held"
STATE_SETTLED = "settled"


def _check_amount(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")
    return value


def _check_time(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number of Unix seconds")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{name} must be finite")
    return float(value)


def _check_task_id(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("task_id must be a string")
    if not value.strip():
        raise ValueError("task_id must not be empty")
    return value


def _check_repo_kind(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("repo_kind must be a string")
    if value not in REPO_KINDS:
        raise ValueError(f"repo_kind must be one of {list(REPO_KINDS)}")
    return value


@dataclass(frozen=True)
class SpendEntry:
    """One task's spend record."""

    task_id: str
    repo_kind: str
    quoted_at: float
    quoted_amount: int
    state: str = STATE_HELD
    settled_amount: Optional[int] = None

    @property
    def effective_amount(self) -> int:
        """Settled amount once Graded, otherwise the quoted hold."""
        if self.state == STATE_SETTLED and self.settled_amount is not None:
            return self.settled_amount
        return self.quoted_amount


@dataclass(frozen=True)
class HoldDecision:
    """Result of a quote request."""

    allowed: bool
    reason: str
    hourly_used: int
    daily_used: int
    hourly_remaining: int
    daily_remaining: int


class SpendCapWindow:
    """Enforce rolling hourly and daily spend caps over holds and settlements."""

    def __init__(self, hourly_cap: int, daily_cap: int) -> None:
        self._hourly_cap = _check_amount("hourly_cap", hourly_cap)
        self._daily_cap = _check_amount("daily_cap", daily_cap)
        if self._hourly_cap > self._daily_cap:
            raise ValueError("hourly_cap must not exceed daily_cap")
        self._entries: Dict[str, SpendEntry] = {}
        self._last_now: Optional[float] = None

    @property
    def hourly_cap(self) -> int:
        return self._hourly_cap

    @property
    def daily_cap(self) -> int:
        return self._daily_cap

    def _advance(self, now: object) -> float:
        t = _check_time("now", now)
        if self._last_now is not None and t < self._last_now:
            raise ValueError("now must not move backwards")
        self._last_now = t
        cutoff = t - DAY_SECONDS
        for task_id in [k for k, e in self._entries.items() if e.quoted_at <= cutoff]:
            del self._entries[task_id]
        return t

    def _used(self, now: float, span: int, repo_kind: Optional[str] = None) -> int:
        cutoff = now - span
        return sum(
            e.effective_amount
            for e in self._entries.values()
            if e.quoted_at > cutoff and (repo_kind is None or e.repo_kind == repo_kind)
        )

    def quote_hold(self, task_id: str, repo_kind: str, amount: int, now: Number) -> HoldDecision:
        """Try to place a hold; a denied request leaves no state behind."""
        task_id = _check_task_id(task_id)
        repo_kind = _check_repo_kind(repo_kind)
        amount = _check_amount("amount", amount)
        t = self._advance(now)
        if task_id in self._entries:
            raise ValueError(f"task_id already tracked: {task_id}")
        hourly = self._used(t, HOUR_SECONDS)
        daily = self._used(t, DAY_SECONDS)
        if hourly + amount > self._hourly_cap:
            allowed, reason = False, "hourly cap exceeded"
        elif daily + amount > self._daily_cap:
            allowed, reason = False, "daily cap exceeded"
        else:
            allowed, reason = True, "ok"
            self._entries[task_id] = SpendEntry(task_id, repo_kind, t, amount)
            hourly += amount
            daily += amount
        return HoldDecision(
            allowed,
            reason,
            hourly,
            daily,
            max(self._hourly_cap - hourly, 0),
            max(self._daily_cap - daily, 0),
        )

    def settle(self, task_id: str, settled_amount: int, now: Number) -> SpendEntry:
        """Replace a hold with its final Graded amount (may be above or below)."""
        task_id = _check_task_id(task_id)
        settled_amount = _check_amount("settled_amount", settled_amount)
        self._advance(now)
        entry = self._entries.get(task_id)
        if entry is None:
            raise ValueError(f"unknown task_id: {task_id}")
        if entry.state != STATE_HELD:
            raise ValueError(f"task already settled: {task_id}")
        updated = SpendEntry(
            entry.task_id,
            entry.repo_kind,
            entry.quoted_at,
            entry.quoted_amount,
            STATE_SETTLED,
            settled_amount,
        )
        self._entries[task_id] = updated
        return updated

    def release(self, task_id: str, now: Number) -> SpendEntry:
        """Drop an unsettled hold, freeing its amount."""
        task_id = _check_task_id(task_id)
        self._advance(now)
        entry = self._entries.get(task_id)
        if entry is None:
            raise ValueError(f"unknown task_id: {task_id}")
        if entry.state != STATE_HELD:
            raise ValueError(f"cannot release settled task: {task_id}")
        del self._entries[task_id]
        return entry

    def usage(self, now: Number) -> Dict[str, object]:
        """Deterministic snapshot of window usage at ``now``."""
        t = self._advance(now)
        held = sum(e.quoted_amount for e in self._entries.values() if e.state == STATE_HELD)
        settled = sum(e.effective_amount for e in self._entries.values() if e.state == STATE_SETTLED)
        hourly = self._used(t, HOUR_SECONDS)
        daily = self._used(t, DAY_SECONDS)
        return {
            "hourly_used": hourly,
            "daily_used": daily,
            "hourly_remaining": max(self._hourly_cap - hourly, 0),
            "daily_remaining": max(self._daily_cap - daily, 0),
            "held_total": held,
            "settled_total": settled,
            "daily_by_repo": {k: self._used(t, DAY_SECONDS, k) for k in REPO_KINDS},
            "tasks": sorted(self._entries),
        }

    def entries(self) -> List[SpendEntry]:
        """Tracked entries ordered by quote time then task id."""
        return sorted(self._entries.values(), key=lambda e: (e.quoted_at, e.task_id))
