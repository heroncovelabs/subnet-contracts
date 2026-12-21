"""Deterministic tests for the partner API rate limit guard.

The guard paces thin MIT partner connectors in the public repo: a token
bucket decides whether a call may be sent now and a backoff controller turns
a partner's ``Retry-After`` response into the wait before the next attempt.
A private repo connector reuses the same guard unchanged, and nothing here is
special-cased for a Graded provider endpoint.

Every test drives the limiter and backoff controller with explicit timestamps
so the suite never reads the wall clock and always produces the same result.
"""

from __future__ import annotations

import dataclasses
import math

import pytest

from subnet_contracts.partner_api_rate_limit_guard import (
    AcquireDecision,
    BackoffDecision,
    BackoffError,
    DEFAULT_BASE_DELAY,
    DEFAULT_CAPACITY,
    DEFAULT_FACTOR,
    DEFAULT_JITTER_FRACTION,
    DEFAULT_MAX_DELAY,
    DEFAULT_REFILL_RATE,
    MAX_RETRY_AFTER_SECONDS,
    REASON_EXPONENTIAL,
    REASON_EXPONENTIAL_CLAMPED,
    REASON_HEADER,
    REASON_HEADER_CLAMPED,
    RETRY_AFTER_PRECISION,
    RateLimitError,
    RateLimitGuardError,
    RetryAfterBackoffController,
    RetryAfterError,
    TokenBucketRateLimiter,
    parse_retry_after,
)

# A fixed HTTP-date used by the parsing tests: Sun, 06 Nov 1994 08:49:37 GMT.
HTTP_DATE_EPOCH = 784111777


def bucket(capacity=3, refill_rate=1.0, initial_tokens=None, clock=0.0):
    return TokenBucketRateLimiter(
        capacity=capacity,
        refill_rate=refill_rate,
        initial_tokens=initial_tokens,
        clock=clock,
    )


def drain(limiter, now=0.0):
    """Consume the whole bucket at ``now`` and return the number of tokens taken."""

    taken = 0
    while limiter.acquire(now).allowed:
        taken += 1
    return taken


def controller(**overrides):
    kwargs = dict(base_delay=1.0, max_delay=16.0, factor=2.0, jitter_fraction=0.0, seed=0)
    kwargs.update(overrides)
    return RetryAfterBackoffController(**kwargs)


# ---------------------------------------------------------------------------
# Token bucket: construction defaults and validation
# ---------------------------------------------------------------------------


def test_defaults_are_exported_and_applied():
    limiter = TokenBucketRateLimiter()

    assert limiter.capacity == DEFAULT_CAPACITY
    assert limiter.refill_rate == DEFAULT_REFILL_RATE
    assert limiter.initial_tokens == float(DEFAULT_CAPACITY)
    assert limiter.last_refill_time == 0.0
    assert DEFAULT_CAPACITY == 10
    assert DEFAULT_REFILL_RATE == 2.0


def test_initial_tokens_default_to_a_full_bucket():
    limiter = bucket(capacity=5)
    assert limiter.peek(0.0) == 5.0
    assert drain(limiter) == 5


def test_initial_tokens_can_start_empty_or_partial():
    empty = bucket(capacity=5, initial_tokens=0)
    partial = bucket(capacity=5, initial_tokens=2)
    assert empty.peek(0.0) == 0.0
    assert partial.peek(0.0) == 2.0
    assert drain(partial) == 2


def test_initial_tokens_accepts_float_within_capacity():
    limiter = bucket(capacity=4, refill_rate=2.0, initial_tokens=1.5)
    assert limiter.acquire(0.0).allowed is True
    assert limiter.peek(0.0) == pytest.approx(0.5)
    assert limiter.acquire(0.0).allowed is False


def test_clock_can_start_at_a_non_zero_timestamp():
    limiter = bucket(capacity=2, refill_rate=1.0, initial_tokens=0, clock=1000.0)
    assert limiter.last_refill_time == 1000.0
    assert limiter.acquire(1000.5).allowed is False
    assert limiter.acquire(1001.0).allowed is True


# ---------------------------------------------------------------------------
# Token bucket: acquire decisions
# ---------------------------------------------------------------------------


