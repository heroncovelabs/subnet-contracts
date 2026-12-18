"""Build and verify content-addressed daily public-record archive manifests.

A manifest summarizes every public-record capture archived on one UTC day.
Each capture is::

    {"jurisdiction_id": str, "source_url": str, "sha256": str}

where ``sha256`` is the lowercase hex digest of the captured bytes.
:func:`build_archive_manifest` returns a JSON-compatible manifest with:

- ``entries``: captures sorted by jurisdiction, URL and digest, each with its
  Merkle ``leaf_hash``;
- ``merkle_root``: an RFC 6962-style Merkle tree hash over the sorted leaves
  (leaf ``SHA-256(0x00 || canonical-entry)``, node
  ``SHA-256(0x01 || left || right)``, empty tree ``SHA-256("")``);
- ``jurisdictions``: per-jurisdiction capture counts, distinct source counts,
  expected source counts and completeness ratios;
- ``completeness_ratio``: captured expected sources over all expected sources,
  with each jurisdiction capped at its expectation;
- ``manifest_sha256``: SHA-256 of the canonical JSON of every other field.

Completeness is ``min(distinct sources, expected) / expected``; it is ``None``
where no expectation was supplied.  The module records only objective
measurements, performs no I/O, reads no clock and uses only the standard
library, so the same input always produces an identical manifest.
:func:`verify_archive_manifest` never raises; malformed input returns
``False``.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any
from urllib.parse import urlsplit

__all__ = ["MANIFEST_VERSION", "build_archive_manifest", "verify_archive_manifest"]

MANIFEST_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _archive_date(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("archive_date must be a YYYY-MM-DD string")
    if not _DATE.fullmatch(value):
        raise ValueError("archive_date must be a YYYY-MM-DD string")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("archive_date must be a valid calendar date") from None
    return value


def _jurisdiction_id(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: jurisdiction_id must be a string")
    if not value.strip() or value != value.strip():
        raise ValueError(
            f"{label}: jurisdiction_id must be non-empty without surrounding whitespace"
        )
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError(f"{label}: jurisdiction_id must not contain control characters")
    return value


def _source_url(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: source_url must be a string")
    if any(char.isspace() or unicodedata.category(char) == "Cc" for char in value):
        raise ValueError(f"{label}: source_url must not contain whitespace")
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
    except ValueError:
        raise ValueError(f"{label}: source_url is not a valid URL") from None
    if parts.scheme.lower() not in ("http", "https") or not hostname:
        raise ValueError(f"{label}: source_url must be an absolute HTTP(S) URL")
    return value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: sha256 must be a string")
    if not _SHA256.fullmatch(value):
        raise ValueError(f"{label}: sha256 must be 64 lowercase hexadecimal characters")
    return value


def _capture(entry: Any, label: str) -> dict:
    if not isinstance(entry, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    return {
        "jurisdiction_id": _jurisdiction_id(entry.get("jurisdiction_id"), label),
        "source_url": _source_url(entry.get("source_url"), label),
        "sha256": _digest(entry.get("sha256"), label),
    }


def _expected_sources(value: Any) -> dict[str, int]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError("expected_sources must be a mapping")
    expected = {}
    for jurisdiction, count in value.items():
        label = f"expected_sources[{jurisdiction!r}]"
        _jurisdiction_id(jurisdiction, label)
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f"{label}: must be an integer")
        if count < 1:
            raise ValueError(f"{label}: must be a positive integer")
        expected[jurisdiction] = count
    return expected


def _leaf_hash(entry: dict) -> str:
    leaf = [entry["jurisdiction_id"], entry["source_url"], entry["sha256"]]
    return _sha256(b"\x00" + _canonical(leaf))


def _merkle_root(leaves: list[bytes]) -> bytes:
    if not leaves:
        return hashlib.sha256(b"").digest()
    if len(leaves) == 1:
        return leaves[0]
    split = 1
    while split * 2 < len(leaves):
        split *= 2
    left = _merkle_root(leaves[:split])
    right = _merkle_root(leaves[split:])
    return hashlib.sha256(b"\x01" + left + right).digest()


def _ratio(captured: int, expected: int | None) -> float | None:
    if expected is None:
        return None
    return min(captured, expected) / expected


def build_archive_manifest(
    captures: Iterable[Mapping],
    *,
    archive_date: str,
    expected_sources: Mapping[str, int] | None = None,
) -> dict:
    """Return the content-addressed manifest for one day of captures.

    ``expected_sources`` optionally maps jurisdiction ids to the number of
    distinct source URLs scheduled for capture that day.  Exact duplicate
    captures raise ``ValueError``; the same URL captured with different
    digests is kept as separate entries.
    """
    day = _archive_date(archive_date)
    expected = _expected_sources(expected_sources)
    if isinstance(captures, (str, bytes, Mapping)) or not isinstance(captures, Iterable):
        raise TypeError("captures must be an iterable of mappings")

    entries = [_capture(entry, f"captures[{index}]") for index, entry in enumerate(captures)]
    entries.sort(key=lambda e: (e["jurisdiction_id"], e["source_url"], e["sha256"]))
    for previous, current in zip(entries, entries[1:]):
        if previous == current:
            raise ValueError(
                f"duplicate capture: {current['source_url']} {current['sha256']}"
            )
    for entry in entries:
        entry["leaf_hash"] = _leaf_hash(entry)

    captures_by_jurisdiction: dict[str, int] = {}
    sources_by_jurisdiction: dict[str, set[str]] = {}
    for entry in entries:
        jurisdiction = entry["jurisdiction_id"]
        captures_by_jurisdiction[jurisdiction] = captures_by_jurisdiction.get(jurisdiction, 0) + 1
        sources_by_jurisdiction.setdefault(jurisdiction, set()).add(entry["source_url"])

    jurisdictions = {}
    for jurisdiction in sorted(set(captures_by_jurisdiction) | set(expected)):
        source_count = len(sources_by_jurisdiction.get(jurisdiction, ()))
        expected_count = expected.get(jurisdiction)
        jurisdictions[jurisdiction] = {
            "capture_count": captures_by_jurisdiction.get(jurisdiction, 0),
            "source_count": source_count,
            "expected_source_count": expected_count,
            "completeness_ratio": _ratio(source_count, expected_count),
        }

    expected_total = sum(expected.values())
    captured_expected = sum(
        min(len(sources_by_jurisdiction.get(jurisdiction, ())), count)
        for jurisdiction, count in expected.items()
    )
    root = _merkle_root([bytes.fromhex(entry["leaf_hash"]) for entry in entries])
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "archive_date": day,
        "entries": entries,
        "capture_count": len(entries),
        "source_count": sum(len(urls) for urls in sources_by_jurisdiction.values()),
        "expected_source_count": expected_total if expected else None,
        "completeness_ratio": (
            captured_expected / expected_total if expected else None
        ),
        "jurisdictions": jurisdictions,
        "merkle_root": root.hex(),
    }
    manifest["manifest_sha256"] = _sha256(_canonical(manifest))
    return manifest


def verify_archive_manifest(
    manifest: Any, captures: Iterable[Mapping] | None = None
) -> bool:
    """Return whether ``manifest`` is internally consistent and untampered.

    The manifest is rebuilt from its own entries, date and expectations and
    must match exactly, including ``merkle_root`` and ``manifest_sha256``.
    When ``captures`` is given, they must rebuild the same manifest too.
    """
    try:
        if not isinstance(manifest, Mapping):
            return False
        if manifest.get("manifest_version") != MANIFEST_VERSION:
            return False
        expected = {
            jurisdiction: summary["expected_source_count"]
            for jurisdiction, summary in manifest["jurisdictions"].items()
            if summary["expected_source_count"] is not None
        }
        source = manifest["entries"] if captures is None else captures
        rebuilt = build_archive_manifest(
            source, archive_date=manifest["archive_date"], expected_sources=expected
        )
        if not hmac.compare_digest(
            str(manifest.get("manifest_sha256")), rebuilt["manifest_sha256"]
        ):
            return False
        return _canonical(dict(manifest)) == _canonical(rebuilt)
    except Exception:
        return False
