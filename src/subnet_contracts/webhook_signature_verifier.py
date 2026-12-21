"""HMAC-SHA256 webhook signature and replay-window verifier.

Client delivery notification consumers receive a header of the form::

    t=<unix seconds>,v1=<64 lowercase hex chars>

``v1`` is the HMAC-SHA256 of ``b"<t>." + body`` keyed by the shared secret.
The timestamp must fall inside a replay window (default 86400 seconds, one
day) around the verifier's clock. Multiple ``v1`` entries are accepted for
secret rotation; unknown schemes are ignored. Malformed input yields a
failed result rather than an exception; programming errors raise
``TypeError`` or ``ValueError``. Pure standard library, deterministic.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass

__all__ = [
    "DEFAULT_WINDOW_S",
    "VerificationResult",
    "compute_signature",
    "build_header",
    "verify_signature",
]

DEFAULT_WINDOW_S = 86400
_DIGITS = re.compile(r"[0-9]{1,15}")
_HEX = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of a verification attempt."""

    valid: bool
    reason: str
    timestamp_s: int | None = None
    age_s: int | None = None


def _int(name: str, value: object, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _key(secret: object) -> bytes:
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    elif not isinstance(secret, (bytes, bytearray)):
        raise TypeError("secret must be str or bytes")
    if not secret:
        raise ValueError("secret must not be empty")
    return bytes(secret)


def _body(body: object) -> bytes:
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise TypeError("body must be bytes-like")
    return bytes(body)


def compute_signature(body: bytes, secret: str | bytes, timestamp_s: int) -> str:
    """Return the lowercase hex HMAC-SHA256 for ``body`` at ``timestamp_s``."""
    data = _body(body)
    key = _key(secret)
    ts = _int("timestamp_s", timestamp_s)
    return hmac.new(key, f"{ts}.".encode("ascii") + data, hashlib.sha256).hexdigest()


def build_header(body: bytes, secret: str | bytes, timestamp_s: int) -> str:
    """Return the signature header value."""
    return f"t={timestamp_s},v1={compute_signature(body, secret, timestamp_s)}"


def verify_signature(
    body: bytes,
    header: str,
    secret: str | bytes,
    *,
    now_s: int,
    window_s: int = DEFAULT_WINDOW_S,
) -> VerificationResult:
    """Verify ``header`` for ``body``.

    Reasons: ``ok``, ``malformed_header``, ``missing_timestamp``,
    ``missing_signature``, ``signature_mismatch``, ``outside_window``.
    The window is checked only after the signature is authenticated; a
    timestamp further than ``window_s`` from ``now_s`` (past or future) fails.
    """
    data = _body(body)
    key = _key(secret)
    now_s = _int("now_s", now_s)
    window_s = _int("window_s", window_s)

    if not isinstance(header, str):
        return VerificationResult(False, "malformed_header")
    timestamp: int | None = None
    sigs: list[str] = []
    for part in header.split(","):
        name, sep, value = part.strip().partition("=")
        if not sep or not name:
            return VerificationResult(False, "malformed_header")
        if name == "t":
            if timestamp is not None or not _DIGITS.fullmatch(value):
                return VerificationResult(False, "malformed_header")
            timestamp = int(value)
        elif name == "v1":
            if not _HEX.fullmatch(value):
                return VerificationResult(False, "malformed_header")
            sigs.append(value)
    if timestamp is None:
        return VerificationResult(False, "missing_timestamp")
    if not sigs:
        return VerificationResult(False, "missing_signature", timestamp)

    expected = hmac.new(key, f"{timestamp}.".encode("ascii") + data, hashlib.sha256).hexdigest()
    matched = False
    for sig in sigs:
        matched |= hmac.compare_digest(expected, sig)
    if not matched:
        return VerificationResult(False, "signature_mismatch", timestamp)

    age = now_s - timestamp
    if abs(age) > window_s:
        return VerificationResult(False, "outside_window", timestamp, age)
    return VerificationResult(True, "ok", timestamp, age)
