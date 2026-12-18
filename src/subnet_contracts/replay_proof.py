"""Deterministic replay proofs binding an input/output pair to a contract.

:func:`build_replay_proof` records the SHA-256 digest and size of the input
and output bytes of a run, together with the SHA-256 of the contract that
produced it and the UTC instant it was recorded.  The proof is sealed with
``proof_sha256``: the canonical JSON SHA-256 (see :mod:`.canonical_json`) of
every other field, so any edit to the proof is detectable.

:func:`verify_replay_proof` replays the check against candidate bytes and
returns a report dict instead of raising on a malformed or tampered proof::

    {"valid": bool, "proof_intact": bool, "input_match": bool,
     "output_match": bool, "errors": [str, ...]}

``valid`` is true only when the proof is well formed, its seal matches, and
both payloads match.  Programming errors (non-bytes payloads, a malformed
``contract_sha256`` or ``recorded_at`` at build time) raise ``TypeError`` or
``ValueError``.  Digests are compared with :func:`hmac.compare_digest`.  The
module uses only the standard library and never reads the wall clock.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime, timezone
from typing import Any

from .canonical_json import canonical_sha256

__all__ = ["REPLAY_PROOF_SCHEMA", "build_replay_proof", "verify_replay_proof"]

REPLAY_PROOF_SCHEMA = "subnet.replay-proof.v1"

_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_DIGEST_FIELDS = ("contract_sha256", "input_sha256", "output_sha256", "proof_sha256")
_SIZE_FIELDS = ("input_size_bytes", "output_size_bytes")
_FIELDS = (
    "schema_version",
    "contract_sha256",
    "recorded_at",
    "input_sha256",
    "input_size_bytes",
    "output_sha256",
    "output_size_bytes",
    "proof_sha256",
)


def _payload_bytes(name: str, value: Any) -> bytes:
    if not isinstance(value, (bytes, bytearray, memoryview)):
        raise TypeError(f"{name} must be bytes-like")
    return bytes(value)


def _contract_digest(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("contract_sha256 must be a str")
    if not _HEX_DIGEST.fullmatch(value):
        raise ValueError("contract_sha256 must be 64 lowercase hex characters")
    return value


def _recorded_at(value: Any) -> str:
    """Normalize a datetime or ISO-8601 string to a canonical UTC ``...Z`` string."""
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError("recorded_at must be an ISO-8601 timestamp") from None
    elif not isinstance(value, datetime):
        raise TypeError("recorded_at must be a datetime or ISO-8601 string")
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def build_replay_proof(
    input_bytes: bytes,
    output_bytes: bytes,
    *,
    contract_sha256: str,
    recorded_at: Any,
) -> dict:
    """Return a sealed replay proof for ``input_bytes`` -> ``output_bytes``.

    ``contract_sha256`` must be 64 lowercase hex characters.  ``recorded_at``
    is a datetime (naive values are taken as UTC) or an ISO-8601 string and
    is stored as a canonical UTC string ending in ``Z``.
    """
    input_data = _payload_bytes("input_bytes", input_bytes)
    output_data = _payload_bytes("output_bytes", output_bytes)
    body = {
        "schema_version": REPLAY_PROOF_SCHEMA,
        "contract_sha256": _contract_digest(contract_sha256),
        "recorded_at": _recorded_at(recorded_at),
        "input_sha256": hashlib.sha256(input_data).hexdigest(),
        "input_size_bytes": len(input_data),
        "output_sha256": hashlib.sha256(output_data).hexdigest(),
        "output_size_bytes": len(output_data),
    }
    return {**body, "proof_sha256": canonical_sha256(body)}


def _structure_errors(proof: dict) -> list[str]:
    errors = [f"missing field: {name}" for name in _FIELDS if name not in proof]
    errors += [f"unexpected field: {name}" for name in sorted(map(str, proof)) if name not in _FIELDS]
    if "schema_version" in proof and proof["schema_version"] != REPLAY_PROOF_SCHEMA:
        errors.append("unsupported schema_version")
    if "recorded_at" in proof and not isinstance(proof["recorded_at"], str):
        errors.append("recorded_at must be a str")
    for name in _DIGEST_FIELDS:
        if name in proof and not (
            isinstance(proof[name], str) and _HEX_DIGEST.fullmatch(proof[name])
        ):
            errors.append(f"{name} must be 64 lowercase hex characters")
    for name in _SIZE_FIELDS:
        value = proof.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            errors.append(f"{name} must be a non-negative int")
    return errors


def _matches(proof: dict, prefix: str, data: bytes) -> bool:
    digest = hashlib.sha256(data).hexdigest()
    return proof[f"{prefix}_size_bytes"] == len(data) and hmac.compare_digest(
        proof[f"{prefix}_sha256"], digest
    )


def verify_replay_proof(proof: Any, input_bytes: bytes, output_bytes: bytes) -> dict:
    """Check ``proof`` against candidate payloads and return a report dict.

    See the module docstring for the report shape.  A non-dict or malformed
    proof yields ``valid=False`` with descriptive ``errors``; it never raises.
    """
    input_data = _payload_bytes("input_bytes", input_bytes)
    output_data = _payload_bytes("output_bytes", output_bytes)
    report = {
        "valid": False,
        "proof_intact": False,
        "input_match": False,
        "output_match": False,
        "errors": [],
    }
    if not isinstance(proof, dict):
        report["errors"].append("proof must be a dict")
        return report
    errors = _structure_errors(proof)
    if errors:
        report["errors"] = errors
        return report

    body = {name: proof[name] for name in _FIELDS if name != "proof_sha256"}
    report["proof_intact"] = hmac.compare_digest(proof["proof_sha256"], canonical_sha256(body))
    report["input_match"] = _matches(proof, "input", input_data)
    report["output_match"] = _matches(proof, "output", output_data)
    if not report["proof_intact"]:
        errors.append("proof_sha256 does not match proof contents")
    if not report["input_match"]:
        errors.append("input does not match proof")
    if not report["output_match"]:
        errors.append("output does not match proof")
    report["errors"] = errors
    report["valid"] = not errors
    return report
