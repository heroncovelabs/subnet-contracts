"""Integrity-checked bundles for ordered lists of JSON snapshot objects.

A snapshot bundle has the following JSON-compatible shape::

    {
        "schema_version": "subnet.snapshot-bundle.v1",
        "bundle_id": "snapshot-set-2026-01-01",
        "created_at": "2026-01-01T00:00:00Z",
        "manifest": [
            {"index": 0, "sha256": "<64 lowercase hex>"},
            {"index": 1, "sha256": "<64 lowercase hex>"},
        ],
        "payload": "<standard padded base64 ASCII>",
    }

``payload`` decodes to ``zlib.compress(canonical)``, where ``canonical`` is
the canonical JSON encoding of the *entire* ordered snapshot list.  The
default zlib compression level is used so that producers can reproduce the
payload byte-for-byte.

Canonical JSON is defined as::

    json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")

The per-snapshot hash material is the canonical JSON encoding of that
individual snapshot.  ``manifest[i]["sha256"]`` is the lowercase hexadecimal
SHA-256 digest of those bytes.  Each manifest entry's ``index`` must equal its
position, and the manifest length must equal the snapshot count, so
reordering, truncation, duplication, or insertion is detected.

Integrity scope: manifest digests are unkeyed and the bundle carries no
signature or external anchor.  Verification therefore establishes internal
consistency only; it detects accidental corruption and naive tampering, but
cannot authenticate a producer or stop an attacker from rewriting both the
payload and the manifest.  Metadata strings are validated but not trusted.

Exceptions: ``pack_snapshot_bundle`` raises TypeError for wrong Python types
(non-list snapshot collection, non-dict snapshot items, non-string metadata)
and ValueError for invalid values (blank metadata, non-JSON data, non-string
object keys, non-finite numbers, circular references).  ``unpack_snapshot_bundle``
treats its input as untrusted and raises ValueError for every malformed or
corrupt bundle, including schema, metadata, manifest, base64, zlib, JSON,
canonical-encoding, count, and digest failures.  It never returns partial
results.  An empty snapshot list is valid and round-trips to ``[]``.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import zlib
from typing import Any

BUNDLE_SCHEMA_VERSION = "subnet.snapshot-bundle.v1"
SNAPSHOT_BUNDLE_SCHEMA_VERSION = BUNDLE_SCHEMA_VERSION

_TOP_LEVEL_FIELDS = frozenset(
    {"schema_version", "bundle_id", "created_at", "manifest", "payload"}
)
_MANIFEST_FIELDS = frozenset({"index", "sha256"})
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")

__all__ = [
    "BUNDLE_SCHEMA_VERSION",
    "SNAPSHOT_BUNDLE_SCHEMA_VERSION",
    "pack_snapshot_bundle",
    "unpack_snapshot_bundle",
]


def _canonical_json_bytes(value: Any) -> bytes:
    """Return the canonical JSON encoding used for hashing and payloads."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _require_metadata(value: Any, field: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if not value.strip():
        raise ValueError(f"{field} must be a non-empty, non-whitespace string")


def _validate_json_value(value: Any, path: str, active: set[int]) -> None:
    """Reject non-JSON values, non-string keys, non-finite floats, and cycles."""
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path}: non-finite numbers are not valid JSON")
        return
    if isinstance(value, list):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{path}: circular reference detected")
        active.add(marker)
        try:
            for index, item in enumerate(value):
                _validate_json_value(item, f"{path}[{index}]", active)
        finally:
            active.remove(marker)
        return
    if isinstance(value, dict):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{path}: circular reference detected")
        active.add(marker)
        try:
            for key, item in value.items():
                if not isinstance(key, str):
                    raise ValueError(
                        f"{path}: object keys must be strings, "
                        f"got {type(key).__name__}"
                    )
                _validate_json_value(item, f"{path}[{key!r}]", active)
        finally:
            active.remove(marker)
        return
    raise ValueError(
        f"{path}: value of type {type(value).__name__} is not JSON-compatible"
    )


def pack_snapshot_bundle(
    snapshots: list[dict], *, bundle_id: str, created_at: str
) -> dict:
    """Build a snapshot bundle from an ordered list of snapshot dicts.

    Order and duplicates are preserved.  The returned bundle contains only
    fresh manifest/payload data and never aliases or mutates ``snapshots``.
    """
    if not isinstance(snapshots, list):
        raise TypeError("snapshots must be a list")
    if not isinstance(bundle_id, str):
        raise TypeError("bundle_id must be a string")
    if not isinstance(created_at, str):
        raise TypeError("created_at must be a string")
    for index, snapshot in enumerate(snapshots):
        if not isinstance(snapshot, dict):
            raise TypeError(f"snapshots[{index}] must be a dict")
    _require_metadata(bundle_id, "bundle_id")
    _require_metadata(created_at, "created_at")

    active = {id(snapshots)}
    try:
        for index, snapshot in enumerate(snapshots):
            _validate_json_value(snapshot, f"snapshots[{index}]", active)
    except RecursionError:
        raise ValueError("snapshots: nesting is too deep to encode") from None

    try:
        canonical_snapshots = _canonical_json_bytes(snapshots)
        manifest = [
            {
                "index": index,
                "sha256": hashlib.sha256(_canonical_json_bytes(snapshot)).hexdigest(),
            }
            for index, snapshot in enumerate(snapshots)
        ]
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"snapshots: cannot be canonically JSON-encoded ({exc})") from None

    payload = base64.b64encode(zlib.compress(canonical_snapshots)).decode("ascii")
    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "bundle_id": bundle_id,
        "created_at": created_at,
        "manifest": manifest,
        "payload": payload,
    }


