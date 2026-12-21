"""Deterministic subnet Gamma offload estimator (standard library only).

This module estimates how much candidate backlog a subnet owner can offload as
**Graded** work and how many engineering hours that saves.  It is a pure,
read-only calculator: it consumes a plain backlog document (a mapping or a JSON
file), applies the rules below and emits a deterministic summary.  It never
fetches, mutates, or publishes anything.

Vocabulary
----------
The estimator reports in three labels only: **public repo**, **private repo**
and **Graded**.  A task whose ``graded_eligible`` flag is true counts as
Graded work; every other task counts as non-graded work kept in-house.  Only
the three vocabulary labels above are accepted or emitted.  All hours come
from published catalog reference ranges (the built-in defaults or an
explicitly supplied catalog); the estimator carries no internal pricing
figures.

Input
-----
A backlog document is a mapping with:

``subnet``
    Non-empty label naming the subnet owner the estimate is for.
``tasks``
    Iterable of task mappings: ``{"task_id", "kind", "graded_eligible"}`` plus
    an optional ``"effort_class"`` (defaults to ``"short"``).  ``task_id``
    must be unique; ``kind`` is ``"public repo"`` or ``"private repo"``;
    ``graded_eligible`` is strictly a bool (the alias ``graded`` is accepted).
``catalog``
    Optional sequence of :class:`CatalogRange` entries or mappings with
    ``effort_class``, ``min_hours`` and ``max_hours``; extra mapping keys are
    ignored.  When omitted the built-in :data:`DEFAULT_CATALOG` reference
    ranges are used.

Hours must be non-negative whole hundredths given as ``int``, ``Decimal`` or
numeric string; floats and bools are rejected because floats are inexact.
``min_hours`` must not exceed ``max_hours``.  Each effort class has one
catalog range, and a class missing from an explicit catalog falls back to the
built-in default.

Output
------
:func:`estimate_offload` returns a JSON-serialisable mapping::

    {
        "subnet": "example-subnet",
        "read_only": true,
        "disclaimer": "...",
        "candidate_task_count": 3,
        "graded_task_count": 2,
        "non_graded_task_count": 1,
        "graded_share_pct": 66.67,
        "by_kind": {"public repo": 1, "private repo": 1},
        "public_catalog_hours": {"min": 6.0, "max": 16.0},
        "estimated_hours_saved": {"min": 4.0, "max": 10.0},
        "tasks": [{"task_id": "t1", "kind": "public repo",
                   "graded_eligible": true, "effort_class": "short",
                   "hours": {"min": 2.0, "max": 6.0}}, ...],
    }

``public_catalog_hours`` sums the reference range of every counted task;
``estimated_hours_saved`` sums the range of the graded-eligible tasks only.
Tasks are ordered by ``task_id`` (plain ``sorted``), and ``by_kind`` always
includes both repo kinds, even when a count is zero.  An empty backlog is
valid and yields zero totals and a ``graded_share_pct`` of ``0.0``.

Hours and percentages are rounded half-up to two decimals and always emitted
as IEEE-754 floats so the output is stable across platforms and round-trips
through JSON (:func:`render_json` adds sorted keys and a trailing newline).

:func:`render_markdown` renders the same figures as a short report; its
external-facing text is signed "The Ormas team".  :func:`main` runs a small
command-line entry point over a backlog JSON file.  Invalid input raises
:class:`InvalidBacklogError`, a ``ValueError`` subclass.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "CATALOG_DEFAULTS",
    "DEFAULT_CATALOG",
    "DISCLAIMER",
    "EFFORT_CLASSES",
    "REPO_KINDS",
    "CatalogRange",
    "InvalidBacklogError",
    "estimate_offload",
    "load_backlog",
    "main",
    "render_json",
    "render_markdown",
]

REPO_KINDS: tuple[str, ...] = ("public repo", "private repo")
EFFORT_CLASSES: tuple[str, ...] = ("short", "medium", "long")

DISCLAIMER = (
    "Read-only informational estimate for subnet owners. Reference ranges come "
    "from the public catalog; the estimate is not a quote or a commitment."
)

_CENT = Decimal("0.01")
_ZERO_HOURS = Decimal("0.00")
_PERCENT_QUANTUM = Decimal("0.01")


class InvalidBacklogError(ValueError):
    """Raised when a backlog document or catalog cannot be estimated."""


def _decimal(value: Any, field: str) -> Decimal:
    """Convert an int, Decimal or numeric string to a finite Decimal.

    Floats and bools are rejected: floats are inexact and bools are ints.
    """
    if isinstance(value, (bool, float)):
        raise InvalidBacklogError(
            f"{field} must be an int, Decimal or string, not {type(value).__name__}"
        )
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("_", "").replace("$", "")
        if not text:
            raise InvalidBacklogError(f"{field} must not be empty")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise InvalidBacklogError(f"{field} is not a number: {value!r}") from None
    else:
        raise InvalidBacklogError(
            f"{field} must be an int, Decimal or string, not {type(value).__name__}"
        )
    if not amount.is_finite():
        raise InvalidBacklogError(f"{field} must be finite")
    return amount


def _hours(value: Any, field: str) -> Decimal:
    """Validate a non-negative, whole-hundredth hour value."""
    amount = _decimal(value, field)
    if amount < 0:
        raise InvalidBacklogError(f"{field} must not be negative")
    if amount != amount.quantize(_CENT):
        raise InvalidBacklogError(f"{field} must be a whole number of hundredths")
    return amount.quantize(_CENT)


def _text(value: Any, field: str) -> str:
    """Return whitespace-collapsed text, rejecting blank or non-string values."""
    if not isinstance(value, str):
        raise InvalidBacklogError(f"{field} must be a string")
    text = " ".join(value.split())
    if not text:
        raise InvalidBacklogError(f"{field} must be a non-empty string")
    return text


def _round_hours(value: Decimal) -> float:
    """Round half-up to two decimals and return a float for JSON stability."""
    return float(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def _percentage(part: int, whole: int) -> float:
    """Return ``part / whole`` as a percentage rounded half-up to two decimals."""
    if whole == 0:
        return 0.0
    exact = Decimal(part) * Decimal(100) / Decimal(whole)
    return float(exact.quantize(_PERCENT_QUANTUM, rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class CatalogRange:
    """One public catalog reference range for an effort class."""

    effort_class: str
    min_hours: Any
    max_hours: Any

    def __post_init__(self) -> None:
        effort_class = _text(self.effort_class, "effort_class")
        if effort_class not in EFFORT_CLASSES:
            raise InvalidBacklogError(
                f"effort_class must be one of {', '.join(EFFORT_CLASSES)}; got {effort_class!r}"
            )
        min_hours = _hours(self.min_hours, f"{effort_class}.min_hours")
        max_hours = _hours(self.max_hours, f"{effort_class}.max_hours")
        if min_hours > max_hours:
            raise InvalidBacklogError(
                f"{effort_class}: min_hours ({min_hours}) must not exceed max_hours ({max_hours})"
            )
        object.__setattr__(self, "effort_class", effort_class)
        object.__setattr__(self, "min_hours", min_hours)
        object.__setattr__(self, "max_hours", max_hours)


CATALOG_DEFAULTS: dict[str, tuple[str, str]] = {
    "short": ("2", "6"),
    "medium": ("6", "16"),
    "long": ("16", "40"),
}

DEFAULT_CATALOG: tuple[CatalogRange, ...] = tuple(
    CatalogRange(name, low, high) for name, (low, high) in CATALOG_DEFAULTS.items()
)


def _catalog_by_class(catalog: Any) -> dict[str, CatalogRange]:
    """Map effort class to its catalog range, defaulting to the public catalog."""
    if catalog is None:
        entries: list[Any] = list(DEFAULT_CATALOG)
    else:
        if isinstance(catalog, (str, bytes, bytearray, Mapping)) or not isinstance(
            catalog, Iterable
        ):
            raise InvalidBacklogError("catalog must be a list of CatalogRange entries or mappings")
        entries = list(catalog)
    ranges: dict[str, CatalogRange] = {}
    for index, entry in enumerate(entries):
        if isinstance(entry, CatalogRange):
            item = entry
        elif isinstance(entry, Mapping):
            missing = [key for key in ("effort_class", "min_hours", "max_hours") if key not in entry]
            if missing:
                raise InvalidBacklogError(f"catalog[{index}] is missing {', '.join(missing)}")
            item = CatalogRange(entry["effort_class"], entry["min_hours"], entry["max_hours"])
        else:
            raise InvalidBacklogError(f"catalog[{index}] must be a CatalogRange or mapping")
        if item.effort_class in ranges:
            raise InvalidBacklogError(f"duplicate catalog effort_class {item.effort_class!r}")
        ranges[item.effort_class] = item
    return ranges


def _task_flag(raw: Mapping[str, Any], index: int) -> bool:
    """Return the strictly-bool graded eligibility flag of a task."""
    if "graded_eligible" in raw:
        value = raw["graded_eligible"]
    elif "graded" in raw:
        value = raw["graded"]
    else:
        raise InvalidBacklogError(f"tasks[{index}] must include 'graded_eligible'")
    if not isinstance(value, bool):
        raise InvalidBacklogError(
            f"tasks[{index}].graded_eligible must be a bool, not {type(value).__name__}"
        )
    return value


def _normalize_tasks(tasks: Any, catalog: Mapping[str, CatalogRange]) -> list[dict[str, Any]]:
    """Validate tasks and return copies sorted by ``task_id``."""
    if isinstance(tasks, (str, bytes, bytearray, Mapping)) or not isinstance(tasks, Iterable):
        raise InvalidBacklogError("tasks must be an iterable of task mappings")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(tasks):
        if not isinstance(raw, Mapping):
            raise InvalidBacklogError(f"tasks[{index}] must be a mapping")
        for key in ("task_id", "kind"):
            if key not in raw:
                raise InvalidBacklogError(f"tasks[{index}] is missing {key!r}")
        task_id = _text(raw["task_id"], f"tasks[{index}].task_id")
        if task_id in seen:
            raise InvalidBacklogError(f"duplicate task_id {task_id!r}")
        seen.add(task_id)
        kind = _text(raw["kind"], f"tasks[{index}].kind")
        if kind not in REPO_KINDS:
            raise InvalidBacklogError(
                f"tasks[{index}].kind must be one of {', '.join(REPO_KINDS)}; got {kind!r}"
            )
        effort_class = raw.get("effort_class")
        if effort_class is None:
            effort_class = "short"
        else:
            effort_class = _text(effort_class, f"tasks[{index}].effort_class")
        if effort_class not in EFFORT_CLASSES:
            raise InvalidBacklogError(
                f"tasks[{index}].effort_class must be one of {', '.join(EFFORT_CLASSES)}; "
                f"got {effort_class!r}"
            )
        hours = catalog.get(effort_class) or DEFAULT_CATALOG[EFFORT_CLASSES.index(effort_class)]
        normalized.append(
            {
                "task_id": task_id,
                "kind": kind,
                "graded_eligible": _task_flag(raw, index),
                "effort_class": effort_class,
                "min_hours": hours.min_hours,
                "max_hours": hours.max_hours,
            }
        )
    normalized.sort(key=lambda task: task["task_id"])
    return normalized


def estimate_offload(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return the deterministic offload estimate for one backlog document.

    Raises :class:`InvalidBacklogError` (a ``ValueError``) for malformed
    input: non-mapping documents, missing or blank fields, duplicate task
    ids, unknown repo kinds or effort classes, non-bool flags, negative or
    sub-cent hours and malformed catalog ranges.  The input is never mutated.
    """
    if not isinstance(document, Mapping):
        raise InvalidBacklogError("backlog document must be a mapping")
    if "subnet" not in document:
        raise InvalidBacklogError("backlog document is missing 'subnet'")
    if "tasks" not in document:
        raise InvalidBacklogError("backlog document is missing 'tasks'")
    subnet = _text(document["subnet"], "subnet")
    catalog = _catalog_by_class(document.get("catalog"))
    tasks = _normalize_tasks(document["tasks"], catalog)

    by_kind = {kind: 0 for kind in REPO_KINDS}
    graded_count = 0
    catalog_min = _ZERO_HOURS
    catalog_max = _ZERO_HOURS
    saved_min = _ZERO_HOURS
    saved_max = _ZERO_HOURS
    rows: list[dict[str, Any]] = []
    for task in tasks:
        by_kind[task["kind"]] += 1
        catalog_min += task["min_hours"]
        catalog_max += task["max_hours"]
        if task["graded_eligible"]:
            graded_count += 1
            saved_min += task["min_hours"]
            saved_max += task["max_hours"]
        rows.append(
            {
                "task_id": task["task_id"],
                "kind": task["kind"],
                "graded_eligible": task["graded_eligible"],
                "effort_class": task["effort_class"],
                "hours": {
                    "min": _round_hours(task["min_hours"]),
                    "max": _round_hours(task["max_hours"]),
                },
            }
        )

    total = len(tasks)
    return {
        "subnet": subnet,
        "read_only": True,
        "disclaimer": DISCLAIMER,
        "candidate_task_count": total,
        "graded_task_count": graded_count,
        "non_graded_task_count": total - graded_count,
        "graded_share_pct": _percentage(graded_count, total),
        "by_kind": by_kind,
        "public_catalog_hours": {
            "min": _round_hours(catalog_min),
            "max": _round_hours(catalog_max),
        },
        "estimated_hours_saved": {
            "min": _round_hours(saved_min),
            "max": _round_hours(saved_max),
        },
        "tasks": rows,
    }


