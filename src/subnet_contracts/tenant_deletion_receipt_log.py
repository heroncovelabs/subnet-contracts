"""Tenant deletion attestation log.

An append-only, hash-chained log of deletion receipts.  Offboarding for a
tenant is complete only when every required checkpoint (primary store, cache,
branch and blob cleanup) has a latest receipt with status ``"deleted"`` and
the whole chain verifies.

Standard library only; all functions are deterministic (timestamps are
supplied by the caller).
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional

CHECKPOINTS = ("primary_store", "cache", "branch", "blob")
STATUSES = ("pending", "deleted", "failed")
GENESIS_HASH = "0" * 64
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_BODY_FIELDS = ("seq", "tenant_id", "checkpoint", "status", "observed_at",
                "evidence_sha256", "prev_hash")


class ReceiptLogError(ValueError):
    """Raised for invalid receipts or a log that fails verification."""


def _digest(body: Mapping[str, Any]) -> str:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _nonempty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReceiptLogError("%s must be a non-empty string" % name)
    return value


def _body(entry: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: entry[k] for k in _BODY_FIELDS}


class TenantDeletionReceiptLog:
    """Append-only deletion receipt log with chained hashes."""

    def __init__(self, entries: Optional[Iterable[Mapping[str, Any]]] = None):
        self._entries: List[Dict[str, Any]] = []
        if entries is not None:
            self._entries = [dict(e) for e in entries]
            self.verify_chain()

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def head_hash(self) -> str:
        return self._entries[-1]["entry_hash"] if self._entries else GENESIS_HASH

    def entries(self) -> List[Dict[str, Any]]:
        return [dict(e) for e in self._entries]

    def append(self, tenant_id: str, checkpoint: str, status: str,
               observed_at: str, evidence_sha256: str = "") -> Dict[str, Any]:
        _nonempty(tenant_id, "tenant_id")
        _nonempty(observed_at, "observed_at")
        if checkpoint not in CHECKPOINTS:
            raise ReceiptLogError("unknown checkpoint: %r" % (checkpoint,))
        if status not in STATUSES:
            raise ReceiptLogError("unknown status: %r" % (status,))
        if status == "deleted" and not (
                isinstance(evidence_sha256, str) and _HEX64.match(evidence_sha256)):
            raise ReceiptLogError("deleted receipts need a sha256 evidence digest")
        entry: Dict[str, Any] = {
            "seq": len(self._entries),
            "tenant_id": tenant_id,
            "checkpoint": checkpoint,
            "status": status,
            "observed_at": observed_at,
            "evidence_sha256": evidence_sha256 or "",
            "prev_hash": self.head_hash,
        }
        entry["entry_hash"] = _digest(_body(entry))
        self._entries.append(entry)
        return dict(entry)

    def verify_chain(self) -> bool:
        """Return True if intact; raise ReceiptLogError otherwise."""
        prev = GENESIS_HASH
        for i, e in enumerate(self._entries):
            try:
                ok = (e["seq"] == i and e["prev_hash"] == prev
                      and e["entry_hash"] == _digest(_body(e)))
            except KeyError as exc:
                raise ReceiptLogError("entry %d missing field %s" % (i, exc))
            if not ok:
                raise ReceiptLogError("chain broken at entry %d" % i)
            prev = e["entry_hash"]
        return True

    def offboarding_status(self, tenant_id: str) -> Dict[str, Any]:
        """Summarise checkpoint state for a tenant.

        ``complete`` is True only if the chain verifies and every required
        checkpoint's latest receipt is ``deleted``.
        """
        self.verify_chain()
        latest: Dict[str, Dict[str, Any]] = {}
        for e in self._entries:
            if e["tenant_id"] == tenant_id:
                latest[e["checkpoint"]] = e
        checkpoints = {c: (latest[c]["status"] if c in latest else "missing")
                       for c in CHECKPOINTS}
        outstanding = [c for c in CHECKPOINTS if checkpoints[c] != "deleted"]
        return {
            "tenant_id": tenant_id,
            "complete": not outstanding,
            "checkpoints": checkpoints,
            "outstanding": outstanding,
            "head_hash": self.head_hash,
        }

    def mark_offboarding_complete(self, tenant_id: str) -> Dict[str, Any]:
        """Return the status, raising if any checkpoint is outstanding."""
        status = self.offboarding_status(tenant_id)
        if not status["complete"]:
            raise ReceiptLogError(
                "offboarding incomplete for %s: %s"
                % (tenant_id, ", ".join(status["outstanding"])))
        return status
