"""Deterministic client-side rate limiting and Retry-After backoff for partner connectors.

Thin MIT partner connectors talk to a partner API through a single public
repo connector client.  This module is the client-side guard those connectors
consult before every call: a token-bucket limiter that decides whether a call
may be sent now, and a backoff controller that turns a partner's
``Retry-After`` response into the number of seconds to wait before the next
attempt.

The guard is pure standard-library Python (``>=3.10``), reads no wall clock,
performs no I/O and never sleeps.  Every method takes an explicit, caller
supplied point in time (seconds since the Unix epoch, as an ``int`` or a
finite ``float``) and returns plain data, so a connector can run the same
sequence of calls under pytest, under an asynchronous scheduler or against a
live partner and observe identical decisions.  Nothing in this module talks to
a Graded provider endpoint; it is preparation for the client-side pacing that
a connector applies to its own outbound calls.

A public repo connector should call :meth:`TokenBucketRateLimiter.acquire`
before each outbound request, and after a rate-limited response feed the
``Retry-After`` header value into :meth:`RetryAfterBackoffController.observe_rate_limit`.
The returned delay is the sole authority on how long to wait; the controller
itself never blocks.  A private repo connector that fronts the same partner
API can reuse the same guard unchanged: the limiter and controller hold only
the caller-supplied pacing state, and no public repo or private repo code is
special-cased.

Token bucket
------------
:class:`TokenBucketRateLimiter` is constructed with::

    TokenBucketRateLimiter(capacity=10, refill_rate=2.0, initial_tokens=None, clock=0.0)

``capacity``
    Maximum number of tokens the bucket can hold.  A positive ``int`` (bools
    are rejected).
``refill_rate``
    Tokens added per second.  A positive finite ``int`` or ``float``; ``0`` is
    rejected because a bucket that never refills would starve the connector.
``initial_tokens``
    Tokens present when the bucket starts.  Defaults to a full bucket
    (``capacity``) and must satisfy ``0 <= initial_tokens <= capacity``.
    ``int`` or finite ``float``; bools are rejected.
``clock``
    Starting point on the limiter's clock, in seconds.  Defaults to ``0.0``
    and must be a non-negative finite number.  Every decision method accepts
    an explicit ``now``; when ``now`` is ``None`` the limiter uses its current
    clock position instead, so a connector that always passes ``now`` never
    depends on it.

Each call to :meth:`acquire` receives a ``now`` timestamp that must not move
backwards relative to the previous call (a backwards timestamp raises
:class:`RateLimitError`; the limiter state is left untouched by the rejected
call).  The limiter refills continuously from the elapsed time, capped at the
bucket capacity, and then either consumes one token and returns
:class:`AcquireDecision` with ``allowed=True`` or, when the bucket is empty,
returns ``allowed=False`` together with ``retry_after``: the exact number of
seconds until one token is available, computed as
``(1 - tokens) / refill_rate`` and rounded up to ``RETRY_AFTER_PRECISION``
decimal places so that waiting exactly that long is always enough.

``acquire_many(count, now)`` reserves ``count`` tokens in a single step and
returns the same decision shape; ``peek(now)`` reports the bucket state
without consuming anything; ``reset(now=None)`` restores the bucket to its
initial token count at ``now`` (or at the current clock) and is the only way
to move the clock backwards.

Retry-After backoff
-------------------
:class:`RetryAfterBackoffController` implements exponential backoff that every
partner rate limit can honour.  It is constructed with::

    RetryAfterBackoffController(base_delay=1.0, max_delay=60.0, factor=2.0, jitter_fraction=0.0, seed=None)

``base_delay``
    Delay after the first rate-limited response, in seconds.  Positive finite
    number.
``max_delay``
    Ceiling on any computed delay, in seconds.  Positive finite number and at
    least ``base_delay``.
``factor``
    Exponential multiplier applied after each consecutive rate-limited
    response.  Finite number greater than ``1.0``.
``jitter_fraction``
    Fraction of the computed delay that may be randomly added to defeat
    synchronised reconnects.  Must satisfy ``0 <= jitter_fraction <= 1``.
    With the default ``0.0`` every delay is fully deterministic.  When jitter
    is enabled the controller draws from a private :class:`random.Random`,
    never from global random state, so two controllers built with the same
    ``seed`` produce the same jitter sequence.
``seed``
    Optional ``int`` seed for the jitter sequence; defaults to a fixed seed
    (``0``) so an unseeded controller still repeats its jitter sequence
    across runs.  Passing a non-``int`` raises :class:`RateLimitError`.

Parsing a ``Retry-After`` header
--------------------------------
:func:`parse_retry_after` accepts the two forms defined for the HTTP header:

* delay-seconds: an integer number of seconds, e.g. ``"120"`` (whitespace is
  ignored, a leading ``+`` is allowed, negatives and fractional values are
  rejected);
* HTTP-date: an RFC 9110 ``IMF-fixdate``, RFC 850 date or ``asctime()`` date,
  interpreted relative to an explicit ``now`` in Unix seconds and converted to
  whole seconds by rounding up.  A date in the past yields ``0``.  Dates
  without an explicit zone are treated as GMT, as the header specifies.

Anything else (``None``, ``""``, an out-of-range value, a malformed date, a
non-string) raises :class:`RetryAfterError`.  ``Retry-After: 0`` is valid and
means "retry immediately".

:meth:`RetryAfterBackoffController.observe_rate_limit` combines the two: it
parses the header, advances the consecutive-failure counter, and returns
``max(header_delay, exponential_delay)`` clamped to ``max_delay``.  The
exponential part starts at ``base_delay`` and multiplies by ``factor`` on
each consecutive call, so a connector that keeps being rate limited backs off
steadily even when the partner sends a small or absent ``Retry-After``.  A
successful call resets the sequence through :meth:`observe_success`; a
positive server supplied delay never shrinks below the exponential floor, and
a server supplied delay larger than ``max_delay`` is clamped so one
pathological header cannot stall a connector indefinitely.

Invalid input
-------------
Constructor arguments are validated eagerly and raise :class:`RateLimitError`
or :class:`BackoffError` (both subclasses of :class:`RateLimitGuardError`).
Booleans are rejected wherever a number is expected, NaN and infinity are
rejected wherever a finite number is expected, and every error message names
the offending parameter.  Inputs are never mutated, and repeated calls with
the same arguments always produce the same result.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Any, Final

__all__ = [
    "AcquireDecision",
    "BackoffDecision",
    "BackoffError",
    "DEFAULT_BASE_DELAY",
    "DEFAULT_CAPACITY",
    "DEFAULT_FACTOR",
    "DEFAULT_JITTER_FRACTION",
    "DEFAULT_MAX_DELAY",
    "DEFAULT_REFILL_RATE",
    "MAX_RETRY_AFTER_SECONDS",
    "REASON_EXPONENTIAL",
    "REASON_EXPONENTIAL_CLAMPED",
    "REASON_HEADER",
    "REASON_HEADER_CLAMPED",
    "RETRY_AFTER_PRECISION",
    "RateLimitError",
    "RateLimitGuardError",
    "RetryAfterBackoffController",
    "RetryAfterError",
    "TokenBucketRateLimiter",
    "parse_retry_after",
]

#: Default token bucket capacity.
DEFAULT_CAPACITY: Final[int] = 10
#: Default token refill rate, in tokens per second.
DEFAULT_REFILL_RATE: Final[float] = 2.0
#: Default base delay after the first rate-limited response, in seconds.
DEFAULT_BASE_DELAY: Final[float] = 1.0
#: Default ceiling on any computed delay, in seconds.
DEFAULT_MAX_DELAY: Final[float] = 60.0
#: Default exponential backoff multiplier.
DEFAULT_FACTOR: Final[float] = 2.0
#: Default jitter fraction; ``0.0`` keeps delays fully deterministic.
DEFAULT_JITTER_FRACTION: Final[float] = 0.0
#: Largest ``Retry-After`` delay-seconds value accepted, one day.
MAX_RETRY_AFTER_SECONDS: Final[int] = 86_400
#: Decimal places kept when a retry delay is rounded up.
RETRY_AFTER_PRECISION: Final[int] = 3

#: Fixed seed used for jitter when the caller does not supply one.
_DEFAULT_SEED: Final[int] = 0

#: Reason codes returned by :meth:`RetryAfterBackoffController.observe_rate_limit`.
REASON_HEADER = "retry_after_header"
REASON_EXPONENTIAL = "exponential_backoff"
REASON_HEADER_CLAMPED = "retry_after_header_clamped"
REASON_EXPONENTIAL_CLAMPED = "exponential_backoff_clamped"


class RateLimitGuardError(ValueError):
    """Base class for every error raised by the partner API rate limit guard."""


class RateLimitError(RateLimitGuardError):
    """Raised when token-bucket input or state is invalid."""


class RetryAfterError(RateLimitGuardError):
    """Raised when a ``Retry-After`` header value cannot be interpreted."""


class BackoffError(RateLimitGuardError):
    """Raised when backoff controller configuration is invalid."""


def _require_int(name: str, value: Any, *, minimum: int | None = None, maximum: int | None = None) -> int:
    """Validate an integer argument (bools rejected) and return it."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise RateLimitError(f"{name} must be an int, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise RateLimitError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise RateLimitError(f"{name} must be <= {maximum}, got {value}")
    return value


