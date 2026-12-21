"""Spend-approval expiry and single-use nonce guard.

A human approval grant authorises exactly one spend inside a bounded time
window.  :class:`SpendApprovalGuard` evaluates such grants and fails closed:
any grant that is malformed, not yet valid, expired, too long-lived, or whose
nonce has already been consumed is denied.  Denials are returned as
:class:`ApprovalDecision` values rather than raised, so callers cannot
accidentally treat an exception path as approval.

Grant format
------------
A grant is a mapping with exactly these keys:

* ``nonce``: string of ``MIN_NONCE_LENGTH``..``MAX_NONCE_LENGTH`` characters
  drawn from ``[A-Za-z0-9_-]``.
* ``issued_at``: non-negative ``int`` Unix seconds (``bool`` rejected).
* ``expires_at``: non-negative ``int`` Unix seconds, strictly greater than
  ``issued_at``.

Time semantics
--------------
The caller supplies ``now`` (Unix seconds); the wall clock is never read.  A
grant is valid while ``issued_at - clock_skew_seconds <= now < expires_at``.
The skew allowance only tolerates an issuer clock slightly ahead of ours; it
never extends expiry.  ``expires_at - issued_at`` must not exceed
``max_ttl_seconds``.  ``now`` must never move backwards across calls on the
same guard; a regression is denied, because pruned nonces could otherwise be
replayed.

Evaluation order
----------------
Checks run in a fixed order so the reported reason is deterministic:
clock regression, malformed grant, invalid window, TTL exceeded, not yet
valid, expired, replayed.

The guard is shared by the public repo and private repo deployments and uses
only the Python standard library.  The Ormas team.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional

__all__ = [
    "APPROVED",
    "CLOCK_REGRESSION",
    "EXPIRED",
    "INVALID_WINDOW",
    "MALFORMED",
    "MAX_NONCE_LENGTH",
    "MIN_NONCE_LENGTH",
    "NOT_YET_VALID",
    "REPLAYED",
    "TTL_EXCEEDED",
    "ApprovalDecision",
    "SpendApprovalGuard",
]

APPROVED = "approved"
CLOCK_REGRESSION = "clock_regression"
MALFORMED = "malformed"
INVALID_WINDOW = "invalid_window"
TTL_EXCEEDED = "ttl_exceeded"
NOT_YET_VALID = "not_yet_valid"
EXPIRED = "expired"
REPLAYED = "replayed"

MIN_NONCE_LENGTH = 16
MAX_NONCE_LENGTH = 128

_GRANT_KEYS = frozenset({"nonce", "issued_at", "expires_at"})
_NONCE_RE = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class ApprovalDecision:
    """Outcome of evaluating one grant; ``allowed`` is true only on approval."""

    allowed: bool
    reason: str
    detail: str
    nonce: Optional[str] = None


def _deny(reason: str, detail: str, nonce: Optional[str] = None) -> ApprovalDecision:
    return ApprovalDecision(allowed=False, reason=reason, detail=detail, nonce=nonce)


def _is_timestamp(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _require_non_negative_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{field}: must be an int")
    if value < 0:
        raise ValueError(f"{field}: must be non-negative")
    return value


def _grant_problem(grant: Any) -> Optional[str]:
    """Return a description of the first structural problem, or ``None``."""

    if not isinstance(grant, Mapping):
        return "grant must be a mapping"
    keys = set(grant.keys())
    if keys != _GRANT_KEYS:
        missing = sorted(_GRANT_KEYS - keys, key=str)
        extra = sorted(keys - _GRANT_KEYS, key=str)
        return f"grant keys mismatch: missing={missing} extra={extra}"
    nonce = grant["nonce"]
    if not isinstance(nonce, str):
        return "nonce must be a string"
    if not MIN_NONCE_LENGTH <= len(nonce) <= MAX_NONCE_LENGTH:
        return (
            f"nonce length must be between {MIN_NONCE_LENGTH} "
            f"and {MAX_NONCE_LENGTH}"
        )
    if not _NONCE_RE.fullmatch(nonce):
        return "nonce contains invalid characters"
    for field in ("issued_at", "expires_at"):
        if not _is_timestamp(grant[field]):
            return f"{field} must be a non-negative int"
    return None


class SpendApprovalGuard:
    """Stateful guard that admits each well-formed, in-window nonce once."""

    def __init__(self, max_ttl_seconds: int, clock_skew_seconds: int = 0) -> None:
        _require_non_negative_int(max_ttl_seconds, "max_ttl_seconds")
        _require_non_negative_int(clock_skew_seconds, "clock_skew_seconds")
        if max_ttl_seconds == 0:
            raise ValueError("max_ttl_seconds: must be positive")
        self._max_ttl_seconds = max_ttl_seconds
        self._clock_skew_seconds = clock_skew_seconds
        self._consumed: dict[str, int] = {}
        self._latest_now: Optional[int] = None

    @property
    def consumed_count(self) -> int:
        """Number of consumed nonces still retained for replay detection."""

        return len(self._consumed)

    def check(self, grant: Any, now: int) -> ApprovalDecision:
        """Evaluate ``grant`` at ``now`` without consuming its nonce."""

        _require_non_negative_int(now, "now")
        return self._evaluate(grant, now)

    def consume(self, grant: Any, now: int) -> ApprovalDecision:
        """Evaluate ``grant`` and, if approved, mark its nonce as used."""

        _require_non_negative_int(now, "now")
        decision = self._evaluate(grant, now)
        if decision.allowed:
            self._consumed[grant["nonce"]] = grant["expires_at"]
            self._latest_now = now
        return decision

    def prune(self, now: int) -> int:
        """Forget nonces whose grants expired at or before ``now``.

        Pruned grants remain denied as expired, and ``now`` becomes the new
        clock floor so an earlier instant cannot revive them.  Returns the
        number of nonces removed.
        """

        _require_non_negative_int(now, "now")
        if self._latest_now is not None and now < self._latest_now:
            raise ValueError("now: must not move backwards")
        stale = [nonce for nonce, expiry in self._consumed.items() if expiry <= now]
        for nonce in stale:
            del self._consumed[nonce]
        self._latest_now = now
        return len(stale)

    def _evaluate(self, grant: Any, now: int) -> ApprovalDecision:
        if self._latest_now is not None and now < self._latest_now:
            return _deny(
                CLOCK_REGRESSION,
                f"now {now} is earlier than last observed {self._latest_now}",
            )
        problem = _grant_problem(grant)
        if problem is not None:
            return _deny(MALFORMED, problem)

        nonce: str = grant["nonce"]
        issued_at: int = grant["issued_at"]
        expires_at: int = grant["expires_at"]
        if expires_at <= issued_at:
            return _deny(INVALID_WINDOW, "expires_at must be after issued_at", nonce)
        if expires_at - issued_at > self._max_ttl_seconds:
            return _deny(
                TTL_EXCEEDED,
                f"lifetime exceeds {self._max_ttl_seconds} seconds",
                nonce,
            )
        if now < issued_at - self._clock_skew_seconds:
            return _deny(NOT_YET_VALID, f"grant valid from {issued_at}", nonce)
        if now >= expires_at:
            return _deny(EXPIRED, f"grant expired at {expires_at}", nonce)
        if nonce in self._consumed:
            return _deny(REPLAYED, "nonce already consumed", nonce)
        return ApprovalDecision(allowed=True, reason=APPROVED, detail="", nonce=nonce)
