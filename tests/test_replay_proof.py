import copy
import hashlib
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.canonical_json import canonical_sha256
from subnet_contracts.replay_proof import (
    REPLAY_PROOF_SCHEMA,
    build_replay_proof,
    verify_replay_proof,
)

CONTRACT = hashlib.sha256(b"contract-v1").hexdigest()
RECORDED = "2026-01-01T00:00:00Z"
INPUT = b'{"prompt":"hello"}'
OUTPUT = b'{"answer":"world"}'


def _proof(**overrides):
    kwargs = {"contract_sha256": CONTRACT, "recorded_at": RECORDED, **overrides}
    return build_replay_proof(INPUT, OUTPUT, **kwargs)


def _reseal(proof):
    body = {k: v for k, v in proof.items() if k != "proof_sha256"}
    return {**body, "proof_sha256": canonical_sha256(body)}


def test_build_shape_and_values():
    proof = _proof()
    assert list(proof) == [
        "schema_version",
        "contract_sha256",
        "recorded_at",
        "input_sha256",
        "input_size_bytes",
        "output_sha256",
        "output_size_bytes",
        "proof_sha256",
    ]
    assert proof["schema_version"] == REPLAY_PROOF_SCHEMA
    assert proof["contract_sha256"] == CONTRACT
    assert proof["recorded_at"] == RECORDED
    assert proof["input_sha256"] == hashlib.sha256(INPUT).hexdigest()
    assert proof["input_size_bytes"] == len(INPUT)
    assert proof["output_sha256"] == hashlib.sha256(OUTPUT).hexdigest()
    assert proof["output_size_bytes"] == len(OUTPUT)
    body = {k: v for k, v in proof.items() if k != "proof_sha256"}
    assert proof["proof_sha256"] == canonical_sha256(body)


def test_build_is_deterministic():
    assert _proof() == _proof()


def test_build_accepts_bytes_like_payloads():
    proof = build_replay_proof(
        bytearray(INPUT), memoryview(OUTPUT), contract_sha256=CONTRACT, recorded_at=RECORDED
    )
    assert proof == _proof()


def test_build_empty_payloads():
    proof = build_replay_proof(b"", b"", contract_sha256=CONTRACT, recorded_at=RECORDED)
    assert proof["input_size_bytes"] == 0
    assert proof["input_sha256"] == hashlib.sha256(b"").hexdigest()
    assert verify_replay_proof(proof, b"", b"")["valid"] is True


@pytest.mark.parametrize(
    "recorded_at",
    [
        "2026-01-01T00:00:00Z",
        "2026-01-01T00:00:00z",
        " 2026-01-01T00:00:00+00:00 ",
        "2026-01-01T02:00:00+02:00",
        datetime(2026, 1, 1),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2025, 12, 31, 19, tzinfo=timezone(timedelta(hours=-5))),
    ],
)
def test_recorded_at_is_normalized_to_utc(recorded_at):
    assert _proof(recorded_at=recorded_at)["recorded_at"] == "2026-01-01T00:00:00Z"


def test_recorded_at_changes_seal():
    later = _proof(recorded_at="2026-01-01T00:00:01Z")
    assert later["proof_sha256"] != _proof()["proof_sha256"]


@pytest.mark.parametrize("recorded_at", ["", "not-a-date", "2026-13-01T00:00:00Z"])
def test_recorded_at_invalid_string(recorded_at):
    with pytest.raises(ValueError):
        _proof(recorded_at=recorded_at)


@pytest.mark.parametrize("recorded_at", [None, 1767225600, b"2026-01-01"])
def test_recorded_at_invalid_type(recorded_at):
    with pytest.raises(TypeError):
        _proof(recorded_at=recorded_at)


@pytest.mark.parametrize("contract", ["", "abc", CONTRACT.upper(), CONTRACT + "0", "g" * 64])
def test_contract_sha256_invalid_value(contract):
    with pytest.raises(ValueError):
        _proof(contract_sha256=contract)


@pytest.mark.parametrize("contract", [None, CONTRACT.encode()])
def test_contract_sha256_invalid_type(contract):
    with pytest.raises(TypeError):
        _proof(contract_sha256=contract)


@pytest.mark.parametrize("payloads", [("text", OUTPUT), (INPUT, None), ([1], OUTPUT)])
def test_build_rejects_non_bytes(payloads):
    with pytest.raises(TypeError):
        build_replay_proof(*payloads, contract_sha256=CONTRACT, recorded_at=RECORDED)


def test_verify_happy_path():
    assert verify_replay_proof(_proof(), INPUT, OUTPUT) == {
        "valid": True,
        "proof_intact": True,
        "input_match": True,
        "output_match": True,
        "errors": [],
    }


