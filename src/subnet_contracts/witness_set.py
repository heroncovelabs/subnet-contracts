"""M-of-N witness quorum over a payload digest.

Each attestation is a mapping ``{"witness": "<id>", "sha256": "<hex digest>"}``
claiming that the named witness observed a payload with that SHA-256 digest.
A quorum is met when at least ``threshold`` distinct trusted witnesses attest
to exactly ``payload_sha256``.

Evaluation is order-independent: every distinct witness is classified once,
in sorted order, as accepted, untrusted, duplicate or mismatched. A witness
that attests more than once is rejected outright (even if every copy matches)
so an equivocating or replayed witness can never count toward the quorum.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

_HEX_DIGITS = frozenset("0123456789abcdef")


def _normalize_digest(value: Any) -> str | None:
    """Return a lowercase 64-character hex digest, or None if ``value`` is not one."""
    if not isinstance(value, str) or len(value) != 64:
        return None
    lowered = value.lower()
    if not set(lowered) <= _HEX_DIGITS:
        return None
    return lowered


def evaluate_witness_quorum(
    payload_sha256: str,
    attestations: Iterable[Mapping[str, Any]],
    *,
    trusted_witnesses: Iterable[str],
    threshold: int,
) -> dict:
    """Check that ``threshold`` distinct trusted witnesses attest to ``payload_sha256``.

    Returns a dict with ``quorum_met`` (bool), ``threshold``, ``approvals``
    (number of accepted witnesses), sorted ``accepted``, ``untrusted``,
    ``duplicates`` and ``mismatched`` witness lists, and human-readable
    ``errors`` (malformed attestations first, in input order, then rejected
    witnesses in sorted order). Digests are compared case-insensitively.

    Raises TypeError or ValueError for an invalid ``payload_sha256``,
    ``trusted_witnesses`` or ``threshold``; malformed attestations are
    reported in ``errors`` rather than raised.
    """
    payload = _normalize_digest(payload_sha256)
    if payload is None:
        raise ValueError("payload_sha256 must be a 64-character hex digest")

    if isinstance(trusted_witnesses, str):
        raise TypeError("trusted_witnesses must be an iterable of witness ids, not a string")
    trusted = set(trusted_witnesses)
    if not all(isinstance(witness, str) and witness for witness in trusted):
        raise TypeError("trusted_witnesses must contain only non-empty strings")
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise TypeError("threshold must be an integer")
    if not 1 <= threshold <= len(trusted):
        raise ValueError(
            f"threshold must be between 1 and the number of trusted witnesses ({len(trusted)})"
        )

    errors: list[str] = []
    digests_by_witness: dict[str, list[Any]] = {}
    for index, attestation in enumerate(attestations):
        where = f"attestations[{index}]"
        if not isinstance(attestation, Mapping):
            errors.append(f"{where}: must be a mapping")
            continue
        witness = attestation.get("witness")
        if not isinstance(witness, str) or not witness:
            errors.append(f"{where}.witness: must be a non-empty string")
            continue
        digests_by_witness.setdefault(witness, []).append(attestation.get("sha256"))

    accepted: list[str] = []
    untrusted: list[str] = []
    duplicates: list[str] = []
    mismatched: list[str] = []
    for witness in sorted(digests_by_witness):
        digests = digests_by_witness[witness]
        if witness not in trusted:
            untrusted.append(witness)
            errors.append(f"witness {witness!r}: not a trusted witness")
        elif len(digests) > 1:
            duplicates.append(witness)
            errors.append(f"witness {witness!r}: attested {len(digests)} times")
        elif _normalize_digest(digests[0]) != payload:
            mismatched.append(witness)
            errors.append(f"witness {witness!r}: digest does not match payload_sha256")
        else:
            accepted.append(witness)

    return {
        "quorum_met": len(accepted) >= threshold,
        "threshold": threshold,
        "approvals": len(accepted),
        "accepted": accepted,
        "untrusted": untrusted,
        "duplicates": duplicates,
        "mismatched": mismatched,
        "errors": errors,
    }