def _check_exact_keys(mapping: dict, expected: frozenset[str], where: str) -> None:
    keys = set(mapping)
    missing = expected - keys
    unexpected = keys - expected
    if not missing and not unexpected:
        return
    problems = []
    if missing:
        problems.append(
            "missing field(s) " + ", ".join(sorted(repr(key) for key in missing))
        )
    if unexpected:
        problems.append(
            "unexpected field(s) "
            + ", ".join(sorted(repr(key) for key in unexpected))
        )
    raise ValueError(f"{where}: " + "; ".join(problems))


def _require_bundle_metadata(bundle: dict, field: str) -> None:
    value = bundle[field]
    if not isinstance(value, str):
        raise ValueError(f"{field}: must be a non-empty string")
    if not value.strip():
        raise ValueError(f"{field}: must not be blank")


def _validate_manifest(manifest: Any) -> list[tuple[int, str]]:
    if not isinstance(manifest, list):
        raise ValueError("manifest: must be a list")
    entries: list[tuple[int, str]] = []
    for position, entry in enumerate(manifest):
        where = f"manifest[{position}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{where}: must be an object")
        _check_exact_keys(entry, _MANIFEST_FIELDS, where)
        index = entry["index"]
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError(f"{where}.index: must be an integer")
        if index != position:
            raise ValueError(f"{where}.index: must equal position {position}")
        digest = entry["sha256"]
        if not isinstance(digest, str) or _SHA256_HEX_RE.fullmatch(digest) is None:
            raise ValueError(
                f"{where}.sha256: must be a lowercase 64-character hex digest"
            )
        entries.append((index, digest))
    return entries


def _decode_payload(payload: Any) -> bytes:
    if not isinstance(payload, str):
        raise ValueError("payload: must be a base64 string")
    try:
        compressed = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError, TypeError) as exc:
        raise ValueError(f"payload: invalid base64 ({exc})") from None

    try:
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(compressed)
        raw += decompressor.flush()
    except zlib.error as exc:
        raise ValueError(f"payload: invalid zlib stream ({exc})") from None
    if not decompressor.eof:
        raise ValueError("payload: truncated zlib stream")
    if decompressor.unused_data:
        raise ValueError("payload: trailing data after zlib stream")
    if decompressor.unconsumed_tail:
        raise ValueError("payload: unconsumed zlib input")
    return raw


def _reject_json_constant(constant: str) -> None:
    raise ValueError(f"non-finite JSON number {constant!r} is not allowed")


def _parse_payload_json(raw: bytes) -> Any:
    try:
        return json.loads(raw, parse_constant=_reject_json_constant)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"payload: invalid JSON ({exc})") from None


def unpack_snapshot_bundle(bundle: dict) -> list[dict]:
    """Validate an untrusted bundle and return its ordered snapshot list.

    Every structural, encoding, or integrity problem raises ValueError.
    Successful verification returns a newly parsed list; the input bundle is
    never mutated and no partial result is exposed on failure.
    """
    if not isinstance(bundle, dict):
        raise ValueError("bundle: must be an object")
    _check_exact_keys(bundle, _TOP_LEVEL_FIELDS, "bundle")
    if bundle["schema_version"] != BUNDLE_SCHEMA_VERSION:
        raise ValueError(f"schema_version: must be {BUNDLE_SCHEMA_VERSION!r}")
    _require_bundle_metadata(bundle, "bundle_id")
    _require_bundle_metadata(bundle, "created_at")
    manifest_entries = _validate_manifest(bundle["manifest"])
    raw = _decode_payload(bundle["payload"])

    parsed = _parse_payload_json(raw)
    if not isinstance(parsed, list):
        raise ValueError("payload: JSON root must be a list of snapshot objects")
    for index, snapshot in enumerate(parsed):
        if not isinstance(snapshot, dict):
            raise ValueError(f"payload[{index}]: must be a JSON object")

    if len(manifest_entries) != len(parsed):
        raise ValueError(
            f"manifest: has {len(manifest_entries)} entries but payload "
            f"contains {len(parsed)} snapshots"
        )

    try:
        canonical = _canonical_json_bytes(parsed)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(
            f"payload: snapshots cannot be canonically JSON-encoded ({exc})"
        ) from None
    if raw != canonical:
        raise ValueError(
            "payload: decompressed bytes are not the canonical JSON encoding "
            "of the snapshot list"
        )

    snapshots: list[dict] = []
    for index, ((_, expected_digest), snapshot) in enumerate(
        zip(manifest_entries, parsed)
    ):
        try:
            actual_digest = hashlib.sha256(
                _canonical_json_bytes(snapshot)
            ).hexdigest()
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(
                f"payload[{index}]: snapshot cannot be canonically "
                f"JSON-encoded ({exc})"
            ) from None
        if not hmac.compare_digest(actual_digest, expected_digest):
            raise ValueError(
                f"manifest[{index}].sha256: does not match snapshot {index}"
            )
        snapshots.append(snapshot)
    return snapshots