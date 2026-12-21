"""Append-only client disposition audit trail with SHA-256 chain integrity.

Each entry records a Graded contract digest, the client's acceptance decision
and the receipt ID issued for it. Entries are plain dicts::

    {"index", "timestamp_utc", "contract_digest", "decision", "receipt_id",
     "previous_hash", "entry_hash"}

The entry hash is the SHA-256 hex digest of the canonical JSON (sorted keys,
compact separators, ASCII) of every field except ``entry_hash``. The first
entry chains to ``GENESIS_HASH``. Verification never raises and never mutates
its input. Truncation of trailing entries is only detectable when the caller
pins the expected length and head hash outside the trail.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

__all__ = [
    "DECISIONS",
    "GENESIS_HASH",
    "append_disposition",
    "verify_trail",
]

GENESIS_HASH = "0" * 64
DECISIONS = ("accepted", "rejected", "deferred")

_HEX = re.compile(r"[0-9a-f]{64}")
_RECEIPT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_FIELDS = (
    "index",
    "timestamp_utc",
    "contract_digest",
    "decision",
    "receipt_id",
    "previous_hash",
    "entry_hash",
)


def _hash(entry: dict[str, Any]) -> str:
    material = {k: entry[k] for k in _FIELDS if k != "entry_hash"}
    text = json.dumps(
        material, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _field_errors(where: str, entry: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    ts = entry["timestamp_utc"]
    if not isinstance(ts, str) or not ts.strip():
        errors.append(f"{where}.timestamp_utc: must be a non-empty string")
    if not _is_digest(entry["contract_digest"]):
        errors.append(f"{where}.contract_digest: must be 64 lowercase hex characters")
    if entry["decision"] not in DECISIONS:
        errors.append(f"{where}.decision: must be one of {', '.join(DECISIONS)}")
    rid = entry["receipt_id"]
    if not isinstance(rid, str) or _RECEIPT.fullmatch(rid) is None:
        errors.append(f"{where}.receipt_id: must be a valid receipt identifier")
    return errors


def verify_trail(entries: Any) -> dict[str, Any]:
    """Verify indexes, fields, links and hashes of a trail.

    Returns ``valid``, ``length``, ``head_hash`` and ``errors``.
    """
    if not isinstance(entries, list):
        return {"valid": False, "length": 0, "head_hash": None, "errors": ["entries: must be a list"]}
    errors: list[str] = []
    prior = GENESIS_HASH
    for pos, entry in enumerate(entries):
        where = f"entries[{pos}]"
        if not isinstance(entry, dict):
            errors.append(f"{where}: must be an object")
            prior = None  # type: ignore[assignment]
            continue
        missing = [k for k in _FIELDS if k not in entry]
        extra = sorted(str(k) for k in entry if k not in _FIELDS)
        if missing:
            errors.append(f"{where}: missing fields {', '.join(missing)}")
        if extra:
            errors.append(f"{where}: unexpected fields {', '.join(extra)}")
        if missing:
            prior = None  # type: ignore[assignment]
            continue
        bad = len(errors)
        if not _is_int(entry["index"]) or entry["index"] != pos:
            errors.append(f"{where}.index: must equal its position {pos}")
        errors.extend(_field_errors(where, entry))
        prev, digest = entry["previous_hash"], entry["entry_hash"]
        if not _is_digest(prev):
            errors.append(f"{where}.previous_hash: must be 64 lowercase hex characters")
        elif prior is not None and prev != prior:
            errors.append(f"{where}.previous_hash: does not chain to the prior entry")
        if not _is_digest(digest):
            errors.append(f"{where}.entry_hash: must be 64 lowercase hex characters")
        elif len(errors) == bad:
            if _hash(entry) != digest:
                errors.append(f"{where}.entry_hash: does not match the recomputed hash")
        prior = digest if len(errors) == bad else None  # type: ignore[assignment]
    head = None
    if entries and isinstance(entries[-1], dict) and _is_digest(entries[-1].get("entry_hash")):
        head = entries[-1]["entry_hash"]
    return {"valid": not errors, "length": len(entries), "head_hash": head, "errors": errors}


def append_disposition(
    entries: list[dict[str, Any]],
    *,
    contract_digest: str,
    decision: str,
    receipt_id: str,
    timestamp_utc: str,
) -> list[dict[str, Any]]:
    """Return a new trail with one disposition appended; input is not mutated.

    Raises TypeError for wrongly typed arguments and ValueError for invalid
    values or when the existing trail fails verification.
    """
    if not isinstance(entries, list):
        raise TypeError("entries: must be a list")
    for name, value in (
        ("contract_digest", contract_digest),
        ("decision", decision),
        ("receipt_id", receipt_id),
        ("timestamp_utc", timestamp_utc),
    ):
        if not isinstance(value, str):
            raise TypeError(f"{name}: must be a string")
    if not timestamp_utc.strip():
        raise ValueError("timestamp_utc: must be a non-empty string")
    if not _is_digest(contract_digest):
        raise ValueError("contract_digest: must be 64 lowercase hex characters")
    if decision not in DECISIONS:
        raise ValueError(f"decision: must be one of {', '.join(DECISIONS)}")
    if _RECEIPT.fullmatch(receipt_id) is None:
        raise ValueError("receipt_id: must be a valid receipt identifier")
    if entries:
        report = verify_trail(entries)
        if not report["valid"]:
            raise ValueError(f"entries: existing trail is invalid ({'; '.join(report['errors'][:3])})")
    entry: dict[str, Any] = {
        "index": len(entries),
        "timestamp_utc": timestamp_utc,
        "contract_digest": contract_digest,
        "decision": decision,
        "receipt_id": receipt_id,
        "previous_hash": entries[-1]["entry_hash"] if entries else GENESIS_HASH,
        "entry_hash": "",
    }
    entry["entry_hash"] = _hash(entry)
    return [dict(e) for e in entries] + [entry]
