"""Deterministic tests for the Hippius / S3 blob reference validator."""

import hashlib

import pytest

from subnet_contracts.hippius_blob_ref_validator import (
    MAX_OBJECT_SIZE,
    BlobRef,
    format_blob_ref,
    parse_blob_ref,
    validate_blob_ref,
)

CONTENT = b"graded artifact from the public repo"
DIGEST = hashlib.sha256(CONTENT).hexdigest()
OTHER_DIGEST = hashlib.sha256(b"private repo artifact").hexdigest()
URI = f"hippius://graded-blobs/acme/sha256/{DIGEST}"


def validate(uri=URI, *, tenant="acme", size_bytes=len(CONTENT), **kwargs):
    return validate_blob_ref(uri, tenant=tenant, size_bytes=size_bytes, **kwargs)


def test_parse_valid_reference():
    ref = parse_blob_ref(URI)
    assert ref == BlobRef(scheme="hippius", bucket="graded-blobs", tenant="acme", digest=DIGEST)
    assert ref.key == f"acme/sha256/{DIGEST}"
    assert ref.uri == URI


def test_parse_nested_tenant_and_s3_scheme():
    ref = parse_blob_ref(f"s3://my.bucket-01/acme/team-2/sha256/{DIGEST}")
    assert ref.scheme == "s3"
    assert ref.bucket == "my.bucket-01"
    assert ref.tenant == "acme/team-2"


@pytest.mark.parametrize(
    "uri",
    [
        "",
        f"graded-blobs/acme/sha256/{DIGEST}",
        f"https://graded-blobs/acme/sha256/{DIGEST}",
        "hippius://graded-blobs",
        f"hippius://graded-blobs/sha256/{DIGEST}",
        f"hippius://graded-blobs/acme/md5/{DIGEST}",
        f"hippius://graded-blobs/acme/sha256/{DIGEST.upper()}",
        f"hippius://graded-blobs/acme/sha256/{DIGEST[:-1]}",
        f"hippius://graded-blobs/acme/sha256/{DIGEST}0",
        "hippius://graded-blobs/acme/sha256/" + "g" * 64,
        f"hippius://graded-blobs/acme/sha256/{DIGEST}/",
        f"hippius://graded-blobs//acme/sha256/{DIGEST}",
        f"hippius://graded-blobs/Acme/sha256/{DIGEST}",
        f"hippius://graded-blobs/-acme/sha256/{DIGEST}",
        f"hippius://graded-blobs/acme-/sha256/{DIGEST}",
        f"hippius://graded-blobs/../sha256/{DIGEST}",
        f"hippius://graded-blobs/{'a' * 64}/sha256/{DIGEST}",
        f"hippius://graded-blobs/acme/sha256/{DIGEST}?v=1",
        f"hippius://graded-blobs/acme/sha256/{DIGEST}#x",
        f"hippius://graded blobs/acme/sha256/{DIGEST}",
        f"hippius://ab/acme/sha256/{DIGEST}",
        f"hippius://{'a' * 64}/acme/sha256/{DIGEST}",
        f"hippius://Graded/acme/sha256/{DIGEST}",
        f"hippius://-blobs/acme/sha256/{DIGEST}",
        f"hippius://blobs-/acme/sha256/{DIGEST}",
        f"hippius://my..bucket/acme/sha256/{DIGEST}",
        f"hippius://my.-bucket/acme/sha256/{DIGEST}",
        f"hippius://192.168.1.10/acme/sha256/{DIGEST}",
        f"hippius://my_bucket/acme/sha256/{DIGEST}",
    ],
)
def test_parse_rejects_malformed(uri):
    with pytest.raises(ValueError):
        parse_blob_ref(uri)


@pytest.mark.parametrize("uri", [None, 42, b"hippius://graded-blobs/acme/sha256/x"])
def test_parse_rejects_non_string(uri):
    with pytest.raises(TypeError):
        parse_blob_ref(uri)


