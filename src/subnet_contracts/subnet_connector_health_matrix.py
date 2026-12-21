"""Deterministic health matrix for neighbor-subnet MIT connector integrations.

Each connector record is a mapping describing one subnet integration::

    {
        "subnet": "sn-12",
        "repo": "public repo",            # or "private repo"
        "license": "MIT",
        "fixtures_expected": 10,
        "fixtures_present": 8,
        "verifications_run": 20,
        "verifications_passed": 19,
        "demo_checks": {"docs": True, "script": True, "recording": False},
    }

Three component scores are derived per connector, each in ``[0.0, 1.0]``:

* ``fixture_coverage`` = ``fixtures_present / fixtures_expected``
* ``verification_pass_rate`` = ``verifications_passed / verifications_run``
* ``demo_readiness`` = share of ``demo_checks`` values that are ``True``

A component with a zero denominator scores ``0.0`` and adds a blocker. A
license other than ``MIT`` also adds a blocker. The overall ``score`` is the
weighted mean of the components (weights default to
:data:`DEFAULT_WEIGHTS`). A connector is ``ready`` when it has no blockers and
its score reaches :data:`READY_THRESHOLD`, ``degraded`` when it has no blockers
and reaches :data:`DEGRADED_THRESHOLD`, and ``blocked`` otherwise.

All scores are rounded to four decimals, rows are ordered by subnet name, and
blockers are sorted, so identical input always yields identical output.
Malformed input raises ValueError or TypeError with a field path. Inputs are
never mutated.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DEFAULT_WEIGHTS",
    "DEGRADED_THRESHOLD",
    "READY_THRESHOLD",
    "REPO_KINDS",
    "ConnectorHealth",
    "HealthMatrix",
    "build_health_matrix",
    "render_health_markdown",
]

REPO_KINDS = ("public repo", "private repo")
REQUIRED_LICENSE = "MIT"
COMPONENTS = ("fixture_coverage", "verification_pass_rate", "demo_readiness")
DEFAULT_WEIGHTS: Mapping[str, float] = {
    "fixture_coverage": 0.4,
    "verification_pass_rate": 0.4,
    "demo_readiness": 0.2,
}
READY_THRESHOLD = 0.9
DEGRADED_THRESHOLD = 0.6
STATUSES = ("ready", "degraded", "blocked")
SIGNATURE = "The Ormas team"
_PRECISION = 4


@dataclass(frozen=True)
class ConnectorHealth:
    """Scored health of one subnet connector."""

    subnet: str
    repo: str
    fixture_coverage: float
    verification_pass_rate: float
    demo_readiness: float
    score: float
    status: str
    blockers: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "subnet": self.subnet,
            "repo": self.repo,
            "fixture_coverage": self.fixture_coverage,
            "verification_pass_rate": self.verification_pass_rate,
            "demo_readiness": self.demo_readiness,
            "score": self.score,
            "status": self.status,
            "blockers": list(self.blockers),
        }


@dataclass(frozen=True)
class HealthMatrix:
    """Aggregate health across all subnet connectors."""

    rows: tuple[ConnectorHealth, ...]
    mean_score: float
    status_counts: Mapping[str, int]
    repo_counts: Mapping[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows": [row.to_dict() for row in self.rows],
            "mean_score": self.mean_score,
            "status_counts": dict(self.status_counts),
            "repo_counts": dict(self.repo_counts),
        }


def _require_str(record: Mapping[str, Any], key: str, where: str) -> str:
    if key not in record:
        raise ValueError(f"{where}.{key}: is required")
    value = record[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}.{key}: must be a non-empty string")
    return value


def _require_count(record: Mapping[str, Any], key: str, where: str) -> int:
    if key not in record:
        raise ValueError(f"{where}.{key}: is required")
    value = record[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{where}.{key}: must be an int")
    if value < 0:
        raise ValueError(f"{where}.{key}: must be >= 0")
    return value


def _ratio(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return round(numerator / denominator, _PRECISION)


def _validate_weights(weights: Any) -> dict[str, float]:
    if not isinstance(weights, Mapping):
        raise TypeError("weights: must be a mapping")
    if set(weights) != set(COMPONENTS):
        raise ValueError(f"weights: keys must be exactly {sorted(COMPONENTS)}")
    validated: dict[str, float] = {}
    for key in COMPONENTS:
        value = weights[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"weights.{key}: must be a number")
        if value != value or value < 0 or value == float("inf"):
            raise ValueError(f"weights.{key}: must be a finite number >= 0")
        validated[key] = float(value)
    if sum(validated.values()) <= 0:
        raise ValueError("weights: must sum to a positive value")
    return validated


def _score_connector(
    record: Any, where: str, weights: Mapping[str, float]
) -> ConnectorHealth:
    if not isinstance(record, Mapping):
        raise TypeError(f"{where}: must be a mapping")
    subnet = _require_str(record, "subnet", where)
    repo = _require_str(record, "repo", where)
    if repo not in REPO_KINDS:
        raise ValueError(f"{where}.repo: must be one of {list(REPO_KINDS)}")
    license_id = _require_str(record, "license", where)

    fixtures_expected = _require_count(record, "fixtures_expected", where)
    fixtures_present = _require_count(record, "fixtures_present", where)
    if fixtures_present > fixtures_expected:
        raise ValueError(f"{where}.fixtures_present: exceeds fixtures_expected")
    verifications_run = _require_count(record, "verifications_run", where)
    verifications_passed = _require_count(record, "verifications_passed", where)
    if verifications_passed > verifications_run:
        raise ValueError(f"{where}.verifications_passed: exceeds verifications_run")

    if "demo_checks" not in record:
        raise ValueError(f"{where}.demo_checks: is required")
    demo_checks = record["demo_checks"]
    if not isinstance(demo_checks, Mapping):
        raise TypeError(f"{where}.demo_checks: must be a mapping")
    for name, passed in demo_checks.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{where}.demo_checks: names must be non-empty strings")
        if not isinstance(passed, bool):
            raise TypeError(f"{where}.demo_checks[{name!r}]: must be a bool")

    blockers: list[str] = []
    if license_id != REQUIRED_LICENSE:
        blockers.append(f"license is {license_id!r}, expected {REQUIRED_LICENSE!r}")
    if fixtures_expected == 0:
        blockers.append("no fixtures declared")
    if verifications_run == 0:
        blockers.append("no verification runs recorded")
    if not demo_checks:
        blockers.append("no demo checks declared")

    components = {
        "fixture_coverage": _ratio(fixtures_present, fixtures_expected),
        "verification_pass_rate": _ratio(verifications_passed, verifications_run),
        "demo_readiness": _ratio(
            sum(1 for passed in demo_checks.values() if passed), len(demo_checks)
        ),
    }
    weighted = sum(components[key] * weights[key] for key in COMPONENTS)
    score = round(weighted / sum(weights.values()), _PRECISION)

    if blockers:
        status = "blocked"
    elif score >= READY_THRESHOLD:
        status = "ready"
    elif score >= DEGRADED_THRESHOLD:
        status = "degraded"
    else:
        status = "blocked"

    return ConnectorHealth(
        subnet=subnet,
        repo=repo,
        fixture_coverage=components["fixture_coverage"],
        verification_pass_rate=components["verification_pass_rate"],
        demo_readiness=components["demo_readiness"],
        score=score,
        status=status,
        blockers=tuple(sorted(blockers)),
    )


def build_health_matrix(
    connectors: Sequence[Mapping[str, Any]],
    weights: Mapping[str, float] | None = None,
) -> HealthMatrix:
    """Score every connector and aggregate the results.

    ``connectors`` must be a list or tuple of connector record mappings with
    unique ``subnet`` names. ``weights`` optionally overrides
    :data:`DEFAULT_WEIGHTS`; it must name exactly the three components with
    finite non-negative numbers summing to a positive value. Empty input
    yields no rows, a ``mean_score`` of ``0.0``, and zeroed counts.
    """
    if not isinstance(connectors, (list, tuple)):
        raise TypeError("connectors: must be a list or tuple of mappings")
    resolved = _validate_weights(DEFAULT_WEIGHTS if weights is None else weights)

    rows: dict[str, ConnectorHealth] = {}
    for index, record in enumerate(connectors):
        where = f"connectors[{index}]"
        row = _score_connector(record, where, resolved)
        if row.subnet in rows:
            raise ValueError(f"{where}.subnet: duplicate subnet {row.subnet!r}")
        rows[row.subnet] = row

    ordered = tuple(rows[name] for name in sorted(rows))
    mean_score = (
        round(sum(row.score for row in ordered) / len(ordered), _PRECISION)
        if ordered
        else 0.0
    )
    status_counts = {status: 0 for status in STATUSES}
    repo_counts = {kind: 0 for kind in REPO_KINDS}
    for row in ordered:
        status_counts[row.status] += 1
        repo_counts[row.repo] += 1
    return HealthMatrix(
        rows=ordered,
        mean_score=mean_score,
        status_counts=status_counts,
        repo_counts=repo_counts,
    )


def _escape_cell(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def render_health_markdown(matrix: HealthMatrix) -> str:
    """Render a :class:`HealthMatrix` as a signed Markdown report.

    The report lists one table row per connector in matrix order, followed by
    aggregate counts and the ``The Ormas team`` signature. Cell text is
    escaped so names cannot break the table. There is no trailing newline.
    """
    if not isinstance(matrix, HealthMatrix):
        raise TypeError("matrix: must be a HealthMatrix")
    lines = [
        "# Subnet connector health matrix",
        "",
        "| Subnet | Repo | Fixture coverage | Verification pass rate "
        "| Demo readiness | Score | Status | Blockers |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in matrix.rows:
        blockers = "; ".join(row.blockers) if row.blockers else "none"
        cells = [
            _escape_cell(row.subnet),
            row.repo,
            f"{row.fixture_coverage:.4f}",
            f"{row.verification_pass_rate:.4f}",
            f"{row.demo_readiness:.4f}",
            f"{row.score:.4f}",
            row.status,
            _escape_cell(blockers),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines.extend(
        [
            "",
            f"Mean score: {matrix.mean_score:.4f}",
            "Status counts: "
            + ", ".join(f"{s}={matrix.status_counts[s]}" for s in STATUSES),
            "Repo counts: "
            + ", ".join(f"{k}={matrix.repo_counts[k]}" for k in REPO_KINDS),
            "",
            f"-- {SIGNATURE}",
        ]
    )
    return "\n".join(lines)
