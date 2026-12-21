"""Deterministic candidate-vs-baseline score delta checks for SN3 Teutonic replays.

The public entry point is :func:`check_score_deltas`.  It compares the
per-metric evaluation scores of a candidate replay against a baseline replay
and flags every metric whose regression exceeds its configured tolerance.
:func:`render_markdown` turns the resulting report into a short, signed
markdown summary suitable for a public repo or private repo review thread.

Inputs
------
``baseline`` and ``candidate`` are mappings from metric name to score.  Metric
names must be non-empty strings without surrounding whitespace; scores must be
finite ``int`` or ``float`` values (``bool`` is rejected).  Both mappings must
be non-empty and cover exactly the same metric names.

``tolerances`` optionally maps metric names to the largest regression allowed
for that metric; metrics not listed use ``default_tolerance``.  Every
tolerance must be a finite, non-negative number, and every key must name a
known metric.

``lower_is_better`` optionally lists metrics where a smaller score is better
(for example a loss).  All other metrics are treated as higher-is-better.
Every listed name must be a known metric.

Invalid types raise :class:`TypeError`; invalid values raise
:class:`ValueError`.  Inputs are never mutated.

Semantics
---------
For every metric, ``delta = candidate - baseline``.  The ``regression`` is the
amount by which the candidate is worse than the baseline:
``-delta`` for higher-is-better metrics and ``delta`` for lower-is-better
metrics.  A metric is flagged as regressed when ``regression > tolerance``.
A regression that equals the tolerance (within ``math.isclose`` with
``rel_tol=1e-9`` and ``abs_tol=1e-12``, to absorb binary floating-point
noise) is within tolerance and is not flagged.

Results are sorted by metric name, so equal inputs always produce equal
reports regardless of mapping insertion order.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "MetricDelta",
    "ScoreDeltaReport",
    "check_score_deltas",
    "render_markdown",
]

_REL_TOL = 1e-9
_ABS_TOL = 1e-12
SIGNATURE = "The Ormas team"


@dataclass(frozen=True)
class MetricDelta:
    """Comparison of one metric between the baseline and the candidate."""

    metric: str
    baseline: float
    candidate: float
    delta: float
    regression: float
    tolerance: float
    higher_is_better: bool
    regressed: bool

    def to_dict(self) -> dict[str, Any]:
        """Return a plain dictionary with keys in field order."""
        return {
            "metric": self.metric,
            "baseline": self.baseline,
            "candidate": self.candidate,
            "delta": self.delta,
            "regression": self.regression,
            "tolerance": self.tolerance,
            "higher_is_better": self.higher_is_better,
            "regressed": self.regressed,
        }


@dataclass(frozen=True)
class ScoreDeltaReport:
    """Outcome of a candidate-vs-baseline score delta check."""

    deltas: tuple[MetricDelta, ...]

    @property
    def regressions(self) -> tuple[str, ...]:
        """Names of metrics whose regression exceeds their tolerance."""
        return tuple(d.metric for d in self.deltas if d.regressed)

    @property
    def passed(self) -> bool:
        """``True`` when no metric regressed beyond its tolerance."""
        return not self.regressions

    def to_dict(self) -> dict[str, Any]:
        """Return a plain, JSON-serialisable dictionary."""
        return {
            "passed": self.passed,
            "regressions": list(self.regressions),
            "deltas": [d.to_dict() for d in self.deltas],
        }


def _check_metric_name(name: object, field: str) -> str:
    if not isinstance(name, str):
        raise TypeError(f"{field}: metric names must be str, got {type(name).__name__}")
    if not name or name != name.strip():
        raise ValueError(f"{field}: metric name {name!r} must be non-empty without surrounding whitespace")
    return name


def _check_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field}: expected a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field}: value must be finite, got {value!r}")
    return number


def _check_tolerance(value: object, field: str) -> float:
    number = _check_number(value, field)
    if number < 0:
        raise ValueError(f"{field}: tolerance must be non-negative, got {value!r}")
    return number


def _check_scores(scores: object, field: str) -> dict[str, float]:
    if not isinstance(scores, Mapping):
        raise TypeError(f"{field}: expected a mapping, got {type(scores).__name__}")
    if not scores:
        raise ValueError(f"{field}: at least one metric is required")
    return {
        _check_metric_name(name, field): _check_number(value, f"{field}[{name!r}]")
        for name, value in scores.items()
    }


def _check_known(names: Iterable[str], known: set[str], field: str) -> None:
    unknown = sorted(set(names) - known)
    if unknown:
        raise ValueError(f"{field}: unknown metrics {unknown}")


def _exceeds(regression: float, tolerance: float) -> bool:
    if math.isclose(regression, tolerance, rel_tol=_REL_TOL, abs_tol=_ABS_TOL):
        return False
    return regression > tolerance


def check_score_deltas(
    baseline: Mapping[str, float],
    candidate: Mapping[str, float],
    tolerances: Mapping[str, float] | None = None,
    *,
    default_tolerance: float = 0.0,
    lower_is_better: Iterable[str] = (),
) -> ScoreDeltaReport:
    """Compare candidate scores to baseline scores and flag regressions.

    See the module docstring for the full validation and comparison rules.
    """
    base = _check_scores(baseline, "baseline")
    cand = _check_scores(candidate, "candidate")
    known = set(base)
    missing = sorted(known - set(cand))
    extra = sorted(set(cand) - known)
    if missing or extra:
        raise ValueError(
            f"candidate: metric names must match baseline (missing {missing}, extra {extra})"
        )

    default = _check_tolerance(default_tolerance, "default_tolerance")

    if tolerances is None:
        tolerances = {}
    if not isinstance(tolerances, Mapping):
        raise TypeError(f"tolerances: expected a mapping, got {type(tolerances).__name__}")
    per_metric = {
        _check_metric_name(name, "tolerances"): _check_tolerance(value, f"tolerances[{name!r}]")
        for name, value in tolerances.items()
    }
    _check_known(per_metric, known, "tolerances")

    if isinstance(lower_is_better, (str, bytes)) or not isinstance(lower_is_better, Iterable):
        raise TypeError("lower_is_better: expected an iterable of metric names")
    lower = {_check_metric_name(name, "lower_is_better") for name in lower_is_better}
    _check_known(lower, known, "lower_is_better")

    deltas = []
    for metric in sorted(known):
        delta = cand[metric] - base[metric]
        higher_is_better = metric not in lower
        regression = -delta if higher_is_better else delta
        tolerance = per_metric.get(metric, default)
        deltas.append(
            MetricDelta(
                metric=metric,
                baseline=base[metric],
                candidate=cand[metric],
                delta=delta,
                regression=regression,
                tolerance=tolerance,
                higher_is_better=higher_is_better,
                regressed=_exceeds(regression, tolerance),
            )
        )
    return ScoreDeltaReport(deltas=tuple(deltas))


def render_markdown(report: ScoreDeltaReport) -> str:
    """Render ``report`` as a deterministic, signed markdown summary."""
    if not isinstance(report, ScoreDeltaReport):
        raise TypeError(f"report: expected ScoreDeltaReport, got {type(report).__name__}")
    status = "PASS" if report.passed else "FAIL"
    lines = [
        f"## SN3 Teutonic replay score delta: {status}",
        "",
        "| Metric | Baseline | Candidate | Delta | Tolerance | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for d in report.deltas:
        flag = "regressed" if d.regressed else "ok"
        lines.append(
            f"| {d.metric} | {d.baseline:.6g} | {d.candidate:.6g} | {d.delta:+.6g} "
            f"| {d.tolerance:.6g} | {flag} |"
        )
    lines += ["", f"— {SIGNATURE}", ""]
    return "\n".join(lines)
