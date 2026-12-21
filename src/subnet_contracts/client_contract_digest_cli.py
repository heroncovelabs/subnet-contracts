"""Deterministic Graded contract digest helper and CLI (standard library only).

Computes the canonical JSON serialization of a Graded contract document and its
SHA-256 digest, so a public repo and a private repo can verify they hold the
same contract content.

Usage: ``python -m subnet_contracts.client_contract_digest_cli FILE [--expect HEX]``

Exit codes: ``0`` success (digest printed, expectation matched), ``1`` digest
mismatch against ``--expect`` and ``2`` usage or input errors.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any, Optional, Sequence

from .canonical_json import canonical_dumps

__all__ = ["canonical_bytes", "contract_digest", "verify_digest", "main"]

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_ERROR = 2


def canonical_bytes(contract: Any) -> bytes:
    """Return the UTF-8 canonical JSON bytes of ``contract``."""
    return canonical_dumps(contract).encode("utf-8")


def contract_digest(contract: Any) -> str:
    """Return the lowercase hex SHA-256 digest of the canonical JSON form."""
    return hashlib.sha256(canonical_bytes(contract)).hexdigest()


def verify_digest(contract: Any, expected: str) -> bool:
    """Return True when ``contract`` hashes to ``expected`` (case-insensitive)."""
    return contract_digest(contract) == expected.strip().lower()


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name} is not allowed")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="client_contract_digest_cli",
        description="Print the canonical SHA-256 digest of a Graded contract JSON file.",
    )
    parser.add_argument("contract", help="path to the contract JSON file, or - for stdin")
    parser.add_argument("--expect", help="expected hex digest; exit 1 on mismatch")
    parser.add_argument("--canonical", action="store_true",
                        help="print the canonical JSON instead of the digest")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return EXIT_ERROR if exc.code else EXIT_OK
    try:
        if args.contract == "-":
            text = sys.stdin.read()
        else:
            with open(args.contract, "r", encoding="utf-8") as handle:
                text = handle.read()
        contract = json.loads(text, parse_constant=_reject_constant)
        canonical = canonical_dumps(contract)
    except (OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    print(canonical if args.canonical else digest)
    if args.expect is not None and digest != args.expect.strip().lower():
        print(f"mismatch: expected {args.expect.strip().lower()} got {digest}", file=sys.stderr)
        return EXIT_MISMATCH
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