def test_acquire_allowed_decision_shape():
    limiter = bucket(capacity=3, refill_rate=0.5, initial_tokens=2)
    decision = limiter.acquire(0.0)

    assert isinstance(decision, AcquireDecision)
    assert decision.allowed is True
    assert decision.tokens == 2.0
    assert decision.capacity == 3
    assert decision.cost == 1
    assert decision.retry_after == 0.0
    assert decision.now == 0.0
    assert decision.reason == "allowed"


def test_acquire_refusal_decision_shape():
    limiter = bucket(capacity=1, refill_rate=0.25, initial_tokens=0)
    decision = limiter.acquire(0.0)

    assert decision.allowed is False
    assert decision.tokens == 0.0
    assert decision.capacity == 1
    assert decision.cost == 1
    assert decision.retry_after == 4.0
    assert decision.now == 0.0
    assert decision.reason == "insufficient_tokens"


def test_acquire_decisions_are_frozen():
    decision = bucket().acquire(0.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        decision.allowed = False


def test_bucket_serves_exactly_capacity_calls_at_the_same_instant():
    limiter = bucket(capacity=4, refill_rate=1.0, initial_tokens=None)
    decisions = [limiter.acquire(0.0) for _ in range(5)]

    assert [d.allowed for d in decisions] == [True, True, True, True, False]
    assert decisions[-1].retry_after == 1.0


def test_elapsed_time_refills_continuously_and_is_capped_at_capacity():
    limiter = bucket(capacity=3, refill_rate=2.0, initial_tokens=0)

    assert limiter.peek(0.5) == 1.0
    assert limiter.peek(1.0) == 2.0
    assert limiter.peek(100.0) == 3.0  # capped at capacity, not 200
    assert limiter.peek(100.0) == 3.0  # peek never strayed from state


def test_acquire_exactly_at_token_boundary_uses_float_tolerance():
    limiter = bucket(capacity=2, refill_rate=0.3, initial_tokens=0)
    # 0.3 tokens per second: one token accumulates at 10/3 seconds.
    assert limiter.acquire(0.0).allowed is False
    assert limiter.acquire(10.0 / 3.0).allowed is True
    assert limiter.acquire(10.0 / 3.0).allowed is False


def test_retry_after_is_rounded_up_so_waiting_that_long_is_sufficient():
    limiter = bucket(capacity=1, refill_rate=3.0, initial_tokens=0)
    refusal = limiter.acquire(0.0)

    assert refusal.allowed is False
    # One token at 3 tokens/s needs 1/3 s; the reported delay rounds up.
    assert refusal.retry_after == pytest.approx(0.334, abs=1e-9)
    assert refusal.retry_after >= 1.0 / 3.0
    assert limiter.acquire(refusal.retry_after).allowed is True


def test_waiting_less_than_retry_after_is_not_enough():
    limiter = bucket(capacity=1, refill_rate=2.0, initial_tokens=0)
    refusal = limiter.acquire(0.0)
    assert refusal.retry_after == 0.5
    assert limiter.acquire(0.499).allowed is False
    assert limiter.acquire(0.5).allowed is True


def test_retry_after_for_multi_token_refusal():
    limiter = bucket(capacity=5, refill_rate=1.0, initial_tokens=0)
    decision = limiter.acquire_many(3, 0.0)
    assert decision.allowed is False
    assert decision.cost == 3
    assert decision.retry_after == 3.0
    assert limiter.acquire_many(3, 2.9).allowed is False
    assert limiter.acquire_many(3, 3.0).allowed is True


def test_acquire_many_deducts_all_reserved_tokens():
    limiter = bucket(capacity=5, refill_rate=1.0, initial_tokens=5)
    decision = limiter.acquire_many(4, 0.0)
    assert decision.allowed is True
    assert decision.cost == 4
    assert limiter.peek(0.0) == 1.0
    second = limiter.acquire_many(2, 0.0)
    assert second.allowed is False
    assert second.tokens == 1.0
    assert limiter.peek(0.0) == 1.0  # refusal leaves tokens untouched


def test_acquire_many_defaults_to_one_token():
    limiter = bucket(capacity=1, initial_tokens=1)
    assert limiter.acquire_many().allowed is True
    assert limiter.acquire_many().allowed is False


def test_refusal_does_not_consume_tokens_or_advance_state():
    limiter = bucket(capacity=2, refill_rate=1.0, initial_tokens=0)
    limiter.acquire(1.0)  # refills to 1.0, consumes it -> 0.0 at t=1.0
    assert limiter.peek(1.0) == 0.0

    refused = limiter.acquire_many(2, 1.5)  # 0.5 tokens available, needs 2
    assert refused.allowed is False
    assert refused.tokens == pytest.approx(0.5)
    # The refusal advanced the refill clock to 1.5 but reserved nothing.
    assert limiter.last_refill_time == 1.5
    assert limiter.peek(1.5) == pytest.approx(0.5)
    assert limiter.acquire(2.0).tokens == pytest.approx(1.0)


def test_peek_does_not_mutate_state():
    limiter = bucket(capacity=3, refill_rate=1.0, initial_tokens=0)
    assert limiter.peek(100.0) == 3.0
    assert limiter.last_refill_time == 0.0
    assert limiter.peek() == 0.0


def test_peek_rejects_a_backwards_timestamp_without_mutating():
    limiter = bucket(capacity=3, initial_tokens=3, clock=10.0)
    with pytest.raises(RateLimitError):
        limiter.peek(9.0)
    assert limiter.last_refill_time == 10.0
    assert limiter.peek() == 3.0


def test_backwards_acquire_timestamp_raises_and_leaves_state_untouched():
    limiter = bucket(capacity=2, refill_rate=1.0, initial_tokens=2)
    limiter.acquire(5.0)
    before = (limiter.peek(5.0), limiter.last_refill_time)

    with pytest.raises(RateLimitError, match="earlier"):
        limiter.acquire(4.0)

    assert (limiter.peek(5.0), limiter.last_refill_time) == before


def test_reset_restores_initial_tokens_and_may_move_clock_backwards():
    limiter = bucket(capacity=3, refill_rate=1.0, initial_tokens=2)
    drain(limiter, 0.0)
    limiter.reset(1.0)
    assert limiter.last_refill_time == 1.0
    assert limiter.peek(1.0) == 2.0
    assert drain(limiter, 1.0) == 2

    # Reset also works from a later clock position and ignores the old time.
    limiter.acquire(100.0)
    limiter.reset(2.0)
    assert limiter.last_refill_time == 2.0
    assert limiter.peek(2.0) == 2.0


def test_reset_without_timestamp_keeps_the_current_clock():
    limiter = bucket(capacity=2, initial_tokens=2, clock=7.5)
    limiter.acquire(7.5)
    limiter.reset()
    assert limiter.last_refill_time == 7.5
    assert limiter.peek(7.5) == 2.0


def test_reset_uses_the_configured_initial_tokens_not_capacity():
    limiter = bucket(capacity=5, initial_tokens=1)
    limiter.acquire(0.0)
    limiter.reset(0.0)
    assert limiter.peek(0.0) == 1.0


def test_acquire_without_timestamp_uses_the_limiter_clock():
    limiter = bucket(capacity=1, refill_rate=1.0, initial_tokens=1, clock=3.0)
    assert limiter.acquire().allowed is True
    assert limiter.acquire().allowed is False
    assert limiter.acquire(4.0).allowed is True


def test_tokens_never_exceed_capacity_after_reset_and_idle():
    limiter = bucket(capacity=3, refill_rate=5.0, initial_tokens=0)
    limiter.reset(0.0)
    assert limiter.peek(1000.0) == 3.0
    assert limiter.acquire(1000.0).tokens == 3.0


# ---------------------------------------------------------------------------
# Token bucket: invalid input edge cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("capacity", [0, -1, 1.5, "3", True, False, None])
def test_capacity_must_be_a_positive_int(capacity):
    with pytest.raises(RateLimitError, match="capacity"):
        TokenBucketRateLimiter(capacity=capacity)


@pytest.mark.parametrize("refill_rate", [0, 0.0, -1.0, float("nan"), float("inf"), True, "2", None])
def test_refill_rate_must_be_a_positive_finite_number(refill_rate):
    with pytest.raises(RateLimitError, match="refill_rate"):
        TokenBucketRateLimiter(refill_rate=refill_rate)


@pytest.mark.parametrize("initial_tokens", [-0.1, 11, float("nan"), float("inf"), True, "3"])
def test_initial_tokens_must_lie_within_the_bucket(initial_tokens):
    with pytest.raises(RateLimitError, match="initial_tokens"):
        TokenBucketRateLimiter(capacity=10, initial_tokens=initial_tokens)


@pytest.mark.parametrize("clock", [-1.0, float("nan"), float("inf"), True, "0"])
def test_clock_must_be_a_non_negative_finite_number(clock):
    with pytest.raises(RateLimitError, match="clock"):
        TokenBucketRateLimiter(clock=clock)


@pytest.mark.parametrize("now", [-0.001, float("nan"), float("inf"), True, "1.0", "bad"])
def test_acquire_rejects_invalid_timestamps(now):
    limiter = bucket()
    with pytest.raises(RateLimitError, match="now"):
        limiter.acquire(now)


@pytest.mark.parametrize("count", [0, -2, 1.0, True, False, "1", None])
def test_acquire_many_rejects_non_positive_or_non_int_counts(count):
    limiter = bucket(capacity=10)
    with pytest.raises(RateLimitError, match="count"):
        limiter.acquire_many(count, 0.0)


def test_acquire_many_rejects_counts_above_capacity():
    limiter = bucket(capacity=3)
    with pytest.raises(RateLimitError, match="capacity"):
        limiter.acquire_many(4, 0.0)


def test_validation_errors_share_a_base_class():
    assert issubclass(RateLimitError, RateLimitGuardError)
    assert issubclass(RetryAfterError, RateLimitGuardError)
    assert issubclass(BackoffError, RateLimitGuardError)
    assert issubclass(RateLimitGuardError, ValueError)


def test_failed_validation_leaves_existing_limiter_usable():
    limiter = bucket(capacity=2, initial_tokens=2)
    limiter.acquire(0.0)
    with pytest.raises(RateLimitError):
        limiter.acquire_many(5, 0.0)
    assert limiter.peek(0.0) == 1.0


def test_repeated_limiter_construction_is_deterministic():
    first = bucket(capacity=4, refill_rate=1.5, initial_tokens=1, clock=20.0)
    second = bucket(capacity=4, refill_rate=1.5, initial_tokens=1, clock=20.0)
    assert repr(first) == repr(second)
    assert [first.acquire(t) for t in (20.0, 20.5, 21.0)] == [second.acquire(t) for t in (20.0, 20.5, 21.0)]


# ---------------------------------------------------------------------------
# Retry-After parsing
# ---------------------------------------------------------------------------


def test_parse_retry_after_integer_seconds():
    assert parse_retry_after("120") == 120.0
    assert parse_retry_after("0") == 0.0
    assert parse_retry_after(" 42 ") == 42.0
    assert parse_retry_after("+7") == 7.0
    assert parse_retry_after("0007") == 7.0


def test_parse_retry_after_accepts_numbers():
    assert parse_retry_after(30) == 30.0
    assert parse_retry_after(1.5) == 1.5
    assert parse_retry_after(0) == 0.0


def test_parse_retry_after_accepts_bytes():
    assert parse_retry_after(b"15") == 15.0
    assert parse_retry_after(bytearray(b"8")) == 8.0


def test_parse_retry_after_accepts_the_maximum():
    assert parse_retry_after(str(MAX_RETRY_AFTER_SECONDS)) == float(MAX_RETRY_AFTER_SECONDS)
    assert parse_retry_after("0" * 500 + str(MAX_RETRY_AFTER_SECONDS)) == float(MAX_RETRY_AFTER_SECONDS)


def test_parse_retry_after_rejects_values_above_the_maximum():
    with pytest.raises(RetryAfterError, match="exceeds"):
        parse_retry_after(str(MAX_RETRY_AFTER_SECONDS + 1))
    with pytest.raises(RetryAfterError, match="exceeds"):
        parse_retry_after("9" * 1000)
    with pytest.raises(RetryAfterError, match="exceeds"):
        parse_retry_after(MAX_RETRY_AFTER_SECONDS + 1)


def test_parse_retry_after_imf_fixdate():
    header = "Sun, 06 Nov 1994 08:49:37 GMT"
    assert parse_retry_after(header, now=HTTP_DATE_EPOCH - 30) == 30.0
    assert parse_retry_after(header, now=HTTP_DATE_EPOCH) == 0.0
    assert parse_retry_after(header, now=HTTP_DATE_EPOCH + 100) == 0.0  # past date clamps to zero


def test_parse_retry_after_http_date_rounds_up_fractional_wait():
    header = "Sun, 06 Nov 1994 08:49:37 GMT"
    assert parse_retry_after(header, now=HTTP_DATE_EPOCH - 0.25) == 1.0
    assert parse_retry_after(header, now=HTTP_DATE_EPOCH - 1.0) == 1.0
    assert parse_retry_after(header, now=HTTP_DATE_EPOCH - 1.5) == 2.0


def test_parse_retry_after_accepts_rfc850_and_asctime_dates():
    rfc850 = "Sunday, 06-Nov-94 08:49:37 GMT"
    asctime = "Sun Nov  6 08:49:37 1994"
    assert parse_retry_after(rfc850, now=HTTP_DATE_EPOCH - 10) == 10.0
    assert parse_retry_after(asctime, now=HTTP_DATE_EPOCH - 5) == 5.0


def test_parse_retry_after_http_date_requires_now():
    with pytest.raises(RetryAfterError, match="now"):
        parse_retry_after("Sun, 06 Nov 1994 08:49:37 GMT")


@pytest.mark.parametrize("bad_now", [-1.0, float("nan"), float("inf"), True])
def test_parse_retry_after_rejects_invalid_now_for_http_dates(bad_now):
    with pytest.raises(RetryAfterError, match="now"):
        parse_retry_after("Sun, 06 Nov 1994 08:49:37 GMT", now=bad_now)


@pytest.mark.parametrize(
    "value",
    [None, "", "   ", "-5", "1.5", "1e3", "abc", "Mon, 99 Xxx 9999 99:99:99 GMT", "Sun, 06 Nov 1994", True, False,
     object(), [1], {"seconds": 1}, float("nan"), float("inf"), -1, -0.5],
)
def test_parse_retry_after_rejects_malformed_values(value):
    with pytest.raises(RetryAfterError):
        parse_retry_after(value, now=HTTP_DATE_EPOCH)


def test_parse_retry_after_rejects_non_ascii_digits_and_bytes():
    with pytest.raises(RetryAfterError):
        parse_retry_after("١٢")  # Arabic-Indic digits are not valid delay-seconds
    with pytest.raises(RetryAfterError):
        parse_retry_after(b"\xff\xfe")


def test_parse_retry_after_malformed_date_does_not_depend_on_now():
    with pytest.raises(RetryAfterError):
        parse_retry_after("not-a-date", now=0.0)
    with pytest.raises(RetryAfterError):
        parse_retry_after("not-a-date")


# ---------------------------------------------------------------------------
# Backoff controller: construction and sequence
# ---------------------------------------------------------------------------


def test_controller_defaults_are_exported_and_applied():
    ctl = RetryAfterBackoffController()
    assert ctl.base_delay == DEFAULT_BASE_DELAY
    assert ctl.max_delay == DEFAULT_MAX_DELAY
    assert ctl.factor == DEFAULT_FACTOR
    assert ctl.jitter_fraction == DEFAULT_JITTER_FRACTION
    assert ctl.consecutive_failures == 0
    assert DEFAULT_BASE_DELAY == 1.0
    assert DEFAULT_MAX_DELAY == 60.0
    assert DEFAULT_FACTOR == 2.0
    assert DEFAULT_JITTER_FRACTION == 0.0


def test_exponential_sequence_without_headers_doubles_until_the_ceiling():
    ctl = controller(base_delay=1.0, max_delay=10.0, factor=2.0)
    delays = [ctl.next_delay().delay for _ in range(6)]
    assert delays == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0]


