"""Deterministic tests for the client connector retry policy."""

import pytest

from subnet_contracts.client_connector_retry_policy import (
    RetryDecision,
    RetryOutcome,
    RetryPolicy,
    backoff_delay,
    backoff_schedule,
    call_with_retry,
    decide_retry,
    is_idempotent_call,
)


def scripted_send(statuses):
    """Return a ``send`` callable replaying ``statuses`` plus a call log."""

    remaining = list(statuses)
    calls = []

    def send():
        calls.append(len(calls) + 1)
        return remaining.pop(0)

    return send, calls


def recording_sleep():
    delays = []
    return delays.append, delays


# --- idempotency classification -------------------------------------------


@pytest.mark.parametrize("method", ["GET", "get", " Head "])
def test_read_methods_are_idempotent(method):
    assert is_idempotent_call(method) is True


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutating_methods_are_not_idempotent(method):
    assert is_idempotent_call(method) is False


def test_quote_operation_is_idempotent_even_over_post():
    assert is_idempotent_call("POST", "quote") is True
    assert is_idempotent_call("POST", " Quote ") is True
    assert is_idempotent_call("POST", "submit_order") is False


@pytest.mark.parametrize("method", ["", "   ", "GE T", "G3T"])
def test_invalid_method_rejected(method):
    with pytest.raises(ValueError):
        is_idempotent_call(method)


def test_non_string_method_rejected():
    with pytest.raises(TypeError):
        is_idempotent_call(None)


def test_invalid_operation_rejected():
    with pytest.raises(TypeError):
        is_idempotent_call("POST", 7)
    with pytest.raises(ValueError):
        is_idempotent_call("POST", "  ")


# --- policy validation ----------------------------------------------------


def test_default_policy_values():
    policy = RetryPolicy()
    assert policy.max_attempts == 3
    assert policy.retryable_statuses == frozenset({502, 503})


def test_retryable_statuses_normalized_to_frozenset():
    policy = RetryPolicy(retryable_statuses=[503, 502, 503])
    assert policy.retryable_statuses == frozenset({502, 503})


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"max_attempts": 0}, ValueError),
        ({"max_attempts": True}, TypeError),
        ({"max_attempts": 2.0}, TypeError),
        ({"base_delay_s": -0.1}, ValueError),
        ({"base_delay_s": "1"}, TypeError),
        ({"base_delay_s": float("nan")}, ValueError),
        ({"multiplier": 0.5}, ValueError),
        ({"multiplier": float("inf")}, ValueError),
        ({"max_delay_s": 0.1}, ValueError),
        ({"retryable_statuses": "502"}, TypeError),
        ({"retryable_statuses": 5}, TypeError),
        ({"retryable_statuses": {429}}, ValueError),
        ({"retryable_statuses": {700}}, ValueError),
        ({"retryable_statuses": {True}}, TypeError),
    ],
)
def test_invalid_policy_rejected(kwargs, error):
    with pytest.raises(error):
        RetryPolicy(**kwargs)


def test_policy_is_immutable():
    policy = RetryPolicy()
    with pytest.raises(AttributeError):
        policy.max_attempts = 9


# --- backoff --------------------------------------------------------------


def test_backoff_is_exponential_and_capped():
    policy = RetryPolicy(max_attempts=7, base_delay_s=0.5, max_delay_s=8.0)
    assert backoff_schedule(policy) == (0.5, 1.0, 2.0, 4.0, 8.0, 8.0)


def test_backoff_with_custom_multiplier():
    policy = RetryPolicy(max_attempts=4, base_delay_s=1, multiplier=3, max_delay_s=100)
    assert backoff_schedule(policy) == (1.0, 3.0, 9.0)


def test_single_attempt_policy_has_empty_schedule():
    assert backoff_schedule(RetryPolicy(max_attempts=1)) == ()


def test_backoff_delay_rejects_out_of_range_retry_numbers():
    policy = RetryPolicy(max_attempts=3)
    with pytest.raises(ValueError):
        backoff_delay(0, policy)
    with pytest.raises(ValueError):
        backoff_delay(3, policy)
    with pytest.raises(TypeError):
        backoff_delay(1.0, policy)


def test_backoff_schedule_is_repeatable():
    policy = RetryPolicy(max_attempts=5)
    assert backoff_schedule(policy) == backoff_schedule(policy)


# --- single decisions -----------------------------------------------------


@pytest.mark.parametrize("status", [502, 503])
def test_get_retried_on_gateway_errors(status):
    assert decide_retry("GET", status, 1) == RetryDecision(
        retry=True, delay_s=0.5, reason="retryable_status"
    )