def test_format_round_trip_and_validation():
    assert format_blob_ref("graded-blobs", "acme", DIGEST) == URI
    assert format_blob_ref("graded-blobs", "acme", DIGEST, scheme="s3").startswith("s3://")
    with pytest.raises(ValueError):
        format_blob_ref("graded-blobs", "acme", DIGEST.upper())
    with pytest.raises(ValueError):
        format_blob_ref("graded-blobs", "acme", DIGEST, scheme="ftp")


def test_valid_reference_passes():
    report = validate(expected_digest=DIGEST.upper(), content=CONTENT)
    assert report.ok
    assert report.issues == ()
    assert report.ref == parse_blob_ref(URI)


def test_empty_blob_allowed_by_default():
    empty_digest = hashlib.sha256(b"").hexdigest()
    report = validate(f"hippius://graded-blobs/acme/sha256/{empty_digest}", size_bytes=0, content=b"")
    assert report.ok


def test_malformed_reference_reported_not_raised():
    for uri in (None, 7, "not a ref", f"hippius://graded-blobs/acme/sha256/{DIGEST[:10]}"):
        report = validate(uri)
        assert not report.ok
        assert report.ref is None
        assert report.codes == ("malformed_ref",)


@pytest.mark.parametrize("ref_tenant", ["other", "acme/team", "acme-two", "team/acme"])
def test_tenant_namespace_must_match_exactly(ref_tenant):
    report = validate(f"hippius://graded-blobs/{ref_tenant}/sha256/{DIGEST}")
    assert report.codes == ("tenant_mismatch",)
    assert report.ref is not None and report.ref.tenant == ref_tenant


def test_nested_tenant_matches():
    report = validate(f"hippius://graded-blobs/acme/team/sha256/{DIGEST}", tenant="acme/team")
    assert report.ok


def test_digest_mismatch():
    assert validate(expected_digest=OTHER_DIGEST).codes == ("digest_mismatch",)


def test_content_digest_and_size_mismatch():
    report = validate(content=b"tampered private repo bytes")
    assert report.codes == ("content_digest_mismatch", "content_size_mismatch")


def test_content_bytearray_accepted():
    assert validate(content=bytearray(CONTENT)).ok


@pytest.mark.parametrize("size", [None, "36", 3.0, True, False])
def test_invalid_size_type(size):
    assert validate(size_bytes=size).codes == ("invalid_size",)


def test_size_bounds():
    assert validate(size_bytes=-1).codes == ("size_below_min",)
    assert validate(size_bytes=MAX_OBJECT_SIZE).ok
    assert validate(size_bytes=MAX_OBJECT_SIZE + 1).codes == ("size_above_max",)
    assert validate(size_bytes=10, min_size=10, max_size=10).ok
    assert validate(size_bytes=9, min_size=10, max_size=10).codes == ("size_below_min",)
    assert validate(size_bytes=11, min_size=10, max_size=10).codes == ("size_above_max",)


def test_all_issues_reported_in_fixed_order():
    uri = f"s3://graded-blobs/other/sha256/{OTHER_DIGEST}"
    report = validate(uri, size_bytes=100, max_size=50, expected_digest=DIGEST, content=CONTENT)
    assert report.codes == (
        "tenant_mismatch",
        "digest_mismatch",
        "content_digest_mismatch",
        "size_above_max",
        "content_size_mismatch",
    )
    assert all(issue.message for issue in report.issues)


def test_deterministic_repeated_calls():
    kwargs = dict(size_bytes=-5, expected_digest=OTHER_DIGEST, content=b"x")
    assert validate(**kwargs) == validate(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"tenant": ""}, ValueError),
        ({"tenant": "Acme"}, ValueError),
        ({"tenant": "acme/"}, ValueError),
        ({"tenant": None}, TypeError),
        ({"min_size": -1}, ValueError),
        ({"min_size": 10, "max_size": 5}, ValueError),
        ({"min_size": 1.5}, TypeError),
        ({"max_size": True}, TypeError),
        ({"expected_digest": "abc"}, ValueError),
        ({"expected_digest": 123}, TypeError),
        ({"content": "text"}, TypeError),
    ],
)
def test_invalid_configuration_raises(kwargs, error):
    with pytest.raises(error):
        validate(**kwargs)
