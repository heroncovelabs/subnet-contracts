import hashlib
from types import SimpleNamespace

import pytest

from subnet_contracts.policy_rules import evaluate_contract_policy

PAYLOAD = b'{"ok":true}'
PAYLOAD_SHA256 = hashlib.sha256(PAYLOAD).hexdigest()
OTHER_PAYLOAD = b'{"ok":false}'
OTHER_SHA256 = hashlib.sha256(OTHER_PAYLOAD).hexdigest()


def make_envelope(**overrides):
    envelope = {
        "schema_version": "subnet.artifact-envelope.v1",
        "producer_id": "subnet-21",
        "payload": PAYLOAD,
        "metadata": {"content_type": "application/json", "region": "us-east"},
        "content_sha256": PAYLOAD_SHA256,
    }
    envelope.update(overrides)
    return envelope


def make_rules(**overrides):
    rules = {
        "required_schema_version": "subnet.artifact-envelope.v1",
        "allowed_producer_ids": ["subnet-21", "subnet-22"],
        "max_payload_bytes": 1024,
        "required_metadata_keys": ["content_type", "region"],
        "require_content_sha256_match": True,
    }
    rules.update(overrides)
    return rules


def rules_for(**overrides):
    return make_rules(**overrides)


# --- happy paths ---------------------------------------------------------


def test_fully_compliant_envelope_is_allowed():
    assert evaluate_contract_policy(make_envelope(), make_rules()) == {
        "allowed": True,
        "violations": [],
    }


def test_empty_policy_allows_any_envelope():
    assert evaluate_contract_policy(make_envelope(), {}) == {
        "allowed": True,
        "violations": [],
    }


def test_empty_policy_allows_minimal_envelope():
    assert evaluate_contract_policy({}, {}) == {"allowed": True, "violations": []}


def test_payload_exactly_at_limit_is_allowed():
    result = evaluate_contract_policy(
        make_envelope(), rules_for(max_payload_bytes=len(PAYLOAD))
    )
    assert result["allowed"] is True


def test_extra_metadata_keys_are_allowed():
    envelope = make_envelope(metadata={"content_type": "application/json", "region": "us", "extra": 1})
    assert evaluate_contract_policy(envelope, make_rules())["allowed"] is True


def test_content_sha256_expected_digest_rule():
    rules = {
        "content_sha256": PAYLOAD_SHA256,
        "required_metadata_keys": ["content_type"],
    }
    assert evaluate_contract_policy(make_envelope(), rules)["allowed"] is True


def test_content_sha256_boolean_true_shorthand():
    rules = {"content_sha256": True}
    assert evaluate_contract_policy(make_envelope(), rules)["allowed"] is True


def test_content_sha256_boolean_false_disables_check():
    envelope = make_envelope(content_sha256="00" * 32)
    assert evaluate_contract_policy(envelope, {"content_sha256": False})["allowed"] is True


# --- schema_version ------------------------------------------------------


def test_schema_version_mismatch_is_rejected():
    result = evaluate_contract_policy(
        make_envelope(schema_version="subnet.artifact-envelope.v2"), make_rules()
    )
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["required_schema_version"]


def test_missing_schema_version_is_rejected():
    envelope = make_envelope()
    del envelope["schema_version"]
    result = evaluate_contract_policy(envelope, make_rules())
    assert [v["rule"] for v in result["violations"]] == ["required_schema_version"]


# --- producer ids --------------------------------------------------------


def test_producer_not_in_allowlist_is_rejected():
    result = evaluate_contract_policy(make_envelope(producer_id="subnet-99"), make_rules())
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["allowed_producer_ids"]


def test_missing_producer_id_is_rejected():
    envelope = make_envelope()
    del envelope["producer_id"]
    result = evaluate_contract_policy(envelope, make_rules())
    assert [v["rule"] for v in result["violations"]] == ["allowed_producer_ids"]


def test_empty_producer_allowlist_denies_everyone():
    result = evaluate_contract_policy(make_envelope(), rules_for(allowed_producer_ids=[]))
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["allowed_producer_ids"]


def test_single_producer_string_is_accepted_as_allowlist():
    result = evaluate_contract_policy(
        make_envelope(producer_id="solo"), rules_for(allowed_producer_ids="solo")
    )
    assert result["allowed"] is True


# --- payload size --------------------------------------------------------


def test_payload_over_limit_is_rejected():
    payload = b"x" * 11
    envelope = make_envelope(
        payload=payload, content_sha256=hashlib.sha256(payload).hexdigest()
    )
    result = evaluate_contract_policy(envelope, rules_for(max_payload_bytes=10))
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["max_payload_bytes"]


