import hashlib
import hmac

import pytest

from subnet_contracts.webhook_verify import (
    SIGNATURE_SCHEME,
    sign_webhook_payload,
    verify_webhook_signature,
)

SECRET = "hunter2"
BODY = b'{"event":"ping","id":1}'
TS = 1_767_225_600


def _sig(body=BODY, secret=SECRET, ts=TS):
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    return hmac.new(key, f"{ts}.".encode("ascii") + body, hashlib.sha256).hexdigest()


def _verify(header, body=BODY, secret=SECRET, now_s=TS, **kwargs):
    return verify_webhook_signature(body, header, secret, now_s=now_s, **kwargs)


def test_sign_matches_reference_hmac():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    assert header == f"t={TS},{SIGNATURE_SCHEME}={_sig()}"


def test_sign_is_deterministic_and_bound_to_inputs():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    assert header == sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    assert header != sign_webhook_payload(BODY + b" ", SECRET, timestamp_s=TS)
    assert header.split(",")[1] != sign_webhook_payload(BODY, SECRET, timestamp_s=TS + 1).split(",")[1]
    assert header != sign_webhook_payload(BODY, "hunter3", timestamp_s=TS)


def test_str_and_bytes_secrets_are_equivalent():
    assert sign_webhook_payload(BODY, SECRET, timestamp_s=TS) == sign_webhook_payload(
        BODY, SECRET.encode(), timestamp_s=TS
    )


def test_roundtrip_valid():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    assert _verify(header, now_s=TS + 10) == {
        "valid": True,
        "reason": "ok",
        "timestamp_s": TS,
        "skew_s": 10,
    }


def test_empty_body_roundtrip():
    header = sign_webhook_payload(b"", SECRET, timestamp_s=TS)
    assert _verify(header, body=b"")["valid"] is True


def test_bytes_like_body_accepted():
    header = sign_webhook_payload(bytearray(BODY), SECRET, timestamp_s=TS)
    assert _verify(header, body=memoryview(BODY))["valid"] is True


def test_tampered_body_rejected():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    result = _verify(header, body=b'{"event":"ping","id":2}')
    assert result == {"valid": False, "reason": "signature_mismatch", "timestamp_s": TS, "skew_s": None}


def test_wrong_secret_rejected():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    assert _verify(header, secret="hunter3")["reason"] == "signature_mismatch"


def test_tampered_timestamp_rejected():
    header = f"t={TS + 1},v1={_sig()}"
    assert _verify(header, now_s=TS + 1)["reason"] == "signature_mismatch"


@pytest.mark.parametrize("skew", [-300, -1, 0, 1, 300])
def test_skew_within_tolerance_inclusive(skew):
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    result = _verify(header, now_s=TS + skew)
    assert result["valid"] is True
    assert result["skew_s"] == skew


@pytest.mark.parametrize("skew", [-301, 301, 10_000])
def test_skew_outside_tolerance_rejected(skew):
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    result = _verify(header, now_s=TS + skew)
    assert result == {
        "valid": False,
        "reason": "timestamp_out_of_tolerance",
        "timestamp_s": TS,
        "skew_s": skew,
    }


def test_custom_and_zero_tolerance():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    assert _verify(header, now_s=TS + 60, max_skew_s=60)["valid"] is True
    assert _verify(header, now_s=TS + 61, max_skew_s=60)["valid"] is False
    assert _verify(header, now_s=TS, max_skew_s=0)["valid"] is True
    assert _verify(header, now_s=TS + 1, max_skew_s=0)["reason"] == "timestamp_out_of_tolerance"


def test_forged_signature_reports_mismatch_before_staleness():
    header = f"t={TS},v1={'0' * 64}"
    result = _verify(header, now_s=TS + 10_000)
    assert result["reason"] == "signature_mismatch"
    assert result["skew_s"] is None


