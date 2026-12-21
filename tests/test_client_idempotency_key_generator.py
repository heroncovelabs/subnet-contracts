"""Deterministic tests for the client idempotency-key generator.

Expected keys are recomputed here directly from :mod:`hashlib` with the
documented domain-separation label and field separators, so the tests do not
depend on implementation-provided hash values.  All fixtures are synthetic.
"""

from __future__ import annotations

import hashlib

import pytest

from subnet_contracts.client_idempotency_key_generator import (
    KEY_LENGTH,
    KEY_SCHEME,
    MIN_CONTRACT_DIGEST_LENGTH,
    generate_idempotency_key,
    is_idempotency_key,
    parse_idempotency_key,
)

TENANT = "tenant-a"
DIGEST = "a" * 64
ACTION = "submit"


def _expected_key(tenant: str, digest: str, action: str) -> str:
    """Independently recompute the documented key for normalised fields."""
    material = (
        KEY_SCHEME.encode("utf-8")
        + b"\x00"
        + tenant.encode("utf-8")
        + b"\x00"
        + digest.encode("utf-8")
        + b"\x00"
        + action.encode("utf-8")
    )
    return hashlib.sha256(material).hexdigest()


def test_key_matches_independent_sha256_computation():
    assert generate_idempotency_key(TENANT, DIGEST, ACTION) == _expected_key(
        TENANT, DIGEST, ACTION
    )


def test_key_uses_lowercased_sha256_digest_when_given_uppercase():
    upper = "ABCDEF" + "0" * 58
    assert generate_idempotency_key(TENANT, upper, ACTION) == _expected_key(
        TENANT, upper.lower(), ACTION
    )
    assert generate_idempotency_key(TENANT, upper, ACTION) == generate_idempotency_key(
        TENANT, upper.lower(), ACTION
    )


def test_key_is_deterministic_across_repeated_calls():
    first = generate_idempotency_key(TENANT, DIGEST, ACTION)
    second = generate_idempotency_key(TENANT, DIGEST, ACTION)
    third = generate_idempotency_key(TENANT, DIGEST, ACTION)
    assert first == second == third


def test_key_is_64_lowercase_hex_characters():
    key = generate_idempotency_key(TENANT, DIGEST, ACTION)
    assert len(key) == KEY_LENGTH == 64
    assert key == key.lower()
    assert all(char in "0123456789abcdef" for char in key)
    assert is_idempotency_key(key) is True


def test_each_identity_field_changes_the_key():
    base = generate_idempotency_key(TENANT, DIGEST, ACTION)
    assert base != generate_idempotency_key("tenant-b", DIGEST, ACTION)
    assert base != generate_idempotency_key(TENANT, "b" * 64, ACTION)
    assert base != generate_idempotency_key(TENANT, DIGEST, "revoke")


def test_fields_are_not_confusable_across_boundaries():
    # Moving text across a field boundary must change the key even though
    # the concatenated text is identical: the NUL separators keep fields apart.
    first = generate_idempotency_key("tenant", "ab000000", "cd")
    second = generate_idempotency_key("tenan", "tab000000", "cd")
    assert first != second
    assert first == _expected_key("tenant", "ab000000", "cd")

    joined = generate_idempotency_key("tenant-sha", DIGEST, ACTION)
    split = generate_idempotency_key("tenant", "sha-" + DIGEST, ACTION)
    assert joined != split


def test_key_length_changes_when_content_moves_between_fields():
    left = generate_idempotency_key("ab", "cd" + "0" * 6, "ef")
    right = generate_idempotency_key("a", "bcd" + "0" * 6, "ef")
    assert left != right


def test_whitespace_is_trimmed_and_collapsed():
    clean = generate_idempotency_key(TENANT, DIGEST, ACTION)
    assert (
        generate_idempotency_key(f"  {TENANT}  ", f" {DIGEST} ", f" {ACTION} ")
        == clean
    )
    assert (
        generate_idempotency_key("tenant  a", DIGEST, ACTION)
        == generate_idempotency_key("tenant a", DIGEST, ACTION)
    )
    assert (
        generate_idempotency_key(TENANT, DIGEST, "  sub\tmit ")
        == generate_idempotency_key(TENANT, DIGEST, "sub mit")
    )


def test_newlines_tabs_and_other_whitespace_are_collapsed():
    with_spaces = generate_idempotency_key("tenant a b", DIGEST, ACTION)
    with_newlines = generate_idempotency_key("tenant\na\tb", DIGEST, ACTION)
    with_nbsp = generate_idempotency_key("tenant\u00a0a\u00a0b", DIGEST, ACTION)
    assert with_spaces == with_newlines == with_nbsp


def test_case_of_tenant_and_action_is_preserved():
    assert generate_idempotency_key("Tenant-A", DIGEST, ACTION) != generate_idempotency_key(
        "tenant-a", DIGEST, ACTION
    )
    assert generate_idempotency_key(TENANT, DIGEST, "Submit") != generate_idempotency_key(
        TENANT, DIGEST, "submit"
    )


def test_unicode_is_nfc_normalised():
    composed = generate_idempotency_key("caf\u00e9", DIGEST, ACTION)
    decomposed = generate_idempotency_key("cafe\u0301", DIGEST, ACTION)
    assert composed == decomposed == _expected_key("caf\u00e9", DIGEST, ACTION)
    assert generate_idempotency_key(TENANT, DIGEST, "\u4f5c\u6210") == _expected_key(
        TENANT, DIGEST, "\u4f5c\u6210"
    )


