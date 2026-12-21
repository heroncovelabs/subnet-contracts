"""Deterministic tests for the spend-approval expiry and nonce guard."""

import pytest

from subnet_contracts.spend_approval_expiry_guard import (
    APPROVED,
    CLOCK_REGRESSION,
    EXPIRED,
    INVALID_WINDOW,
    MALFORMED,
    MAX_NONCE_LENGTH,
    MIN_NONCE_LENGTH,
    NOT_YET_VALID,
    REPLAYED,
    TTL_EXCEEDED,
    ApprovalDecision,
    SpendApprovalGuard,
)

ISSUED = 1_800_000_000
TTL = 600
NONCE = "public-repo-grant-0001"


def grant(nonce=NONCE, issued_at=ISSUED, expires_at=ISSUED + TTL):
    return {"nonce": nonce, "issued_at": issued_at, "expires_at": expires_at}


def make_guard(max_ttl_seconds=TTL, clock_skew_seconds=0):
    return SpendApprovalGuard(max_ttl_seconds, clock_skew_seconds=clock_skew_seconds)


def test_fresh_grant_is_approved_and_consumed_once():
    guard = make_guard()
    decision = guard.consume(grant(), ISSUED + 10)
    assert decision == ApprovalDecision(
        allowed=True, reason=APPROVED, detail="", nonce=NONCE
    )
    assert guard.consumed_count == 1


def test_replayed_grant_fails_closed():
    guard = make_guard()
    assert guard.consume(grant(), ISSUED).allowed
    replay = guard.consume(grant(), ISSUED + 1)
    assert not replay.allowed
    assert replay.reason == REPLAYED
    assert replay.nonce == NONCE


def test_replay_with_altered_window_is_still_rejected():
    guard = make_guard()
    assert guard.consume(grant(), ISSUED).allowed
    reissued = grant(issued_at=ISSUED + 5, expires_at=ISSUED + 100)
    assert guard.consume(reissued, ISSUED + 6).reason == REPLAYED


def test_distinct_nonces_are_independent():
    guard = make_guard()
    assert guard.consume(grant(nonce="private-repo-grant-0001"), ISSUED).allowed
    assert guard.consume(grant(nonce="private-repo-grant-0002"), ISSUED).allowed
    assert guard.consumed_count == 2


def test_check_does_not_consume():
    guard = make_guard()
    assert guard.check(grant(), ISSUED).allowed
    assert guard.check(grant(), ISSUED).allowed
    assert guard.consumed_count == 0
    assert guard.consume(grant(), ISSUED).allowed
    assert guard.check(grant(), ISSUED).reason == REPLAYED


def test_expiry_boundary_is_exclusive():
    guard = make_guard()
    assert guard.check(grant(), ISSUED + TTL - 1).allowed
    stale = guard.consume(grant(), ISSUED + TTL)
    assert not stale.allowed
    assert stale.reason == EXPIRED
    assert guard.consumed_count == 0


def test_issued_at_boundary_is_inclusive():
    guard = make_guard()
    assert guard.check(grant(), ISSUED).allowed
    early = guard.check(grant(), ISSUED - 1)
    assert early.reason == NOT_YET_VALID


def test_clock_skew_tolerates_early_arrival_only():
    guard = make_guard(clock_skew_seconds=30)
    assert guard.check(grant(), ISSUED - 30).allowed
    assert guard.check(grant(), ISSUED - 31).reason == NOT_YET_VALID
    assert guard.check(grant(), ISSUED + TTL).reason == EXPIRED


def test_ttl_limit_is_enforced():
    guard = make_guard()
    assert guard.check(grant(expires_at=ISSUED + TTL), ISSUED).allowed
    too_long = guard.check(grant(expires_at=ISSUED + TTL + 1), ISSUED)
    assert too_long.reason == TTL_EXCEEDED


@pytest.mark.parametrize("expires_at", [ISSUED, ISSUED - 1])
def test_non_positive_window_is_rejected(expires_at):
    decision = make_guard().check(grant(expires_at=expires_at), ISSUED)
    assert decision.reason == INVALID_WINDOW


