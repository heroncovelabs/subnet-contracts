import hashlib

import pytest

from subnet_contracts.hippius_object_manifest_check import (
    DEFAULT_MAX_SIZE_BYTES,
    REQUIRED_FIELDS,
    build_object_manifest,
    check_object_manifest,
)

CIPHERTEXT = b"\x00\x01encrypted-public-repo-artifact\xff"
URI = "hippius://graded-artifacts/public-repo/run-0001.bin"
TENANT = "private-repo:key-01"


def _manifest(**overrides):
    manifest = build_object_manifest(URI, CIPHERTEXT, TENANT)
    manifest.update(overrides)
    return manifest


def _errors(manifest, **kwargs):
    return check_object_manifest(manifest, **kwargs)["errors"]


def test_build_matches_reference_digest_and_length():
    manifest = build_object_manifest(URI, CIPHERTEXT, TENANT)
    assert manifest == {
        "uri": URI,
        "sha256": hashlib.sha256(CIPHERTEXT).hexdigest(),
        "size_bytes": len(CIPHERTEXT),
        "tenant_key_id": TENANT,
    }


def test_build_accepts_bytearray_and_memoryview():
    expected = build_object_manifest(URI, CIPHERTEXT, TENANT)
    assert build_object_manifest(URI, bytearray(CIPHERTEXT), TENANT) == expected
    assert build_object_manifest(URI, memoryview(CIPHERTEXT), TENANT) == expected


def test_build_rejects_bad_inputs():
    with pytest.raises(ValueError):
        build_object_manifest("ftp://bucket/key", CIPHERTEXT, TENANT)
    with pytest.raises(ValueError):
        build_object_manifest(URI, CIPHERTEXT, "bad key id")
    with pytest.raises(TypeError):
        build_object_manifest(URI, "not bytes", TENANT)


def test_valid_manifest_with_ciphertext():
    result = check_object_manifest(_manifest(), ciphertext=CIPHERTEXT, allowed_tenant_key_ids=[TENANT])
    assert result == {"valid": True, "errors": []}


def test_valid_manifest_without_ciphertext():
    assert check_object_manifest(_manifest()) == {"valid": True, "errors": []}


def test_s3_scheme_accepted():
    manifest = build_object_manifest("s3://graded-bucket/private-repo/obj", CIPHERTEXT, TENANT)
    assert check_object_manifest(manifest, ciphertext=CIPHERTEXT)["valid"] is True


def test_empty_object_is_valid_at_zero_size():
    manifest = build_object_manifest(URI, b"", TENANT)
    assert manifest["sha256"] == hashlib.sha256(b"").hexdigest()
    assert check_object_manifest(manifest, ciphertext=b"")["valid"] is True


def test_deterministic_results():
    manifest = _manifest(sha256="0" * 64, size_bytes=-1)
    first = check_object_manifest(manifest, ciphertext=CIPHERTEXT)
    second = check_object_manifest(manifest, ciphertext=CIPHERTEXT)
    assert first == second


@pytest.mark.parametrize("manifest", [None, [], "manifest", 42])
def test_non_mapping_manifest(manifest):
    assert check_object_manifest(manifest) == {"valid": False, "errors": ["manifest_not_mapping"]}


def test_missing_fields_reported_in_order():
    assert _errors({}) == [f"missing_field:{name}" for name in REQUIRED_FIELDS]


def test_single_missing_field():
    manifest = _manifest()
    del manifest["tenant_key_id"]
    assert _errors(manifest, ciphertext=CIPHERTEXT) == ["missing_field:tenant_key_id"]


@pytest.mark.parametrize(
    "uri",
    [
        "https://bucket/key",
        "hippius://bucket",
        "hippius://bucket/",
        "hippius:///key",
        "s3://UPPER/key",
        "s3://ab/key",
        "s3://bad..bucket/key",
        "s3://bucket/key\nnext",
        "bucket/key",
        b"hippius://bucket/key",
        None,
    ],
)
def test_invalid_uri(uri):
    assert _errors(_manifest(uri=uri)) == ["invalid_uri"]