def _require_number(
    name: str,
    value: Any,
    *,
    minimum: float | None = None,
    exclusive_minimum: float | None = None,
    maximum: float | None = None,
    error: type[RateLimitGuardError] = RateLimitGuardError,
) -> float:
    """Validate a finite real number (bools rejected) and return it as ``float``."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise error(f"{name} must be a finite number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise error(f"{name} must be finite, got {value!r}")
    if minimum is not None and number < minimum:
        raise error(f"{name} must be >= {minimum}, got {value!r}")
    if exclusive_minimum is not None and number <= exclusive_minimum:
        raise error(f"{name} must be > {exclusive_minimum}, got {value!r}")
    if maximum is not None and number > maximum:
        raise error(f"{name} must be <= {maximum}, got {value!r}")
    return number


def _require_timestamp(name: str, value: Any, *, error: type[RateLimitGuardError] = RateLimitError) -> float:
    """Validate a non-negative finite timestamp in seconds."""

    return _require_number(name, value, minimum=0.0, error=error)


def _ceil_to_precision(value: float) -> float:
    """Round ``value`` up to ``RETRY_AFTER_PRECISION`` decimal places."""

    scale = 10**RETRY_AFTER_PRECISION
    return math.ceil(value * scale - 1e-12) / scale


@dataclass(frozen=True)
class AcquireDecision:
    """Result of one token-bucket admission check.

    ``allowed`` is ``True`` when the tokens were reserved and the connector may
    send the call immediately.  When it is ``False``, ``retry_after`` is the
    number of seconds to wait before a single token will be available and
    ``reason`` explains the refusal.  ``tokens`` is the bucket level observed
    at the decision's timestamp, before any reservation; ``cost`` is the
    number of tokens the call would have consumed.
    """

    allowed: bool
    tokens: float
    capacity: int
    cost: int
    retry_after: float
    now: float
    reason: str


@dataclass(frozen=True)
class BackoffDecision:
    """Result of feeding one response into the backoff controller.

    ``delay`` is the number of seconds a connector must wait before the next
    attempt.  ``exponential_delay`` is the unclamped exponential component and
    ``header_delay`` is the parsed ``Retry-After`` value (or ``None`` when the
    response carried no header).  ``attempt`` counts consecutive rate-limited
    responses, starting at ``1``.  ``reason`` is one of the module constants
    ``REASON_*``.
    """

    delay: float
    attempt: int
    header_delay: float | None
    exponential_delay: float
    reason: str


class TokenBucketRateLimiter:
    """A deterministic token bucket for pacing outbound partner API calls.

    Tokens refill continuously at ``refill_rate`` tokens per second up to
    ``capacity``.  All state transitions take an explicit ``now`` timestamp in
    seconds, so the limiter is reproducible and never reads the wall clock.
    """

    __slots__ = ("_capacity", "_refill_rate", "_initial_tokens", "_tokens", "_last")

    def __init__(
        self,
        capacity: int = DEFAULT_CAPACITY,
        refill_rate: float = DEFAULT_REFILL_RATE,
        initial_tokens: float | None = None,
        clock: float = 0.0,
    ) -> None:
        self._capacity = _require_int("capacity", capacity, minimum=1)
        self._refill_rate = _require_number(
            "refill_rate", refill_rate, exclusive_minimum=0.0, error=RateLimitError
        )
        if initial_tokens is None:
            start = float(self._capacity)
        else:
            start = _require_number(
                "initial_tokens",
                initial_tokens,
                minimum=0.0,
                maximum=float(self._capacity),
                error=RateLimitError,
            )
        self._initial_tokens = start
        self._tokens = start
        self._last = _require_timestamp("clock", clock)

    # -- read-only properties ------------------------------------------------

    @property
    def capacity(self) -> int:
        """Maximum number of tokens the bucket can hold."""

        return self._capacity

    @property
    def refill_rate(self) -> float:
        """Tokens added per second."""

        return self._refill_rate

    @property
    def initial_tokens(self) -> float:
        """Token level restored by :meth:`reset`."""

        return self._initial_tokens

    @property
    def last_refill_time(self) -> float:
        """Timestamp of the most recent refill or reservation."""

        return self._last

    def peek(self, now: float | None = None) -> float:
        """Return the token level at ``now`` without consuming or mutating state."""

        if now is None:
            return self._tokens_at(self._last)
        return self._tokens_at(_require_timestamp("now", now))

    def _tokens_at(self, now: float) -> float:
        elapsed = now - self._last
        if elapsed < 0:
            raise RateLimitError(
                f"now ({now!r}) must not be earlier than the last refill time ({self._last!r})"
            )
        refilled = self._tokens + elapsed * self._refill_rate
        return min(float(self._capacity), refilled)

    def _advance(self, now: float) -> float:
        """Move the clock to ``now`` and refill; return the current token level."""

        tokens = self._tokens_at(now)
        self._tokens = tokens
        self._last = now
        return tokens

    def _refusal(self, tokens: float, cost: int, now: float) -> AcquireDecision:
        deficit = cost - tokens
        retry = _ceil_to_precision(deficit / self._refill_rate)
        return AcquireDecision(
            allowed=False,
            tokens=tokens,
            capacity=self._capacity,
            cost=cost,
            retry_after=retry,
            now=now,
            reason="insufficient_tokens",
        )

    def acquire_many(self, count: int = 1, now: float | None = None) -> AcquireDecision:
        """Reserve ``count`` tokens at ``now``.

        On success the tokens are deducted and ``allowed`` is ``True`` with
        ``retry_after=0.0``.  On refusal no tokens are deducted and
        ``retry_after`` is the seconds until ``count`` tokens accumulate,
        rounded up to :data:`RETRY_AFTER_PRECISION` places.
        """

        cost = _require_int("count", count, minimum=1)
        if cost > self._capacity:
            raise RateLimitError(
                f"count ({cost}) exceeds bucket capacity ({self._capacity}) and can never be satisfied"
            )
        timestamp = self._last if now is None else _require_timestamp("now", now)
        tokens = self._advance(timestamp)
        if tokens >= cost:
            self._tokens = tokens - cost
            return AcquireDecision(
                allowed=True,
                tokens=tokens,
                capacity=self._capacity,
                cost=cost,
                retry_after=0.0,
                now=timestamp,
                reason="allowed",
            )
        return self._refusal(tokens, cost, timestamp)

    def acquire(self, now: float | None = None) -> AcquireDecision:
        """Reserve one token at ``now``; see :meth:`acquire_many`."""

        return self.acquire_many(1, now)

    def reset(self, now: float | None = None) -> None:
        """Restore the bucket to its initial tokens and set the clock to ``now``.

        This is the only operation allowed to move the clock backwards.
        """

        timestamp = self._last if now is None else _require_timestamp("now", now)
        self._tokens = self._initial_tokens
        self._last = timestamp

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return (
            f"{type(self).__name__}(capacity={self._capacity}, refill_rate={self._refill_rate}, "
            f"initial_tokens={self._initial_tokens})"
        )


class RetryAfterBackoffController:
    """Exponential backoff combined with the partner's ``Retry-After`` header.

    The controller is stateless with respect to time: it produces delays and
    never sleeps.  Call :meth:`observe_rate_limit` after a rate-limited
    response, wait the returned ``delay`` seconds, and call
    :meth:`observe_success` after a successful response to reset the sequence.
    """

    __slots__ = (
        "_base_delay",
        "_max_delay",
        "_factor",
        "_jitter_fraction",
        "_rng",
        "_consecutive",
    )

    def __init__(
        self,
        base_delay: float = DEFAULT_BASE_DELAY,
        max_delay: float = DEFAULT_MAX_DELAY,
        factor: float = DEFAULT_FACTOR,
        jitter_fraction: float = DEFAULT_JITTER_FRACTION,
        seed: int | None = None,
    ) -> None:
        self._base_delay = _require_number(
            "base_delay", base_delay, exclusive_minimum=0.0, error=BackoffError
        )
        self._max_delay = _require_number(
            "max_delay", max_delay, exclusive_minimum=0.0, error=BackoffError
        )
        if self._max_delay < self._base_delay:
            raise BackoffError(
                f"max_delay ({max_delay!r}) must be >= base_delay ({base_delay!r})"
            )
        self._factor = _require_number(
            "factor", factor, exclusive_minimum=1.0, error=BackoffError
        )
        self._jitter_fraction = _require_number(
            "jitter_fraction", jitter_fraction, minimum=0.0, maximum=1.0, error=BackoffError
        )
        if seed is None:
            self._rng = random.Random(_DEFAULT_SEED)
        else:
            self._rng = random.Random(_require_int("seed", seed))
        self._consecutive = 0

    # -- read-only properties ------------------------------------------------

    @property
    def base_delay(self) -> float:
        """Delay after the first rate-limited response, in seconds."""

        return self._base_delay

    @property
    def max_delay(self) -> float:
        """Ceiling on any computed delay, in seconds."""

        return self._max_delay

    @property
    def factor(self) -> float:
        """Exponential multiplier applied per consecutive rate-limited response."""

        return self._factor

    @property
    def jitter_fraction(self) -> float:
        """Largest fraction of the computed delay that may be added as jitter."""

        return self._jitter_fraction

    @property
    def consecutive_failures(self) -> int:
        """Number of consecutive rate-limited responses observed since the last reset."""

        return self._consecutive

    def exponential_delay(self, attempt: int) -> float:
        """Return the unclamped exponential delay for ``attempt`` (1-based).

        ``attempt`` is the number of consecutive rate-limited responses,
        starting at ``1``: the delay is ``base_delay * factor ** (attempt - 1)``
        so the first rate-limited response waits ``base_delay``.
        """

        index = _require_int("attempt", attempt, minimum=1)
        try:
            exponent = (self._factor) ** (index - 1)
            raw = self._base_delay * exponent
        except OverflowError:  # pragma: no cover - only for absurd inputs
            return float("inf")
        if math.isinf(raw) or math.isnan(raw):
            return float("inf")
        return raw

    def _with_jitter(self, delay: float) -> float:
        if self._jitter_fraction == 0.0:
            return delay
        extra = self._rng.random() * self._jitter_fraction * delay
        return delay + extra

    def _clamp(self, delay: float) -> float:
        return min(delay, self._max_delay)

    def reset(self) -> None:
        """Reset the consecutive-failure counter to zero.

        With jitter enabled the controller's private random stream is not
        rewound; construct a fresh controller with the same ``seed`` to
        reproduce a jittered sequence from the start.
        """

        self._consecutive = 0

    def observe_success(self) -> None:
        """Record a successful response and reset the backoff sequence."""

        self._consecutive = 0

    def next_delay(self) -> BackoffDecision:
        """Advance the sequence for a rate-limited response without a header.

        Equivalent to :meth:`observe_rate_limit` with the ``Retry-After``
        header absent (``None``): the delay is the exponential component
        clamped to ``max_delay``.
        """

        return self._record(None)

    def observe_rate_limit(
        self,
        retry_after: str | int | float | None,
        now: float | None = None,
    ) -> BackoffDecision:
        """Record a rate-limited response and return the delay to honour.

        ``retry_after`` is the raw ``Retry-After`` header value (see
        :func:`parse_retry_after`), or ``None`` when the response carried no
        ``Retry-After`` header.  ``now`` (Unix seconds) is required only to
        resolve an HTTP-date header; it is ignored for delay-seconds and for
        ``None``.  The returned delay is ``max(header_delay, exponential_delay)``
        clamped to ``max_delay``; jitter, when configured, is added last and
        does not exceed ``max_delay``.
        """

        header_delay: float | None
        if retry_after is None:
            header_delay = None
        else:
            header_delay = parse_retry_after(retry_after, now=now)
        return self._record(header_delay)

    def _record(self, header_delay: float | None) -> BackoffDecision:
        self._consecutive += 1
        attempt = self._consecutive
        raw_exponential = self.exponential_delay(attempt)
        exponential = self._clamp(raw_exponential)
        clamped_exponential = (
            REASON_EXPONENTIAL_CLAMPED if raw_exponential > self._max_delay else REASON_EXPONENTIAL
        )

        if header_delay is None or header_delay < exponential:
            base, reason = exponential, clamped_exponential
        elif header_delay > self._max_delay:
            base, reason = self._max_delay, REASON_HEADER_CLAMPED
        else:
            base, reason = header_delay, REASON_HEADER

        delay = self._clamp(self._with_jitter(base))
        return BackoffDecision(
            delay=delay,
            attempt=attempt,
            header_delay=header_delay,
            exponential_delay=exponential,
            reason=reason,
        )

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return (
            f"{type(self).__name__}(base_delay={self._base_delay}, max_delay={self._max_delay}, "
            f"factor={self._factor}, jitter_fraction={self._jitter_fraction})"
        )


# ---------------------------------------------------------------------------
# Retry-After parsing
# ---------------------------------------------------------------------------

_RETRY_AFTER_SECONDS_MAX_LEN = len(str(MAX_RETRY_AFTER_SECONDS))


def _parse_delay_seconds(text: str) -> int | None:
    """Parse the delay-seconds form; return ``None`` when ``text`` is not one."""

    body = text.strip()
    if not body:
        return None
    digits = body[1:] if body.startswith("+") else body
    if not digits.isdigit():
        return None
    # ``str.isdigit`` accepts non-ASCII decimal digits; require ASCII here.
    if not digits.isascii():
        return None
    if len(digits.lstrip("0")) > _RETRY_AFTER_SECONDS_MAX_LEN:
        raise RetryAfterError(
            f"Retry-After delay-seconds exceeds {MAX_RETRY_AFTER_SECONDS} seconds: {text!r}"
        )
    value = int(digits)
    if value > MAX_RETRY_AFTER_SECONDS:
        raise RetryAfterError(
            f"Retry-After delay-seconds exceeds {MAX_RETRY_AFTER_SECONDS} seconds: {text!r}"
        )
    return value


def _parse_http_date(text: str, now: float | None) -> int:
    """Parse an HTTP-date form and return whole seconds from ``now``."""

    if now is None:
        raise RetryAfterError(
            "an HTTP-date Retry-After header requires an explicit 'now' timestamp in Unix seconds"
        )
    reference = _require_timestamp("now", now, error=RetryAfterError)
    try:
        moment = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError, IndexError) as exc:
        raise RetryAfterError(f"unparseable Retry-After HTTP-date: {text!r}") from exc
    if moment is None:  # pragma: no cover - defensive, parsedate_to_datetime raises
        raise RetryAfterError(f"unparseable Retry-After HTTP-date: {text!r}")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    delta = moment.astimezone(timezone.utc).timestamp() - reference
    if delta <= 0:
        return 0
    return int(math.ceil(delta - 1e-9))


def parse_retry_after(value: Any, now: float | None = None) -> float:
    """Parse a ``Retry-After`` header value into a delay in seconds.

    ``value`` is either the raw header string, or a non-negative ``int`` /
    finite ``float`` already expressed in seconds (bools are rejected).  A
    string is interpreted as delay-seconds when it is a non-negative integer
    (up to :data:`MAX_RETRY_AFTER_SECONDS`) and otherwise as an HTTP-date,
    which requires ``now`` to be supplied as Unix seconds.  HTTP-dates are
    converted to whole seconds by rounding up; dates in the past give ``0``.

    Raises :class:`RetryAfterError` for anything that is neither form.
    """

    if value is None:
        raise RetryAfterError("Retry-After header value is None")
    if isinstance(value, bool):
        raise RetryAfterError("Retry-After must not be a bool")
    if isinstance(value, (int, float)):
        seconds = _require_number(
            "retry_after", value, minimum=0.0, error=RetryAfterError
        )
        if seconds > MAX_RETRY_AFTER_SECONDS:
            raise RetryAfterError(
                f"Retry-After exceeds {MAX_RETRY_AFTER_SECONDS} seconds: {value!r}"
            )
        return seconds
    if isinstance(value, bytes):
        try:
            value = value.decode("ascii")
        except UnicodeDecodeError as exc:
            raise RetryAfterError(f"Retry-After header is not ASCII: {value!r}") from exc
    if isinstance(value, bytearray):
        try:
            value = bytes(value).decode("ascii")
        except UnicodeDecodeError as exc:
            raise RetryAfterError(f"Retry-After header is not ASCII: {value!r}") from exc
    if not isinstance(value, str):
        raise RetryAfterError(
            f"Retry-After must be a string, int or float, got {type(value).__name__}"
        )
    if not value.strip():
        raise RetryAfterError("Retry-After header is empty")
    seconds_part = _parse_delay_seconds(value)
    if seconds_part is not None:
        return float(seconds_part)
    return float(_parse_http_date(value, now))
