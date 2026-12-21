"""Tenant-scoped envelope encryption metadata header validation.

The public entry point is :func:`validate_envelope_header`.  It checks the
metadata header that accompanies an envelope-encrypted artifact stored for a
tenant, whether the artifact lives in a public repo or a private repo, and
reports every problem found as a :class:`HeaderIssue`.

Header fields
-------------
* ``tenant_id``: non-empty tenant identifier matching ``expected_tenant_id``.
* ``key_version_id``: ``"<tenant_id>/v<N>"`` where ``N`` is a positive integer
  without leading zeros.  The tenant prefix must match ``expected_tenant_id``
  so a header can never reference another tenant's key.
* ``rotated_at``: ISO-8601 timestamp with an explicit UTC offset (a trailing
  ``Z`` is accepted) recording when the key version was rotated in.  It must
  not be later than ``now`` and, when ``max_key_age`` is given, must not be
  older than ``now - max_key_age``.
* ``nonce``: non-empty, strictly padded standard base64 string that decodes
  to at least one byte.

Unknown fields are ignored.  Issues are reported in the fixed field order
above, so results are deterministic.  The module uses only the Python standard
library and never reads the wall clock.

The Ormas team
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

__all__ = [
    "HeaderIssue",
    "HeaderValidation",
    "parse_key_version_id",
    "validate_envelope_header",
]

_TENANT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_KEY_VERSION_ID_RE = re.compile(r"(?P<tenant>[^/\s]+)/v(?P<version>[1-9][0-9]*)")


@dataclass(frozen=True)
class HeaderIssue:
    """A single validation problem attached to a header field."""

    field: str
    code: str
    message: str


@dataclass(frozen=True)
class HeaderValidation:
    """Outcome of validating one envelope encryption header."""

    tenant_id: str
    issues: tuple[HeaderIssue, ...]
    key_version: int | None = None
    rotated_at: datetime | None = None

    @property
    def ok(self) -> bool:
        return not self.issues


def parse_key_version_id(value: str) -> tuple[str, int]:
    """Split ``"<tenant_id>/v<N>"`` into ``(tenant_id, N)``.

    Raises :class:`ValueError` when the value does not follow that format.
    """

    match = _KEY_VERSION_ID_RE.fullmatch(value)
    if match is None or not _TENANT_ID_RE.fullmatch(match.group("tenant")):
        raise ValueError(f"key_version_id: {value!r} is not '<tenant_id>/v<N>'")
    return match.group("tenant"), int(match.group("version"))


def _parse_timestamp(value: str) -> datetime:
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must carry an explicit UTC offset")
    return parsed.astimezone(timezone.utc)


def _check_tenant(header: Mapping[str, Any], expected: str) -> list[HeaderIssue]:
    value = header.get("tenant_id")
    if value is None:
        return [HeaderIssue("tenant_id", "missing", "tenant_id is required")]
    if not isinstance(value, str):
        return [HeaderIssue("tenant_id", "invalid_type", "tenant_id must be a string")]
    if not value.strip():
        return [HeaderIssue("tenant_id", "empty", "tenant_id must not be empty")]
    if value != expected:
        return [
            HeaderIssue(
                "tenant_id",
                "tenant_mismatch",
                f"tenant_id {value!r} does not match expected tenant {expected!r}",
            )
        ]
    return []


def _check_key_version(
    header: Mapping[str, Any], expected: str
) -> tuple[list[HeaderIssue], int | None]:
    value = header.get("key_version_id")
    if value is None:
        return [HeaderIssue("key_version_id", "missing", "key_version_id is required")], None
    if not isinstance(value, str):
        return [
            HeaderIssue("key_version_id", "invalid_type", "key_version_id must be a string")
        ], None
    try:
        tenant, version = parse_key_version_id(value)
    except ValueError as exc:
        return [HeaderIssue("key_version_id", "invalid_format", str(exc))], None
    if tenant != expected:
        return [
            HeaderIssue(
                "key_version_id",
                "tenant_mismatch",
                f"key_version_id belongs to tenant {tenant!r}, expected {expected!r}",
            )
        ], None
    return [], version


def _check_rotation(
    header: Mapping[str, Any], now: datetime, max_key_age: timedelta | None
) -> tuple[list[HeaderIssue], datetime | None]:
    value = header.get("rotated_at")
    if value is None:
        return [HeaderIssue("rotated_at", "missing", "rotated_at is required")], None
    if not isinstance(value, str):
        return [
            HeaderIssue("rotated_at", "invalid_type", "rotated_at must be an ISO-8601 string")
        ], None
    try:
        rotated_at = _parse_timestamp(value)
    except ValueError:
        return [
            HeaderIssue(
                "rotated_at",
                "invalid_timestamp",
                "rotated_at must be an ISO-8601 timestamp with a UTC offset",
            )
        ], None
    if rotated_at > now:
        return [
            HeaderIssue("rotated_at", "in_future", "rotated_at is later than the reference time")
        ], rotated_at
    if max_key_age is not None and now - rotated_at > max_key_age:
        return [
            HeaderIssue(
                "rotated_at",
                "rotation_overdue",
                f"key version is older than the maximum age of {max_key_age}",
            )
        ], rotated_at
    return [], rotated_at


def _check_nonce(header: Mapping[str, Any]) -> list[HeaderIssue]:
    value = header.get("nonce")
    if value is None:
        return [HeaderIssue("nonce", "missing", "nonce is required")]
    if not isinstance(value, str):
        return [HeaderIssue("nonce", "invalid_type", "nonce must be a base64 string")]
    if not value.strip():
        return [HeaderIssue("nonce", "empty", "nonce must not be empty")]
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return [HeaderIssue("nonce", "invalid_encoding", "nonce must be standard base64")]
    if not decoded:
        return [HeaderIssue("nonce", "empty", "nonce must decode to at least one byte")]
    return []


def validate_envelope_header(
    header: Mapping[str, Any],
    *,
    expected_tenant_id: str,
    now: datetime,
    max_key_age: timedelta | None = None,
) -> HeaderValidation:
    """Validate an envelope encryption metadata header for one tenant.

    ``now`` is the timezone-aware reference time used for rotation checks.
    ``max_key_age``, when given, must be a positive :class:`timedelta`.
    Malformed arguments raise :class:`TypeError` or :class:`ValueError`;
    problems in the header itself are returned as issues.
    """

    if not isinstance(header, Mapping):
        raise TypeError("header must be a mapping")
    if not isinstance(expected_tenant_id, str):
        raise TypeError("expected_tenant_id must be a string")
    if not _TENANT_ID_RE.fullmatch(expected_tenant_id):
        raise ValueError(f"expected_tenant_id {expected_tenant_id!r} is not a valid tenant id")
    if not isinstance(now, datetime):
        raise TypeError("now must be a datetime")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if max_key_age is not None:
        if not isinstance(max_key_age, timedelta):
            raise TypeError("max_key_age must be a timedelta or None")
        if max_key_age <= timedelta(0):
            raise ValueError("max_key_age must be positive")

    reference = now.astimezone(timezone.utc)
    issues = _check_tenant(header, expected_tenant_id)
    key_issues, key_version = _check_key_version(header, expected_tenant_id)
    rotation_issues, rotated_at = _check_rotation(header, reference, max_key_age)
    issues += key_issues + rotation_issues + _check_nonce(header)
    return HeaderValidation(
        tenant_id=expected_tenant_id,
        issues=tuple(issues),
        key_version=key_version,
        rotated_at=rotated_at,
    )