def render_json(estimate: Mapping[str, Any]) -> str:
    """Render an estimate mapping as stable, sorted JSON text with a newline."""
    return json.dumps(estimate, indent=2, sort_keys=True, allow_nan=False) + "\n"


def render_markdown(estimate: Mapping[str, Any]) -> str:
    """Render an estimate mapping as deterministic Markdown for subnet owners."""
    saved = estimate["estimated_hours_saved"]
    catalog = estimate["public_catalog_hours"]
    lines = [
        "# Subnet Gamma Offload Estimate",
        "",
        f"Subnet: {estimate['subnet']}",
        "",
        f"- Candidate tasks: {estimate['candidate_task_count']}",
        f"- Graded tasks: {estimate['graded_task_count']}",
        f"- Non-graded tasks: {estimate['non_graded_task_count']}",
        f"- Graded share: {estimate['graded_share_pct']:.2f}%",
        f"- Public catalog reference hours: {catalog['min']:.2f}-{catalog['max']:.2f}",
        f"- Estimated engineering hours saved: {saved['min']:.2f}-{saved['max']:.2f}",
        "",
        f"> {estimate['disclaimer']}",
        "",
        "The Ormas team",
    ]
    return "\n".join(lines) + "\n"


def load_backlog(path: str | Path) -> dict[str, Any]:
    """Read a backlog document from a JSON file and return it as a dict."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidBacklogError(f"{path}: invalid JSON: {exc.msg}") from None
    if not isinstance(data, Mapping):
        raise InvalidBacklogError(f"{path}: backlog document must be a JSON object")
    return dict(data)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the estimator CLI and return a process exit code.

    ``0`` on success and ``2`` for usage or input errors.  Output is written
    to stdout as JSON by default, or as Markdown with ``--markdown``; the
    optional ``--output`` file receives the same text.
    """
    parser = argparse.ArgumentParser(
        prog="gamma-offload-estimator",
        description="Read-only subnet Gamma offload estimator.",
    )
    parser.add_argument("backlog", help="path to a backlog JSON document")
    parser.add_argument("--markdown", action="store_true", help="render Markdown instead of JSON")
    parser.add_argument("--output", metavar="FILE", help="write to FILE instead of stdout")
    args = parser.parse_args(argv)

    try:
        estimate = estimate_offload(load_backlog(args.backlog))
    except (OSError, InvalidBacklogError) as exc:
        print(f"gamma-offload-estimator: error: {exc}", file=sys.stderr)
        return 2
    text = render_markdown(estimate) if args.markdown else render_json(estimate)
    if args.output:
        try:
            Path(args.output).write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"gamma-offload-estimator: error: {exc}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