@pytest.mark.parametrize("sha256", ["", "0" * 63, "0" * 65, "A" * 64, "g" * 64, 123, None])
def test_invalid_sha256(sha256):
    assert _errors(_manifest(sha256=sha256), ciphertext=CIPHERTEXT) == ["invalid_sha256"]


@pytest.mark.parametrize("size", [-1, 1.0, "10", True, None])
def test_invalid_size_bytes(size):
    assert _errors(_manifest(size_bytes=size), ciphertext=CIPHERTEXT) == ["invalid_size_bytes"]


def test_size_bounds_are_inclusive():
    size = len(CIPHERTEXT)
    manifest = _manifest()
    assert _errors(manifest, min_size_bytes=size, max_size_bytes=size) == []
    assert _errors(manifest, min_size_bytes=size + 1) == ["size_below_minimum"]
    assert _errors(manifest, max_size_bytes=size - 1) == ["size_above_maximum"]


def test_default_maximum_bound():
    assert _errors(_manifest(size_bytes=DEFAULT_MAX_SIZE_BYTES)) == []
    assert _errors(_manifest(size_bytes=DEFAULT_MAX_SIZE_BYTES + 1)) == ["size_above_maximum"]


@pytest.mark.parametrize("key_id", ["", " key", "-leading", "has space", "k" * 129, 7, None])
def test_invalid_tenant_key_id(key_id):
    assert _errors(_manifest(tenant_key_id=key_id)) == ["invalid_tenant_key_id"]


def test_tenant_key_id_allow_list():
    assert _errors(_manifest(), allowed_tenant_key_ids={"public-repo:key-02"}) == ["tenant_key_id_not_allowed"]
    assert _errors(_manifest(), allowed_tenant_key_ids=()) == ["tenant_key_id_not_allowed"]
    assert _errors(_manifest(), allowed_tenant_key_ids=(TENANT, "other")) == []


def test_sha256_mismatch():
    assert _errors(_manifest(), ciphertext=CIPHERTEXT[:-1] + b"\x00") == ["sha256_mismatch"]


def test_size_and_sha256_mismatch():
    assert _errors(_manifest(), ciphertext=CIPHERTEXT + b"!") == ["size_mismatch", "sha256_mismatch"]


def test_size_mismatch_only():
    manifest = _manifest(size_bytes=len(CIPHERTEXT) + 1)
    assert _errors(manifest, ciphertext=CIPHERTEXT) == ["size_mismatch"]


def test_ciphertext_checks_skip_malformed_fields():
    manifest = _manifest(sha256="bad", size_bytes="bad")
    assert _errors(manifest, ciphertext=b"other") == ["invalid_sha256", "invalid_size_bytes"]


def test_multiple_errors_in_fixed_order():
    manifest = {"uri": "ftp://x/y", "sha256": "zz", "size_bytes": 10, "tenant_key_id": "bad id"}
    assert _errors(manifest, max_size_bytes=5) == [
        "invalid_uri",
        "invalid_sha256",
        "size_above_maximum",
        "invalid_tenant_key_id",
    ]


def test_manifest_not_mutated():
    manifest = _manifest()
    snapshot = dict(manifest)
    check_object_manifest(manifest, ciphertext=b"tampered")
    assert manifest == snapshot


@pytest.mark.parametrize(
    "kwargs, exc",
    [
        ({"min_size_bytes": -1}, ValueError),
        ({"max_size_bytes": -1}, ValueError),
        ({"min_size_bytes": 10, "max_size_bytes": 5}, ValueError),
        ({"min_size_bytes": 1.5}, TypeError),
        ({"max_size_bytes": True}, TypeError),
        ({"ciphertext": "text"}, TypeError),
        ({"allowed_tenant_key_ids": TENANT}, TypeError),
        ({"allowed_tenant_key_ids": [TENANT, 3]}, TypeError),
        ({"allowed_tenant_key_ids": 5}, TypeError),
    ],
)
def test_programming_errors_raise(kwargs, exc):
    with pytest.raises(exc):
        check_object_manifest(_manifest(), **kwargs)