def test_declared_size_is_used_when_payload_is_not_embedded():
    envelope = make_envelope()
    del envelope["payload"]
    envelope["content_sha256"] = "unused"
    envelope["size_bytes"] = 2048
    result = evaluate_contract_policy(
        envelope, rules_for(max_payload_bytes=1024, require_content_sha256_match=False)
    )
    assert [v["rule"] for v in result["violations"]] == ["max_payload_bytes"]


def test_missing_payload_counts_as_empty_for_size():
    envelope = make_envelope()
    del envelope["payload"]
    result = evaluate_contract_policy(
        envelope, rules_for(max_payload_bytes=0, require_content_sha256_match=False)
    )
    assert result["allowed"] is True


def test_bytearray_and_memoryview_payloads_are_measured_in_bytes():
    for payload in (bytearray(b"12345"), memoryview(b"12345")):
        result = evaluate_contract_policy(
            make_envelope(payload=payload, content_sha256=hashlib.sha256(b"12345").hexdigest()),
            rules_for(max_payload_bytes=5),
        )
        assert result["allowed"] is True


def test_text_payload_is_measured_as_utf8():
    text = "héllo"
    envelope = make_envelope(
        payload=text, content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest()
    )
    assert evaluate_contract_policy(envelope, rules_for(max_payload_bytes=6))["allowed"] is True
    result = evaluate_contract_policy(envelope, rules_for(max_payload_bytes=5))
    assert [v["rule"] for v in result["violations"]] == ["max_payload_bytes"]


# --- metadata ------------------------------------------------------------


def test_missing_metadata_key_is_rejected():
    envelope = make_envelope(metadata={"content_type": "application/json"})
    result = evaluate_contract_policy(envelope, make_rules())
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["required_metadata_keys"]
    assert "region" in result["violations"][0]["message"]


def test_missing_metadata_object_reports_each_required_key_in_order():
    envelope = make_envelope()
    del envelope["metadata"]
    result = evaluate_contract_policy(envelope, make_rules())
    assert [v["rule"] for v in result["violations"]] == ["required_metadata_keys"] * 2
    assert "content_type" in result["violations"][0]["message"]
    assert "region" in result["violations"][1]["message"]


def test_non_mapping_metadata_is_treated_as_empty():
    result = evaluate_contract_policy(make_envelope(metadata=None), make_rules())
    assert [v["rule"] for v in result["violations"]] == ["required_metadata_keys"] * 2


def test_single_required_metadata_key_string_is_accepted():
    envelope = make_envelope(metadata={"content_type": "application/json"})
    result = evaluate_contract_policy(
        envelope, rules_for(required_metadata_keys="content_type")
    )
    assert result["allowed"] is True


# --- content_sha256 ------------------------------------------------------


def test_content_sha256_mismatch_is_rejected():
    result = evaluate_contract_policy(
        make_envelope(content_sha256=OTHER_SHA256), make_rules()
    )
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["content_sha256"]


def test_content_sha256_is_case_insensitive():
    envelope = make_envelope(content_sha256=PAYLOAD_SHA256.upper())
    assert evaluate_contract_policy(envelope, make_rules())["allowed"] is True


def test_missing_content_sha256_is_rejected_when_match_required():
    envelope = make_envelope()
    del envelope["content_sha256"]
    result = evaluate_contract_policy(envelope, make_rules())
    assert [v["rule"] for v in result["violations"]] == ["content_sha256"]


def test_missing_payload_is_rejected_when_match_required():
    envelope = make_envelope()
    del envelope["payload"]
    result = evaluate_contract_policy(
        envelope, rules_for(max_payload_bytes=None, require_content_sha256_match=True)
    )
    assert [v["rule"] for v in result["violations"]] == ["content_sha256"]


def test_expected_content_sha256_mismatch_is_rejected():
    rules = {"content_sha256": OTHER_SHA256}
    result = evaluate_contract_policy(make_envelope(), rules)
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["content_sha256"]


def test_expected_content_sha256_detects_tampered_payload_even_if_claim_matches():
    envelope = make_envelope(payload=OTHER_PAYLOAD, content_sha256=PAYLOAD_SHA256)
    rules = {"content_sha256": PAYLOAD_SHA256}
    result = evaluate_contract_policy(envelope, rules)
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["content_sha256"]


