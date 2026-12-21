"""Deterministic retry policy for the client connector's HTTP calls.

The policy retries only idempotent calls -- ``GET``/``HEAD`` requests and
read-only ``quote`` operations -- and only when the upstream answered with a
transient gateway status (``502`` or ``503`` by default).  Mutating calls such
as a ``POST`` that creates or updates state are never retried blindly, because
the first attempt may already have been applied server-side.

Backoff is exponential and jitter-free so that schedules are reproducible:
the delay before retry ``n`` (1-based) is
``min(max_delay_s, base_delay_s * multiplier ** (n - 1))``.

:func:`decide_retry` answers a single "retry or not" question,
:func:`backoff_schedule` lists every delay a policy may use, and
:func:`call_with_retry` drives an injected ``send`` callable with an injected
``sleep`` callable, so nothing here reads the wall clock or touches the
network.  The module uses only the Python standard library.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

__all__ = [
    "RetryDecision",
    "RetryOutcome",
    "RetryPolicy",
    "backoff_delay",
    "backoff_schedule",
    "call_with_retry",
    "decide_retry",
    "is_idempotent_call",
]

_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD"})
_QUOTE_OPERATION = "quote"

REASON_RETRYABLE = "retryable_status"
REASON_SUCCESS = "success"
REASON_NOT_RETRYABLE = "status_not_retryable"
REASON_UNSAFE = "unsafe_method"
REASON_EXHAUSTED = "attempts_exhausted"


def _require_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label}: must be a number")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{label}: must be finite")
    return float(value)


def _require_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    return value


def _require_status(value: object) -> int:
    status = _require_int(value, "status")
    if not 100 <= status <= 599:
        raise ValueError("status: must be an HTTP status code in 100..599")
    return status


def _normalize_method(method: object) -> str:
    if not isinstance(method, str):
        raise TypeError("method: must be a string")
    normalized = method.strip().upper()
    if not normalized or not normalized.isalpha():
        raise ValueError("method: must be a non-empty HTTP method token")
    return normalized


def _normalize_operation(operation: object) -> str | None:
    if operation is None:
        return None
    if not isinstance(operation, str):
        raise TypeError("operation: must be a string or None")
    normalized = operation.strip().lower()
    if not normalized:
        raise ValueError("operation: must not be empty")
    return normalized


@dataclass(frozen=True)
class RetryPolicy:
    """Immutable retry settings; validated on construction.

    ``max_attempts`` counts the first attempt, so ``1`` disables retries.
    """

    max_attempts: int = 3
    base_delay_s: float = 0.5
    multiplier: float = 2.0
    max_delay_s: float = 8.0
    retryable_statuses: frozenset[int] = field(
        default_factory=lambda: frozenset({502, 503})
    )

    def __post_init__(self) -> None:
        if _require_int(self.max_attempts, "max_attempts") < 1:
            raise ValueError("max_attempts: must be >= 1")
        base = _require_number(self.base_delay_s, "base_delay_s")
        if base < 0:
            raise ValueError("base_delay_s: must be >= 0")
        if _require_number(self.multiplier, "multiplier") < 1:
            raise ValueError("multiplier: must be >= 1")
        if _require_number(self.max_delay_s, "max_delay_s") < base:
            raise ValueError("max_delay_s: must be >= base_delay_s")
        if isinstance(self.retryable_statuses, (str, bytes)):
            raise TypeError("retryable_statuses: must be a collection of ints")
        try:
            statuses = frozenset(self.retryable_statuses)
        except TypeError:
            raise TypeError(
                "retryable_statuses: must be a collection of ints"
            ) from None
        for status in statuses:
            if _require_status(status) < 500:
                raise ValueError(
                    "retryable_statuses: only 5xx statuses may be retried"
                )
        object.__setattr__(self, "retryable_statuses", statuses)


DEFAULT_POLICY = RetryPolicy()


@dataclass(frozen=True)
class RetryDecision:
    """Outcome of :func:`decide_retry`; ``delay_s`` is ``0.0`` unless retrying."""

    retry: bool
    delay_s: float
    reason: str


@dataclass(frozen=True)
class RetryOutcome:
    """Final result of :func:`call_with_retry`."""

    status: int
    attempts: int
    delays_s: tuple[float, ...]
    reason: str


def is_idempotent_call(method: str, operation: str | None = None) -> bool:
    """Return whether a call is safe to repeat without side effects.

    ``GET`` and ``HEAD`` are always idempotent.  Any other method is treated as
    mutating unless ``operation`` is ``"quote"``, a read-only price lookup.
    """

    normalized = _normalize_method(method)
    if normalized in _IDEMPOTENT_METHODS:
        return True
    return _normalize_operation(operation) == _QUOTE_OPERATION


def backoff_delay(retry_number: int, policy: RetryPolicy = DEFAULT_POLICY) -> float:
    """Return the delay in seconds before 1-based retry ``retry_number``."""

    if _require_int(retry_number, "retry_number") < 1:
        raise ValueError("retry_number: must be >= 1")
    if retry_number >= policy.max_attempts:
        raise ValueError("retry_number: exceeds the policy's retry budget")
    delay = policy.base_delay_s * policy.multiplier ** (retry_number - 1)
    return min(policy.max_delay_s, delay)


def backoff_schedule(policy: RetryPolicy = DEFAULT_POLICY) -> tuple[float, ...]:
    """Return every retry delay the policy allows, in order."""

    return tuple(
        backoff_delay(retry_number, policy)
        for retry_number in range(1, policy.max_attempts)
    )


def decide_retry(
    method: str,
    status: int,
    attempt: int,
    *,
    operation: str | None = None,
    policy: RetryPolicy = DEFAULT_POLICY,
) -> RetryDecision:
    """Decide whether to retry after ``attempt`` (1-based) returned ``status``.

    Non-retryable statuses (including successes) and mutating calls are never
    retried; idempotent calls on a retryable status are retried until
    ``policy.max_attempts`` attempts have been made.
    """

    idempotent = is_idempotent_call(method, operation)
    status = _require_status(status)
    if _require_int(attempt, "attempt") < 1:
        raise ValueError("attempt: must be >= 1")
    if attempt > policy.max_attempts:
        raise ValueError("attempt: exceeds policy max_attempts")

    if status not in policy.retryable_statuses:
        reason = REASON_SUCCESS if status < 400 else REASON_NOT_RETRYABLE
        return RetryDecision(retry=False, delay_s=0.0, reason=reason)
    if not idempotent:
        return RetryDecision(retry=False, delay_s=0.0, reason=REASON_UNSAFE)
    if attempt >= policy.max_attempts:
        return RetryDecision(retry=False, delay_s=0.0, reason=REASON_EXHAUSTED)
    return RetryDecision(
        retry=True, delay_s=backoff_delay(attempt, policy), reason=REASON_RETRYABLE
    )


def call_with_retry(
    send: Callable[[], int],
    sleep: Callable[[float], None],
    method: str,
    *,
    operation: str | None = None,
    policy: RetryPolicy = DEFAULT_POLICY,
) -> RetryOutcome:
    """Invoke ``send`` (returning an HTTP status) under the retry policy.

    ``sleep`` receives each backoff delay; inject a recorder in tests to keep
    runs instant and deterministic.
    """

    if not callable(send):
        raise TypeError("send: must be callable")
    if not callable(sleep):
        raise TypeError("sleep: must be callable")
    # Validate the call shape before any request is sent.
    is_idempotent_call(method, operation)

    delays: list[float] = []
    attempt = 0
    while True:
        attempt += 1
        status = send()
        decision = decide_retry(
            method, status, attempt, operation=operation, policy=policy
        )
        if not decision.retry:
            return RetryOutcome(
                status=status,
                attempts=attempt,
                delays_s=tuple(delays),
                reason=decision.reason,
            )
        delays.append(decision.delay_s)
        sleep(decision.delay_s)
