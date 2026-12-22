"""Deterministic Markdown handoff notes for Yubot PR deliveries.

The public entry point is :func:`build_pr_review_handoff`.  It renders a
Graded delivery handoff listing the changed paths, a summary of the test runs
and the hashes of accepted receipts, signed by "The Ormas team".

Inputs
------
- ``job_id``: non-empty identifier made of ASCII letters, digits, ``_`` and
  ``-``.
- ``visibility``: ``"public"`` or ``"private"``; rendered as "public repo" or
  "private repo".
- ``changed_paths``: relative POSIX paths.  Absolute paths, ``.``/``..``
  segments, empty segments, backslashes, backticks and control characters are
  rejected.  Duplicates are dropped and the list is sorted.
- ``test_runs``: mappings ``{"command": str, "passed": int, "failed": int,
  "skipped": int}``.  Commands must be unique; runs are sorted by command.
- ``receipts``: mappings ``{"status": str, "sha256": str}``.  Only receipts
  whose status is ``"accepted"`` (case-insensitive) are listed; each hash must
  be 64 hex digits, optionally prefixed with ``sha256:``.  Hashes are
  lowercased, deduplicated and sorted.
- ``forbidden_terms``: caller-supplied terms (for example model or provider
  names) that must never appear in the note; any rendered field containing one
  case-insensitively raises ``ValueError``.

Every other receipt or test-run key is ignored and never copied into the
output, inputs are never mutated, and the result does not depend on input
order.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "ACCEPTED_STATUS",
    "SIGNATURE",
    "VISIBILITY_LABELS",
    "build_pr_review_handoff",
]

ACCEPTED_STATUS = "accepted"
SIGNATURE = "The Ormas team"
VISIBILITY_LABELS = {"public": "public repo", "private": "private repo"}

_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]+")
_HASH_RE = re.compile(r"[0-9a-f]{64}")
_HASH_PREFIX = "sha256:"
_COUNT_KEYS = ("passed", "failed", "skipped")


def _require_iterable(value: Any, label: str) -> None:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Iterable
    ):
        raise TypeError(f"{label}: must be an iterable")


def _check_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must be non-empty")
    if "`" in text or any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError(f"{label}: must not contain backticks or control characters")
    return text


def _check_path(value: Any, label: str) -> str:
    path = _check_text(value, label)
    if path != value:
        raise ValueError(f"{label}: must not have surrounding whitespace")
    if "\\" in path:
        raise ValueError(f"{label}: must use forward slashes")
    if path.startswith("/"):
        raise ValueError(f"{label}: must be relative")
    if any(segment in ("", ".", "..") for segment in path.split("/")):
        raise ValueError(f"{label}: must not contain empty, '.' or '..' segments")
    return path


def _check_count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an int")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return value


def _check_hash(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    digest = value.strip().lower()
    if digest.startswith(_HASH_PREFIX):
        digest = digest[len(_HASH_PREFIX) :]
    if not _HASH_RE.fullmatch(digest):
        raise ValueError(f"{label}: must be 64 hex digits")
    return digest


def _format_counts(counts: Mapping[str, int]) -> str:
    return ", ".join(f"{counts[key]} {key}" for key in _COUNT_KEYS)


def _collect_paths(changed_paths: Iterable[str]) -> list[str]:
    _require_iterable(changed_paths, "changed_paths")
    paths = {
        _check_path(path, f"changed_paths[{index}]")
        for index, path in enumerate(changed_paths)
    }
    if not paths:
        raise ValueError("changed_paths: must list at least one path")
    return sorted(paths)


def _collect_runs(test_runs: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    _require_iterable(test_runs, "test_runs")
    runs: dict[str, dict[str, int]] = {}
    for index, run in enumerate(test_runs):
        label = f"test_runs[{index}]"
        if not isinstance(run, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        for key in ("command", *_COUNT_KEYS):
            if key not in run:
                raise ValueError(f"{label}: missing {key}")
        command = _check_text(run["command"], f"{label}.command")
        if command in runs:
            raise ValueError(f"{label}: duplicate command {command!r}")
        runs[command] = {
            key: _check_count(run[key], f"{label}.{key}") for key in _COUNT_KEYS
        }
    if not runs:
        raise ValueError("test_runs: must list at least one run")
    return dict(sorted(runs.items()))


def _collect_accepted_hashes(receipts: Iterable[Mapping[str, Any]]) -> list[str]:
    _require_iterable(receipts, "receipts")
    hashes: set[str] = set()
    for index, receipt in enumerate(receipts):
        label = f"receipts[{index}]"
        if not isinstance(receipt, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        for key in ("status", "sha256"):
            if key not in receipt:
                raise ValueError(f"{label}: missing {key}")
        status = _check_text(receipt["status"], f"{label}.status").lower()
        digest = _check_hash(receipt["sha256"], f"{label}.sha256")
        if status == ACCEPTED_STATUS:
            hashes.add(digest)
    return sorted(hashes)


def _collect_terms(forbidden_terms: Iterable[str]) -> list[str]:
    _require_iterable(forbidden_terms, "forbidden_terms")
    return [
        _check_text(term, f"forbidden_terms[{index}]").lower()
        for index, term in enumerate(forbidden_terms)
    ]


def build_pr_review_handoff(
    *,
    job_id: str,
    visibility: str,
    changed_paths: Iterable[str],
    test_runs: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
    forbidden_terms: Iterable[str] = (),
) -> str:
    """Render a deterministic Markdown handoff note for a Graded PR delivery.

    The note always ends with a newline.  The overall test status is
    "passing" when no run reports a failure, otherwise "failing".

    Raises ``TypeError`` or ``ValueError`` describing the first invalid input
    found, including any rendered field containing a forbidden term.
    """
    if not isinstance(job_id, str):
        raise TypeError("job_id: must be a string")
    if not _JOB_ID_RE.fullmatch(job_id):
        raise ValueError("job_id: must be non-empty ASCII letters, digits, '_' or '-'")
    if visibility not in VISIBILITY_LABELS:
        raise ValueError("visibility: must be 'public' or 'private'")

    paths = _collect_paths(changed_paths)
    runs = _collect_runs(test_runs)
    hashes = _collect_accepted_hashes(receipts)
    terms = _collect_terms(forbidden_terms)

    for field in (job_id, *paths, *runs):
        lowered = field.lower()
        for term in terms:
            if term in lowered:
                raise ValueError(f"handoff: field {field!r} contains a forbidden term")

    totals = {key: sum(run[key] for run in runs.values()) for key in _COUNT_KEYS}
    outcome = "failing" if totals["failed"] else "passing"

    lines = [
        f"## Graded PR delivery handoff: {job_id}",
        "",
        f"Repository: {VISIBILITY_LABELS[visibility]}",
        "",
        f"### Changed paths ({len(paths)})",
        *(f"- `{path}`" for path in paths),
        "",
        "### Test summary",
        *(f"- `{command}`: {_format_counts(counts)}" for command, counts in runs.items()),
        f"Total: {_format_counts(totals)} ({outcome})",
        "",
        f"### Accepted receipt hashes ({len(hashes)})",
        *(f"- `{_HASH_PREFIX}{digest}`" for digest in hashes),
        *(() if hashes else ("- none",)),
        "",
        SIGNATURE,
    ]
    return "\n".join(lines) + "\n"
