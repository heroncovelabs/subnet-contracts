"""Tamper-evident evidence bundles over named artifacts.

A bundle is a JSON-compatible mapping::

    {
        "schema_version": "subnet.evidence-bundle.v1",
        "created_at": "2026-01-01T00:00:00Z",
        "manifest": [{"name": "a.json", "sha256": "...", "size_bytes": 11}, ...],
        "root_sha256": "...",
        "artifacts": {"a.json": "<base64 content>", ...},
    }

Each manifest entry carries the SHA-256 of the artifact content (the leaf
hash). Entries are sorted by name and folded into a Merkle-like tree whose
root is ``root_sha256``, so the root depends only on artifact names and
contents, never on input order or ``created_at``. Verification recomputes
every leaf and the root and reports modified, missing and unexpected
artifacts.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Any, Mapping

BUNDLE_SCHEMA_VERSION = "subnet.evidence-bundle.v1"

# Domain-separation prefixes keep leaf nodes and interior nodes distinct.
_LEAF_PREFIX = b"\x00"
_NODE_PREFIX = b"\x01"


def _leaf_node(name: str, sha256_hex: str, size_bytes: int) -> bytes:
    record = f"{name}\x00{sha256_hex}\x00{size_bytes}".encode("utf-8")
    return hashlib.sha256(_LEAF_PREFIX + record).digest()


def _merkle_root(entries: list[dict]) -> str:
    """Fold name-sorted manifest entries into a single hex root digest."""
    level = [
        _leaf_node(entry["name"], entry["sha256"], entry["size_bytes"])
        for entry in sorted(entries, key=lambda entry: entry["name"])
    ]
    while len(level) > 1:
        paired = []
        for index in range(0, len(level) - 1, 2):
            paired.append(hashlib.sha256(_NODE_PREFIX + level[index] + level[index + 1]).digest())
        if len(level) % 2:
            # An odd trailing node is promoted unchanged to the next level.
            paired.append(level[-1])
        level = paired
    return level[0].hex()


def build_evidence_bundle(artifacts: Mapping[str, bytes], *, created_at: str) -> dict:
    """Build a bundle from a mapping of artifact name to content bytes.

    Raises TypeError for non-string names, non-bytes contents or a non-string
    ``created_at``, and ValueError for an empty mapping or an empty name.
    """
    if not isinstance(created_at, str):
        raise TypeError("created_at must be a string")
    if not isinstance(artifacts, Mapping):
        raise TypeError("artifacts must be a mapping of name to bytes")
    if not artifacts:
        raise ValueError("artifacts must contain at least one artifact")

    if not all(isinstance(name, str) for name in artifacts):
        raise TypeError("artifact names must be strings")
    if "" in artifacts:
        raise ValueError("artifact names must be non-empty")

    manifest: list[dict] = []
    encoded: dict[str, str] = {}
    for name in sorted(artifacts):
        content = artifacts[name]
        if not isinstance(content, (bytes, bytearray)):
            raise TypeError(f"artifact {name!r} content must be bytes")
        manifest.append(
            {
                "name": name,
                "sha256": hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content),
            }
        )
        encoded[name] = base64.b64encode(bytes(content)).decode("ascii")

    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "created_at": created_at,
        "manifest": manifest,
        "root_sha256": _merkle_root(manifest),
        "artifacts": encoded,
    }


def _result(errors: list[str], root: str | None, **groups: list[str]) -> dict:
    result = {
        "valid": not errors,
        "root_sha256": root,
        "modified": [],
        "missing": [],
        "unexpected": [],
        "errors": errors,
    }
    result.update(groups)
    return result


def _manifest_errors(manifest: Any) -> list[str]:
    if not isinstance(manifest, list) or not manifest:
        return ["manifest: must be a non-empty list"]
    errors: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(manifest):
        where = f"manifest[{index}]"
        if not isinstance(entry, dict) or set(entry) != {"name", "sha256", "size_bytes"}:
            errors.append(f"{where}: must have exactly name, sha256 and size_bytes")
            continue
        name, digest, size = entry["name"], entry["sha256"], entry["size_bytes"]
        if not isinstance(name, str) or not name:
            errors.append(f"{where}.name: must be a non-empty string")
        elif name in seen:
            errors.append(f"{where}.name: duplicate artifact name")
        else:
            seen.add(name)
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            errors.append(f"{where}.sha256: must be a 64-character hex digest")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            errors.append(f"{where}.size_bytes: must be a non-negative integer")
    return errors


def verify_evidence_bundle(bundle: Any) -> dict:
    """Recompute leaf and root digests and report any tampering.

    Returns a dict with ``valid`` (bool), ``root_sha256`` (the recomputed root,
    or None if the manifest is malformed), sorted ``modified``, ``missing`` and
    ``unexpected`` artifact name lists, and human-readable ``errors``. Never
    raises for malformed input.
    """
    if not isinstance(bundle, dict):
        return _result(["bundle: must be an object"], None)
    if bundle.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        return _result([f"schema_version: must be {BUNDLE_SCHEMA_VERSION!r}"], None)

    manifest = bundle.get("manifest")
    errors = _manifest_errors(manifest)
    artifacts = bundle.get("artifacts")
    if not isinstance(artifacts, dict):
        errors.append("artifacts: must be an object")
    if errors:
        return _result(errors, None)

    root = _merkle_root(manifest)
    if bundle.get("root_sha256") != root:
        errors.append("root_sha256: does not match manifest")

    expected = {entry["name"]: entry for entry in manifest}
    missing = sorted(name for name in expected if name not in artifacts)
    unexpected = sorted(str(name) for name in artifacts if name not in expected)
    modified: list[str] = []
    for name in sorted(expected.keys() & artifacts.keys()):
        entry, encoded = expected[name], artifacts[name]
        try:
            content = base64.b64decode(encoded, validate=True)
        except (TypeError, ValueError, binascii.Error):
            modified.append(name)
            continue
        if (
            len(content) != entry["size_bytes"]
            or hashlib.sha256(content).hexdigest() != entry["sha256"]
        ):
            modified.append(name)

    errors.extend(f"artifact {name!r}: content does not match manifest" for name in modified)
    errors.extend(f"artifact {name!r}: missing from bundle" for name in missing)
    errors.extend(f"artifact {name!r}: not listed in manifest" for name in unexpected)
    return _result(
        errors, root, modified=modified, missing=missing, unexpected=unexpected
    )
