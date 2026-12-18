"""Fail-closed evaluation of a remote attestation against a verifier policy.

The public entry point is :func:`evaluate_attestation_policy`.  It checks an
attestation document against three policy requirements and only reports
``allowed=True`` when every requirement is positively satisfied:

* every expected PCR/measurement digest is present and matches;
* the attestation is no older than ``max_age_seconds`` relative to
  ``now_utc`` (and not issued in the future);
* every required issuer field is present, non-empty, and -- when the policy
  pins a value -- equal to the expected value.

The wall clock is never read and inputs are never mutated.

Attestation shape
-----------------
``attestation`` is a mapping with:

* ``measurements``: mapping of measurement name (e.g. ``"pcr0"``) to a hex
  digest string;
* ``issued_at``: timestamp (see *Timestamp inputs*);
* ``issuer``: mapping of issuer field name to string value.

Any missing or malformed attestation data is reported as a violation, never
silently accepted.  A non-mapping attestation yields a single
``invalid_attestation`` violation.

Policy shape
------------
``policy`` is a mapping with all of the following keys:

* ``expected_measurements``: non-empty mapping of measurement name to either
  one hex digest or a non-empty sequence of acceptable hex digests;
* ``max_age_seconds``: non-negative integer (bools rejected);
* ``required_issuer_fields``: non-empty sequence of field names (presence
  only) or non-empty mapping of field name to exact expected string value
  (``None`` means presence only).

A malformed policy is a configuration error and raises :class:`TypeError`
or :class:`ValueError` rather than producing a verdict.

Digests are compared case-insensitively after stripping an optional ``0x``
prefix, using :func:`hmac.compare_digest`.

Timestamp inputs
----------------
``now_utc`` and ``attestation["issued_at"]`` accept a
:class:`datetime.datetime` (naive values are UTC), Unix seconds as ``int`` or
``float`` (``bool`` rejected), or an ISO-8601 string with optional trailing
``Z``.  An invalid ``now_utc`` raises; an invalid ``issued_at`` is a
violation.

Output
------
A plain :class:`dict` with keys, in order: ``allowed`` (bool), ``violations``
(list of ``{"code", "field", "detail"}`` dicts in deterministic order),
``now_utc`` and ``issued_at_utc`` (canonical ISO strings ending in ``Z``, the
latter ``None`` when unparseable), ``age_seconds`` (int, truncated toward
zero, or ``None``), ``max_age_seconds``, and ``checked_measurements``
(sorted names).
"""

from __future__ import annotations

import hmac
import string
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

__all__ = ["evaluate_attestation_policy"]

_UTC = timezone.utc
_HEX_DIGITS = frozenset(string.hexdigits)


def _parse_timestamp(value: Any, field: str) -> datetime:
    """Parse a supported timestamp value and return an aware UTC datetime."""

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, bool):
        raise TypeError(f"{field}: bool is not a supported timestamp")
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(value, tz=_UTC)
        except (ValueError, OverflowError, OSError):
            raise ValueError(f"{field}: Unix timestamp is out of range") from None
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{field}: must be an ISO-8601 timestamp") from None
    else:
        raise TypeError(
            f"{field}: must be a datetime, Unix seconds, or ISO-8601 string"
        )

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=_UTC)
    return parsed.astimezone(_UTC)