def test_multiple_signatures_any_match_accepted():
    header = f"t={TS},v1={'0' * 64},v1={_sig()}"
    assert _verify(header)["valid"] is True


def test_unknown_schemes_ignored_and_whitespace_tolerated():
    header = f" v0=legacy , t={TS} , v1={_sig()} "
    assert _verify(header)["valid"] is True


def test_only_unknown_scheme_is_missing_signature():
    result = _verify(f"t={TS},v0={_sig()}")
    assert result == {"valid": False, "reason": "missing_signature", "timestamp_s": TS, "skew_s": None}


def test_missing_timestamp():
    assert _verify(f"v1={_sig()}")["reason"] == "missing_timestamp"


@pytest.mark.parametrize(
    "header",
    [
        "",
        "garbage",
        f"t={TS},v1={_sig()},",
        f"t=,v1={_sig()}",
        f"t=-5,v1={_sig()}",
        f"t=12.5,v1={_sig()}",
        f"t=١٢٣,v1={_sig()}",
        f"t={TS},t={TS},v1={_sig()}",
        f"t={TS},v1={_sig().upper()}",
        f"t={TS},v1={_sig()[:-1]}",
        f"t={TS},v1={_sig()}00",
        f"t={TS},v1=zz{_sig()[2:]}",
        f"t={TS},v1=é{_sig()[1:]}",
        f"=x,t={TS},v1={_sig()}",
    ],
)
def test_malformed_headers_rejected_without_raising(header):
    result = _verify(header)
    assert result["valid"] is False
    assert result["reason"] == "malformed_header"
    assert result["skew_s"] is None


@pytest.mark.parametrize("header", [None, b"t=1,v1=00", 123])
def test_non_string_header_is_malformed(header):
    assert _verify(header)["reason"] == "malformed_header"


def test_compare_digest_is_used(monkeypatch):
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    header = f"t={TS},v1={'0' * 64},v1={_sig()}"
    assert _verify(header)["valid"] is True
    assert len(calls) == 2


@pytest.mark.parametrize("secret", ["", b""])
def test_empty_secret_raises(secret):
    with pytest.raises(ValueError):
        sign_webhook_payload(BODY, secret, timestamp_s=TS)
    with pytest.raises(ValueError):
        _verify(f"t={TS},v1={_sig()}", secret=secret)


@pytest.mark.parametrize("secret", [None, 123, ["hunter2"]])
def test_non_string_secret_raises(secret):
    with pytest.raises(TypeError):
        sign_webhook_payload(BODY, secret, timestamp_s=TS)


@pytest.mark.parametrize("body", ["text", None, 1])
def test_non_bytes_body_raises(body):
    with pytest.raises(TypeError):
        sign_webhook_payload(body, SECRET, timestamp_s=TS)
    with pytest.raises(TypeError):
        _verify(f"t={TS},v1={_sig()}", body=body)


@pytest.mark.parametrize("timestamp", [True, 1.5, "1", None])
def test_invalid_timestamp_type_raises(timestamp):
    with pytest.raises(TypeError):
        sign_webhook_payload(BODY, SECRET, timestamp_s=timestamp)


def test_negative_timestamp_raises():
    with pytest.raises(ValueError):
        sign_webhook_payload(BODY, SECRET, timestamp_s=-1)


def test_invalid_now_and_tolerance_raise():
    header = sign_webhook_payload(BODY, SECRET, timestamp_s=TS)
    with pytest.raises(TypeError):
        _verify(header, now_s=float(TS))
    with pytest.raises(TypeError):
        _verify(header, max_skew_s=True)
    with pytest.raises(ValueError):
        _verify(header, max_skew_s=-1)


def test_time_arguments_are_keyword_only():
    with pytest.raises(TypeError):
        sign_webhook_payload(BODY, SECRET, TS)
    with pytest.raises(TypeError):
        verify_webhook_signature(BODY, "t=1,v1=00", SECRET, TS)
