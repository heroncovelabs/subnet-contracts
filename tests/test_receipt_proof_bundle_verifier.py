import copy

from subnet_contracts.canonical_json import canonical_sha256
from subnet_contracts.receipt_proof_bundle_verifier import (
    ACCEPTANCE_WINDOW_S,
    find_forbidden_keys,
    verify_receipt_proof_bundle,
)


def make_bundle():
    contract = {"name": "graded-public", "terms": {"tier": 1}, "tags": ["a", "b"]}
    digest = canonical_sha256(contract)
    return {
        "contract": contract,
        "contract_digest": digest,
        "receipt": {
            "contract_digest": digest,
            "verdict": "accepted",
            "policy_version": "graded-v0-shadow",
            "submitted_at": 1000,
            "decided_at": 2000,
            "reasons": [],
        },
    }


def errors_of(bundle):
    result = verify_receipt_proof_bundle(bundle)
    assert result.ok is (not result.errors)
    return result.errors


def test_valid_bundle():
    assert verify_receipt_proof_bundle(make_bundle()).ok


def test_valid_rejected_bundle():
    b = make_bundle()
    b["receipt"]["verdict"] = "rejected"
    b["receipt"]["reasons"] = ["terms mismatch"]
    assert errors_of(b) == ()


def test_deterministic_and_non_mutating():
    b = make_bundle()
    before = copy.deepcopy(b)
    assert verify_receipt_proof_bundle(b) == verify_receipt_proof_bundle(b)
    assert b == before


def test_non_mapping_bundle():
    for bad in (None, [], "x", 3):
        assert errors_of(bad) == ("bundle: must be a mapping",)


def test_missing_parts():
    errs = errors_of({})
    assert any(e.startswith("contract:") for e in errs)
    assert any(e.startswith("contract_digest:") for e in errs)
    assert any(e.startswith("receipt:") for e in errs)


def test_digest_mismatch():
    b = make_bundle()
    b["contract"]["terms"]["tier"] = 2
    assert any("does not match the contract" in e for e in errors_of(b))


def test_digest_malformed_and_uppercase():
    b = make_bundle()
    b["contract_digest"] = b["contract_digest"].upper()
    assert any(e.startswith("contract_digest:") for e in errors_of(b))
    b["contract_digest"] = "abc"
    assert any(e.startswith("contract_digest:") for e in errors_of(b))


def test_receipt_digest_mismatch():
    b = make_bundle()
    b["receipt"]["contract_digest"] = "0" * 64
    assert any("does not match bundle" in e for e in errors_of(b))


def test_uncanonicalizable_contract():
    b = make_bundle()
    b["contract"] = {"x": float("nan")}
    assert any("not canonicalizable" in e for e in errors_of(b))


def test_bad_verdict_and_policy():
    b = make_bundle()
    b["receipt"]["verdict"] = "maybe"
    b["receipt"]["policy_version"] = "other"
    errs = errors_of(b)
    assert any("verdict" in e for e in errs)
    assert any("policy_version" in e for e in errs)


def test_rejected_requires_reasons():
    b = make_bundle()
    b["receipt"]["verdict"] = "rejected"
    for reasons in ([], None, [""], [1], "text"):
        b["receipt"]["reasons"] = reasons
        assert any("reasons" in e for e in errors_of(b))


def test_accepted_with_reasons_rejected():
    b = make_bundle()
    b["receipt"]["reasons"] = ["x"]
    assert any("reasons" in e for e in errors_of(b))


def test_timestamps():
    b = make_bundle()
    b["receipt"]["decided_at"] = 500
    assert any("precede" in e for e in errors_of(b))
    b["receipt"]["decided_at"] = 1000 + ACCEPTANCE_WINDOW_S
    assert errors_of(b) == ()
    b["receipt"]["decided_at"] = 1000 + ACCEPTANCE_WINDOW_S + 1
    assert any("acceptance window" in e for e in errors_of(b))
    b["receipt"]["decided_at"] = True
    assert any("decided_at" in e for e in errors_of(b))
    b["receipt"]["submitted_at"] = -1
    assert any("submitted_at" in e for e in errors_of(b))
    del b["receipt"]["decided_at"]
    assert any("decided_at" in e for e in errors_of(b))


def test_forbidden_keys_nested():
    b = make_bundle()
    b["receipt"]["private_estimator"] = {"x": 1}
    b["contract"]["tags"] = [{"Model-ID": "m"}]
    b["contract_digest"] = canonical_sha256(b["contract"])
    b["receipt"]["contract_digest"] = b["contract_digest"]
    errs = errors_of(b)
    assert any("$.receipt.private_estimator" in e for e in errs)
    assert any("$.contract.tags[0].Model-ID" in e for e in errs)


def test_find_forbidden_keys():
    assert find_forbidden_keys({"ok": 1, "a": [{"estimator_state": 1}]}) == [
        "$.a[0].estimator_state"
    ]
    assert find_forbidden_keys({"ok": {"model_identity": 1}, "model": 2}) == [
        "$.model",
        "$.ok.model_identity",
    ]
    assert find_forbidden_keys([1, "model", None]) == []