def test_verify_does_not_mutate_proof():
    proof = _proof()
    snapshot = copy.deepcopy(proof)
    verify_replay_proof(proof, INPUT, OUTPUT)
    assert proof == snapshot


def test_verify_output_mismatch():
    report = verify_replay_proof(_proof(), INPUT, b'{"answer":"other"}')
    assert report["valid"] is False
    assert report["proof_intact"] is True
    assert report["input_match"] is True
    assert report["output_match"] is False
    assert report["errors"] == ["output does not match proof"]


def test_verify_input_mismatch():
    report = verify_replay_proof(_proof(), b"other", OUTPUT)
    assert report["input_match"] is False
    assert report["output_match"] is True
    assert report["errors"] == ["input does not match proof"]


def test_verify_swapped_payloads():
    report = verify_replay_proof(_proof(), OUTPUT, INPUT)
    assert report["valid"] is False
    assert report["errors"] == ["input does not match proof", "output does not match proof"]


def test_verify_detects_tampered_field():
    proof = _proof()
    proof["contract_sha256"] = "0" * 64
    report = verify_replay_proof(proof, INPUT, OUTPUT)
    assert report["valid"] is False
    assert report["proof_intact"] is False
    assert report["input_match"] is True
    assert report["errors"] == ["proof_sha256 does not match proof contents"]


def test_verify_detects_forged_output_without_reseal():
    forged_output = b"forged"
    proof = _proof()
    proof["output_sha256"] = hashlib.sha256(forged_output).hexdigest()
    proof["output_size_bytes"] = len(forged_output)
    report = verify_replay_proof(proof, INPUT, forged_output)
    assert report["output_match"] is True
    assert report["proof_intact"] is False
    assert report["valid"] is False


def test_verify_size_mismatch_with_matching_digest():
    proof = _reseal({**_proof(), "input_size_bytes": len(INPUT) + 1})
    report = verify_replay_proof(proof, INPUT, OUTPUT)
    assert report["proof_intact"] is True
    assert report["input_match"] is False


@pytest.mark.parametrize("proof", [None, [], "proof", 42])
def test_verify_non_dict_proof(proof):
    report = verify_replay_proof(proof, INPUT, OUTPUT)
    assert report["valid"] is False
    assert report["errors"] == ["proof must be a dict"]


def test_verify_missing_field():
    proof = _proof()
    del proof["output_sha256"]
    report = verify_replay_proof(proof, INPUT, OUTPUT)
    assert report["valid"] is False
    assert report["proof_intact"] is False
    assert report["errors"] == ["missing field: output_sha256"]


def test_verify_unexpected_field():
    proof = _reseal({**_proof(), "extra": 1})
    report = verify_replay_proof(proof, INPUT, OUTPUT)
    assert report["valid"] is False
    assert report["errors"] == ["unexpected field: extra"]


def test_verify_empty_proof_lists_all_missing_fields():
    report = verify_replay_proof({}, INPUT, OUTPUT)
    assert report["valid"] is False
    assert len(report["errors"]) == 8
    assert all(error.startswith("missing field: ") for error in report["errors"])


def test_verify_unsupported_schema():
    proof = _reseal({**_proof(), "schema_version": "subnet.replay-proof.v0"})
    assert verify_replay_proof(proof, INPUT, OUTPUT)["errors"] == ["unsupported schema_version"]


@pytest.mark.parametrize(
    "field, value, error",
    [
        ("input_sha256", "XYZ", "input_sha256 must be 64 lowercase hex characters"),
        ("proof_sha256", None, "proof_sha256 must be 64 lowercase hex characters"),
        ("contract_sha256", CONTRACT.upper(), "contract_sha256 must be 64 lowercase hex characters"),
        ("output_size_bytes", -1, "output_size_bytes must be a non-negative int"),
        ("input_size_bytes", True, "input_size_bytes must be a non-negative int"),
        ("input_size_bytes", 18.0, "input_size_bytes must be a non-negative int"),
        ("recorded_at", 1767225600, "recorded_at must be a str"),
    ],
)
def test_verify_malformed_field(field, value, error):
    proof = {**_proof(), field: value}
    report = verify_replay_proof(proof, INPUT, OUTPUT)
    assert report["valid"] is False
    assert report["proof_intact"] is False
    assert report["errors"] == [error]


@pytest.mark.parametrize("payloads", [("text", OUTPUT), (INPUT, None)])
def test_verify_rejects_non_bytes(payloads):
    with pytest.raises(TypeError):
        verify_replay_proof(_proof(), *payloads)


def test_verify_is_deterministic():
    proof = _proof()
    assert verify_replay_proof(proof, INPUT, b"x") == verify_replay_proof(proof, INPUT, b"x")
