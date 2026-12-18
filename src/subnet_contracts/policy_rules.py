"""Deterministic policy evaluation for contract artifact envelopes.

``evaluate_contract_policy(envelope, rules)`` compares a content-addressed
artifact envelope against a small declarative policy and returns::

    {
        "allowed": bool,
        "violations": [{"rule": str, "message": str}, ...],
    }

The envelope is normally a mapping with these fields (all optional unless a
rule refers to them):

``schema_version``
    Version string the envelope claims to follow.
``producer_id``
    Identity of the subnet/producer that created the envelope.
``payload``
    The content bytes. ``bytearray``/``memoryview`` and text (encoded as
    UTF-8) are accepted too. When content is not embedded, a
    ``size_bytes``/``payload_size_bytes`` integer may be supplied instead.
``metadata``
    Mapping of auxiliary attributes.
``content_sha256``
    Hex SHA-256 digest claimed for the payload.

The rules mapping may contain any of the following optional entries:

``required_schema_version``
    The only ``schema_version`` value accepted.
``allowed_producer_ids``
    Collection of producer ids that may submit the envelope.
``max_payload_bytes``
    Largest permitted payload size in bytes (inclusive).
``required_metadata_keys``
    Metadata keys that must all be present.
``require_content_sha256_match``
    When true, the envelope's ``content_sha256`` must equal the SHA-256 of
    its payload.
``content_sha256``
    Expected hex digest. The payload (when embedded) and any claimed
    ``content_sha256`` must both match it. A boolean value is accepted as
    shorthand for ``require_content_sha256_match``.

Omitted rule sections impose no constraint, so an empty policy allows every
well-formed envelope. Violations are reported in a fixed rule order and
never depend on hash/set iteration order, which makes the result stable for
identical inputs. Malformed envelopes and rules produce violations rather
than exceptions.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from collections.abc import Mapping
from typing import Any

__all__ = ["evaluate_contract_policy"]

_RULE_SCHEMA_VERSION = "required_schema_version"
_RULE_PRODUCER_IDS = "allowed_producer_ids"
_RULE_MAX_PAYLOAD = "max_payload_bytes"
_RULE_METADATA_KEYS = "required_metadata_keys"
_RULE_CONTENT_SHA256 = "content_sha256"

_SCHEMA_RULE_KEYS = (
    "required_schema_version",
    "required_schema",
    "schema_version",
)
_PRODUCER_RULE_KEYS = (
    "allowed_producer_ids",
    "allowed_producers",
    "producer_ids",
    "producer_allowlist",
)
_MAX_PAYLOAD_RULE_KEYS = (
    "max_payload_bytes",
    "max_payload_size_bytes",
    "max_bytes",
)
_METADATA_RULE_KEYS = (
    "required_metadata_keys",
    "required_metadata",
    "metadata_keys",
)
_CONTENT_FLAG_KEYS = (
    "require_content_sha256_match",
    "require_content_sha256",
    "verify_content_sha256",
    "content_sha256_match",
    "verify_content_integrity",
)
_CONTENT_EXPECTED_KEYS = (
    "content_sha256",
    "expected_content_sha256",
    "sha256",
)
_PAYLOAD_CONTENT_KEYS = ("payload", "content", "data", "content_bytes")
_PAYLOAD_BASE64_KEYS = ("payload_base64", "content_base64")
_PAYLOAD_SIZE_KEYS = (
    "payload_size_bytes",
    "size_bytes",
    "content_size_bytes",
    "payload_length",
    "content_length",
)
_DIGEST_KEYS = ("content_sha256", "sha256", "payload_sha256", "content_digest")

_MISSING = object()


def _violation(rule: str, message: str) -> dict:
    """Build a violation entry; key order is part of the stable output."""
    return {"rule": rule, "message": message}


def _lookup(source: Any, name: str) -> tuple[bool, Any]:
    if isinstance(source, Mapping):
        if name in source:
            return True, source[name]
        return False, None
    if hasattr(source, name):
        return True, getattr(source, name)
    return False, None


def _first(source: Any, names: tuple[str, ...]) -> tuple[bool, Any]:
    for name in names:
        found, value = _lookup(source, name)
        if found:
            return True, value
    return False, None


def _as_bytes(value: Any) -> bytes | None:
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    return None


def _payload(envelope: Any) -> tuple[bool, bytes | None]:
    """Return (present, content). ``present`` false means no payload field."""
    found, value = _first(envelope, _PAYLOAD_CONTENT_KEYS)
    if found:
        return True, _as_bytes(value)
    found, value = _first(envelope, _PAYLOAD_BASE64_KEYS)
    if found:
        if isinstance(value, str):
            try:
                return True, base64.b64decode(value, validate=True)
            except (binascii.Error, ValueError):
                return True, None
        return True, None
    found, value = _lookup(envelope, "payload_bytes")
    if found and not isinstance(value, bool) and isinstance(
        value, (bytes, bytearray, memoryview)
    ):
        return True, bytes(value)
    return False, None


def _payload_size(envelope: Any, payload_present: bool, payload: bytes | None) -> int | None:
    if payload is not None:
        return len(payload)
    found, value = _first(envelope, _PAYLOAD_SIZE_KEYS)
    if not found:
        found, value = _lookup(envelope, "payload_bytes")
    if found:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value
    if payload_present:
        return None
    return 0


def _ordered_values(value: Any) -> list:
    """Normalize a rule collection to a deterministic list."""
    if isinstance(value, Mapping):
        return list(value.keys())
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=lambda item: (type(item).__name__, repr(item)))
    return [value]


def _normalize_digest(value: Any) -> str | None:
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).hex()
    if not isinstance(value, str):
        return None
    return value.strip().lower()


def _content_rule(rules: Any) -> tuple[bool, Any]:
    """Return (require_match, expected_digest) for the content checks."""
    require_match = False
    expected: Any = _MISSING
    for name in _CONTENT_FLAG_KEYS:
        found, value = _lookup(rules, name)
        if found and value:
            require_match = True
    for name in _CONTENT_EXPECTED_KEYS:
        found, value = _lookup(rules, name)
        if not found:
            continue
        if isinstance(value, bool):
            if value:
                require_match = True
        elif value is not None:
            expected = value
    return require_match, expected


def _check_content_sha256(envelope: Any, rules: Any) -> list[dict]:
    require_match, expected = _content_rule(rules)
    if not require_match and expected is _MISSING:
        return []

    payload_present, payload = _payload(envelope)
    computed = (
        hashlib.sha256(payload).hexdigest()
        if payload_present and payload is not None
        else None
    )
    claimed_found, claimed_raw = _first(envelope, _DIGEST_KEYS)
    claimed = _normalize_digest(claimed_raw) if claimed_found else None

    if expected is not _MISSING:
        expected_digest = _normalize_digest(expected)
        candidates = [value for value in (claimed, computed) if value is not None]
        if expected_digest is None or not candidates:
            return [
                _violation(
                    _RULE_CONTENT_SHA256,
                    "content_sha256 cannot be verified against the expected digest",
                )
            ]
        if any(candidate != expected_digest for candidate in candidates):
            return [
                _violation(
                    _RULE_CONTENT_SHA256,
                    "content_sha256 does not match the expected digest",
                )
            ]
        return []

    if computed is None or claimed is None:
        return [
            _violation(
                _RULE_CONTENT_SHA256,
                "content_sha256 match requires both payload and content_sha256",
            )
        ]
    if computed != claimed:
        return [
            _violation(
                _RULE_CONTENT_SHA256,
                "content_sha256 does not match the payload",
            )
        ]
    return []


def evaluate_contract_policy(envelope: Any, rules: Any) -> dict:
    """Evaluate ``envelope`` against ``rules``.

    Returns ``{"allowed": bool, "violations": list[dict]}`` where each
    violation has a ``rule`` name and a human-readable ``message``. The
    function is deterministic: identical inputs always produce the same
    result, and violations follow a fixed rule order. It never raises for
    malformed input.
    """
    if not isinstance(rules, Mapping) and not hasattr(rules, "__dict__"):
        return {
            "allowed": False,
            "violations": [_violation("rules", "rules must be a mapping")],
        }
    if not isinstance(envelope, Mapping) and not hasattr(envelope, "__dict__"):
        return {
            "allowed": False,
            "violations": [_violation("envelope", "envelope must be a mapping")],
        }

    violations: list[dict] = []

    schema_rule_found, required_schema = _first(rules, _SCHEMA_RULE_KEYS)
    if schema_rule_found and required_schema is not None:
        _, actual_schema = _lookup(envelope, "schema_version")
        if actual_schema != required_schema:
            violations.append(
                _violation(
                    _RULE_SCHEMA_VERSION,
                    f"schema_version must be {required_schema!r}",
                )
            )

    producer_rule_found, allowed_producers = _first(rules, _PRODUCER_RULE_KEYS)
    if producer_rule_found and allowed_producers is not None:
        allowed_values = _ordered_values(allowed_producers)
        producer_found, producer_id = _lookup(envelope, "producer_id")
        if not producer_found or producer_id not in allowed_values:
            violations.append(
                _violation(
                    _RULE_PRODUCER_IDS,
                    "producer_id is not in the allowed producer list",
                )
            )

    max_rule_found, max_payload = _first(rules, _MAX_PAYLOAD_RULE_KEYS)
    if max_rule_found and max_payload is not None:
        if (
            isinstance(max_payload, bool)
            or not isinstance(max_payload, int)
            or max_payload < 0
        ):
            violations.append(
                _violation(
                    _RULE_MAX_PAYLOAD,
                    "max_payload_bytes must be a non-negative integer",
                )
            )
        else:
            payload_present, payload = _payload(envelope)
            size = _payload_size(envelope, payload_present, payload)
            if size is None:
                violations.append(
                    _violation(
                        _RULE_MAX_PAYLOAD,
                        "payload size is not available",
                    )
                )
            elif size > max_payload:
                violations.append(
                    _violation(
                        _RULE_MAX_PAYLOAD,
                        f"payload size {size} exceeds maximum {max_payload}",
                    )
                )

    metadata_rule_found, required_keys = _first(rules, _METADATA_RULE_KEYS)
    if metadata_rule_found and required_keys is not None:
        _, metadata = _lookup(envelope, "metadata")
        if not isinstance(metadata, Mapping):
            metadata = {}
        seen: list = []
        for key in _ordered_values(required_keys):
            if key in seen:
                continue
            seen.append(key)
            if key not in metadata:
                violations.append(
                    _violation(
                        _RULE_METADATA_KEYS,
                        f"metadata key {key!r} is required",
                    )
                )

    violations.extend(_check_content_sha256(envelope, rules))

    return {"allowed": not violations, "violations": violations}