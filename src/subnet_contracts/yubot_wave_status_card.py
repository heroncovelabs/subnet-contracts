"""Deterministic Yubot wave status summary cards for Graded tasks.

The public entry points are :func:`tally_wave_statuses`,
:func:`validate_wave_counts` and :func:`render_wave_status_card`.

A wave's Graded tasks are each in one of four statuses, always reported in
this order: ``active``, ``grading``, ``accepted`` and ``rejected``.  Counts are
non-negative integers (bools are rejected); a missing status counts as zero
and an unknown status is an error.

A rendered card looks like::

    Yubot wave status: wave-7 (public repo)
    Graded tasks
      Active     3
      Grading    2
      Accepted   5
      Rejected   1
      Total     11
    Acceptance rate: 83.3% (5 of 6 decided)
    The Ormas team

The acceptance rate uses exact integer arithmetic, rounded half up to one
decimal place, and reads ``n/a`` until at least one task is decided.  Inputs
are never mutated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "REPOS",
    "STATUSES",
    "render_wave_status_card",
    "tally_wave_statuses",
    "validate_wave_counts",
]

STATUSES = ("active", "grading", "accepted", "rejected")
REPOS = ("public", "private")
SIGNATURE = "The Ormas team"


def _validate_count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return value


def _validate_status(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    if value not in STATUSES:
        raise ValueError(f"{label}: unknown status {value!r}")
    return value


def validate_wave_counts(counts: Any) -> dict[str, int]:
    """Validate *counts* and return a normalized copy.

    The result maps every status in :data:`STATUSES` order to its count,
    filling missing statuses with zero.  Raises ``TypeError`` or
    ``ValueError`` describing the first problem found.
    """

    if not isinstance(counts, Mapping):
        raise TypeError("counts: must be a mapping of status to count")
    for status in counts:
        _validate_status(status, "counts")
    return {
        status: _validate_count(counts.get(status, 0), f"counts[{status!r}]")
        for status in STATUSES
    }


def tally_wave_statuses(statuses: Iterable[str]) -> dict[str, int]:
    """Count Graded task *statuses* into a normalized counts mapping."""

    if isinstance(statuses, (str, bytes, bytearray, Mapping)) or not isinstance(
        statuses, Iterable
    ):
        raise TypeError("statuses: must be an iterable of status strings")
    counts = dict.fromkeys(STATUSES, 0)
    for index, status in enumerate(statuses):
        counts[_validate_status(status, f"statuses[{index}]")] += 1
    return counts


def _acceptance_line(accepted: int, rejected: int) -> str:
    decided = accepted + rejected
    if decided == 0:
        return "Acceptance rate: n/a (0 decided)"
    tenths = (accepted * 2000 + decided) // (2 * decided)
    return (
        f"Acceptance rate: {tenths // 10}.{tenths % 10}% "
        f"({accepted} of {decided} decided)"
    )


def render_wave_status_card(wave: str, counts: Any, *, repo: str = "public") -> str:
    """Render a plain-text status card for *wave* from Graded task *counts*.

    *wave* is a non-empty single-line label and *repo* is ``"public"`` or
    ``"private"``.  The card lists each status count, the total, the
    acceptance rate over decided (accepted plus rejected) tasks and is signed
    by the Ormas team.  The output has no trailing newline.
    """

    if not isinstance(wave, str):
        raise TypeError("wave: must be a string")
    wave = wave.strip()
    if not wave:
        raise ValueError("wave: must be a non-empty string")
    if "\n" in wave or "\r" in wave:
        raise ValueError("wave: must be a single line")
    if repo not in REPOS:
        raise ValueError(f"repo: must be one of {', '.join(REPOS)}")

    normalized = validate_wave_counts(counts)
    total = sum(normalized.values())
    rows = [(status.capitalize(), count) for status, count in normalized.items()]
    rows.append(("Total", total))
    label_width = max(len(label) for label, _ in rows)
    count_width = len(str(total))

    lines = [f"Yubot wave status: {wave} ({repo} repo)", "Graded tasks"]
    lines.extend(
        f"  {label:<{label_width}}  {count:>{count_width}}" for label, count in rows
    )
    lines.append(_acceptance_line(normalized["accepted"], normalized["rejected"]))
    lines.append(SIGNATURE)
    return "\n".join(lines)
