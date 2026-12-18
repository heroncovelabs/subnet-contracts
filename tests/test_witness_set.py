import hashlib
import itertools

import pytest

from subnet_contracts.witness_set import evaluate_witness_quorum

PAYLOAD = hashlib.sha256(b'{"ok":true}').hexdigest()
OTHER = hashlib.sha256(b'{"ok":false}').hexdigest()
TRUSTED = ["alice", "bob", "carol"]


def _att(witness, digest=PAYLOAD):
    return {"witness": witness, "sha256": digest}


def _evaluate(attestations, *, trusted=TRUSTED, threshold=2, payload=PAYLOAD):
    return evaluate_witness_quorum(
        payload, attestations, trusted_witnesses=trusted, threshold=threshold
    )


def test_quorum_met_with_exact_threshold():
    result = _evaluate([_att("alice"), _att("bob")])
    assert result == {
        "quorum_met": True,
        "threshold": 2,
        "approvals": 2,
        "accepted": ["alice", "bob"],
        "untrusted": [],
        "duplicates": [],
        "mismatched": [],
        "errors": [],
    }


def test_quorum_met_with_all_witnesses():
    result = _evaluate([_att("carol"), _att("alice"), _att("bob")], threshold=3)
    assert result["quorum_met"] is True
    assert result["approvals"] == 3
    assert result["accepted"] == ["alice", "bob", "carol"]


def test_quorum_not_met_below_threshold():
    result = _evaluate([_att("alice")])
    assert result["quorum_met"] is False
    assert result["approvals"] == 1
    assert result["errors"] == []


def test_no_attestations():
    result = _evaluate([], threshold=1)
    assert result["quorum_met"] is False
    assert result["approvals"] == 0
    assert result["accepted"] == []


def test_mismatched_digest_rejected():
    result = _evaluate([_att("alice"), _att("bob", OTHER)])
    assert result["quorum_met"] is False
    assert result["accepted"] == ["alice"]
    assert result["mismatched"] == ["bob"]
    assert result["errors"] == ["witness 'bob': digest does not match payload_sha256"]


@pytest.mark.parametrize("digest", [None, "", "abc", PAYLOAD[:-1] + "z", 42])
def test_invalid_attested_digest_counts_as_mismatch(digest):
    result = _evaluate([_att("alice", digest)], threshold=1)
    assert result["quorum_met"] is False
    assert result["mismatched"] == ["alice"]


def test_missing_digest_counts_as_mismatch():
    result = _evaluate([{"witness": "alice"}], threshold=1)
    assert result["mismatched"] == ["alice"]


def test_digest_comparison_is_case_insensitive():
    result = _evaluate([_att("alice", PAYLOAD.upper()), _att("bob")], payload=PAYLOAD.upper())
    assert result["quorum_met"] is True
    assert result["accepted"] == ["alice", "bob"]


def test_untrusted_witness_does_not_count():
    result = _evaluate([_att("alice"), _att("mallory")])
    assert result["quorum_met"] is False
    assert result["accepted"] == ["alice"]
    assert result["untrusted"] == ["mallory"]
    assert result["errors"] == ["witness 'mallory': not a trusted witness"]


def test_duplicate_witness_rejected_even_when_all_copies_match():
    result = _evaluate([_att("alice"), _att("alice"), _att("bob")])
    assert result["quorum_met"] is False
    assert result["accepted"] == ["bob"]
    assert result["duplicates"] == ["alice"]
    assert result["errors"] == ["witness 'alice': attested 2 times"]


def test_duplicate_witness_cannot_reach_threshold_alone():
    result = _evaluate([_att("alice")] * 3, threshold=1)
    assert result["quorum_met"] is False
    assert result["duplicates"] == ["alice"]


def test_equivocating_witness_reported_as_duplicate_not_mismatch():
    result = _evaluate([_att("alice", OTHER), _att("alice"), _att("bob")], threshold=1)
    assert result["quorum_met"] is True
    assert result["duplicates"] == ["alice"]
    assert result["mismatched"] == []


def test_untrusted_duplicate_reported_as_untrusted():
    result = _evaluate([_att("mallory"), _att("mallory")], threshold=1)
    assert result["untrusted"] == ["mallory"]
    assert result["duplicates"] == []


def test_malformed_attestations_reported_in_input_order():
    result = _evaluate(
        ["not-a-mapping", {"sha256": PAYLOAD}, _att(""), _att(7), _att("alice")],
        threshold=1,
    )
    assert result["quorum_met"] is True
    assert result["accepted"] == ["alice"]
    assert result["errors"] == [
        "attestations[0]: must be a mapping",
        "attestations[1].witness: must be a non-empty string",
        "attestations[2].witness: must be a non-empty string",
        "attestations[3].witness: must be a non-empty string",
    ]


def test_result_independent_of_attestation_order():
    attestations = [
        _att("alice"),
        _att("bob", OTHER),
        _att("carol"),
        _att("carol"),
        _att("mallory"),
    ]
    expected = _evaluate(attestations, threshold=1)
    for permutation in itertools.permutations(attestations):
        assert _evaluate(list(permutation), threshold=1) == expected
    assert expected["accepted"] == ["alice"]
    assert expected["errors"] == [
        "witness 'bob': digest does not match payload_sha256",
        "witness 'carol': attested 2 times",
        "witness 'mallory': not a trusted witness",
    ]


def test_accepts_generators_and_sets():
    result = evaluate_witness_quorum(
        PAYLOAD,
        (_att(name) for name in ("bob", "alice")),
        trusted_witnesses={"alice", "bob"},
        threshold=2,
    )
    assert result["quorum_met"] is True


def test_duplicate_trusted_ids_collapse():
    result = _evaluate([_att("alice")], trusted=["alice", "alice"], threshold=1)
    assert result["quorum_met"] is True


def test_inputs_not_mutated():
    attestations = [_att("alice"), _att("bob")]
    trusted = list(TRUSTED)
    _evaluate(attestations, trusted=trusted)
    assert attestations == [_att("alice"), _att("bob")]
    assert trusted == TRUSTED


@pytest.mark.parametrize("payload", [None, "", "abc", PAYLOAD + "0", "g" * 64, b"x" * 64])
def test_invalid_payload_digest_raises(payload):
    with pytest.raises(ValueError, match="payload_sha256"):
        _evaluate([_att("alice")], payload=payload)


@pytest.mark.parametrize("threshold", [0, -1, 4])
def test_threshold_out_of_range_raises(threshold):
    with pytest.raises(ValueError, match="threshold"):
        _evaluate([_att("alice")], threshold=threshold)


@pytest.mark.parametrize("threshold", [True, 1.0, "2", None])
def test_threshold_wrong_type_raises(threshold):
    with pytest.raises(TypeError, match="threshold"):
        _evaluate([_att("alice")], threshold=threshold)


def test_empty_trusted_set_raises():
    with pytest.raises(ValueError, match="threshold"):
        _evaluate([], trusted=[], threshold=1)


@pytest.mark.parametrize("trusted", ["alice", ["alice", ""], ["alice", 3]])
def test_invalid_trusted_witnesses_raise(trusted):
    with pytest.raises(TypeError, match="trusted_witnesses"):
        _evaluate([], trusted=trusted, threshold=1)