def test_exponential_delay_requires_a_positive_attempt():
    ctl = controller()
    assert ctl.exponential_delay(1) == 1.0
    assert ctl.exponential_delay(2) == 2.0
    assert ctl.exponential_delay(5) == 16.0
    with pytest.raises(RateLimitError):
        ctl.exponential_delay(0)


def test_next_delay_decision_shape():
    ctl = controller(base_delay=0.5, max_delay=4.0, factor=3.0)
    decision = ctl.next_delay()
    assert isinstance(decision, BackoffDecision)
    assert decision == BackoffDecision(
        delay=0.5,
        attempt=1,
        header_delay=None,
        exponential_delay=0.5,
        reason=REASON_EXPONENTIAL,
    )


def test_backoff_decisions_are_frozen():
    decision = controller().next_delay()
    with pytest.raises(dataclasses.FrozenInstanceError):
        decision.delay = 0.0


def test_exponential_reason_marks_clamped_attempts():
    ctl = controller(base_delay=1.0, max_delay=3.0, factor=2.0)
    decisions = [ctl.next_delay() for _ in range(4)]
    assert [d.delay for d in decisions] == [1.0, 2.0, 3.0, 3.0]
    assert [d.reason for d in decisions] == [
        REASON_EXPONENTIAL,
        REASON_EXPONENTIAL,
        REASON_EXPONENTIAL_CLAMPED,
        REASON_EXPONENTIAL_CLAMPED,
    ]
    assert decisions[3].exponential_delay == 3.0


