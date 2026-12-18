"""Deterministic chained epoch checkpoints over ordered record batches.

A checkpoint is a JSON-compatible commitment to an ordered batch of records
and to the checkpoint that precedes it.  Checkpoints form a tamper-evident
ledger of epoch roots::

    {
        "schema_version": "subnet.checkpoint.v1",
        "epoch_index": 0,
        "prev_root": None,
        "record_count": 2,
        "records_root": "<64 lowercase hex>",
        "records": [{"...": "..."}, {"...": "..."}],
        "root": "<64 lowercase hex>",
    }

Hashing rules
-------------
Records are normalized to plain JSON values and hashed into an RFC 6962-style
binary Merkle tree:

* leaf ``SHA-256(0x00 || canonical_json(record))``;
* node ``SHA-256(0x01 || left || right)``;
* an odd trailing node is promoted to the next level unchanged;
* the empty tree root is ``SHA-256(b"")``.

``records_root`` therefore depends on record order and content, but not on
object key order.  ``root`` is the canonical-JSON SHA-256 of every other
checkpoint field, so it commits to the schema version, epoch index, previous
root, record count, records root and the records themselves.  Changing any of
them changes ``root`` and breaks the link to the next checkpoint.

Verification
------------
:func:`verify_checkpoint_sequence` recomputes every records root and
checkpoint root and checks the links between adjacent checkpoints.  The first
checkpoint must chain to ``None``; every later checkpoint must carry the
previous checkpoint's ``root`` and the next consecutive ``epoch_index``.
Only ``epoch_index``, ``prev_root`` and ``root`` are required; the remaining
fields are verified when present, and ``root`` is recomputed over every other
field, so compact checkpoints and checkpoints carrying extra metadata are
checked by the same rule.  Malformed checkpoints are reported in ``errors``
rather than raised.  An empty sequence is valid.  As with any hash chain,
truncation of a suffix is only detectable when the expected length and head
root are pinned externally.

The module uses only the Python standard library, performs no I/O, and never
reads the wall clock.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

from .canonical_json import canonical_dumps, canonical_sha256

__all__ = [
    "CHECKPOINT_SCHEMA_VERSION",
    "build_checkpoint",
    "verify_checkpoint_sequence",
]

CHECKPOINT_SCHEMA_VERSION = "subnet.checkpoint.v1"

_LEAF_PREFIX = b"\x00"
_NODE_PREFIX = b"\x01"
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")

_REQUIRED_FIELDS = ("epoch_index", "prev_root", "root")


def _is_digest(value: Any) -> bool:
    """Return True when ``value`` is a lowercase 64-character hex digest."""
    return isinstance(value, str) and _DIGEST_RE.fullmatch(value) is not None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_json(value: Any, path: str, active: set[int]) -> Any:
    """Return a plain JSON copy of ``value``, rejecting ambiguous content."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path}: non-finite numbers are not valid JSON")
        return value
    if isinstance(value, Mapping):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{path}: circular reference detected")
        active.add(marker)
        try:
            if any(not isinstance(key, str) for key in value):
                raise TypeError(f"{path}: object keys must be strings")
            normalized = {}
            for key in sorted(value):
                normalized[key] = _normalize_json(value[key], f"{path}.{key}", active)
            return normalized
        finally:
            active.remove(marker)
    if isinstance(value, (list, tuple)):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{path}: circular reference detected")
        active.add(marker)
        try:
            return [
                _normalize_json(item, f"{path}[{index}]", active)
                for index, item in enumerate(value)
            ]
        finally:
            active.remove(marker)
    raise TypeError(f"{path}: type {type(value).__name__} is not JSON serializable")


def _normalize_records(records: Any) -> list[dict]:
    if isinstance(records, (str, bytes, bytearray, Mapping)) or not isinstance(
        records, Iterable
    ):
        raise TypeError("records must be an iterable of mappings")
    normalized = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise TypeError(f"records[{index}] must be a mapping")
        try:
            normalized.append(_normalize_json(record, f"records[{index}]", set()))
        except RecursionError:
            raise ValueError(f"records[{index}]: nesting is too deep") from None
    return normalized


