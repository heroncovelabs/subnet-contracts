"""Frozen evaluation baseline lockfile for SN3 Teutonic (public repo contract).

A lockfile freezes the baseline used for Graded evaluation runs.  It records,
per evaluation suite, the SHA-256 digest of the suite content, the baseline
pass rate and the allowed pass-rate tolerance.

Lockfile shape (JSON object)::

    {
        "schema": "teutonic-baseline-lockfile/1",
        "suites": [
            {"name": "core", "sha256": "<64 hex>",
             "pass_rate": "0.9250", "tolerance": "0.0100"},
        ],
        "lock_digest": "<64 hex>"
    }

Pass rates and tolerances are decimal strings in ``[0, 1]`` (floats are
rejected to keep arithmetic exact).  ``lock_digest`` is the SHA-256 of the
canonical JSON encoding of the schema and suites.  Output is deterministic:
suites are sorted by name and keys are sorted.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

SCHEMA = "teutonic-baseline-lockfile/1"

_HEX64 = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_ONE = Decimal(1)
_ZERO = Decimal(0)


class LockfileError(ValueError):
    """Raised when a lockfile is malformed or fails verification."""


def sha256_hex(data: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def _rate(value: Any, label: str) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (str, int, Decimal)):
        raise LockfileError(f"{label} must be a decimal string, int or Decimal")
    try:
        d = Decimal(value)
    except (InvalidOperation, ValueError):
        raise LockfileError(f"{label} is not a valid decimal") from None
    if not d.is_finite():
        raise LockfileError(f"{label} must be finite")
    if d < _ZERO or d > _ONE:
        raise LockfileError(f"{label} must be within [0, 1]")
    return d


def _fmt(d: Decimal) -> str:
    return format(d, "f")


def _normalize_suite(raw: Any, index: int) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise LockfileError(f"suite #{index} must be an object")
    extra = set(raw) - {"name", "sha256", "pass_rate", "tolerance"}
    if extra:
        raise LockfileError(f"suite #{index} has unknown keys: {sorted(map(str, extra))}")
    for key in ("name", "sha256", "pass_rate", "tolerance"):
        if key not in raw:
            raise LockfileError(f"suite #{index} is missing {key!r}")
    name = raw["name"]
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise LockfileError(f"suite #{index} has an invalid name")
    digest = raw["sha256"]
    if not isinstance(digest, str) or not _HEX64.fullmatch(digest):
        raise LockfileError(f"suite {name!r} sha256 must be 64 lowercase hex characters")
    return {
        "name": name,
        "sha256": digest,
        "pass_rate": _fmt(_rate(raw["pass_rate"], f"suite {name!r} pass_rate")),
        "tolerance": _fmt(_rate(raw["tolerance"], f"suite {name!r} tolerance")),
    }


def _normalize_suites(suites: Any) -> list[dict[str, str]]:
    if isinstance(suites, (str, bytes, Mapping)) or not isinstance(suites, Sequence):
        raise LockfileError("suites must be a list")
    if not suites:
        raise LockfileError("suites must not be empty")
    out = [_normalize_suite(s, i) for i, s in enumerate(suites)]
    names = [s["name"] for s in out]
    if len(set(names)) != len(names):
        raise LockfileError("duplicate suite name")
    return sorted(out, key=lambda s: s["name"])


def _compute_lock_digest(suites: list[dict[str, str]]) -> str:
    canon = json.dumps(
        {"schema": SCHEMA, "suites": suites},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return sha256_hex(canon.encode("ascii"))


def build_lockfile(suites: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate ``suites`` and return a complete lockfile document."""
    norm = _normalize_suites(suites)
    return {"schema": SCHEMA, "suites": norm, "lock_digest": _compute_lock_digest(norm)}


def dumps_lockfile(suites_or_doc: Any) -> str:
    """Serialize a lockfile deterministically (sorted keys, trailing newline).

    Accepts either a list of suites or a full document (which is re-verified).
    """
    if isinstance(suites_or_doc, Mapping):
        doc = loads_lockfile_obj(suites_or_doc)
    else:
        doc = build_lockfile(suites_or_doc)
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def loads_lockfile_obj(doc: Any) -> dict[str, Any]:
    """Verify a parsed lockfile document and return its normalized form."""
    if not isinstance(doc, Mapping):
        raise LockfileError("lockfile must be an object")
    extra = set(doc) - {"schema", "suites", "lock_digest"}
    if extra:
        raise LockfileError(f"unknown top-level keys: {sorted(map(str, extra))}")
    if doc.get("schema") != SCHEMA:
        raise LockfileError("unsupported schema")
    norm = _normalize_suites(doc.get("suites"))
    declared = doc.get("lock_digest")
    if not isinstance(declared, str) or not _HEX64.fullmatch(declared):
        raise LockfileError("lock_digest must be 64 lowercase hex characters")
    if declared != _compute_lock_digest(norm):
        raise LockfileError("lock_digest mismatch")
    return {"schema": SCHEMA, "suites": norm, "lock_digest": declared}


def _reject_dup_keys(pairs: list) -> dict:
    d: dict = {}
    for k, v in pairs:
        if k in d:
            raise LockfileError(f"duplicate key {k!r}")
        d[k] = v
    return d


def _reject_constant(name: str) -> Any:
    raise LockfileError(f"invalid JSON constant {name}")


def loads_lockfile(text: str | bytes) -> dict[str, Any]:
    """Parse and verify lockfile JSON text."""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            raise LockfileError("lockfile is not valid UTF-8") from None
    try:
        doc = json.loads(text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise LockfileError(f"invalid JSON: {exc.msg}") from None
    return loads_lockfile_obj(doc)


def write_lockfile(path: Any, suites_or_doc: Any) -> str:
    """Write a lockfile to ``path`` and return the written text."""
    text = dumps_lockfile(suites_or_doc)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return text


def read_lockfile(path: Any) -> dict[str, Any]:
    """Read and verify a lockfile from ``path``."""
    with open(path, "rb") as fh:
        return loads_lockfile(fh.read())


def _find(lock: Mapping[str, Any], name: str) -> Mapping[str, str]:
    for suite in lock["suites"]:
        if suite["name"] == name:
            return suite
    raise LockfileError(f"suite {name!r} not in lockfile")


def verify_suite_digest(lock: Mapping[str, Any], name: str, content: bytes) -> bool:
    """Return True if SHA-256 of ``content`` matches the locked suite digest."""
    return sha256_hex(content) == _find(lock, name)["sha256"]


def verify_results(
    lock: Mapping[str, Any], observed: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Compare observed Graded results against the lock.

    ``observed`` maps suite name to ``{"sha256": ..., "pass_rate": ...}``.
    Returns a list of problem strings; empty means verified.  A pass rate
    passes when ``|observed - baseline| <= tolerance`` (exact decimals).
    """
    problems: list[str] = []
    locked = {s["name"]: s for s in lock["suites"]}
    for name in sorted(set(observed) - set(locked)):
        problems.append(f"{name}: not in lockfile")
    for name in sorted(locked):
        suite = locked[name]
        obs = observed.get(name)
        if obs is None:
            problems.append(f"{name}: missing result")
            continue
        if obs.get("sha256") != suite["sha256"]:
            problems.append(f"{name}: sha256 mismatch")
        try:
            rate = _rate(obs.get("pass_rate"), "pass_rate")
        except LockfileError as exc:
            problems.append(f"{name}: {exc}")
            continue
        if abs(rate - Decimal(suite["pass_rate"])) > Decimal(suite["tolerance"]):
            problems.append(f"{name}: pass_rate outside tolerance")
    return problems
