"""Verification of encrypted object manifests for S3-compatible / Hippius storage.

A manifest describes one encrypted object as stored in a bucket::

    {
        "uri": "hippius://bucket/path/to/object",   # or "s3://bucket/key"
        "sha256": "<64 lowercase hex chars>",       # digest of the stored ciphertext
        "size_bytes": 1024,                         # length of the stored ciphertext
        "tenant_key_id": "tenant-a:key-01",         # id of the tenant encryption key
    }

:func:`check_object_manifest` validates the shape of an untrusted manifest,
enforces byte-length bounds and an optional tenant key allow-list, and, when
the ciphertext is supplied, recomputes its SHA-256 digest and length. Problems
in the manifest are reported as error codes in the returned dict rather than
raised. Programming errors (wrong argument types, inverted bounds) raise
``TypeError`` or ``ValueError``.

Hashes and lengths always refer to the encrypted bytes, so a manifest can be
checked by any party holding the object without access to the tenant key.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "DEFAULT_MAX_SIZE_BYTES",
    "REQUIRED_FIELDS",
    "SUPPORTED_SCHEMES",
    "build_object_manifest",
    "check_object_manifest",
]

DEFAULT_MAX_SIZE_BYTES = 5 * 1024**4  # 5 TiB, the S3 single-object limit.
SUPPORTED_SCHEMES = ("hippius", "s3")
REQUIRED_FIELDS = ("uri", "sha256", "size_bytes", "tenant_key_id")

_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_TENANT_KEY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


def _require_int(name: str, value: Any, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _ciphertext_bytes(ciphertext: Any) -> bytes:
    if not isinstance(ciphertext, (bytes, bytearray, memoryview)):
        raise TypeError("ciphertext must be bytes-like")
    return bytes(ciphertext)


def _allowed_ids(allowed_tenant_key_ids: Any) -> frozenset[str] | None:
    if allowed_tenant_key_ids is None:
        return None
    if isinstance(allowed_tenant_key_ids, (str, bytes)) or not isinstance(allowed_tenant_key_ids, Iterable):
        raise TypeError("allowed_tenant_key_ids must be an iterable of str")
    allowed = frozenset(allowed_tenant_key_ids)
    if not all(isinstance(item, str) for item in allowed):
        raise TypeError("allowed_tenant_key_ids must be an iterable of str")
    return allowed


def _valid_uri(uri: Any) -> bool:
    if not isinstance(uri, str):
        return False
    scheme, sep, rest = uri.partition("://")
    if not sep or scheme not in SUPPORTED_SCHEMES:
        return False
    bucket, slash, key = rest.partition("/")
    if not slash or not key or not _BUCKET.fullmatch(bucket) or ".." in bucket:
        return False
    return not any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in key)


def _valid_tenant_key_id(value: Any) -> bool:
    return isinstance(value, str) and _TENANT_KEY_ID.fullmatch(value) is not None


def _valid_size(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def build_object_manifest(uri: str, ciphertext: bytes, tenant_key_id: str) -> dict[str, Any]:
    """Return a manifest describing ``ciphertext`` stored at ``uri``.

    Raises ``ValueError`` if ``uri`` or ``tenant_key_id`` would not pass
    :func:`check_object_manifest`.
    """
    data = _ciphertext_bytes(ciphertext)
    if not _valid_uri(uri):
        raise ValueError("uri must be hippius:// or s3:// with a bucket and key")
    if not _valid_tenant_key_id(tenant_key_id):
        raise ValueError("tenant_key_id is malformed")
    return {
        "uri": uri,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
        "tenant_key_id": tenant_key_id,
    }


def check_object_manifest(
    manifest: Any,
    *,
    ciphertext: bytes | None = None,
    allowed_tenant_key_ids: Iterable[str] | None = None,
    min_size_bytes: int = 0,
    max_size_bytes: int = DEFAULT_MAX_SIZE_BYTES,
) -> dict[str, Any]:
    """Validate ``manifest`` and, if given, the ``ciphertext`` it describes.

    Returns ``{"valid": bool, "errors": list[str]}``. ``errors`` is empty when
    valid and otherwise lists codes in a fixed order:

    * ``"manifest_not_mapping"`` - the manifest is not a mapping;
    * ``"missing_field:<name>"`` - a required field is absent;
    * ``"invalid_uri"`` - not ``hippius://`` or ``s3://`` with bucket and key;
    * ``"invalid_sha256"`` - not 64 lowercase hex characters;
    * ``"invalid_size_bytes"`` - not a non-negative int;
    * ``"size_below_minimum"`` / ``"size_above_maximum"`` - outside bounds;
    * ``"invalid_tenant_key_id"`` - malformed key id;
    * ``"tenant_key_id_not_allowed"`` - not in ``allowed_tenant_key_ids``;
    * ``"size_mismatch"`` / ``"sha256_mismatch"`` - ``ciphertext`` disagrees
      with the declared length or digest.

    Ciphertext checks only run for fields that are themselves well formed.
    """
    min_size_bytes = _require_int("min_size_bytes", min_size_bytes)
    max_size_bytes = _require_int("max_size_bytes", max_size_bytes)
    if min_size_bytes > max_size_bytes:
        raise ValueError("min_size_bytes must be <= max_size_bytes")
    allowed = _allowed_ids(allowed_tenant_key_ids)
    data = None if ciphertext is None else _ciphertext_bytes(ciphertext)

    if not isinstance(manifest, Mapping):
        return {"valid": False, "errors": ["manifest_not_mapping"]}

    errors = [f"missing_field:{name}" for name in REQUIRED_FIELDS if name not in manifest]

    if "uri" in manifest and not _valid_uri(manifest["uri"]):
        errors.append("invalid_uri")

    sha256 = manifest.get("sha256")
    sha256_ok = isinstance(sha256, str) and _HEX_DIGEST.fullmatch(sha256) is not None
    if "sha256" in manifest and not sha256_ok:
        errors.append("invalid_sha256")

    size = manifest.get("size_bytes")
    size_ok = _valid_size(size)
    if "size_bytes" in manifest:
        if not size_ok:
            errors.append("invalid_size_bytes")
        elif size < min_size_bytes:
            errors.append("size_below_minimum")
        elif size > max_size_bytes:
            errors.append("size_above_maximum")

    if "tenant_key_id" in manifest:
        tenant_key_id = manifest["tenant_key_id"]
        if not _valid_tenant_key_id(tenant_key_id):
            errors.append("invalid_tenant_key_id")
        elif allowed is not None and tenant_key_id not in allowed:
            errors.append("tenant_key_id_not_allowed")

    if data is not None:
        if size_ok and len(data) != size:
            errors.append("size_mismatch")
        if sha256_ok and not hmac.compare_digest(hashlib.sha256(data).hexdigest(), sha256):
            errors.append("sha256_mismatch")

    return {"valid": not errors, "errors": errors}
