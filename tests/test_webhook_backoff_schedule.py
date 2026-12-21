"""Deterministic tests for the webhook backoff schedule calculator."""

import hashlib

import pytest

from subnet_contracts.webhook_backoff_schedule import (
    DEAD_LETTER_MAX_ATTEMPTS,
    DEAD_LETTER_MAX_ELAPSED,
    BackoffSchedule,
    RetryAttempt,
    compute_backoff_schedule,
    next_retry_delay_ms,
)

KEY = "public-repo-delivery-0001"


def schedule(key=KEY, **overrides):
    return compute_backoff_schedule(key, **overrides)


# --- un-jittered exponential growth --------------------------------------


def test_no_jitter_doubles_until_cap():
    result = schedule(
        base_delay_ms=1_000, max_delay_ms=10_000, jitter_bps=0, max_attempts=6
    )

    assert [a.delay_ms for a in result.attempts] == [
        1_000, 2_000, 4_000, 8_000, 10_000, 10_000,
    ]
    assert [a.cumulative_ms for a in result.attempts] == [
        1_000, 3_000, 7_000, 15_000, 25_000, 35_000,
    ]
    assert all(a.jitter_ms == 0 for a in result.attempts)
    assert result.dead_letter_reason == DEAD_LETTER_MAX_ATTEMPTS
    assert result.dead_letter_at_ms == 35_000


def test_full_result_without_jitter():
    result = schedule(base_delay_ms=500, multiplier=3, jitter_bps=0, max_attempts=2)

    assert result == BackoffSchedule(
        delivery_key=KEY,
        attempts=(
            RetryAttempt(1, 500, 0, 500, 500),
            RetryAttempt(2, 1_500, 0, 1_500, 2_000),
        ),
        dead_letter_reason=DEAD_LETTER_MAX_ATTEMPTS,
    )


def test_multiplier_one_gives_constant_delay():
    result = schedule(base_delay_ms=250, multiplier=1, jitter_bps=0, max_attempts=4)

    assert [a.delay_ms for a in result.attempts] == [250, 250, 250, 250]


def test_large_attempt_count_stays_capped():
    result = schedule(jitter_bps=0, max_attempts=200, max_delay_ms=60_000)

    assert len(result.attempts) == 200
    assert result.attempts[-1].base_delay_ms == 60_000
    assert result.attempts[-1].delay_ms == 60_000


# --- bounded deterministic jitter ----------------------------------------


def test_jitter_matches_sha256_derivation():
    result = schedule(base_delay_ms=1_000, jitter_bps=2_000, max_attempts=1)
    digest = hashlib.sha256(f"{KEY}:1".encode("utf-8")).digest()
    expected = int.from_bytes(digest[:8], "big") % 401 - 200

    assert result.attempts[0].jitter_ms == expected
    assert result.attempts[0].delay_ms == 1_000 + expected


def test_jitter_stays_within_bounds_and_cap():
    for index in range(50):
        result = schedule(
            key=f"private-repo-delivery-{index}",
            base_delay_ms=1_000,
            max_delay_ms=20_000,
            jitter_bps=2_500,
            max_attempts=8,
        )
        for attempt in result.attempts:
            span = attempt.base_delay_ms * 2_500 // 10_000
            assert -span <= attempt.jitter_ms <= span
            assert 0 < attempt.delay_ms <= 20_000
            assert attempt.delay_ms == attempt.base_delay_ms + attempt.jitter_ms


def test_full_jitter_never_negative():
    for index in range(50):
        result = schedule(key=f"graded-{index}", jitter_bps=10_000, max_attempts=5)
        assert all(a.delay_ms >= 0 for a in result.attempts)


def test_schedule_is_deterministic():
    assert schedule() == schedule()


def test_different_keys_produce_different_jitter():
    first = schedule(key="public-repo-delivery-a")
    second = schedule(key="public-repo-delivery-b")

    assert [a.base_delay_ms for a in first.attempts] == [
        a.base_delay_ms for a in second.attempts
    ]
    assert [a.jitter_ms for a in first.attempts] != [
        a.jitter_ms for a in second.attempts
    ]


def test_cumulative_is_running_sum():
    result = schedule(max_attempts=10)
    total = 0
    for attempt in result.attempts:
        total += attempt.delay_ms
        assert attempt.cumulative_ms == total


