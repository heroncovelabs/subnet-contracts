"""Deterministic completion reports for neighbor-subnet pilots.

The public entry points are :func:`build_pilot_acceptance_report`, which
aggregates pilot receipts into a report dict, and
:func:`render_pilot_acceptance_report`, which turns that dict into Markdown
signed as "The Ormas team".

Receipt shape
-------------
Each receipt is a mapping::

    {
        "receipt_id": "pilot-001",
        "status": "accepted",
        "repo": "public repo",
        "tests_passed": 12,
        "tests_total": 12,
        "wall_time_s": 41.5,
    }

``receipt_id`` is a non-empty string, unique across the pilot.  ``status`` is
a non-empty string compared case-insensitively; a receipt is *accepted* when
it is ``"accepted"``.  ``repo`` is ``"public repo"`` or ``"private repo"``
(case-insensitive).  Accepted receipts must also carry ``tests_passed`` and
``tests_total`` (non-negative ints with ``tests_passed <= tests_total``) and
``wall_time_s`` (a finite, non-negative int or float).  These three fields
are ignored on receipts that were not accepted.

Every other key is ignored and never copied into the report.  Inputs are
never mutated and the report depends only on the multiset of receipts, not
on their order.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "ACCEPTED_STATUS",
    "REPO_KINDS",
    "SIGNATURE",
    "build_pilot_acceptance_report",
    "render_pilot_acceptance_report",
]

ACCEPTED_STATUS = "accepted"
REPO_KINDS = ("public repo", "private repo")
SIGNATURE = "The Ormas team"


def _validate_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must be non-empty")
    return text


def _validate_count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an int")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return value


def _validate_wall_time(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label}: must be an int or float")
    if not math.isfinite(value):
        raise ValueError(f"{label}: must be finite")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return float(value)


def _require(receipt: Mapping[str, Any], key: str, label: str) -> Any:
    if key not in receipt:
        raise ValueError(f"{label}: missing {key}")
    return receipt[key]


def _empty_bucket() -> dict[str, Any]:
    return {"receipt_count": 0, "accepted_count": 0, "tests_passed": 0, "tests_total": 0}


def _finish_bucket(bucket: dict[str, Any], wall_times: list[float]) -> dict[str, Any]:
    median = float(statistics.median(wall_times)) if wall_times else None
    return {**bucket, "median_wall_time_s": median}


def build_pilot_acceptance_report(
    subnet: str, receipts: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Aggregate pilot *receipts* for *subnet* into a completion report.

    Returns a dict with exactly these keys:

    - ``subnet``: the stripped subnet name.
    - ``receipt_count``: number of receipts.
    - ``accepted_count``: receipts whose status is ``"accepted"``.
    - ``tests_passed`` / ``tests_total``: sums over accepted receipts.
    - ``median_wall_time_s``: median wall time of accepted receipts as a
      float, averaging the two middle values for an even count, or ``None``
      when nothing was accepted.
    - ``by_repo``: ``"public repo"`` and ``"private repo"`` mapped to the
      same counts and median restricted to that repo kind.
    - ``signed_by``: always ``"The Ormas team"``.

    Raises ``TypeError`` or ``ValueError`` describing the first invalid input.
    """
    subnet_name = _validate_text(subnet, "subnet")
    if isinstance(receipts, (str, bytes, bytearray, Mapping)) or not isinstance(
        receipts, Iterable
    ):
        raise TypeError("receipts: must be an iterable of mappings")

    seen_ids: set[str] = set()
    totals = _empty_bucket()
    buckets = {kind: _empty_bucket() for kind in REPO_KINDS}
    wall_times: list[float] = []
    repo_wall_times: dict[str, list[float]] = {kind: [] for kind in REPO_KINDS}

    for index, receipt in enumerate(receipts):
        label = f"receipts[{index}]"
        if not isinstance(receipt, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        receipt_id = _validate_text(
            _require(receipt, "receipt_id", label), f"{label}.receipt_id"
        )
        if receipt_id in seen_ids:
            raise ValueError(f"{label}.receipt_id: duplicate {receipt_id!r}")
        seen_ids.add(receipt_id)
        status = _validate_text(_require(receipt, "status", label), f"{label}.status")
        repo = _validate_text(_require(receipt, "repo", label), f"{label}.repo").lower()
        if repo not in REPO_KINDS:
            raise ValueError(f"{label}.repo: must be one of {', '.join(REPO_KINDS)}")

        bucket = buckets[repo]
        totals["receipt_count"] += 1
        bucket["receipt_count"] += 1
        if status.lower() != ACCEPTED_STATUS:
            continue

        passed = _validate_count(
            _require(receipt, "tests_passed", label), f"{label}.tests_passed"
        )
        total = _validate_count(
            _require(receipt, "tests_total", label), f"{label}.tests_total"
        )
        if passed > total:
            raise ValueError(f"{label}.tests_passed: must be <= tests_total")
        wall_time = _validate_wall_time(
            _require(receipt, "wall_time_s", label), f"{label}.wall_time_s"
        )
        for target in (totals, bucket):
            target["accepted_count"] += 1
            target["tests_passed"] += passed
            target["tests_total"] += total
        wall_times.append(wall_time)
        repo_wall_times[repo].append(wall_time)

    return {
        "subnet": subnet_name,
        **_finish_bucket(totals, wall_times),
        "by_repo": {
            kind: _finish_bucket(buckets[kind], repo_wall_times[kind])
            for kind in REPO_KINDS
        },
        "signed_by": SIGNATURE,
    }


def _format_wall_time(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def render_pilot_acceptance_report(report: Mapping[str, Any]) -> str:
    """Render a report from :func:`build_pilot_acceptance_report` as Markdown.

    The output is a Graded pilot completion summary ending with the
    "The Ormas team" signature line, and always ends with a newline.
    """
    lines = [
        f"# Graded pilot completion report: {report['subnet']}",
        "",
        f"- Receipts: {report['receipt_count']} (accepted: {report['accepted_count']})",
        f"- Tests passed: {report['tests_passed']}/{report['tests_total']}",
        f"- Median wall time (s): {_format_wall_time(report['median_wall_time_s'])}",
        "",
        "| Repo | Receipts | Accepted | Tests passed | Median wall time (s) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for kind in REPO_KINDS:
        row = report["by_repo"][kind]
        lines.append(
            f"| {kind} | {row['receipt_count']} | {row['accepted_count']} | "
            f"{row['tests_passed']}/{row['tests_total']} | "
            f"{_format_wall_time(row['median_wall_time_s'])} |"
        )
    lines += ["", f"Signed: {report['signed_by']}"]
    return "\n".join(lines) + "\n"