def test_non_hex_contract_digest_is_whitespace_normalised_and_case_preserved():
    digest = "Contract-Digest-0001"
    assert generate_idempotency_key(TENANT, f"  {digest} ", ACTION) == _expected_key(
        TENANT, digest, ACTION
    )
    assert generate_idempotency_key(
        TENANT, "contract-digest-0001", ACTION
    ) != generate_idempotency_key(TENANT, digest, ACTION)
    # Internal whitespace runs are collapsed to a single space; other
    # characters of a non-hex digest are kept verbatim.
    spaced = "Contract  Digest\u00a00001"
    collapsed = "Contract Digest 0001"
    assert generate_idempotency_key(TENANT, spaced, ACTION) == _expected_key(
        TENANT, collapsed, ACTION
    )


def test_short_text_digest_is_accepted_at_minimum_length():
    digest = "d" * MIN_CONTRACT_DIGEST_LENGTH
    assert generate_idempotency_key(TENANT, digest, ACTION) == _expected_key(
        TENANT, digest, ACTION
    )


def test_long_non_hex_digest_is_accepted_verbatim():
    digest = "sha256-style-" + "Q" * 51
    assert len(digest) == 64  # 64 characters, but not hexadecimal
    assert generate_idempotency_key(TENANT, digest, ACTION) == _expected_key(
        TENANT, digest, ACTION
    )
    assert generate_idempotency_key(TENANT, digest, ACTION) != _expected_key(
        TENANT, digest.lower(), ACTION
    )


def test_key_is_accepted_by_parse_and_recognised_as_valid():
    key = generate_idempotency_key(TENANT, DIGEST, ACTION)
    assert parse_idempotency_key(key) == key


def test_is_idempotency_key_rejects_malformed_values_without_raising():
    key = generate_idempotency_key(TENANT, DIGEST, ACTION)
    malformed = [
        None,
        123,
        b"0" * 64,
        ["0" * 64],
        "",
        key[:-1],
        key + "0",
        key.upper(),
        "g" * 64,
        " " + key,
        key + "\n",
        "0" * 63 + "-",
        "\ud800" + "0" * 63,
    ]
    for value in malformed:
        assert is_idempotency_key(value) is False


def test_parse_idempotency_key_rejects_malformed_values():
    for value in (None, 7, "", "0" * 63, "0" * 65, "A" * 64, "z" * 64, " " * 64):
        with pytest.raises(ValueError):
            parse_idempotency_key(value)


@pytest.mark.parametrize("field", ["tenant_id", "contract_digest", "action_type"])
def test_non_string_fields_raise_type_error(field):
    arguments = {"tenant_id": TENANT, "contract_digest": DIGEST, "action_type": ACTION}
    arguments[field] = None
    with pytest.raises(TypeError):
        generate_idempotency_key(**arguments)

    for bad in (123, 1.5, True, b"bytes", ["x"]):
        arguments[field] = bad
        with pytest.raises(TypeError):
            generate_idempotency_key(**arguments)


@pytest.mark.parametrize("field", ["tenant_id", "contract_digest", "action_type"])
def test_empty_or_whitespace_only_fields_raise_value_error(field):
    arguments = {"tenant_id": TENANT, "contract_digest": DIGEST, "action_type": ACTION}
    for empty in ("", " ", "\t\n ", "\u00a0\u2003"):
        arguments[field] = empty
        with pytest.raises(ValueError):
            generate_idempotency_key(**arguments)


@pytest.mark.parametrize("field", ["tenant_id", "contract_digest", "action_type"])
def test_lone_surrogates_raise_value_error(field):
    arguments = {"tenant_id": TENANT, "contract_digest": DIGEST, "action_type": ACTION}
    arguments[field] = "bad\ud800value"
    with pytest.raises(ValueError):
        generate_idempotency_key(**arguments)


def test_contract_digest_shorter_than_minimum_raises_value_error():
    short = "a" * (MIN_CONTRACT_DIGEST_LENGTH - 1)
    with pytest.raises(ValueError):
        generate_idempotency_key(TENANT, short, ACTION)
    with pytest.raises(ValueError):
        generate_idempotency_key(TENANT, "   ", ACTION)


def test_input_arguments_are_not_mutated():
    tenant_id = f" {TENANT} "
    digest = f" {DIGEST.upper()} "
    action = f" {ACTION} "
    before = (tenant_id, digest, action)

    generate_idempotency_key(tenant_id, digest, action)
    assert (tenant_id, digest, action) == before


def test_generated_keys_are_unique_across_many_identities():
    keys = {
        generate_idempotency_key(f"tenant-{index}", DIGEST, ACTION)
        for index in range(200)
    }
    assert len(keys) == 200
    assert all(is_idempotency_key(key) for key in keys)


def test_key_is_stable_across_equivalent_raw_digest_spellings():
    base = generate_idempotency_key(TENANT, DIGEST, ACTION)
    variants = [DIGEST, DIGEST.upper(), f"  {DIGEST}  ", f"\n{DIGEST.upper()}\t"]
    for variant in variants:
        assert generate_idempotency_key(TENANT, variant, ACTION) == base
