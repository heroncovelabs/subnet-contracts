"""Append-only hash-chained audit log for GovernanceDiff publications.

The log is a JSON-compatible list of entries. Each entry has exactly these
keys::

    {
        "index": 1,
        "timestamp_utc": "2026-01-01T00:00:00Z",
        "payload": {"...": "GovernanceDiff result"},
        "previous_hash": "<64 hex chars>",
        "prev_hash": "<same value as previous_hash>",
        "entry_hash": "<64 hex chars>",
        "hash": "<same value as entry_hash>",
    }

The aliases ``prev_hash`` and ``hash`` mirror ``previous_hash`` and
``entry_hash`` for consumers that use the shorter names. They carry no extra
meaning and are excluded from the hash material.

Hash rule: the material is the canonical JSON of the four semantic fields
``index``, ``timestamp_utc``, ``payload`` and ``previous_hash``, serialized
with ``sort_keys=True``, ``separators=(",", ":")``, ``ensure_ascii=True`` and
``allow_nan=False``. The entry hash is the lowercase hexadecimal SHA-256 of
the ASCII encoding of that string. The first entry chains to ``GENESIS_HASH``
(64 zeros); each later entry chains to the prior entry's ``entry_hash``.

Verification recomputes every hash and link and reports human-readable errors
instead of raising. It does not mutate the log. A valid prefix of the log
verifies on its own: without an externally trusted head anchor (the expected
length and head hash stored somewhere outside this structure), truncation of
trailing entries cannot be detected. Callers that need truncation resistance
must pin ``head_hash`` together with ``length`` in an independent location.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from collections.abc import Mapping
from typing import Any

__all__ = ["GENESIS_HASH", "append_hash_chain", "verify_hash_chain"]

GENESIS_HASH = "0" * 64

_INDEX = "index"
_TIMESTAMP = "timestamp_utc"
_PAYLOAD = "payload"
_PREVIOUS_HASH = "previous_hash"
_ENTRY_HASH = "entry_hash"
_PREV_HASH_ALIAS = "prev_hash"
_HASH_ALIAS = "hash"
_SEMANTIC_FIELDS = (_INDEX, _TIMESTAMP, _PAYLOAD, _PREVIOUS_HASH)
_SCHEMA_FIELDS = frozenset(
    (
        _INDEX,
        _TIMESTAMP,
        _PAYLOAD,
        _PREVIOUS_HASH,
        _PREV_HASH_ALIAS,
        _ENTRY_HASH,
        _HASH_ALIAS,
    )
)
_HEX = re.compile(r"[0-9a-f]{64}")


def _json_value(value: Any, label: str) -> Any:
    """Copy JSON values, rejecting ambiguous keys, non-finite numbers and cycles."""
    active: set[int] = set()

    def copy(node: Any) -> Any:
        if node is None or isinstance(node, (str, bool, int)):
            return node
        if isinstance(node, float):
            if not math.isfinite(node):
                raise ValueError(f"{label}: numbers must be finite")
            return node
        if not isinstance(node, (Mapping, list)):
            raise ValueError(f"{label}: must contain only JSON-compatible values")
        marker = id(node)
        if marker in active:
            raise ValueError(f"{label}: cyclic containers are not supported")
        active.add(marker)
        try:
            if isinstance(node, Mapping):
                if any(not isinstance(key, str) for key in node):
                    raise ValueError(f"{label}: object keys must be strings")
                return {key: copy(node[key]) for key in sorted(node)}
            return [copy(item) for item in node]
        finally:
            active.remove(marker)

    try:
        return copy(value)
    except RecursionError:
        raise ValueError(f"{label}: nesting is too deep") from None


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _entry_hash(
    index: Any, timestamp_utc: Any, payload: Any, previous_hash: Any
) -> str:
    """Return the lowercase hex digest over the four semantic fields."""
    material = {
        _INDEX: index,
        _TIMESTAMP: timestamp_utc,
        _PAYLOAD: payload,
        _PREVIOUS_HASH: previous_hash,
    }
    return hashlib.sha256(_canonical(material).encode("ascii")).hexdigest()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _timestamp(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("timestamp_utc: must be a string")
    if not value.strip():
        raise ValueError("timestamp_utc: must be a non-empty string")
    return value


def _build_entry(index: int, timestamp_utc: str, payload: Any, previous_hash: str) -> dict:
    digest = _entry_hash(index, timestamp_utc, payload, previous_hash)
    return {
        _INDEX: index,
        _TIMESTAMP: timestamp_utc,
        _PAYLOAD: payload,
        _PREVIOUS_HASH: previous_hash,
        _PREV_HASH_ALIAS: previous_hash,
        _ENTRY_HASH: digest,
        _HASH_ALIAS: digest,
    }


def _entry_errors(
    entry: Any, position: int, prior_hash: str | None
) -> list[str]:
    """Return error messages for one entry, guarding every type before hashing."""
    where = f"entries[{position}]"
    if not isinstance(entry, dict):
        return [f"{where}: must be an object"]

    errors: list[str] = []
    keys = set(entry)
    missing = sorted(_SCHEMA_FIELDS - keys)
    if missing:
        errors.append(f"{where}: missing fields {', '.join(missing)}")
    extra = sorted(str(key) for key in keys - _SCHEMA_FIELDS)
    if extra:
        errors.append(f"{where}: unexpected fields {', '.join(extra)}")
    if missing:
        return errors

    index = entry[_INDEX]
    timestamp = entry[_TIMESTAMP]
    previous = entry[_PREVIOUS_HASH]
    digest = entry[_ENTRY_HASH]

    if not _is_int(index):
        errors.append(f"{where}.index: must be an integer")
    elif index != position:
        errors.append(f"{where}.index: must equal its position {position}")

    if not isinstance(timestamp, str):
        errors.append(f"{where}.timestamp_utc: must be a string")
    elif not timestamp.strip():
        errors.append(f"{where}.timestamp_utc: must be a non-empty string")

    previous_ok = True
    if not _is_digest(previous):
        previous_ok = False
        errors.append(f"{where}.previous_hash: must be 64 lowercase hex characters")
    if entry[_PREV_HASH_ALIAS] != previous:
        errors.append(f"{where}.prev_hash: must equal previous_hash")

    digest_ok = True
    if not _is_digest(digest):
        digest_ok = False
        errors.append(f"{where}.entry_hash: must be 64 lowercase hex characters")
    if entry[_HASH_ALIAS] != digest:
        errors.append(f"{where}.hash: must equal entry_hash")

    if previous_ok:
        expected = GENESIS_HASH if position == 0 else prior_hash
        if expected is not None and previous != expected:
            label = "the genesis hash" if position == 0 else f"entries[{position - 1}].entry_hash"
            errors.append(f"{where}.previous_hash: does not chain to {label}")

    if digest_ok and _is_int(index) and isinstance(timestamp, str):
        try:
            recomputed = _entry_hash(index, timestamp, entry[_PAYLOAD], previous)
        except (TypeError, ValueError, RecursionError) as exc:
            errors.append(f"{where}: payload cannot be canonicalized ({exc})")
        else:
            if recomputed != digest:
                errors.append(f"{where}.entry_hash: does not match the recomputed hash")
    return errors


def _result(entries: Any, errors: list[str], head_hash: str | None) -> dict:
    return {
        "valid": not errors,
        "length": len(entries) if isinstance(entries, list) else 0,
        "head_hash": head_hash,
        "errors": errors,
    }


def verify_hash_chain(entries: Any) -> dict:
    """Recompute the hash chain and report any tampering.

    Returns a dict with ``valid`` (bool), ``length`` (int), ``head_hash`` (the
    last entry's ``entry_hash`` or None) and human-readable ``errors``. Never
    raises for malformed input and never mutates ``entries``. An empty list is
    valid. A valid prefix cannot reveal truncation without an external anchor.
    """
    if not isinstance(entries, list):
        return _result(entries, ["entries: must be a list"], None)

    errors: list[str] = []
    head_hash: str | None = None
    is_sequence = True
    prior_hash: str | None = None
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.extend(_entry_errors(entry, position, prior_hash))
            is_sequence = False
        else:
            entry_errors = _entry_errors(entry, position, prior_hash)
            if not entry_errors and is_sequence:
                digest = entry[_ENTRY_HASH]
                if isinstance(digest, str):
                    prior_hash = digest
                else:  # pragma: no cover - unreachable for error-free entries
                    is_sequence = False
            else:
                is_sequence = False
            errors.extend(entry_errors)

    if entries:
        last = entries[-1]
        if isinstance(last, dict) and isinstance(last.get(_ENTRY_HASH), str):
            head_hash = last[_ENTRY_HASH]
    return _result(entries, errors, head_hash)


def append_hash_chain(
    entries: list[dict], payload: Any, *, timestamp_utc: str
) -> list[dict]:
    """Return a new log with ``payload`` appended as the next chained entry.

    Raises TypeError for a non-list ``entries`` or non-string ``timestamp_utc``,
    and ValueError for a blank timestamp, a non-JSON payload, or an existing
    chain that does not verify (a tampered chain is never extended). Neither
    ``entries`` nor any entry in it is mutated or aliased by the result.
    """
    if not isinstance(entries, list):
        raise TypeError("entries: must be a list")
    timestamp = _timestamp(timestamp_utc)
    copied_payload = _json_value(payload, _PAYLOAD)

    if entries:
        report = verify_hash_chain(entries)
        if not report["valid"]:
            detail = "; ".join(report["errors"][:3])
            raise ValueError(f"entries: existing chain is invalid ({detail})")
        previous_hash = entries[-1][_ENTRY_HASH]
        index = len(entries)
    else:
        previous_hash = GENESIS_HASH
        index = 0

    result = copy.deepcopy(entries)
    result.append(_build_entry(index, timestamp, copied_payload, previous_hash))
    return result