def _validate_epoch_index(value: Any) -> int:
    if not _is_int(value):
        raise TypeError("epoch_index must be an integer")
    if value < 0:
        raise ValueError("epoch_index must be >= 0")
    return value


def _validate_prev_root(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("prev_root must be None or a 64-character lowercase hex string")
    if not _is_digest(value):
        raise ValueError("prev_root must be None or a 64-character lowercase hex string")
    return value


def _canonical_bytes(value: Any) -> bytes:
    return canonical_dumps(value).encode("utf-8")


def _leaf_hash(record: Any) -> bytes:
    return hashlib.sha256(_LEAF_PREFIX + _canonical_bytes(record)).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(_NODE_PREFIX + left + right).digest()


def _records_root(records: list[dict]) -> str:
    """Return the Merkle root of ``records`` (the empty tree is SHA-256(b""))."""
    if not records:
        return hashlib.sha256(b"").hexdigest()
    level = [_leaf_hash(record) for record in records]
    while len(level) > 1:
        next_level = []
        for index in range(0, len(level) - 1, 2):
            next_level.append(_node_hash(level[index], level[index + 1]))
        if len(level) % 2 == 1:
            next_level.append(level[-1])
        level = next_level
    return level[0].hex()


def build_checkpoint(
    records: Iterable[Mapping[str, Any]],
    *,
    epoch_index: int,
    prev_root: str | None = None,
) -> dict:
    """Build a deterministic checkpoint for ``records`` at ``epoch_index``.

    ``records`` must be an iterable of mappings containing JSON-compatible
    values; it is materialized once, so generators are accepted.  The
    checkpoint stores a normalized copy and never aliases or mutates the
    caller's objects.  ``prev_root`` is the preceding checkpoint's ``root``,
    or ``None`` for the first checkpoint of a ledger.

    Raises TypeError for a non-iterable record collection, a non-mapping
    record, a non-integer ``epoch_index``, or a non-string ``prev_root``.
    Raises ValueError for a negative ``epoch_index``, a malformed
    ``prev_root``, or records that are not JSON-compatible.
    """
    epoch = _validate_epoch_index(epoch_index)
    previous = _validate_prev_root(prev_root)
    normalized = _normalize_records(records)
    try:
        records_root = _records_root(normalized)
    except RecursionError:
        raise ValueError("records: nesting is too deep") from None

    body = {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "epoch_index": epoch,
        "prev_root": previous,
        "record_count": len(normalized),
        "records_root": records_root,
        "records": normalized,
    }
    try:
        root = canonical_sha256(body)
    except RecursionError:
        raise ValueError("records: nesting is too deep") from None
    return {**body, "root": root}


def _structure_errors(checkpoint: Mapping[str, Any], where: str) -> list[str]:
    missing = [name for name in _REQUIRED_FIELDS if name not in checkpoint]
    if missing:
        return [f"{where}: missing fields {', '.join(missing)}"]
    return []


def _checkpoint_errors(
    checkpoint: Mapping[str, Any],
    position: int,
    prior_root: str | None,
    prior_epoch: int | None,
) -> tuple[list[str], str | None, int | None]:
    """Return (errors, usable root, usable epoch) for one checkpoint."""
    where = f"checkpoints[{position}]"
    errors = _structure_errors(checkpoint, where)

    if "schema_version" in checkpoint:
        schema_version = checkpoint["schema_version"]
        if not isinstance(schema_version, str) or not schema_version:
            errors.append(f"{where}.schema_version: must be a non-empty string")

    epoch = checkpoint.get("epoch_index")
    epoch_ok = False
    if "epoch_index" in checkpoint:
        if not _is_int(epoch) or epoch < 0:
            errors.append(f"{where}.epoch_index: must be a non-negative integer")
        else:
            epoch_ok = True

    prev_root = checkpoint.get("prev_root")
    prev_root_ok = False
    if "prev_root" in checkpoint:
        if prev_root is None:
            prev_root_ok = True
        elif not isinstance(prev_root, str) or not _is_digest(prev_root):
            errors.append(
                f"{where}.prev_root: must be None or a 64-character lowercase hex string"
            )
        else:
            prev_root_ok = True

    record_count = checkpoint.get("record_count")
    record_count_ok = False
    if "record_count" in checkpoint:
        if not _is_int(record_count) or record_count < 0:
            errors.append(f"{where}.record_count: must be a non-negative integer")
        else:
            record_count_ok = True

    records = checkpoint.get("records")
    records_ok = False
    if "records" in checkpoint:
        if not isinstance(records, list):
            errors.append(f"{where}.records: must be a list")
        else:
            records_ok = True
            for index, record in enumerate(records):
                if not isinstance(record, Mapping):
                    errors.append(f"{where}.records[{index}]: must be a mapping")
                    records_ok = False

    records_root = checkpoint.get("records_root")
    records_root_ok = False
    if "records_root" in checkpoint:
        if not _is_digest(records_root):
            errors.append(
                f"{where}.records_root: must be a 64-character lowercase hex string"
            )
        else:
            records_root_ok = True

    root = checkpoint.get("root")
    root_ok = False
    if "root" in checkpoint:
        if not _is_digest(root):
            errors.append(f"{where}.root: must be a 64-character lowercase hex string")
        else:
            root_ok = True

    if position == 0:
        if prev_root_ok and prev_root is not None:
            errors.append(f"{where}.prev_root: first checkpoint must be None")
    elif prev_root_ok and prev_root != prior_root:
        errors.append(
            f"{where}.prev_root: does not match checkpoints[{position - 1}].root"
        )

    if position > 0 and epoch_ok and prior_epoch is not None:
        if epoch != prior_epoch + 1:
            errors.append(f"{where}.epoch_index: must be {prior_epoch + 1}")

    if records_ok and record_count_ok and record_count != len(records):
        errors.append(f"{where}.record_count: does not match the number of records")

    if records_ok and records_root_ok:
        try:
            normalized = [
                _normalize_json(record, f"{where}.records[{index}]", set())
                for index, record in enumerate(records)
            ]
            recomputed_records_root = _records_root(normalized)
        except (TypeError, ValueError, RecursionError) as exc:
            errors.append(f"{where}.records: cannot be canonicalized ({exc})")
        else:
            if not hmac.compare_digest(records_root, recomputed_records_root):
                errors.append(
                    f"{where}.records_root: does not match recomputed records root"
                )

    if root_ok:
        body = {key: value for key, value in checkpoint.items() if key != "root"}
        try:
            normalized_body = _normalize_json(body, where, set())
            recomputed_root = canonical_sha256(normalized_body)
        except (TypeError, ValueError, RecursionError) as exc:
            errors.append(f"{where}: cannot be canonicalized ({exc})")
        else:
            if not hmac.compare_digest(root, recomputed_root):
                errors.append(f"{where}.root: does not match recomputed root")

    return (
        errors,
        root if root_ok else None,
        epoch if epoch_ok else None,
    )


def verify_checkpoint_sequence(checkpoints: list[dict] | tuple[dict, ...]) -> dict:
    """Verify a sequence of checkpoints and return a report dict.

    The report has ``valid`` (bool), ``length`` (number of checkpoints),
    ``head_root`` (the last checkpoint's ``root`` when valid, else ``None``)
    and ``errors`` (human-readable messages in sequence order).  An empty
    sequence is valid.

    Raises TypeError if ``checkpoints`` is not a list or tuple.  Malformed
    checkpoints are reported in ``errors`` rather than raised, and the input
    is never mutated.
    """
    if not isinstance(checkpoints, (list, tuple)):
        raise TypeError("checkpoints must be a list or tuple of checkpoints")

    errors: list[str] = []
    prior_root: str | None = None
    prior_epoch: int | None = None
    for position, checkpoint in enumerate(checkpoints):
        where = f"checkpoints[{position}]"
        if not isinstance(checkpoint, Mapping):
            errors.append(f"{where}: must be a mapping")
            prior_root = None
            prior_epoch = None
            continue
        checkpoint_errors, prior_root, prior_epoch = _checkpoint_errors(
            checkpoint, position, prior_root, prior_epoch
        )
        errors.extend(checkpoint_errors)

    valid = not errors
    head_root = checkpoints[-1]["root"] if valid and checkpoints else None
    return {
        "valid": valid,
        "length": len(checkpoints),
        "head_root": head_root,
        "errors": errors,
    }