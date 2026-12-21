"""Deterministic SN3 Teutonic evaluation gate summaries.

The public entry points are :func:`build_eval_gate_summary` and
:func:`render_eval_gate_markdown`.  The builder compares a baseline and a
candidate evaluation run, subset by subset, and emits a fail-closed release
verdict: the verdict is ``"release"`` only when every check positively
passes, and ``"block"`` otherwise.

Inputs
------
``baseline`` and ``candidate`` are mappings from benchmark subset name to a
mapping with exactly the integer keys ``"passed"`` and ``"failed"``.  Subset
names must be non-empty strings without surrounding whitespace.  Counts must
be non-negative ints (``bool`` is rejected).  Wrong types raise
:class:`TypeError`; wrong values raise :class:`ValueError`.  Inputs are
never mutated.

Thresholds
----------
``max_pass_rate_drop`` is the largest tolerated drop in pass rate from the
baseline to the candidate, and ``min_pass_rate`` is the floor every
candidate subset must reach.  Both are real numbers in ``[0, 1]``.  They are
converted through ``Fraction(str(value))`` and every comparison uses exact
rational arithmetic, so results never depend on float rounding.

Subset statuses
---------------
Each subset in the union of both runs gets exactly one status, checked in
this order:

* ``"missing"``: present in the baseline but absent from the candidate.
* ``"empty"``: present in the candidate with zero total results.
* ``"below_floor"``: candidate pass rate is under ``min_pass_rate``.
* ``"regressed"``: pass rate dropped by more than ``max_pass_rate_drop``.
* ``"new"``: present only in the candidate and otherwise healthy.
* ``"pass"``: otherwise.

Only ``"pass"`` and ``"new"`` are healthy.  Names listed in
``required_subsets`` must appear in the candidate; any that do not add a
``"required_missing"`` reason.  An evaluation with no subsets at all is
blocked with the ``"no_subsets"`` reason.

Output
------
A plain :class:`dict` with keys ``gate``, ``source``, ``verdict``,
``reasons``, ``thresholds``, ``totals`` and ``subsets``.  Subsets are sorted
by name, reasons are sorted, and rates are reported as floats rounded to six
decimal places (``None`` where a run has no results).  ``source`` records
whether the evaluation came from the ``"public repo"`` or the
``"private repo"``.

The implementation uses only the Python standard library.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any, Iterable, Mapping

__all__ = [
    "GATE_NAME",
    "SIGNATURE",
    "SOURCES",
    "build_eval_gate_summary",
    "render_eval_gate_markdown",
]

GATE_NAME = "sn3-teutonic-eval"
SIGNATURE = "The Ormas team"
SOURCES = ("public repo", "private repo")

_COUNT_KEYS = ("passed", "failed")
_HEALTHY = frozenset({"pass", "new"})
_RATE_DIGITS = 6


def _validate_name(name: Any, field: str) -> str:
    if not isinstance(name, str):
        raise TypeError(f"{field}: subset name must be a str")
    if not name or name != name.strip():
        raise ValueError(
            f"{field}: subset name must be non-empty without surrounding whitespace"
        )
    return name


def _validate_count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an int")
    if value < 0:
        raise ValueError(f"{field}: must be non-negative")
    return value


def _validate_run(run: Any, field: str) -> dict[str, tuple[int, int]]:
    """Return ``{subset: (passed, failed)}`` for a validated run mapping."""

    if not isinstance(run, Mapping):
        raise TypeError(f"{field}: must be a mapping of subset results")
    counts: dict[str, tuple[int, int]] = {}
    for name, result in run.items():
        _validate_name(name, field)
        if not isinstance(result, Mapping):
            raise TypeError(f"{field}[{name!r}]: must be a mapping")
        if set(result) != set(_COUNT_KEYS):
            raise ValueError(
                f"{field}[{name!r}]: keys must be exactly 'passed' and 'failed'"
            )
        counts[name] = (
            _validate_count(result["passed"], f"{field}[{name!r}].passed"),
            _validate_count(result["failed"], f"{field}[{name!r}].failed"),
        )
    return counts


def _validate_threshold(value: Any, field: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise TypeError(f"{field}: must be a real number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{field}: must be finite")
    exact = value if isinstance(value, Fraction) else Fraction(str(value))
    if not 0 <= exact <= 1:
        raise ValueError(f"{field}: must be within [0, 1]")
    return exact


def _validate_required(required: Any) -> list[str]:
    if isinstance(required, (str, bytes)) or not isinstance(required, Iterable):
        raise TypeError("required_subsets: must be an iterable of subset names")
    return sorted({_validate_name(name, "required_subsets") for name in required})


def _rate(passed: int, failed: int) -> Fraction | None:
    total = passed + failed
    return Fraction(passed, total) if total else None


def _as_float(value: Fraction | None) -> float | None:
    return None if value is None else round(float(value), _RATE_DIGITS)


def _subset_status(
    base: tuple[int, int] | None,
    cand: tuple[int, int] | None,
    max_drop: Fraction,
    floor: Fraction,
) -> str:
    if cand is None:
        return "missing"
    cand_rate = _rate(*cand)
    if cand_rate is None:
        return "empty"
    if cand_rate < floor:
        return "below_floor"
    base_rate = None if base is None else _rate(*base)
    if base_rate is not None and base_rate - cand_rate > max_drop:
        return "regressed"
    return "new" if base is None else "pass"


def build_eval_gate_summary(
    baseline: Mapping[str, Mapping[str, int]],
    candidate: Mapping[str, Mapping[str, int]],
    *,
    max_pass_rate_drop: float = 0.0,
    min_pass_rate: float = 0.0,
    required_subsets: Iterable[str] = (),
    source: str = "public repo",
) -> dict[str, Any]:
    """Compare two evaluation runs and return a fail-closed gate summary."""

    base_counts = _validate_run(baseline, "baseline")
    cand_counts = _validate_run(candidate, "candidate")
    max_drop = _validate_threshold(max_pass_rate_drop, "max_pass_rate_drop")
    floor = _validate_threshold(min_pass_rate, "min_pass_rate")
    required = _validate_required(required_subsets)
    if source not in SOURCES:
        raise ValueError("source: must be 'public repo' or 'private repo'")

    reasons: list[str] = []
    subsets: list[dict[str, Any]] = []
    totals = dict.fromkeys(
        ("baseline_passed", "baseline_failed", "candidate_passed", "candidate_failed"),
        0,
    )
    for name in sorted(set(base_counts) | set(cand_counts)):
        base = base_counts.get(name)
        cand = cand_counts.get(name)
        base_passed, base_failed = base or (0, 0)
        cand_passed, cand_failed = cand or (0, 0)
        totals["baseline_passed"] += base_passed
        totals["baseline_failed"] += base_failed
        totals["candidate_passed"] += cand_passed
        totals["candidate_failed"] += cand_failed

        base_rate = None if base is None else _rate(*base)
        cand_rate = None if cand is None else _rate(*cand)
        rate_delta = (
            None
            if base_rate is None or cand_rate is None
            else cand_rate - base_rate
        )
        status = _subset_status(base, cand, max_drop, floor)
        if status not in _HEALTHY:
            reasons.append(f"subset:{name}:{status}")
        subsets.append(
            {
                "subset": name,
                "status": status,
                "baseline_passed": base_passed,
                "baseline_failed": base_failed,
                "candidate_passed": cand_passed,
                "candidate_failed": cand_failed,
                "pass_delta": cand_passed - base_passed,
                "fail_delta": cand_failed - base_failed,
                "baseline_pass_rate": _as_float(base_rate),
                "candidate_pass_rate": _as_float(cand_rate),
                "pass_rate_delta": _as_float(rate_delta),
            }
        )

    reasons.extend(
        f"required_missing:{name}" for name in required if name not in cand_counts
    )
    if not subsets:
        reasons.append("no_subsets")
    reasons.sort()

    return {
        "gate": GATE_NAME,
        "source": source,
        "verdict": "block" if reasons else "release",
        "reasons": reasons,
        "thresholds": {
            "max_pass_rate_drop": float(max_drop),
            "min_pass_rate": float(floor),
            "required_subsets": required,
        },
        "totals": {
            **totals,
            "pass_delta": totals["candidate_passed"] - totals["baseline_passed"],
            "fail_delta": totals["candidate_failed"] - totals["baseline_failed"],
        },
        "subsets": subsets,
    }


def _format_rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.6f}"


def render_eval_gate_markdown(summary: Mapping[str, Any]) -> str:
    """Render a summary from :func:`build_eval_gate_summary` as signed Markdown."""

    if not isinstance(summary, Mapping):
        raise TypeError("summary: must be a mapping")
    missing = [
        key
        for key in ("gate", "source", "verdict", "reasons", "totals", "subsets")
        if key not in summary
    ]
    if missing:
        raise ValueError(f"summary: missing keys {missing}")

    totals = summary["totals"]
    lines = [
        f"# Graded release gate: {summary['gate']}",
        "",
        f"- Source: {summary['source']}",
        f"- Verdict: **{str(summary['verdict']).upper()}**",
        f"- Pass delta: {totals['pass_delta']:+d}",
        f"- Fail delta: {totals['fail_delta']:+d}",
        "",
        "| Subset | Status | Pass delta | Fail delta | Pass rate delta |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in summary["subsets"]:
        lines.append(
            f"| {row['subset']} | {row['status']} | {row['pass_delta']:+d} "
            f"| {row['fail_delta']:+d} | {_format_rate(row['pass_rate_delta'])} |"
        )
    lines.append("")
    if summary["reasons"]:
        lines.append("Blocking reasons:")
        lines.extend(f"- {reason}" for reason in summary["reasons"])
    else:
        lines.append("No blocking reasons.")
    lines.extend(["", f"Signed, {SIGNATURE}", ""])
    return "\n".join(lines)