def test_exponential_overflow_is_clamped_rather_than_raising():
    ctl = controller(base_delay=1.0, max_delay=30.0, factor=1e300)
    first = ctl.observe_rate_limit(None)  # base_delay * factor ** 0 -> 1.0
    assert first.delay == 1.0
    assert first.reason == REASON_EXPONENTIAL
    second = ctl.observe_rate_limit(None)  # 1.0 * 1e300 -> clamped to 30.0
    assert second.delay == 30.0
    assert second.reason == REASON_EXPONENTIAL_CLAMPED


def test_observe_success_resets_the_sequence():
    ctl = controller(base_delay=1.0, max_delay=64.0)
    assert ctl.observe_rate_limit(None).delay == 1.0
    assert ctl.observe_rate_limit(None).delay == 2.0
    assert ctl.consecutive_failures == 2

    ctl.observe_success()
    assert ctl.consecutive_failures == 0

    after = ctl.observe_rate_limit(None)
    assert after.attempt == 1
    assert after.delay == 1.0


def test_reset_is_equivalent_to_observe_success():
    ctl = controller()
    ctl.next_delay()
    ctl.next_delay()
    ctl.reset()
    assert ctl.consecutive_failures == 0
    assert ctl.next_delay().attempt == 1


def test_consecutive_observation_starts_at_one():
    ctl = controller()
    first = ctl.observe_rate_limit("0")
    assert first.attempt == 1
    second = ctl.observe_rate_limit("0")
    assert second.attempt == 2


