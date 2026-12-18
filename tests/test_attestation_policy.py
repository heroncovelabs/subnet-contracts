"""Deterministic tests for the fail-closed attestation policy evaluator."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.attestation_policy import evaluate_attestation_policy

PCR0 = "a1" * 32
PCR1 = "b2" * 32
OTHER = "c3" * 32
NOW = datetime(2026, 5, 20, 12, 0, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-05-20T12:00:00Z"
ISSUED_ISO = "2026-05-20T11:55:00Z"

EXPECTED_KEYS = [
    "allowed",
    "violations",
    "now_utc",
    "issued_at_utc",
    "age_seconds",
    "max_age_seconds",
    "checked_measurements",
]


def make_attestation(**overrides):
    attestation = {
        "measurements": {"pcr0": PCR0, "pcr1": PCR1},
        "issued_at": ISSUED_ISO,
        "issuer": {"vendor": "nitro", "key_id": "k-1"},
    }
    attestation.update(overrides)
    return attestation


def make_policy(**overrides):
    policy = {
        "expected_measurements": {"pcr0": PCR0, "pcr1": PCR1},
        "max_age_seconds": 600,
        "required_issuer_fields": {"vendor": "nitro", "key_id": None},
    }
    policy.update(overrides)
    return policy


def evaluate(attestation=None, policy=None, now=NOW_ISO):
    return evaluate_attestation_policy(
        make_attestation() if attestation is None else attestation,
        make_policy() if policy is None else policy,
        now_utc=now,
    )


def codes(result):
    return [v["code"] for v in result["violations"]]


# --- happy paths -----------------------------------------------------------


def test_valid_attestation_is_allowed_with_exact_output_shape():
    result = evaluate()
    assert list(result) == EXPECTED_KEYS
    assert result == {
        "allowed": True,
        "violations": [],
        "now_utc": NOW_ISO,
        "issued_at_utc": ISSUED_ISO,
        "age_seconds": 300,
        "max_age_seconds": 600,
        "checked_measurements": ["pcr0", "pcr1"],
    }


def test_digest_comparison_ignores_case_and_0x_prefix():
    attestation = make_attestation(
        measurements={"pcr0": "0x" + PCR0.upper(), "pcr1": PCR1}
    )
    assert evaluate(attestation)["allowed"] is True


def test_any_of_multiple_allowed_digests_matches():
    policy = make_policy(expected_measurements={"pcr0": [OTHER, PCR0]})
    assert evaluate(policy=policy)["allowed"] is True


def test_extra_measurements_and_issuer_fields_are_ignored():
    attestation = make_attestation(
        measurements={"pcr0": PCR0, "pcr1": PCR1, "pcr8": OTHER},
        issuer={"vendor": "nitro", "key_id": "k-1", "region": "eu"},
    )
    assert evaluate(attestation)["allowed"] is True


def test_required_issuer_fields_as_sequence_checks_presence_only():
    policy = make_policy(required_issuer_fields=["vendor", "key_id"])
    attestation = make_attestation(issuer={"vendor": "other", "key_id": "x"})
    assert evaluate(attestation, policy)["allowed"] is True


def test_age_exactly_at_limit_is_allowed():
    attestation = make_attestation(issued_at="2026-05-20T11:50:00Z")
    result = evaluate(attestation)
    assert result["allowed"] is True
    assert result["age_seconds"] == 600


def test_zero_max_age_allows_same_instant():
    policy = make_policy(max_age_seconds=0)
    attestation = make_attestation(issued_at=NOW_ISO)
    assert evaluate(attestation, policy)["allowed"] is True


@pytest.mark.parametrize(
    "issued_at",
    [
        ISSUED_ISO,
        "2026-05-20T13:55:00+02:00",
        datetime(2026, 5, 20, 11, 55),
        NOW - timedelta(minutes=5),
        (NOW - timedelta(minutes=5)).timestamp(),
        int((NOW - timedelta(minutes=5)).timestamp()),
    ],
)
def test_equivalent_issued_at_representations(issued_at):
    result = evaluate(make_attestation(issued_at=issued_at))
    assert result["allowed"] is True
    assert result["issued_at_utc"] == ISSUED_ISO


@pytest.mark.parametrize("now", [NOW_ISO, NOW, NOW.timestamp(), "2026-05-20T14:00:00+02:00"])
def test_equivalent_now_representations(now):
    assert evaluate(now=now) == evaluate()


def test_deterministic_and_does_not_mutate_inputs():
    attestation = make_attestation()
    policy = make_policy()
    before = (copy.deepcopy(attestation), copy.deepcopy(policy))
    first = evaluate(attestation, policy)
    second = evaluate(attestation, policy)
    assert first == second
    assert (attestation, policy) == before


# --- measurement failures --------------------------------------------------


def test_mismatched_measurement_is_denied():
    attestation = make_attestation(measurements={"pcr0": OTHER, "pcr1": PCR1})
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert result["violations"] == [
        {
            "code": "measurement_mismatch",
            "field": "measurements.pcr0",
            "detail": "digest does not match policy",
        }
    ]


def test_missing_measurement_is_denied():
    result = evaluate(make_attestation(measurements={"pcr1": PCR1}))
    assert result["allowed"] is False
    assert codes(result) == ["missing_measurement"]
    assert result["violations"][0]["field"] == "measurements.pcr0"


@pytest.mark.parametrize("value", [None, "", "zz" * 32, "abc", 123, b"\xa1" * 32])
def test_malformed_measurement_value_is_denied(value):
    result = evaluate(make_attestation(measurements={"pcr0": value, "pcr1": PCR1}))
    assert result["allowed"] is False
    assert codes(result) == ["invalid_measurement"]


@pytest.mark.parametrize("measurements", [None, [PCR0, PCR1], PCR0])
def test_non_mapping_measurements_is_denied(measurements):
    result = evaluate(make_attestation(measurements=measurements))
    assert result["allowed"] is False
    assert codes(result) == ["invalid_measurements"]


def test_missing_measurements_key_is_denied():
    attestation = make_attestation()
    del attestation["measurements"]
    assert codes(evaluate(attestation)) == ["invalid_measurements"]


# --- freshness failures ----------------------------------------------------


def test_stale_attestation_is_denied():
    attestation = make_attestation(issued_at="2026-05-20T11:49:59Z")
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert result["age_seconds"] == 601
    assert codes(result) == ["attestation_expired"]


def test_sub_second_staleness_is_denied():
    attestation = make_attestation(issued_at="2026-05-20T11:49:59.999Z")
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert result["age_seconds"] == 600
    assert codes(result) == ["attestation_expired"]


def test_future_issued_at_is_denied():
    attestation = make_attestation(issued_at="2026-05-20T12:00:01Z")
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert result["age_seconds"] == -1
    assert codes(result) == ["issued_in_future"]


def test_missing_issued_at_is_denied():
    attestation = make_attestation()
    del attestation["issued_at"]
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert codes(result) == ["missing_issued_at"]
    assert result["issued_at_utc"] is None
    assert result["age_seconds"] is None


@pytest.mark.parametrize("issued_at", ["", "yesterday", None, True, 1e20, [1]])
def test_malformed_issued_at_is_denied(issued_at):
    result = evaluate(make_attestation(issued_at=issued_at))
    assert result["allowed"] is False
    assert codes(result) == ["invalid_issued_at"]
    assert result["issued_at_utc"] is None


# --- issuer failures -------------------------------------------------------


def test_issuer_value_mismatch_is_denied():
    attestation = make_attestation(issuer={"vendor": "sev", "key_id": "k-1"})
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert result["violations"] == [
        {
            "code": "issuer_field_mismatch",
            "field": "issuer.vendor",
            "detail": "value does not match policy",
        }
    ]


@pytest.mark.parametrize("key_id", [None, "", "   ", 7])
def test_empty_or_non_string_issuer_field_is_denied(key_id):
    attestation = make_attestation(issuer={"vendor": "nitro", "key_id": key_id})
    assert codes(evaluate(attestation)) == ["missing_issuer_field"]


def test_absent_issuer_field_is_denied():
    attestation = make_attestation(issuer={"vendor": "nitro"})
    result = evaluate(attestation)
    assert codes(result) == ["missing_issuer_field"]
    assert result["violations"][0]["field"] == "issuer.key_id"


@pytest.mark.parametrize("issuer", [None, "nitro", ["vendor"]])
def test_non_mapping_issuer_is_denied(issuer):
    assert codes(evaluate(make_attestation(issuer=issuer))) == ["invalid_issuer"]


# --- combined / structural failures ----------------------------------------


def test_all_violations_are_reported_in_deterministic_order():
    attestation = {
        "measurements": {"pcr1": OTHER},
        "issued_at": "2026-05-20T10:00:00Z",
        "issuer": {},
    }
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert [(v["code"], v["field"]) for v in result["violations"]] == [
        ("missing_measurement", "measurements.pcr0"),
        ("measurement_mismatch", "measurements.pcr1"),
        ("attestation_expired", "issued_at"),
        ("missing_issuer_field", "issuer.key_id"),
        ("missing_issuer_field", "issuer.vendor"),
    ]


@pytest.mark.parametrize("attestation", [{}, [], "doc", 0])
def test_empty_or_non_mapping_attestation_is_denied(attestation):
    result = evaluate(attestation)
    assert result["allowed"] is False
    assert result["violations"]


def test_non_mapping_attestation_reports_single_violation():
    result = evaluate("not-a-document")
    assert codes(result) == ["invalid_attestation"]
    assert result["max_age_seconds"] == 600
    assert result["checked_measurements"] == ["pcr0", "pcr1"]


# --- policy and argument validation ----------------------------------------


def test_now_utc_is_keyword_only():
    with pytest.raises(TypeError):
        evaluate_attestation_policy(make_attestation(), make_policy(), NOW_ISO)


@pytest.mark.parametrize(
    "now, exc",
    [("not a time", ValueError), (True, TypeError), (None, TypeError)],
)
def test_invalid_now_raises(now, exc):
    with pytest.raises(exc, match="now_utc"):
        evaluate(now=now)


def test_non_mapping_policy_raises():
    with pytest.raises(TypeError, match="policy"):
        evaluate(policy=[("max_age_seconds", 10)])


@pytest.mark.parametrize(
    "expected",
    [None, {}, {"pcr0": "nothex"}, {"pcr0": []}, {"pcr0": [PCR0, None]}, {"": PCR0}],
)
def test_invalid_expected_measurements_raise(expected):
    with pytest.raises(ValueError, match="expected_measurements"):
        evaluate(policy=make_policy(expected_measurements=expected))


@pytest.mark.parametrize(
    "max_age, exc",
    [(None, TypeError), (True, TypeError), (1.5, TypeError), ("60", TypeError), (-1, ValueError)],
)
def test_invalid_max_age_raises(max_age, exc):
    with pytest.raises(exc, match="max_age_seconds"):
        evaluate(policy=make_policy(max_age_seconds=max_age))


def test_missing_max_age_raises():
    policy = make_policy()
    del policy["max_age_seconds"]
    with pytest.raises(TypeError, match="max_age_seconds"):
        evaluate(policy=policy)


@pytest.mark.parametrize(
    "required, exc",
    [
        (None, TypeError),
        ("vendor", TypeError),
        ([], ValueError),
        ({}, ValueError),
        ([""], ValueError),
        ({"vendor": 1}, TypeError),
    ],
)
def test_invalid_required_issuer_fields_raise(required, exc):
    with pytest.raises(exc, match="required_issuer_fields"):
        evaluate(policy=make_policy(required_issuer_fields=required))
