"""Client-side verifier for Graded receipt proof bundles (stdlib only).

Bundle shape::

    {
        "contract": {...},                  # public contract document
        "contract_digest": "<sha256 hex>",  # canonical digest of "contract"
        "receipt": {
            "contract_digest": "<sha256 hex>",
            "verdict": "accepted" | "rejected",
            "policy_version": "graded-v0-shadow",
            "submitted_at": <int epoch seconds>,
            "decided_at": <int epoch seconds>,
            "reasons": ["..."]              # required, non-empty, if rejected
        }
    }

Checks: contract digest consistency, acceptance verdict fields (including the
acceptance window) and absence of private-repo estimator or model-identity
keys anywhere in the bundle.  Only public repo data is inspected; the verifier
never mutates its input.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .canonical_json import canonical_sha256

__all__ = [
    "ACCEPTANCE_WINDOW_S",
    "POLICY_VERSION",
    "VERDICTS",
    "VerificationResult",
    "find_forbidden_keys",
    "verify_receipt_proof_bundle",
]

ACCEPTANCE_WINDOW_S = 86400
POLICY_VERSION = "graded-v0-shadow"
VERDICTS = ("accepted", "rejected")

_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_FORBIDDEN_EXACT = frozenset(
    {
        "estimator",
        "private_estimator",
        "estimator_output",
        "estimator_state",
        "estimator_weights",
        "model",
        "model_id",
        "model_name",
        "model_identity",
        "model_version",
        "provider",
        "provider_name",
    }
)
_FORBIDDEN_PREFIXES = ("estimator_", "private_estimator", "model_", "provider_")


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of verification: ``ok`` is True only when ``errors`` is empty."""

    ok: bool
    errors: tuple[str, ...]


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")


def _is_forbidden(key: str) -> bool:
    norm = _normalize_key(key)
    return norm in _FORBIDDEN_EXACT or norm.startswith(_FORBIDDEN_PREFIXES)


def find_forbidden_keys(value: Any, path: str = "$") -> list[str]:
    """Return sorted paths of private estimator or model-identity keys in *value*."""
    found: list[str] = []
    stack: list[tuple[Any, str]] = [(value, path)]
    seen: set[int] = set()
    while stack:
        node, here = stack.pop()
        if isinstance(node, (Mapping, list, tuple)):
            if id(node) in seen:
                continue
            seen.add(id(node))
        if isinstance(node, Mapping):
            for key, child in node.items():
                child_path = f"{here}.{key}"
                if isinstance(key, str) and _is_forbidden(key):
                    found.append(child_path)
                stack.append((child, child_path))
        elif isinstance(node, (list, tuple)):
            for i, child in enumerate(node):
                stack.append((child, f"{here}[{i}]"))
    return sorted(found)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST_RE.fullmatch(value) is not None


def _check_receipt(receipt: Mapping[str, Any], errors: list[str]) -> None:
    if receipt.get("policy_version") != POLICY_VERSION:
        errors.append(f"receipt.policy_version: must be {POLICY_VERSION!r}")
    verdict = receipt.get("verdict")
    if verdict not in VERDICTS:
        errors.append("receipt.verdict: must be 'accepted' or 'rejected'")
    reasons = receipt.get("reasons")
    if verdict == "rejected":
        if (
            not isinstance(reasons, list)
            or not reasons
            or not all(isinstance(r, str) and r.strip() for r in reasons)
        ):
            errors.append("receipt.reasons: rejected verdict needs non-empty string reasons")
    elif verdict == "accepted" and reasons not in (None, []):
        errors.append("receipt.reasons: must be empty for an accepted verdict")
    times_ok = True
    for name in ("submitted_at", "decided_at"):
        value = receipt.get(name)
        if not _is_int(value) or value < 0:
            errors.append(f"receipt.{name}: must be a non-negative integer")
            times_ok = False
    if times_ok:
        elapsed = receipt["decided_at"] - receipt["submitted_at"]
        if elapsed < 0:
            errors.append("receipt.decided_at: must not precede submitted_at")
        elif elapsed > ACCEPTANCE_WINDOW_S:
            errors.append(
                f"receipt.decided_at: outside the {ACCEPTANCE_WINDOW_S}s acceptance window"
            )


def verify_receipt_proof_bundle(bundle: Any) -> VerificationResult:
    """Verify a Graded receipt proof bundle and report every problem found."""
    if not isinstance(bundle, Mapping):
        return VerificationResult(False, ("bundle: must be a mapping",))
    errors: list[str] = []

    contract = bundle.get("contract")
    declared = bundle.get("contract_digest")
    computed: str | None = None
    if not isinstance(contract, Mapping):
        errors.append("contract: must be a mapping")
    else:
        try:
            computed = canonical_sha256(contract)
        except (TypeError, ValueError) as exc:
            errors.append(f"contract: not canonicalizable ({exc})")
    if not _is_digest(declared):
        errors.append("contract_digest: must be a 64-character lowercase hex digest")
    elif computed is not None and declared != computed:
        errors.append("contract_digest: does not match the contract")

    receipt = bundle.get("receipt")
    if not isinstance(receipt, Mapping):
        errors.append("receipt: must be a mapping")
    else:
        receipt_digest = receipt.get("contract_digest")
        if not _is_digest(receipt_digest):
            errors.append("receipt.contract_digest: must be a 64-character lowercase hex digest")
        elif _is_digest(declared) and receipt_digest != declared:
            errors.append("receipt.contract_digest: does not match bundle contract_digest")
        _check_receipt(receipt, errors)

    for path in find_forbidden_keys(bundle):
        errors.append(f"{path}: private estimator or model-identity key is not allowed")

    return VerificationResult(not errors, tuple(errors))