@pytest.mark.parametrize(
    "bad_grant",
    [
        None,
        "not a mapping",
        [("nonce", NONCE)],
        {"nonce": NONCE, "issued_at": ISSUED},
        {**grant(), "amount": 5},
        grant(nonce=12345678901234567),
        grant(nonce="a" * (MIN_NONCE_LENGTH - 1)),
        grant(nonce="a" * (MAX_NONCE_LENGTH + 1)),
        grant(nonce="graded grant nonce with spaces"),
        grant(nonce="graded-grant-nonce\n"),
        grant(issued_at=True),
        grant(issued_at=-1),
        grant(issued_at=float(ISSUED)),
        grant(expires_at="1800000600"),
        grant(expires_at=None),
    ],
)
def test_malformed_grants_fail_closed(bad_grant):
    guard = make_guard()
    decision = guard.consume(bad_grant, ISSUED)
    assert decision.allowed is False
    assert decision.reason == MALFORMED
    assert decision.detail
    assert guard.consumed_count == 0


def test_nonce_length_bounds_are_inclusive():
    guard = make_guard()
    assert guard.check(grant(nonce="a" * MIN_NONCE_LENGTH), ISSUED).allowed
    assert guard.check(grant(nonce="b" * MAX_NONCE_LENGTH), ISSUED).allowed


def test_clock_regression_after_consume_is_denied():
    guard = make_guard()
    assert guard.consume(grant(), ISSUED + 100).allowed
    other = grant(nonce="public-repo-grant-0002")
    assert guard.check(other, ISSUED + 50).reason == CLOCK_REGRESSION


def test_prune_forgets_only_expired_nonces():
    guard = make_guard()
    assert guard.consume(grant(), ISSUED).allowed
    later = grant(
        nonce="public-repo-grant-0002",
        issued_at=ISSUED + 100,
        expires_at=ISSUED + 100 + TTL,
    )
    assert guard.consume(later, ISSUED + 100).allowed
    assert guard.prune(ISSUED + TTL - 1) == 0
    assert guard.prune(ISSUED + TTL) == 1
    assert guard.consumed_count == 1
    assert guard.check(later, ISSUED + TTL).reason == REPLAYED


def test_pruned_grant_cannot_be_replayed_by_rewinding_clock():
    guard = make_guard()
    assert guard.consume(grant(), ISSUED).allowed
    assert guard.prune(ISSUED + TTL) == 1
    assert guard.consume(grant(), ISSUED + TTL).reason == EXPIRED
    assert guard.consume(grant(), ISSUED + 1).reason == CLOCK_REGRESSION
    with pytest.raises(ValueError, match="backwards"):
        guard.prune(ISSUED)


def test_denied_consume_does_not_record_nonce():
    guard = make_guard()
    assert guard.consume(grant(), ISSUED - 1).reason == NOT_YET_VALID
    assert guard.consumed_count == 0
    assert guard.consume(grant(), ISSUED).allowed


def test_evaluation_order_is_deterministic():
    guard = make_guard()
    # Invalid window takes precedence over timing problems.
    assert guard.check(grant(expires_at=ISSUED), ISSUED + 10_000).reason == INVALID_WINDOW
    # TTL is checked before expiry.
    long_lived = grant(expires_at=ISSUED + TTL * 2)
    assert guard.check(long_lived, ISSUED + TTL * 3).reason == TTL_EXCEEDED
    # Expiry is reported before replay.
    assert guard.consume(grant(), ISSUED).allowed
    assert guard.check(grant(), ISSUED + TTL).reason == EXPIRED


def test_grant_mapping_is_not_mutated():
    original = grant()
    snapshot = dict(original)
    make_guard().consume(original, ISSUED)
    assert original == snapshot


def test_repeated_evaluation_is_deterministic():
    results = [make_guard().consume(grant(), ISSUED + 1) for _ in range(3)]
    assert results[0] == results[1] == results[2]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"max_ttl_seconds": 0}, ValueError),
        ({"max_ttl_seconds": -1}, ValueError),
        ({"max_ttl_seconds": 1.5}, TypeError),
        ({"max_ttl_seconds": True}, TypeError),
        ({"max_ttl_seconds": TTL, "clock_skew_seconds": -1}, ValueError),
        ({"max_ttl_seconds": TTL, "clock_skew_seconds": "5"}, TypeError),
    ],
)
def test_invalid_configuration_is_rejected(kwargs, error):
    with pytest.raises(error):
        SpendApprovalGuard(**kwargs)


@pytest.mark.parametrize(
    ("now", "error"),
    [(-1, ValueError), (1.0, TypeError), (False, TypeError), ("0", TypeError)],
)
def test_invalid_now_is_rejected(now, error):
    guard = make_guard()
    with pytest.raises(error):
        guard.check(grant(), now)
    with pytest.raises(error):
        guard.consume(grant(), now)
    with pytest.raises(error):
        guard.prune(now)
