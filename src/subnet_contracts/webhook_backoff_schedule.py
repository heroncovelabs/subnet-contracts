"""Deterministic exponential-backoff retry schedules for webhook listeners.

The public entry points are :func:`compute_backoff_schedule` and
:func:`next_retry_delay_ms`.  Given a delivery key and a retry policy, the
schedule lists every retry a client webhook listener should attempt, with
the exact delay before each one, and states when the delivery moves to the
dead-letter queue.  The wall clock and the global random state are never
read, so repeated calls with equal inputs always return equal schedules.

Delay arithmetic
----------------
All durations are integer milliseconds.  For retry ``n`` (1-based) the
un-jittered delay is ``min(base_delay_ms * multiplier ** (n - 1),
max_delay_ms)``.

Bounded jitter
--------------
``jitter_bps`` is the jitter span in basis points of the un-jittered delay
(``0`` disables jitter, ``10000`` allows up to +/-100%).  The span is
``base * jitter_bps // 10000`` and the jitter offset is drawn uniformly from
``[-span, +span]`` using the first eight bytes of
``sha256(f"{delivery_key}:{n}")``.  The jittered delay is clamped to
``max_delay_ms``, so no delay is ever negative or above the cap.  The
reported ``jitter_ms`` is the applied offset after clamping.

Dead-letter cutoff
------------------
The schedule stops at the first of:

* ``"max_attempts"``: ``max_attempts`` retries have been scheduled;
* ``"max_elapsed"``: the next retry would start later than
  ``max_elapsed_ms`` after the initial failed delivery.  A retry landing
  exactly on ``max_elapsed_ms`` is still scheduled.

Validation
----------
Integer parameters reject ``bool`` and non-``int`` values with
:class:`TypeError` and out-of-range values with :class:`ValueError`.  Every
message is prefixed with the offending field name.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DEAD_LETTER_MAX_ATTEMPTS",
    "DEAD_LETTER_MAX_ELAPSED",
    "BackoffSchedule",
    "RetryAttempt",
    "compute_backoff_schedule",
    "next_retry_delay_ms",
]

_BPS_SCALE = 10_000
DEAD_LETTER_MAX_ATTEMPTS = "max_attempts"
DEAD_LETTER_MAX_ELAPSED = "max_elapsed"


@dataclass(frozen=True)
class RetryAttempt:
    """One scheduled retry and its timing, all in milliseconds."""

    attempt: int
    base_delay_ms: int
    jitter_ms: int
    delay_ms: int
    cumulative_ms: int


@dataclass(frozen=True)
class BackoffSchedule:
    """Full retry plan for one webhook delivery."""

    delivery_key: str
    attempts: tuple[RetryAttempt, ...]
    dead_letter_reason: str

    @property
    def dead_letter_at_ms(self) -> int:
        """Elapsed time after which the delivery is dead-lettered."""

        return self.attempts[-1].cumulative_ms if self.attempts else 0


def _validate_int(value: Any, field: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < minimum:
        raise ValueError(f"{field}: must be >= {minimum}")
    return value


def _jitter_offset(delivery_key: str, attempt: int, span: int) -> int:
    if span == 0:
        return 0
    digest = hashlib.sha256(f"{delivery_key}:{attempt}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % (2 * span + 1) - span


def compute_backoff_schedule(
    delivery_key: str,
    *,
    base_delay_ms: int = 1_000,
    multiplier: int = 2,
    max_delay_ms: int = 300_000,
    jitter_bps: int = 2_000,
    max_attempts: int = 8,
    max_elapsed_ms: int | None = None,
) -> BackoffSchedule:
    """Return the deterministic retry schedule for ``delivery_key``.

    See the module docstring for delay arithmetic, jitter bounds, the
    dead-letter cutoff rules, and validation behaviour.
    """

    if not isinstance(delivery_key, str):
        raise TypeError("delivery_key: must be a string")
    if not delivery_key.strip():
        raise ValueError("delivery_key: must not be empty")
    base_delay_ms = _validate_int(base_delay_ms, "base_delay_ms", minimum=1)
    multiplier = _validate_int(multiplier, "multiplier", minimum=1)
    max_delay_ms = _validate_int(max_delay_ms, "max_delay_ms", minimum=1)
    if max_delay_ms < base_delay_ms:
        raise ValueError("max_delay_ms: must be >= base_delay_ms")
    jitter_bps = _validate_int(jitter_bps, "jitter_bps", minimum=0)
    if jitter_bps > _BPS_SCALE:
        raise ValueError(f"jitter_bps: must be <= {_BPS_SCALE}")
    max_attempts = _validate_int(max_attempts, "max_attempts", minimum=0)
    if max_elapsed_ms is not None:
        max_elapsed_ms = _validate_int(max_elapsed_ms, "max_elapsed_ms", minimum=0)

    attempts: list[RetryAttempt] = []
    reason = DEAD_LETTER_MAX_ATTEMPTS
    base = base_delay_ms
    cumulative = 0
    for attempt in range(1, max_attempts + 1):
        span = base * jitter_bps // _BPS_SCALE
        jitter = _jitter_offset(delivery_key, attempt, span)
        delay = min(base + jitter, max_delay_ms)
        if max_elapsed_ms is not None and cumulative + delay > max_elapsed_ms:
            reason = DEAD_LETTER_MAX_ELAPSED
            break
        cumulative += delay
        attempts.append(
            RetryAttempt(
                attempt=attempt,
                base_delay_ms=base,
                jitter_ms=delay - base,
                delay_ms=delay,
                cumulative_ms=cumulative,
            )
        )
        base = min(base * multiplier, max_delay_ms)

    return BackoffSchedule(
        delivery_key=delivery_key,
        attempts=tuple(attempts),
        dead_letter_reason=reason,
    )


def next_retry_delay_ms(schedule: BackoffSchedule, failed_attempts: int) -> int | None:
    """Return the delay before the next retry, or ``None`` to dead-letter.

    ``failed_attempts`` counts retries that have already failed, excluding
    the initial delivery; ``0`` asks for the delay before the first retry.
    """

    if not isinstance(schedule, BackoffSchedule):
        raise TypeError("schedule: must be a BackoffSchedule")
    failed_attempts = _validate_int(failed_attempts, "failed_attempts", minimum=0)
    if failed_attempts >= len(schedule.attempts):
        return None
    return schedule.attempts[failed_attempts].delay_ms