# ---------------------------------------------------------------------------
# Backoff controller: Retry-After header precedence
# ---------------------------------------------------------------------------


def test_header_delay_is_used_when_larger_than_exponential():
    ctl = controller(base_delay=1.0, max_delay=10.0, factor=2.0)
    decision = ctl.observe_rate_limit("5")
    assert decision.header_delay == 5.0
    assert decision.exponential_delay == 1.0
    assert decision.delay == 5.0
    assert decision.reason == REASON_HEADER


def test_header_delay_equal_to_exponential_uses_the_header_reason():
    ctl = controller(base_delay=2.0, max_delay=10.0, factor=2.0)
    decision = ctl.observe_rate_limit("2")
    assert decision.delay == 2.0
    assert decision.reason == REASON_HEADER


def test_exponential_floor_wins_when_header_delay_is_smaller():
    ctl = controller(base_delay=4.0, max_delay=20.0, factor=2.0)
    decision = ctl.observe_rate_limit("1")
    assert decision.header_delay == 1.0
    assert decision.exponential_delay == 4.0
    assert decision.delay == 4.0
    assert decision.reason == REASON_EXPONENTIAL


def test_zero_header_still_honours_the_exponential_floor():
    ctl = controller(base_delay=0.5, max_delay=10.0, factor=3.0)
    ctl.observe_rate_limit(None)
    decision = ctl.observe_rate_limit("0")
    assert decision.header_delay == 0.0
    assert decision.delay == 1.5
    assert decision.reason == REASON_EXPONENTIAL


