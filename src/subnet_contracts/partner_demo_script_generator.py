"""Deterministic 60-second partner demo runbook generator.

The public entry point is :func:`generate_partner_demo_script`.  It turns a
repo URL, the IDs of accepted Graded receipts, diff statistics and test
outcomes into a plain-text runbook split into timed segments that add up to
exactly 60 seconds, signed as "The Ormas team".

Inputs
------
- ``repo_url``: an ``https://`` URL with a host and a path, no embedded
  credentials, query, fragment or whitespace.
- ``visibility``: ``"public"`` or ``"private"``; rendered as "public repo" or
  "private repo".
- ``receipt_ids``: a non-empty iterable of unique receipt ID strings made of
  ASCII letters, digits and ``_ . : -``.  They are listed in sorted order.
- ``diff_stats``: a mapping with ``files_changed``, ``insertions`` and
  ``deletions`` as non-negative ints.
- ``test_outcomes``: a mapping with ``passed``, ``failed`` and ``skipped`` as
  non-negative ints, with at least one test run.

Extra mapping keys are ignored and never copied into the output.  The output
depends only on the inputs (not on receipt order, time or environment) and
inputs are never mutated.  Invalid input raises ``TypeError`` or
``ValueError`` naming the offending field.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "DEMO_DURATION_S",
    "MAX_LISTED_RECEIPTS",
    "SIGNATURE",
    "generate_partner_demo_script",
]

DEMO_DURATION_S = 60
SIGNATURE = "The Ormas team"
# Receipts beyond this many are summarized as "+N more" to fit the time slot.
MAX_LISTED_RECEIPTS = 5

_VISIBILITY_LABELS = {"public": "public repo", "private": "private repo"}
_RECEIPT_ID_PATTERN = re.compile(r"[A-Za-z0-9_.:-]+")
_DIFF_FIELDS = ("files_changed", "insertions", "deletions")
_TEST_FIELDS = ("passed", "failed", "skipped")

# (title, seconds) for each runbook segment, in speaking order.
_SEGMENTS = (
    ("Introduction", 10),
    ("Repository", 10),
    ("Accepted Graded receipts", 15),
    ("Diff stats", 10),
    ("Test outcomes", 10),
    ("Close", 5),
)


def _validate_repo_url(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("repo_url: must be a string")
    if not value or any(char.isspace() for char in value):
        raise ValueError("repo_url: must be non-empty without whitespace")
    parts = urlsplit(value)
    if parts.scheme != "https":
        raise ValueError("repo_url: must use https")
    if not parts.hostname:
        raise ValueError("repo_url: missing host")
    if parts.username is not None or parts.password is not None:
        raise ValueError("repo_url: must not embed credentials")
    if parts.query or parts.fragment:
        raise ValueError("repo_url: must not have a query or fragment")
    if not parts.path.strip("/"):
        raise ValueError("repo_url: missing repository path")
    return value


def _validate_visibility(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("visibility: must be a string")
    if value not in _VISIBILITY_LABELS:
        raise ValueError("visibility: must be 'public' or 'private'")
    return _VISIBILITY_LABELS[value]


def _validate_receipt_ids(value: Any) -> list[str]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Iterable
    ):
        raise TypeError("receipt_ids: must be an iterable of strings")
    seen: set[str] = set()
    for index, receipt_id in enumerate(value):
        label = f"receipt_ids[{index}]"
        if not isinstance(receipt_id, str):
            raise TypeError(f"{label}: must be a string")
        if not _RECEIPT_ID_PATTERN.fullmatch(receipt_id):
            raise ValueError(f"{label}: must match [A-Za-z0-9_.:-]+")
        if receipt_id in seen:
            raise ValueError(f"{label}: duplicate receipt ID {receipt_id!r}")
        seen.add(receipt_id)
    if not seen:
        raise ValueError("receipt_ids: at least one accepted receipt is required")
    return sorted(seen)


def _validate_counts(
    value: Any, name: str, fields: tuple[str, ...]
) -> dict[str, int]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name}: must be a mapping")
    counts: dict[str, int] = {}
    for field in fields:
        label = f"{name}.{field}"
        if field not in value:
            raise ValueError(f"{label}: missing")
        count = value[field]
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f"{label}: must be an int")
        if count < 0:
            raise ValueError(f"{label}: must be >= 0")
        counts[field] = count
    return counts


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _timestamp(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def generate_partner_demo_script(
    repo_url: str,
    receipt_ids: Iterable[str],
    diff_stats: Mapping[str, int],
    test_outcomes: Mapping[str, int],
    *,
    visibility: str = "public",
) -> str:
    """Return a 60-second partner demo runbook as newline-terminated text.

    The runbook has a header, one line per timed segment (``[m:ss-m:ss]``
    followed by the segment title and its talking point) and ends with the
    "The Ormas team" signature.  See the module docstring for input rules.
    """
    url = _validate_repo_url(repo_url)
    repo_label = _validate_visibility(visibility)
    receipts = _validate_receipt_ids(receipt_ids)
    diff = _validate_counts(diff_stats, "diff_stats", _DIFF_FIELDS)
    tests = _validate_counts(test_outcomes, "test_outcomes", _TEST_FIELDS)
    total_tests = sum(tests.values())
    if total_tests == 0:
        raise ValueError("test_outcomes: at least one test must have run")

    listed = ", ".join(receipts[:MAX_LISTED_RECEIPTS])
    hidden = len(receipts) - MAX_LISTED_RECEIPTS
    if hidden > 0:
        listed += f" (+{hidden} more)"
    verdict = (
        "all passing" if tests["failed"] == 0 else f"{tests['failed']} failing"
    )

    talking_points = (
        f"Walk through Graded work delivered on a {repo_label}.",
        f"Open the {repo_label} at {url}.",
        f"{_plural(len(receipts), 'accepted receipt')}: {listed}.",
        f"{_plural(diff['files_changed'], 'file')} changed, "
        f"+{diff['insertions']} / -{diff['deletions']} lines.",
        f"{_plural(total_tests, 'test')}: {tests['passed']} passed, "
        f"{tests['failed']} failed, {tests['skipped']} skipped ({verdict}).",
        "Questions and next steps.",
    )

    lines = [f"Partner demo runbook ({DEMO_DURATION_S} seconds)", ""]
    start = 0
    for (title, seconds), point in zip(_SEGMENTS, talking_points):
        end = start + seconds
        lines.append(f"[{_timestamp(start)}-{_timestamp(end)}] {title}: {point}")
        start = end
    lines.extend(["", f"-- {SIGNATURE}"])
    return "\n".join(lines) + "\n"
