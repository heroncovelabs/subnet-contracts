import hashlib
import hmac

import pytest

from subnet_contracts.webhook_signature_verifier import (
    DEFAULT_WINDOW_S,
    build_header,
    compute_signature,
    verify_signature,
)

BODY = b'{"event":"delivery.graded"}'
SECRET = "shared-secret"
T = 1_767_225_600


def test_compute_matches_reference():
    expected = hmac.new(b"shared-secret", f"{T}.".encode() + BODY, hashlib.sha256).hexdigest()
    assert compute_signature(BODY, SECRET, T) == expected
    assert compute_signature(BODY, SECRET.encode(), T) == expected


def test_valid_roundtrip():
    r = verify_signature(BODY, build_header(BODY, SECRET, T), SECRET, now_s=T + 10)
    assert r.valid and r.reason == "ok" and r.timestamp_s == T and r.age_s == 10


def test_default_window_boundaries():
    h = build_header(BODY, SECRET, T)
    assert DEFAULT_WINDOW_S == 86400
    assert verify_signature(BODY, h, SECRET, now_s=T + 86400).valid
    r = verify_signature(BODY, h, SECRET, now_s=T + 86401)
    assert not r.valid and r.reason == "outside_window"
    assert verify_signature(BODY, h, SECRET, now_s=T - 86400).valid
    assert verify_signature(BODY, h, SECRET, now_s=T - 86401).reason == "outside_window"


def test_custom_window_zero():
    h = build_header(BODY, SECRET, T)
    assert verify_signature(BODY, h, SECRET, now_s=T, window_s=0).valid
    assert not verify_signature(BODY, h, SECRET, now_s=T + 1, window_s=0).valid


def test_tampered_body_and_wrong_secret():
    h = build_header(BODY, SECRET, T)
    assert verify_signature(BODY + b" ", h, SECRET, now_s=T).reason == "signature_mismatch"
    assert verify_signature(BODY, h, "other", now_s=T).reason == "signature_mismatch"


def test_timestamp_tamper_detected():
    sig = compute_signature(BODY, SECRET, T)
    r = verify_signature(BODY, f"t={T + 1},v1={sig}", SECRET, now_s=T)
    assert r.reason == "signature_mismatch"


def test_rotation_and_unknown_scheme():
    good = compute_signature(BODY, SECRET, T)
    h = f"t={T},v1={'0' * 64},v0=abc,v1={good}"
    assert verify_signature(BODY, h, SECRET, now_s=T).valid


@pytest.mark.parametrize(
    "header,reason",
    [
        ("", "malformed_header"),
        ("garbage", "malformed_header"),
        (f"t=abc,v1={'a' * 64}", "malformed_header"),
        (f"t=-5,v1={'a' * 64}", "malformed_header"),
        (f"t={T},t={T},v1={'a' * 64}", "malformed_header"),
        (f"t={T},v1={'A' * 64}", "malformed_header"),
        (f"t={T},v1=abc", "malformed_header"),
        (f"v1={'a' * 64}", "missing_timestamp"),
        (f"t={T}", "missing_signature"),
        (f"t={T},v0=abc", "missing_signature"),
    ],
)
def test_bad_headers(header, reason):
    r = verify_signature(BODY, header, SECRET, now_s=T)
    assert not r.valid and r.reason == reason


def test_non_string_header():
    assert verify_signature(BODY, None, SECRET, now_s=T).reason == "malformed_header"  # type: ignore[arg-type]


def test_programming_errors():
    with pytest.raises(ValueError):
        compute_signature(BODY, "", T)
    with pytest.raises(TypeError):
        compute_signature(BODY, 5, T)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        compute_signature("text", SECRET, T)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        compute_signature(BODY, SECRET, -1)
    with pytest.raises(TypeError):
        compute_signature(BODY, SECRET, True)
    h = build_header(BODY, SECRET, T)
    with pytest.raises(ValueError):
        verify_signature(BODY, h, SECRET, now_s=T, window_s=-1)
    with pytest.raises(TypeError):
        verify_signature(BODY, h, SECRET, now_s="1")  # type: ignore[arg-type]


def test_deterministic():
    assert build_header(BODY, SECRET, T) == build_header(bytearray(BODY), SECRET, T)