# --- dead-letter cutoff --------------------------------------------------


def test_max_elapsed_cutoff_stops_schedule():
    result = schedule(jitter_bps=0, max_attempts=10, max_elapsed_ms=10_000)

    assert [a.delay_ms for a in result.attempts] == [1_000, 2_000, 4_000]
    assert result.dead_letter_reason == DEAD_LETTER_MAX_ELAPSED
    assert result.dead_letter_at_ms == 7_000


def test_retry_exactly_on_max_elapsed_is_kept():
    result = schedule(jitter_bps=0, max_attempts=10, max_elapsed_ms=7_000)

    assert result.dead_letter_at_ms == 7_000
    assert len(result.attempts) == 3
    assert result.dead_letter_reason == DEAD_LETTER_MAX_ELAPSED


def test_max_attempts_wins_when_reached_first():
    result = schedule(jitter_bps=0, max_attempts=3, max_elapsed_ms=7_000)

    assert len(result.attempts) == 3
    assert result.dead_letter_reason == DEAD_LETTER_MAX_ATTEMPTS


def test_zero_attempts_dead_letters_immediately():
    result = schedule(max_attempts=0)

    assert result.attempts == ()
    assert result.dead_letter_at_ms == 0
    assert result.dead_letter_reason == DEAD_LETTER_MAX_ATTEMPTS


def test_zero_max_elapsed_dead_letters_immediately():
    result = schedule(max_elapsed_ms=0)

    assert result.attempts == ()
    assert result.dead_letter_reason == DEAD_LETTER_MAX_ELAPSED


# --- next_retry_delay_ms -------------------------------------------------


def test_next_retry_delay_walks_schedule_then_dead_letters():
    result = schedule(jitter_bps=0, max_attempts=3)

    assert next_retry_delay_ms(result, 0) == 1_000
    assert next_retry_delay_ms(result, 1) == 2_000
    assert next_retry_delay_ms(result, 2) == 4_000
    assert next_retry_delay_ms(result, 3) is None
    assert next_retry_delay_ms(result, 99) is None


def test_next_retry_delay_rejects_invalid_inputs():
    result = schedule()

    with pytest.raises(TypeError, match="schedule"):
        next_retry_delay_ms({"attempts": []}, 0)
    with pytest.raises(TypeError, match="failed_attempts"):
        next_retry_delay_ms(result, True)
    with pytest.raises(TypeError, match="failed_attempts"):
        next_retry_delay_ms(result, 1.0)
    with pytest.raises(ValueError, match="failed_attempts"):
        next_retry_delay_ms(result, -1)


# --- validation ----------------------------------------------------------


@pytest.mark.parametrize("key", [None, 7, b"public-repo"])
def test_delivery_key_type_errors(key):
    with pytest.raises(TypeError, match="delivery_key"):
        compute_backoff_schedule(key)


@pytest.mark.parametrize("key", ["", "   "])
def test_delivery_key_empty_errors(key):
    with pytest.raises(ValueError, match="delivery_key"):
        compute_backoff_schedule(key)


@pytest.mark.parametrize(
    "field",
    ["base_delay_ms", "multiplier", "max_delay_ms", "jitter_bps", "max_attempts",
     "max_elapsed_ms"],
)
@pytest.mark.parametrize("value", [True, 1.5, "10"])
def test_integer_fields_reject_non_integers(field, value):
    with pytest.raises(TypeError, match=field):
        schedule(**{field: value})


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"base_delay_ms": 0}, "base_delay_ms"),
        ({"multiplier": 0}, "multiplier"),
        ({"max_delay_ms": 0}, "max_delay_ms"),
        ({"base_delay_ms": 5_000, "max_delay_ms": 4_999}, "max_delay_ms"),
        ({"jitter_bps": -1}, "jitter_bps"),
        ({"jitter_bps": 10_001}, "jitter_bps"),
        ({"max_attempts": -1}, "max_attempts"),
        ({"max_elapsed_ms": -1}, "max_elapsed_ms"),
    ],
)
def test_out_of_range_values(overrides, field):
    with pytest.raises(ValueError, match=field):
        schedule(**overrides)


def test_schedule_is_immutable():
    result = schedule()

    with pytest.raises(AttributeError):
        result.dead_letter_reason = "other"
    with pytest.raises(AttributeError):
        result.attempts[0].delay_ms = 0
