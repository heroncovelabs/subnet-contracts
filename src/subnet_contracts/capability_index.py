"""Deterministic index of Bittensor subnet capability manifests by ability and semver.

``build_capability_index`` validates each manifest (raising ``ValueError`` on
the first invalid one) and groups normalized entries under their
``capability_class``. Entries within a capability are ordered by semantic
version (ascending), then netuid, then canonical SHA-256, so the same set of
manifests always yields the same index regardless of input order.

``query_capabilities`` returns copies of the matching entries whose
``schema_version`` is ``>= min_version`` (when given), in the same order.
"""
from __future__ import annotations

import copy
from typing import Any, Iterable, Optional

from subnet_contracts.manifest import (
    _SEMVER_RE,
    _normalize,
    _require_valid,
    canonical_manifest_sha256,
)

INDEX_VERSION = "capability-index.v1"


def _semver_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in version.split("."))
    return (major, minor, patch)


def _entry_sort_key(entry: dict) -> tuple:
    return (_semver_key(entry["schema_version"]), entry["netuid"], entry["sha256"])


def build_capability_index(manifests: Iterable[Any]) -> dict:
    """Index valid capability manifests by ``capability_class`` and semver.

    Returns a dict ``{"version": INDEX_VERSION, "capabilities": {...}}`` where
    each capability maps to a list of entries sorted deterministically. Raises
    ValueError if any manifest is invalid or ``manifests`` is not an iterable
    of manifests.
    """
    if manifests is None or isinstance(manifests, (str, bytes, dict)):
        raise TypeError("manifests must be an iterable of manifest objects")

    grouped: dict[str, list[dict]] = {}
    for doc in manifests:
        _require_valid(doc, "manifest")
        normalized = _normalize(doc)
        entry = {**normalized, "sha256": canonical_manifest_sha256(doc)}
        grouped.setdefault(entry["capability_class"], []).append(entry)

    capabilities = {
        cls: sorted(entries, key=_entry_sort_key)
        for cls, entries in sorted(grouped.items())
    }
    return {"version": INDEX_VERSION, "capabilities": capabilities}


def query_capabilities(
    index: dict,
    *,
    capability: str,
    min_version: Optional[str] = None,
) -> list[dict]:
    """Return copies of entries for ``capability`` with version >= ``min_version``.

    ``min_version`` must be a MAJOR.MINOR.PATCH string when provided. Unknown
    capabilities yield an empty list. Results keep the index's deterministic
    order (ascending semver, then netuid, then sha256).
    """
    if not isinstance(capability, str):
        raise TypeError("capability must be a string")
    if min_version is not None:
        if not isinstance(min_version, str) or _SEMVER_RE.match(min_version) is None:
            raise ValueError("min_version must be a MAJOR.MINOR.PATCH version string")
        floor = _semver_key(min_version)
    else:
        floor = None

    capabilities = index.get("capabilities", {}) if isinstance(index, dict) else {}
    entries = capabilities.get(capability, [])
    results = [
        copy.deepcopy(entry)
        for entry in entries
        if floor is None or _semver_key(entry["schema_version"]) >= floor
    ]
    return results