def test_expected_content_sha256_works_without_embedded_payload():
    envelope = make_envelope()
    del envelope["payload"]
    envelope["size_bytes"] = len(PAYLOAD)
    rules = {"content_sha256": PAYLOAD_SHA256, "max_payload_bytes": 1024}
    assert evaluate_contract_policy(envelope, rules)["allowed"] is True


def test_expected_content_sha256_without_any_digest_is_rejected():
    envelope = make_envelope()
    del envelope["payload"]
    del envelope["content_sha256"]
    result = evaluate_contract_policy(envelope, {"content_sha256": PAYLOAD_SHA256})
    assert [v["rule"] for v in result["violations"]] == ["content_sha256"]


# --- determinism and robustness -----------------------------------------


def test_multiple_violations_have_stable_order_and_content():
    envelope = {
        "schema_version": "v0",
        "producer_id": "intruder",
        "payload": b"x" * 20,
        "metadata": {},
        "content_sha256": "00" * 32,
    }
    rules = {
        "required_schema_version": "v1",
        "allowed_producer_ids": ["subnet-21"],
        "max_payload_bytes": 10,
        "required_metadata_keys": ["b", "a"],
        "require_content_sha256_match": True,
    }
    expected = {
        "allowed": False,
        "violations": [
            {"rule": "required_schema_version", "message": "schema_version must be 'v1'"},
            {
                "rule": "allowed_producer_ids",
                "message": "producer_id is not in the allowed producer list",
            },
            {
                "rule": "max_payload_bytes",
                "message": "payload size 20 exceeds maximum 10",
            },
            {"rule": "required_metadata_keys", "message": "metadata key 'b' is required"},
            {"rule": "required_metadata_keys", "message": "metadata key 'a' is required"},
            {
                "rule": "content_sha256",
                "message": "content_sha256 does not match the payload",
            },
        ],
    }
    assert evaluate_contract_policy(envelope, rules) == expected
    assert evaluate_contract_policy(envelope, rules) == expected


def test_repeated_calls_are_deterministic_for_set_inputs():
    rules = {
        "allowed_producer_ids": {"subnet-22", "subnet-21"},
        "required_metadata_keys": {"region", "content_type"},
    }
    envelope = make_envelope()
    first = evaluate_contract_policy(envelope, rules)
    for _ in range(10):
        assert evaluate_contract_policy(envelope, rules) == first
    assert first["allowed"] is True


def test_rule_aliases_are_supported():
    envelope = make_envelope()
    rules = {
        "schema_version": "subnet.artifact-envelope.v1",
        "allowed_producers": ("subnet-21",),
        "max_payload_size_bytes": len(PAYLOAD),
        "metadata_keys": ["content_type"],
        "verify_content_sha256": True,
    }
    assert evaluate_contract_policy(envelope, rules)["allowed"] is True


def test_attribute_based_envelope_is_supported():
    envelope = SimpleNamespace(
        schema_version="subnet.artifact-envelope.v1",
        producer_id="subnet-21",
        payload=PAYLOAD,
        metadata={"content_type": "application/json"},
        content_sha256=PAYLOAD_SHA256,
    )
    rules = {
        "required_schema_version": "subnet.artifact-envelope.v1",
        "allowed_producer_ids": ["subnet-21"],
        "required_metadata_keys": ["content_type"],
        "require_content_sha256_match": True,
    }
    assert evaluate_contract_policy(envelope, rules)["allowed"] is True


def test_evaluation_does_not_mutate_inputs():
    envelope = make_envelope()
    rules = make_rules()
    envelope_copy = {
        **envelope,
        "metadata": dict(envelope["metadata"]),
    }
    rules_copy = {
        **rules,
        "allowed_producer_ids": list(rules["allowed_producer_ids"]),
        "required_metadata_keys": list(rules["required_metadata_keys"]),
    }
    evaluate_contract_policy(envelope, rules)
    assert envelope == envelope_copy
    assert rules == rules_copy


@pytest.mark.parametrize("envelope", [None, 42, "envelope", b"bytes", ["list"]])
def test_non_mapping_envelope_is_rejected_without_raising(envelope):
    result = evaluate_contract_policy(envelope, {})
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["envelope"]


@pytest.mark.parametrize("rules", [None, 42, "rules", b"bytes", ["list"]])
def test_non_mapping_rules_is_rejected_without_raising(rules):
    result = evaluate_contract_policy(make_envelope(), rules)
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["rules"]


def test_invalid_max_payload_rule_is_reported():
    result = evaluate_contract_policy(
        make_envelope(), rules_for(max_payload_bytes="1024")
    )
    assert result["allowed"] is False
    assert [v["rule"] for v in result["violations"]] == ["max_payload_bytes"]