def test_oversized_header_is_clamped_to_max_delay():
    ctl = controller(base_delay=1.0, max_delay=10.0, factor=2.0)
    decision = ctl.observe_rate_limit("120")
    assert decision.header_delay == 120.0
    assert decision.delay == 10.0
    assert decision.reason == REASON_HEADER_CLAMPED


def test_exponential_clamped_beats_small_header_and_reports_clamped_reason():
    ctl = controller(base_delay=4.0, max_delay=10.0, factor=2.0)
    ctl.next_delay()  # attempt 1 -> 4.0; next attempt is 8.0
    ctl.next_delay()  # attempt 2 -> 8.0; next attempt is 16.0, clamped to 10.0
    decision = ctl.observe_rate_limit("3")
    assert decision.exponential_delay == 10.0
    assert decision.header_delay == 3.0
    assert decision.delay == 10.0
    assert decision.reason == REASON_EXPONENTIAL_CLAMPED


def test_header_delay_between_exponential_and_ceiling_is_not_clamped():
    ctl = controller(base_delay=1.0, max_delay=10.0, factor=2.0)
    decision = ctl.observe_rate_limit("7")
    assert decision.delay == 7.0
    assert decision.reason == REASON_HEADER


def test_header_can_be_an_integer_or_float():
    ctl = controller(base_delay=1.0, max_delay=10.0)
    assert ctl.observe_rate_limit(2).delay == 2.0
    assert ctl.observe_rate_limit(3.5).delay == 3.5
    assert ctl.observe_rate_limit(0).header_delay == 0.0


