"""HMAC-SHA256 webhook signing and verification.

A signature header has the form::

    t=1767225600,v1=<64 lowercase hex chars>

The signed material is ``f"{timestamp_s}.".encode("ascii") + body_bytes`` and
``v1`` is the hexadecimal HMAC-SHA256 of that material keyed by the shared
secret. Binding the timestamp into the MAC lets the verifier reject replays
outside a tolerance window.

Verification accepts several ``v1`` entries (for secret rotation), ignores
unknown schemes such as ``v0``, compares digests with
:func:`hmac.compare_digest` and reports the outcome as a dict instead of
raising on malformed or untrusted header input. Programming errors (wrong
argument types, empty secret, negative tolerance) raise ``TypeError`` or
``ValueError``.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

__all__ = ["SIGNATURE_SCHEME", "sign_webhook_payload", "verify_webhook_signature"]

SIGNATURE_SCHEME = "v1"

_TIMESTAMP_KEY = "t"
_DIGITS = re.compile(r"[0-9]+")
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")


def _require_int(name: str, value: Any, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _secret_bytes(secret: Any) -> bytes:
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    elif not isinstance(secret, (bytes, bytearray)):
        raise TypeError("secret must be str or bytes")
    if not secret:
        raise ValueError("secret must not be empty")
    return bytes(secret)


def _body_bytes(body_bytes: Any) -> bytes:
    if not isinstance(body_bytes, (bytes, bytearray, memoryview)):
        raise TypeError("body_bytes must be bytes-like")
    return bytes(body_bytes)


def _digest(body: bytes, key: bytes, timestamp_s: int) -> str:
    material = f"{timestamp_s}.".encode("ascii") + body
    return hmac.new(key, material, hashlib.sha256).hexdigest()


def sign_webhook_payload(body_bytes: bytes, secret: str | bytes, *, timestamp_s: int) -> str:
    """Return the signature header value for ``body_bytes`` at ``timestamp_s``."""
    body = _body_bytes(body_bytes)
    key = _secret_bytes(secret)
    timestamp_s = _require_int("timestamp_s", timestamp_s)
    return f"{_TIMESTAMP_KEY}={timestamp_s},{SIGNATURE_SCHEME}={_digest(body, key, timestamp_s)}"


def _parse_header(header: str) -> tuple[int | None, list[str], str | None]:
    """Split a header into (timestamp, v1 signatures, error reason)."""
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep or not key:
            return None, [], "malformed_header"
        if key == _TIMESTAMP_KEY:
            if timestamp is not None or not _DIGITS.fullmatch(value):
                return None, [], "malformed_header"
            timestamp = int(value)
        elif key == SIGNATURE_SCHEME:
            if not _HEX_DIGEST.fullmatch(value):
                return None, [], "malformed_header"
            signatures.append(value)
    if timestamp is None:
        return None, [], "missing_timestamp"
    if not signatures:
        return timestamp, [], "missing_signature"
    return timestamp, signatures, None


def verify_webhook_signature(
    body_bytes: bytes,
    header: str,
    secret: str | bytes,
    *,
    now_s: int,
    max_skew_s: int = 300,
) -> dict[str, Any]:
    """Verify a signature header against ``body_bytes`` and the current time.

    Returns ``{"valid": bool, "reason": str, "timestamp_s": int | None,
    "skew_s": int | None}``. ``reason`` is ``"ok"`` when valid, otherwise one
    of ``"malformed_header"``, ``"missing_timestamp"``,
    ``"missing_signature"``, ``"signature_mismatch"`` or
    ``"timestamp_out_of_tolerance"``. ``skew_s`` is ``now_s - timestamp_s``
    and is only reported once the signature itself has been authenticated.
    """
    body = _body_bytes(body_bytes)
    key = _secret_bytes(secret)
    now_s = _require_int("now_s", now_s)
    max_skew_s = _require_int("max_skew_s", max_skew_s)

    def result(reason: str, timestamp_s: int | None = None, skew_s: int | None = None) -> dict[str, Any]:
        return {"valid": reason == "ok", "reason": reason, "timestamp_s": timestamp_s, "skew_s": skew_s}

    if not isinstance(header, str):
        return result("malformed_header")
    timestamp_s, signatures, error = _parse_header(header)
    if error is not None:
        return result(error, timestamp_s)

    expected = _digest(body, key, timestamp_s)
    # Compare against every candidate so timing does not reveal which matched.
    matched = False
    for signature in signatures:
        matched |= hmac.compare_digest(expected, signature)
    if not matched:
        return result("signature_mismatch", timestamp_s)

    skew_s = now_s - timestamp_s
    if abs(skew_s) > max_skew_s:
        return result("timestamp_out_of_tolerance", timestamp_s, skew_s)
    return result("ok", timestamp_s, skew_s)
