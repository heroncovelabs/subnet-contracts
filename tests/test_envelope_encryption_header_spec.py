from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.envelope_encryption_header_spec import (
    HeaderIssue,
    parse_key_version_id,
    validate_envelope_header,
)

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
TENANT = "private-repo-tenant"
_DROP = object()


def _header(**overrides):
    header = {
        "tenant_id": TENANT,
        "key_version_id": f"{TENANT}/v3",
        "rotated_at": "2026-05-01T00:00:00Z",
        "nonce": "AAECAwQFBgcICQoL",
    }
    header.update(overrides)
    return {key: value for key, value in header.items() if value is not _DROP}


def _codes(result):
    return [(issue.field, issue.code) for issue in result.issues]


def _validate(header, **kwargs):
    kwargs.setdefault("expected_tenant_id", TENANT)
    kwargs.setdefault("now", NOW)
    return validate_envelope_header(header, **kwargs)


def test_valid_header_passes():
    result = _validate(_header())
    assert result.ok
    assert result.issues == ()
    assert result.tenant_id == TENANT
    assert result.key_version == 3
    assert result.rotated_at == datetime(2026, 5, 1, tzinfo=timezone.utc)


def test_unknown_fields_are_ignored():
    assert _validate(_header(scope="public repo", note="Graded")).ok


def test_rotated_at_offset_is_normalized_to_utc():
    result = _validate(_header(rotated_at="2026-05-01T02:00:00+02:00"))
    assert result.ok
    assert result.rotated_at == datetime(2026, 5, 1, tzinfo=timezone.utc)


def test_parse_key_version_id():
    assert parse_key_version_id("public-repo/v12") == ("public-repo", 12)


@pytest.mark.parametrize(
    "value", ["tenant/v0", "tenant/v01", "tenant/3", "tenant/v", "/v1", "a/b/v1", "-x/v1", "tenant/v1 "]
)
def test_parse_key_version_id_rejects_malformed(value):
    with pytest.raises(ValueError):
        parse_key_version_id(value)


def test_empty_header_reports_every_field_in_order():
    result = _validate({})
    assert not result.ok
    assert _codes(result) == [
        ("tenant_id", "missing"),
        ("key_version_id", "missing"),
        ("rotated_at", "missing"),
        ("nonce", "missing"),
    ]
    assert result.key_version is None
    assert result.rotated_at is None


@pytest.mark.parametrize(
    "tenant_id, code",
    [("", "empty"), ("   ", "empty"), (7, "invalid_type"), ("public-repo-tenant", "tenant_mismatch")],
)
def test_tenant_id_issues(tenant_id, code):
    assert _codes(_validate(_header(tenant_id=tenant_id))) == [("tenant_id", code)]


@pytest.mark.parametrize(
    "key_version_id, code",
    [
        (3, "invalid_type"),
        ("", "invalid_format"),
        (f"{TENANT}/v0", "invalid_format"),
        (f"{TENANT}/version3", "invalid_format"),
        ("public-repo-tenant/v3", "tenant_mismatch"),
    ],
)
def test_key_version_id_issues(key_version_id, code):
    result = _validate(_header(key_version_id=key_version_id))
    assert _codes(result) == [("key_version_id", code)]
    assert result.key_version is None


@pytest.mark.parametrize(
    "rotated_at, code",
    [
        (1717200000, "invalid_type"),
        ("", "invalid_timestamp"),
        ("not a date", "invalid_timestamp"),
        ("2026-05-01T00:00:00", "invalid_timestamp"),
        ("2026-06-01T12:00:01Z", "in_future"),
    ],
)
def test_rotated_at_issues(rotated_at, code):
    assert _codes(_validate(_header(rotated_at=rotated_at))) == [("rotated_at", code)]


def test_rotated_at_equal_to_now_is_accepted():
    assert _validate(_header(rotated_at="2026-06-01T12:00:00Z")).ok


def test_rotation_overdue_respects_max_key_age():
    header = _header(rotated_at="2026-05-01T12:00:00Z")
    assert _validate(header, max_key_age=timedelta(days=31)).ok
    result = _validate(header, max_key_age=timedelta(days=30, seconds=-1))
    assert _codes(result) == [("rotated_at", "rotation_overdue")]
    assert result.rotated_at == datetime(2026, 5, 1, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "nonce, code",
    [
        ("", "empty"),
        ("  ", "empty"),
        (b"\x00\x01", "invalid_type"),
        ("not base64!", "invalid_encoding"),
        ("AAEC=", "invalid_encoding"),
    ],
)
def test_nonce_issues(nonce, code):
    assert _codes(_validate(_header(nonce=nonce))) == [("nonce", code)]


def test_missing_single_field_is_reported():
    assert _codes(_validate(_header(nonce=_DROP))) == [("nonce", "missing")]


def test_issue_is_structured():
    result = _validate(_header(nonce="not base64!"))
    assert result.issues == (
        HeaderIssue("nonce", "invalid_encoding", "nonce must be standard base64"),
    )


def test_validation_is_deterministic_and_does_not_mutate_input():
    header = _header(tenant_id="other", rotated_at="bad", nonce="")
    snapshot = dict(header)
    first = _validate(header)
    second = _validate(header)
    assert first == second
    assert header == snapshot


def test_reference_time_in_other_offset_is_normalized():
    now = datetime(2026, 6, 1, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    assert _codes(_validate(_header(rotated_at="2026-06-01T12:00:01Z"), now=now)) == [
        ("rotated_at", "in_future")
    ]


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"expected_tenant_id": 1}, TypeError),
        ({"expected_tenant_id": ""}, ValueError),
        ({"expected_tenant_id": "bad/tenant"}, ValueError),
        ({"now": "2026-06-01"}, TypeError),
        ({"now": datetime(2026, 6, 1)}, ValueError),
        ({"max_key_age": 30}, TypeError),
        ({"max_key_age": timedelta(0)}, ValueError),
    ],
)
def test_invalid_arguments_raise(kwargs, error):
    with pytest.raises(error):
        _validate(_header(), **kwargs)


def test_non_mapping_header_raises():
    with pytest.raises(TypeError):
        _validate([("tenant_id", TENANT)])