def test_header_http_date_is_resolved_relative_to_now():
    ctl = controller(base_delay=1.0, max_delay=100.0)
    header = "Sun, 06 Nov 1994 08:49:37 GMT"
    decision = ctl.observe_rate_limit(header, now=HTTP_DATE_EPOCH - 12)
    assert decision.header_delay == 12.0
    assert decision.delay == 12.0
    assert decision.reason == REASON_HEADER


def test_invalid_header_raises_without_advancing_the_sequence():
    ctl = controller()
    with pytest.raises(RetryAfterError):
        ctl.observe_rate_limit("soon")
    assert ctl.consecutive_failures == 0
    assert ctl.observe_rate_limit(None).attempt == 1


def test_header_delay_clamping_still_counts_as_a_consecutive_failure():
    ctl = controller(base_delay=1.0, max_delay=10.0, factor=2.0)
    ctl.observe_rate_limit("120")
    assert ctl.consecutive_failures == 1
    # Next attempt uses attempt 2 exponential floor (2.0) but the header still wins, clamped.
    second = ctl.observe_rate_limit("120")
    assert second.attempt == 2
    assert second.delay == 10.0
    assert second.reason == REASON_HEADER_CLAMPED


# ---------------------------------------------------------------------------
# Backoff controller: jitter determinism
# ---------------------------------------------------------------------------


def test_zero_jitter_is_fully_deterministic_and_seed_free():
    one = controller(jitter_fraction=0.0)
    two = controller(jitter_fraction=0.0, seed=99)
    assert [one.next_delay().delay for _ in range(5)] == [two.next_delay().delay for _ in range(5)]


def test_jitter_is_reproducible_for_a_given_seed():
    first = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=7)
    second = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=7)
    first_delays = [first.next_delay().delay for _ in range(5)]
    second_delays = [second.next_delay().delay for _ in range(5)]
    assert first_delays == second_delays


def test_jitter_stays_within_its_fraction_and_ceiling():
    ctl = controller(base_delay=2.0, max_delay=100.0, factor=2.0, jitter_fraction=0.25, seed=3)
    for decision in (ctl.next_delay() for _ in range(4)):
        assert decision.exponential_delay <= decision.delay <= decision.exponential_delay * 1.25 + 1e-12
        assert decision.delay >= decision.exponential_delay


def test_jitter_never_exceeds_max_delay():
    ctl = controller(base_delay=8.0, max_delay=10.0, factor=2.0, jitter_fraction=1.0, seed=1)
    for _ in range(10):
        decision = ctl.next_delay()
        assert decision.delay <= 10.0
        assert decision.delay >= 8.0


def test_unseeded_controllers_still_repeat_their_jitter_sequence():
    one = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=None)
    two = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=None)
    assert [one.next_delay().delay for _ in range(3)] == [two.next_delay().delay for _ in range(3)]


def test_jitter_does_not_touch_global_random_state():
    import random

    state = random.getstate()
    ctl = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=11)
    for _ in range(5):
        ctl.next_delay()
    assert random.getstate() == state


def test_jitter_sequence_differs_between_seeds():
    one = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=1)
    two = controller(base_delay=1.0, max_delay=100.0, jitter_fraction=0.5, seed=2)
    assert [one.next_delay().delay for _ in range(5)] != [two.next_delay().delay for _ in range(5)]


# ---------------------------------------------------------------------------
# Backoff controller: invalid configuration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("base_delay", [0, 0.0, -1.0, float("nan"), float("inf"), True, "1", None])
def test_base_delay_must_be_positive_and_finite(base_delay):
    with pytest.raises(BackoffError, match="base_delay"):
        RetryAfterBackoffController(base_delay=base_delay)