def _format_utc(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _normalize_digest(value: Any) -> str | None:
    """Return a lowercase hex digest, or ``None`` if ``value`` is not one."""

    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if not text or len(text) % 2 or not set(text) <= _HEX_DIGITS:
        return None
    return text


def _is_sequence(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _validate_policy(
    policy: Any,
) -> tuple[dict[str, list[str]], int, dict[str, str | None]]:
    if not isinstance(policy, Mapping):
        raise TypeError("policy: must be a mapping")

    raw_measurements = policy.get("expected_measurements")
    if not isinstance(raw_measurements, Mapping) or not raw_measurements:
        raise ValueError("expected_measurements: must be a non-empty mapping")
    expected: dict[str, list[str]] = {}
    for name, raw in raw_measurements.items():
        if not isinstance(name, str) or not name:
            raise ValueError("expected_measurements: names must be non-empty strings")
        candidates = list(raw) if _is_sequence(raw) else [raw]
        digests = [_normalize_digest(candidate) for candidate in candidates]
        if not digests or None in digests:
            raise ValueError(
                f"expected_measurements[{name!r}]: must be hex digest(s)"
            )
        expected[name] = digests

    max_age = policy.get("max_age_seconds")
    if isinstance(max_age, bool) or not isinstance(max_age, int):
        raise TypeError("max_age_seconds: must be an integer")
    if max_age < 0:
        raise ValueError("max_age_seconds: must be >= 0")

    raw_issuer = policy.get("required_issuer_fields")
    if isinstance(raw_issuer, Mapping):
        issuer = dict(raw_issuer)
    elif _is_sequence(raw_issuer):
        issuer = dict.fromkeys(raw_issuer)
    else:
        raise TypeError(
            "required_issuer_fields: must be a sequence or mapping of field names"
        )
    if not issuer:
        raise ValueError("required_issuer_fields: must not be empty")
    for field, value in issuer.items():
        if not isinstance(field, str) or not field:
            raise ValueError("required_issuer_fields: names must be non-empty strings")
        if value is not None and not isinstance(value, str):
            raise TypeError(
                f"required_issuer_fields[{field!r}]: expected value must be a string"
            )

    return expected, max_age, issuer


def _violation(code: str, field: str, detail: str) -> dict[str, str]:
    return {"code": code, "field": field, "detail": detail}


def _check_measurements(
    measurements: Any, expected: dict[str, list[str]]
) -> list[dict[str, str]]:
    if not isinstance(measurements, Mapping):
        return [
            _violation(
                "invalid_measurements", "measurements", "measurements must be a mapping"
            )
        ]
    violations = []
    for name in sorted(expected):
        field = f"measurements.{name}"
        if name not in measurements:
            violations.append(
                _violation("missing_measurement", field, "measurement is absent")
            )
            continue
        actual = _normalize_digest(measurements[name])
        if actual is None:
            violations.append(
                _violation("invalid_measurement", field, "value is not a hex digest")
            )
        elif not any(hmac.compare_digest(actual, d) for d in expected[name]):
            violations.append(
                _violation(
                    "measurement_mismatch", field, "digest does not match policy"
                )
            )
    return violations


def _check_issuer(
    issuer: Any, required: dict[str, str | None]
) -> list[dict[str, str]]:
    if not isinstance(issuer, Mapping):
        return [_violation("invalid_issuer", "issuer", "issuer must be a mapping")]
    violations = []
    for name in sorted(required):
        field = f"issuer.{name}"
        value = issuer.get(name)
        if not isinstance(value, str) or not value.strip():
            violations.append(
                _violation(
                    "missing_issuer_field", field, "field is absent or empty"
                )
            )
        elif required[name] is not None and value != required[name]:
            violations.append(
                _violation(
                    "issuer_field_mismatch", field, "value does not match policy"
                )
            )
    return violations


def evaluate_attestation_policy(
    attestation: Any, policy: Any, *, now_utc: Any
) -> dict:
    """Evaluate ``attestation`` against ``policy`` at ``now_utc``.

    See the module docstring for the accepted shapes, fail-closed rules and
    the exact output dictionary.
    """

    now = _parse_timestamp(now_utc, "now_utc")
    expected, max_age, required_issuer = _validate_policy(policy)

    result: dict[str, Any] = {
        "allowed": False,
        "violations": [],
        "now_utc": _format_utc(now),
        "issued_at_utc": None,
        "age_seconds": None,
        "max_age_seconds": max_age,
        "checked_measurements": sorted(expected),
    }

    if not isinstance(attestation, Mapping):
        result["violations"].append(
            _violation(
                "invalid_attestation", "attestation", "attestation must be a mapping"
            )
        )
        return result

    violations = _check_measurements(attestation.get("measurements"), expected)

    if "issued_at" not in attestation:
        violations.append(
            _violation("missing_issued_at", "issued_at", "timestamp is absent")
        )
    else:
        try:
            issued = _parse_timestamp(attestation["issued_at"], "issued_at")
        except (TypeError, ValueError) as exc:
            violations.append(_violation("invalid_issued_at", "issued_at", str(exc)))
        else:
            age = (now - issued).total_seconds()
            result["issued_at_utc"] = _format_utc(issued)
            result["age_seconds"] = int(age)
            if age < 0:
                violations.append(
                    _violation(
                        "issued_in_future", "issued_at", "timestamp is after now_utc"
                    )
                )
            elif age > max_age:
                violations.append(
                    _violation(
                        "attestation_expired",
                        "issued_at",
                        f"age exceeds {max_age} seconds",
                    )
                )

    violations.extend(_check_issuer(attestation.get("issuer"), required_issuer))

    result["violations"] = violations
    result["allowed"] = not violations
    return result
