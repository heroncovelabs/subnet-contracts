"""Multi-repository client API-key scoping matrix verifier (stdlib only).

Each partner agent is authorized for a set of project IDs, each with a subset
of the scopes ``"read"`` and ``"write"``. A *held* grant is a key issued to an
agent for a project with a scope. The verifier compares held grants against the
authorized matrix and reports, deterministically, every grant that exceeds it.

Project visibility is either ``"public repo"`` or ``"private repo"``. A scope
is only valid when explicitly authorized; ``write`` never implies ``read``.

Violation kinds:
- ``unknown_project``      project ID is not registered
- ``unknown_agent``        agent has no entry in the authorized matrix
- ``unauthorized_project`` agent is not authorized for that project
- ``excess_scope``         scope held but not authorized for that project

Invalid input raises ``ValueError`` / ``TypeError``. Graded reports are
read-only informational output.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Mapping, Set, Tuple

__all__ = [
    "PUBLIC_REPO",
    "PRIVATE_REPO",
    "SCOPES",
    "KeyGrant",
    "Violation",
    "MatrixReport",
    "verify_key_matrix",
]

PUBLIC_REPO = "public repo"
PRIVATE_REPO = "private repo"
SCOPES = ("read", "write")
_VISIBILITIES = (PUBLIC_REPO, PRIVATE_REPO)


@dataclass(frozen=True)
class KeyGrant:
    """An API key held by ``agent`` for ``project_id`` with ``scope``."""

    agent: str
    key_id: str
    project_id: str
    scope: str


@dataclass(frozen=True)
class Violation:
    kind: str
    agent: str
    key_id: str
    project_id: str
    scope: str

    def sort_key(self) -> Tuple[str, str, str, str, str]:
        return (self.agent, self.project_id, self.scope, self.key_id, self.kind)


@dataclass(frozen=True)
class MatrixReport:
    """Result of a matrix verification; ``ok`` is true when no violations."""

    grant_count: int
    violations: Tuple[Violation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations

    def to_json(self) -> str:
        """Deterministic JSON text for the report."""
        obj = {
            "schema_version": 1,
            "ok": self.ok,
            "grant_count": self.grant_count,
            "violation_count": len(self.violations),
            "violations": [
                {
                    "kind": v.kind,
                    "agent": v.agent,
                    "key_id": v.key_id,
                    "project_id": v.project_id,
                    "scope": v.scope,
                }
                for v in self.violations
            ],
        }
        return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _check_name(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not value or value != value.strip():
        raise ValueError(f"{name} must be a non-empty string without surrounding whitespace")
    return value


def _check_scope(value: object, name: str) -> str:
    text = _check_name(value, name)
    if text not in SCOPES:
        raise ValueError(f"{name} must be one of {SCOPES}: {text!r}")
    return text


def verify_key_matrix(
    projects: Mapping[str, str],
    authorized: Mapping[str, Mapping[str, Iterable[str]]],
    held: Iterable[KeyGrant],
) -> MatrixReport:
    """Verify held key grants against the authorized agent/project matrix.

    ``projects`` maps project ID to ``"public repo"`` or ``"private repo"``.
    ``authorized`` maps agent -> project ID -> iterable of scopes.
    ``held`` is the collection of :class:`KeyGrant` to check.
    Duplicate ``(agent, key_id)`` pairs are rejected.
    """
    for pid, vis in projects.items():
        _check_name(pid, "project_id")
        if vis not in _VISIBILITIES:
            raise ValueError(f"visibility of {pid!r} must be one of {_VISIBILITIES}: {vis!r}")

    matrix: Dict[str, Dict[str, FrozenSet[str]]] = {}
    for agent, per_project in authorized.items():
        _check_name(agent, "agent")
        entry: Dict[str, FrozenSet[str]] = {}
        for pid, scopes in per_project.items():
            _check_name(pid, "project_id")
            if pid not in projects:
                raise ValueError(f"authorized project is not registered: {pid!r}")
            if isinstance(scopes, str):
                raise TypeError("scopes must be an iterable of scope strings, not a string")
            entry[pid] = frozenset(_check_scope(s, "scope") for s in scopes)
        matrix[agent] = entry

    seen: Set[Tuple[str, str]] = set()
    violations: List[Violation] = []
    count = 0
    for grant in held:
        if not isinstance(grant, KeyGrant):
            raise TypeError("held entries must be KeyGrant instances")
        _check_name(grant.agent, "agent")
        _check_name(grant.key_id, "key_id")
        _check_name(grant.project_id, "project_id")
        _check_scope(grant.scope, "scope")
        ident = (grant.agent, grant.key_id)
        if ident in seen:
            raise ValueError(f"duplicate key for agent: {ident!r}")
        seen.add(ident)
        count += 1

        kind = None
        if grant.project_id not in projects:
            kind = "unknown_project"
        elif grant.agent not in matrix:
            kind = "unknown_agent"
        elif grant.project_id not in matrix[grant.agent]:
            kind = "unauthorized_project"
        elif grant.scope not in matrix[grant.agent][grant.project_id]:
            kind = "excess_scope"
        if kind is not None:
            violations.append(
                Violation(kind, grant.agent, grant.key_id, grant.project_id, grant.scope)
            )

    violations.sort(key=Violation.sort_key)
    return MatrixReport(grant_count=count, violations=tuple(violations))