@pytest.mark.parametrize("max_delay", [0, -1.0, float("nan"), float("inf"), True, "5"])
def test_max_delay_must_be_positive_and_finite(max_delay):
    with pytest.raises(BackoffError, match="max_delay"):
        RetryAfterBackoffController(max_delay=max_delay)


def test_max_delay_must_be_at_least_base_delay():
    with pytest.raises(BackoffError, match="max_delay"):
        RetryAfterBackoffController(base_delay=5.0, max_delay=4.0)
    assert RetryAfterBackoffController(base_delay=5.0, max_delay=5.0).max_delay == 5.0


@pytest.mark.parametrize("factor", [1.0, 0.5, -2.0, 0.0, float("nan"), float("inf"), True, "2"])
def test_factor_must_be_finite_and_greater_than_one(factor):
    with pytest.raises(BackoffError, match="factor"):
        RetryAfterBackoffController(factor=factor)


@pytest.mark.parametrize("jitter_fraction", [-0.01, 1.01, float("nan"), float("inf"), True, "0.1"])
def test_jitter_fraction_must_be_a_fraction(jitter_fraction):
    with pytest.raises(BackoffError, match="jitter_fraction"):
        RetryAfterBackoffController(jitter_fraction=jitter_fraction)


def test_jitter_fraction_accepts_both_endpoints():
    assert RetryAfterBackoffController(jitter_fraction=0.0).jitter_fraction == 0.0
    assert RetryAfterBackoffController(jitter_fraction=1.0).jitter_fraction == 1.0


@pytest.mark.parametrize("seed", [1.5, "7", True, False])
def test_seed_must_be_an_int_when_given(seed):
    with pytest.raises(RateLimitError, match="seed"):
        RetryAfterBackoffController(seed=seed)


def test_seed_none_is_allowed():
    assert RetryAfterBackoffController(seed=None).base_delay == DEFAULT_BASE_DELAY


# ---------------------------------------------------------------------------
# End-to-end connector pacing scenario
# ---------------------------------------------------------------------------


def test_connector_paces_calls_and_honours_retry_after():
    limiter = bucket(capacity=2, refill_rate=1.0, initial_tokens=2)
    ctl = controller(base_delay=1.0, max_delay=30.0, factor=2.0)

    now = 0.0
    outbound: list[float] = []
    # First two calls are allowed immediately.
    for _ in range(2):
        decision = limiter.acquire(now)
        assert decision.allowed is True
        outbound.append(now)
    assert outbound == [0.0, 0.0]

    # Third call is refused; the connector waits exactly retry_after.
    refused = limiter.acquire(now)
    assert refused.allowed is False
    now += refused.retry_after
    assert limiter.acquire(now).allowed is True
    outbound.append(now)
    assert outbound[-1] == 1.0

    # A 429 with Retry-After: 5 pushes the next attempt out by 5 seconds.
    backoff = ctl.observe_rate_limit("5")
    assert backoff.delay == 5.0
    now += backoff.delay

    # Refill is capped at capacity; one call is allowed again at t=6.
    allowed = limiter.acquire(now)
    assert allowed.allowed is True
    assert allowed.tokens == 2.0
    assert now == 6.0


def test_limiter_and_controller_are_independent_and_repeatable():
    def run():
        limiter = bucket(capacity=3, refill_rate=0.5, initial_tokens=0)
        ctl = controller(base_delay=0.25, max_delay=4.0, factor=2.0, jitter_fraction=0.2, seed=5)
        trace = []
        now = 0.0
        for _ in range(6):
            decision = limiter.acquire(now)
            if not decision.allowed:
                now += decision.retry_after
                trace.append(("wait", decision.retry_after))
                continue
            trace.append(("call", now))
            if len(trace) % 2 == 0:
                backoff = ctl.observe_rate_limit("2")
                now += backoff.delay
                trace.append(("backoff", backoff.delay))
        return trace

    first = run()
    second = run()
    assert first == second
    assert all(isinstance(kind, str) and isinstance(value, float) for kind, value in first)
    assert all(math.isfinite(value) for _, value in first)


def test_retry_after_precision_constant_matches_documented_rounding():
    assert RETRY_AFTER_PRECISION == 3
    # 1 / 7 rounds up at three decimals.
    limiter = bucket(capacity=1, refill_rate=7.0, initial_tokens=0)
    assert limiter.acquire(0.0).retry_after == 0.143
    assert limiter.acquire(0.143).allowed is True