def test_quote_post_retried_on_gateway_error():
    decision = decide_retry("POST", 503, 2, operation="quote")
    assert decision == RetryDecision(retry=True, delay_s=1.0, reason="retryable_status")


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutating_call_never_blindly_retried(method):
    assert decide_retry(method, 503, 1) == RetryDecision(
        retry=False, delay_s=0.0, reason="unsafe_method"
    )


@pytest.mark.parametrize("status", [500, 504, 404, 429])
def test_other_errors_not_retried(status):
    assert decide_retry("GET", status, 1) == RetryDecision(
        retry=False, delay_s=0.0, reason="status_not_retryable"
    )


@pytest.mark.parametrize("status", [200, 204, 304])
def test_success_not_retried(status):
    assert decide_retry("POST", status, 1).reason == "success"


def test_last_attempt_reports_exhaustion():
    assert decide_retry("GET", 502, 3) == RetryDecision(
        retry=False, delay_s=0.0, reason="attempts_exhausted"
    )


def test_custom_retryable_statuses_respected():
    policy = RetryPolicy(retryable_statuses={500})
    assert decide_retry("GET", 500, 1, policy=policy).retry is True
    assert decide_retry("GET", 502, 1, policy=policy).retry is False


@pytest.mark.parametrize(
    "status, attempt, error",
    [
        (99, 1, ValueError),
        (600, 1, ValueError),
        ("503", 1, TypeError),
        (True, 1, TypeError),
        (503, 0, ValueError),
        (503, 4, ValueError),
        (503, 1.0, TypeError),
    ],
)
def test_invalid_decision_inputs_rejected(status, attempt, error):
    with pytest.raises(error):
        decide_retry("GET", status, attempt)


# --- driven calls ---------------------------------------------------------


def test_get_recovers_after_transient_failures():
    send, calls = scripted_send([502, 503, 200])
    sleep, slept = recording_sleep()
    outcome = call_with_retry(send, sleep, "GET")
    assert outcome == RetryOutcome(
        status=200, attempts=3, delays_s=(0.5, 1.0), reason="success"
    )
    assert calls == [1, 2, 3]
    assert slept == [0.5, 1.0]


def test_get_gives_up_after_max_attempts():
    send, calls = scripted_send([503, 503, 503, 200])
    sleep, slept = recording_sleep()
    outcome = call_with_retry(send, sleep, "GET")
    assert outcome == RetryOutcome(
        status=503, attempts=3, delays_s=(0.5, 1.0), reason="attempts_exhausted"
    )
    assert len(calls) == 3
    assert slept == [0.5, 1.0]


def test_mutating_post_sent_exactly_once():
    send, calls = scripted_send([503, 200])
    sleep, slept = recording_sleep()
    outcome = call_with_retry(send, sleep, "POST")
    assert outcome == RetryOutcome(
        status=503, attempts=1, delays_s=(), reason="unsafe_method"
    )
    assert calls == [1]
    assert slept == []


def test_quote_post_retried_until_success():
    send, calls = scripted_send([502, 200])
    sleep, slept = recording_sleep()
    outcome = call_with_retry(send, sleep, "POST", operation="quote")
    assert outcome.status == 200
    assert outcome.attempts == 2
    assert slept == [0.5]


def test_non_retryable_error_returned_immediately():
    send, calls = scripted_send([404])
    sleep, slept = recording_sleep()
    outcome = call_with_retry(send, sleep, "GET")
    assert outcome.reason == "status_not_retryable"
    assert calls == [1]
    assert slept == []


def test_invalid_status_from_send_raises():
    send, _ = scripted_send(["oops"])
    sleep, _ = recording_sleep()
    with pytest.raises(TypeError):
        call_with_retry(send, sleep, "GET")


def test_invalid_call_shape_rejected_before_sending():
    send, calls = scripted_send([200])
    sleep, _ = recording_sleep()
    with pytest.raises(ValueError):
        call_with_retry(send, sleep, "")
    assert calls == []
    with pytest.raises(TypeError):
        call_with_retry(None, sleep, "GET")
    with pytest.raises(TypeError):
        call_with_retry(send, None, "GET")


def test_driven_calls_are_deterministic():
    policy = RetryPolicy(max_attempts=4, base_delay_s=0.25)
    outcomes = []
    for _ in range(3):
        send, _ = scripted_send([503, 502, 503, 200])
        sleep, _ = recording_sleep()
        outcomes.append(call_with_retry(send, sleep, "HEAD", policy=policy))
    assert outcomes[0] == outcomes[1] == outcomes[2]
    assert outcomes[0].delays_s == (0.25, 0.5, 1.0)
