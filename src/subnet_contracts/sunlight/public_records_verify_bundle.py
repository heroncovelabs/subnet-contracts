"""Self-verifying provenance bundles for public-record snapshots.

:func:`build_verify_bundle` packages where a public record was fetched from
(``source_url``), when (``retrieved_at_utc``), what raw bytes were received
(``snapshot_sha256`` and ``snapshot_size_bytes``) and the canonical digest of
the change set derived from that snapshot (``diff_digest``).  The bundle ends
with a ``bundle_digest``: the SHA-256 of the canonical JSON of every other
field, so any edit to the bundle is detectable without outside help.

:func:`verify_bundle` checks a bundle offline.  It always validates the
bundle's shape and its own ``bundle_digest``; when the caller also holds the
raw snapshot bytes or the diff, those are checked against the bundle too.

:func:`dump_bundle` serialises a bundle to canonical JSON text, and
:func:`canonical_diff_digest` exposes the diff hashing rule so producers and
verifiers agree byte-for-byte.

Only the Python standard library is used.  No wall-clock time or network
access is consulted: every timestamp is supplied by the caller.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "BUNDLE_VERSION",
    "build_verify_bundle",
    "canonical_diff_digest",
    "dump_bundle",
    "verify_bundle",
]

BUNDLE_VERSION = "sunlight.verify-bundle/1"

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_BUNDLE_KEYS = frozenset(
    {
        "bundle_version",
        "source_url",
        "retrieved_at_utc",
        "snapshot_sha256",
        "snapshot_size_bytes",
        "diff_digest",
        "bundle_digest",
    }
)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_url(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("source_url: must be a non-empty string")
    if any(char.isspace() or char in '<>"' or ord(char) < 0x20 for char in value):
        raise ValueError("source_url: must not contain whitespace, quotes or angle brackets")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("source_url: must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("source_url: must not embed credentials")
    return value


def _utc_text(value: Any) -> str:
    """Normalise an aware datetime or ISO 8601 string to ``...Z`` UTC text."""
    if isinstance(value, str):
        text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(
                f"retrieved_at_utc: not an ISO 8601 timestamp: {value!r}"
            ) from None
    if not isinstance(value, datetime):
        raise ValueError("retrieved_at_utc: must be a datetime or ISO 8601 string")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("retrieved_at_utc: timestamp must include a UTC offset")
    value = value.astimezone(timezone.utc)
    timespec = "seconds" if value.microsecond == 0 else "microseconds"
    return value.replace(tzinfo=None).isoformat(timespec=timespec) + "Z"


def _check_snapshot(snapshot: Any) -> bytes:
    if not isinstance(snapshot, (bytes, bytearray, memoryview)):
        raise ValueError("snapshot: must be bytes")
    return bytes(snapshot)


def canonical_diff_digest(diff: Any) -> str:
    """Return the SHA-256 hex digest of ``diff`` in canonical JSON form.

    ``diff`` must be JSON-compatible (mappings with string keys, lists,
    strings, finite numbers, booleans or ``None``).  Keys are sorted and no
    insignificant whitespace is emitted, so equal diffs always hash equally
    regardless of key order.
    """
    try:
        text = _canonical(diff)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"diff: not canonical-JSON serialisable: {exc}") from None
    return _sha256_text(text)


def _bundle_digest(fields: Mapping[str, Any]) -> str:
    return _sha256_text(_canonical({k: v for k, v in fields.items() if k != "bundle_digest"}))


def build_verify_bundle(
    source_url: str,
    retrieved_at_utc: datetime | str,
    snapshot: bytes,
    diff: Any,
) -> dict[str, Any]:
    """Build a JSON-compatible, self-verifying provenance bundle.

    ``snapshot`` is the raw bytes received from ``source_url``; ``diff`` is the
    JSON-compatible change set derived from it (use ``[]`` or ``{}`` when
    nothing changed).  ``retrieved_at_utc`` must carry a UTC offset and is
    normalised to ``YYYY-MM-DDTHH:MM:SSZ`` (microseconds kept when non-zero).
    Raises :class:`ValueError` on any invalid input.
    """
    raw = _check_snapshot(snapshot)
    fields: dict[str, Any] = {
        "bundle_version": BUNDLE_VERSION,
        "source_url": _check_url(source_url),
        "retrieved_at_utc": _utc_text(retrieved_at_utc),
        "snapshot_sha256": hashlib.sha256(raw).hexdigest(),
        "snapshot_size_bytes": len(raw),
        "diff_digest": canonical_diff_digest(diff),
    }
    fields["bundle_digest"] = _bundle_digest(fields)
    return fields


def dump_bundle(bundle: Mapping[str, Any]) -> str:
    """Serialise ``bundle`` to canonical JSON text (sorted keys, no spaces)."""
    return _canonical(dict(bundle))


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _load(bundle: Any) -> Mapping[str, Any]:
    if isinstance(bundle, (bytes, bytearray)):
        try:
            bundle = bytes(bundle).decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("bundle: not valid UTF-8") from None
    if isinstance(bundle, str):
        try:
            bundle = json.loads(bundle, object_pairs_hook=_reject_duplicate_keys)
        except ValueError as exc:
            raise ValueError(f"bundle: invalid JSON: {exc}") from None
    if not isinstance(bundle, Mapping):
        raise ValueError("bundle: must be a mapping or a JSON object")
    return bundle


def _field_problems(bundle: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    keys = set(bundle)
    for key in sorted(_BUNDLE_KEYS - keys):
        problems.append(f"{key}: missing")
    for key in sorted(keys - _BUNDLE_KEYS, key=str):
        problems.append(f"{key}: unexpected field")
    if problems:
        return problems

    if bundle["bundle_version"] != BUNDLE_VERSION:
        problems.append(f"bundle_version: unsupported {bundle['bundle_version']!r}")
    try:
        _check_url(bundle["source_url"])
    except ValueError as exc:
        problems.append(str(exc))
    stamp = bundle["retrieved_at_utc"]
    try:
        if not isinstance(stamp, str) or _utc_text(stamp) != stamp:
            problems.append("retrieved_at_utc: not in normalised UTC form")
    except ValueError as exc:
        problems.append(str(exc))
    for key in ("snapshot_sha256", "diff_digest", "bundle_digest"):
        value = bundle[key]
        if not isinstance(value, str) or not _SHA256_HEX.fullmatch(value):
            problems.append(f"{key}: must be 64 lowercase hex characters")
    size = bundle["snapshot_size_bytes"]
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        problems.append("snapshot_size_bytes: must be a non-negative integer")
    return problems


_NOT_GIVEN: Any = object()


def verify_bundle(
    bundle: Mapping[str, Any] | str | bytes,
    *,
    snapshot: bytes | None = None,
    diff: Any = _NOT_GIVEN,
) -> list[str]:
    """Check ``bundle`` offline and return a list of problems (empty when valid).

    ``bundle`` may be a mapping or its JSON text.  The bundle's shape and its
    ``bundle_digest`` are always checked.  When ``snapshot`` bytes are given,
    their SHA-256 and length must match; when ``diff`` is given (``None`` is a
    valid diff), its canonical digest must match ``diff_digest``.  Problems
    are reported in a fixed order so results are deterministic.
    """
    try:
        loaded = _load(bundle)
    except ValueError as exc:
        return [str(exc)]
    problems = _field_problems(loaded)
    if problems:
        return problems

    if _bundle_digest(loaded) != loaded["bundle_digest"]:
        problems.append("bundle_digest: does not match bundle contents")
    if snapshot is not None:
        try:
            raw = _check_snapshot(snapshot)
        except ValueError as exc:
            problems.append(str(exc))
        else:
            if hashlib.sha256(raw).hexdigest() != loaded["snapshot_sha256"]:
                problems.append("snapshot_sha256: does not match the supplied snapshot")
            if len(raw) != loaded["snapshot_size_bytes"]:
                problems.append("snapshot_size_bytes: does not match the supplied snapshot")
    if diff is not _NOT_GIVEN:
        try:
            if canonical_diff_digest(diff) != loaded["diff_digest"]:
                problems.append("diff_digest: does not match the supplied diff")
        except ValueError as exc:
            problems.append(str(exc))
    return problems
