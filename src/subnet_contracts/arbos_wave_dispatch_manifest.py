"""Deterministic validation of Arbos multi-task wave dispatch manifests.

An Arbos dispatch manifest groups tasks into *waves*.  All tasks in a wave
run concurrently, so a wave is only safe to dispatch when:

* its spend stays within budget: every task budget is a positive integer
  number of cents, the task budgets sum to no more than the wave's
  ``budget_cap_cents``, and that cap does not exceed the caller-supplied
  ``max_wave_budget_cents`` ceiling;
* its tasks touch disjoint file scopes, so no two concurrent tasks can edit
  the same file in the same repo;
* a human has approved the spend with a spend-approval token bound to that
  wave and covering its total.

Manifest shape
--------------
::

    {
        "manifest_id": "arbos-2026-12-21",
        "waves": [
            {
                "wave_id": "wave-1",
                "budget_cap_cents": 5000,
                "approval": {
                    "token_id": "apr-wave-1-0001",
                    "approved_by": "human",
                    "wave_id": "wave-1",
                    "max_spend_cents": 5000,
                },
                "tasks": [
                    {
                        "task_id": "task-a",
                        "repo": "public repo",
                        "budget_cents": 2000,
                        "file_scope": ["src/pkg/", "tests/test_pkg.py"],
                        "graded": True,
                    },
                ],
            },
        ],
    }

``repo`` is ``"public repo"`` or ``"private repo"``.  ``graded`` is an
optional bool (default ``False``) marking a Graded task; Graded tasks must
declare at least one file scope entry so the reviewer knows what changed.
``approval`` may be ``None`` or absent, which is reported as a violation.

File scope entries are relative POSIX paths.  A trailing ``/`` marks a
directory scope that covers everything beneath it.  Two entries overlap
when they are equal after normalisation or when one is a directory scope
that contains the other.  Scopes are compared per repo: the same path in
the public repo and the private repo does not conflict.

Errors and violations
---------------------
A manifest whose *shape* is wrong (wrong types, missing keys, empty or
duplicate identifiers, malformed paths) raises :class:`TypeError` or
:class:`ValueError`, with messages prefixed by the offending location.

A well-formed manifest that breaks a dispatch rule does not raise; the rule
breach is returned as a :class:`Violation` in the
:class:`WaveDispatchReport`.  Violations are sorted by
``(wave_id, task_id, code, detail)`` so output is stable for equivalent
input.  Inputs are never mutated.

The implementation uses only the Python standard library.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "APPROVAL_INSUFFICIENT",
    "APPROVAL_MALFORMED_TOKEN",
    "APPROVAL_MISSING",
    "APPROVAL_NOT_HUMAN",
    "APPROVAL_TOKEN_REUSED",
    "APPROVAL_WAVE_MISMATCH",
    "BUDGET_CAP_EXCEEDED",
    "FILE_SCOPE_OVERLAP",
    "GRADED_SCOPE_MISSING",
    "REPO_KINDS",
    "WAVE_CAP_ABOVE_CEILING",
    "Violation",
    "WaveDispatchReport",
    "render_report",
    "validate_wave_dispatch_manifest",
]

REPO_KINDS = ("public repo", "private repo")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TOKEN_RE = re.compile(r"^apr-[a-z0-9][a-z0-9-]{5,63}$")
_HUMAN_APPROVER = "human"

# Violation codes.
BUDGET_CAP_EXCEEDED = "budget_cap_exceeded"
WAVE_CAP_ABOVE_CEILING = "wave_cap_above_ceiling"
FILE_SCOPE_OVERLAP = "file_scope_overlap"
GRADED_SCOPE_MISSING = "graded_scope_missing"
APPROVAL_MISSING = "approval_missing"
APPROVAL_NOT_HUMAN = "approval_not_human"
APPROVAL_MALFORMED_TOKEN = "approval_malformed_token"
APPROVAL_WAVE_MISMATCH = "approval_wave_mismatch"
APPROVAL_INSUFFICIENT = "approval_insufficient"
APPROVAL_TOKEN_REUSED = "approval_token_reused"


@dataclass(frozen=True)
class Violation:
    """A single dispatch-rule breach found in a well-formed manifest."""

    code: str
    wave_id: str
    task_id: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "wave_id": self.wave_id,
            "task_id": self.task_id,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class WaveDispatchReport:
    """Outcome of validating a manifest; ``ok`` is true when no violations."""

    manifest_id: str
    wave_totals: tuple[tuple[str, int], ...]
    violations: tuple[Violation, ...]

    @property
    def ok(self) -> bool:
        return not self.violations

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_id": self.manifest_id,
            "ok": self.ok,
            "wave_totals": {wave_id: total for wave_id, total in self.wave_totals},
            "violations": [violation.to_dict() for violation in self.violations],
        }


@dataclass(frozen=True)
class _Task:
    task_id: str
    repo: str
    budget_cents: int
    file_scope: tuple[str, ...]
    graded: bool


def _require_mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{where}: must be a mapping")
    return value


def _require_list(value: Any, where: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f"{where}: must be a list")
    return value


def _require_key(data: Mapping[str, Any], key: str, where: str) -> Any:
    if key not in data:
        raise ValueError(f"{where}: missing required key {key!r}")
    return data[key]


def _require_id(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{where}: must be a string")
    if not _ID_RE.match(value):
        raise ValueError(
            f"{where}: must be 1-64 chars of letters, digits, '.', '_' or '-'"
        )
    return value


def _require_int(value: Any, where: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{where}: must be an integer")
    if value < minimum:
        raise ValueError(f"{where}: must be >= {minimum}")
    return value


def _normalize_scope(value: Any, where: str) -> str:
    """Return a canonical scope path; directory scopes keep a trailing ``/``."""

    if not isinstance(value, str):
        raise TypeError(f"{where}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{where}: must not be empty")
    if "\\" in text or "\x00" in text:
        raise ValueError(f"{where}: must be a POSIX path")
    if text.startswith("/"):
        raise ValueError(f"{where}: must be relative")
    if ".." in text.split("/"):
        raise ValueError(f"{where}: must not contain '..'")
    is_dir = text.endswith("/")
    normalized = posixpath.normpath(text)
    if normalized == ".":
        raise ValueError(f"{where}: must name a path inside the repo")
    return normalized + "/" if is_dir else normalized


def _scopes_overlap(left: str, right: str) -> bool:
    if left == right:
        return True
    if left.endswith("/") and right.startswith(left):
        return True
    if right.endswith("/") and left.startswith(right):
        return True
    # A file scope and a directory scope naming the same path also collide.
    return left.rstrip("/") == right.rstrip("/")


def _parse_task(raw: Any, where: str) -> _Task:
    data = _require_mapping(raw, where)
    task_id = _require_id(_require_key(data, "task_id", where), f"{where}.task_id")
    repo = _require_key(data, "repo", where)
    if repo not in REPO_KINDS:
        raise ValueError(f"{where}.repo: must be one of {list(REPO_KINDS)}")
    budget = _require_int(
        _require_key(data, "budget_cents", where), f"{where}.budget_cents", minimum=1
    )
    raw_scope = _require_list(
        _require_key(data, "file_scope", where), f"{where}.file_scope"
    )
    scope = tuple(
        _normalize_scope(entry, f"{where}.file_scope[{index}]")
        for index, entry in enumerate(raw_scope)
    )
    graded = data.get("graded", False)
    if not isinstance(graded, bool):
        raise TypeError(f"{where}.graded: must be a bool")
    return _Task(task_id, repo, budget, scope, graded)


def _check_scopes(wave_id: str, tasks: Sequence[_Task]) -> list[Violation]:
    violations: list[Violation] = []
    for task in tasks:
        if task.graded and not task.file_scope:
            violations.append(
                Violation(
                    GRADED_SCOPE_MISSING,
                    wave_id,
                    task.task_id,
                    "Graded task must declare a file scope",
                )
            )
    for i, first in enumerate(tasks):
        for second in tasks[i + 1 :]:
            if first.repo != second.repo:
                continue
            for left in first.file_scope:
                for right in second.file_scope:
                    if _scopes_overlap(left, right):
                        violations.append(
                            Violation(
                                FILE_SCOPE_OVERLAP,
                                wave_id,
                                first.task_id,
                                f"{left!r} overlaps {right!r} of task "
                                f"{second.task_id!r} in the {first.repo}",
                            )
                        )
    return violations


def _check_approval(
    raw: Any, wave_id: str, total: int, where: str, seen_tokens: dict[str, str]
) -> list[Violation]:
    if raw is None:
        return [
            Violation(APPROVAL_MISSING, wave_id, "", "no human spend-approval token")
        ]
    data = _require_mapping(raw, where)
    token_id = _require_key(data, "token_id", where)
    approved_by = _require_key(data, "approved_by", where)
    bound_wave = _require_key(data, "wave_id", where)
    max_spend = _require_int(
        _require_key(data, "max_spend_cents", where),
        f"{where}.max_spend_cents",
        minimum=0,
    )
    if not isinstance(token_id, str):
        raise TypeError(f"{where}.token_id: must be a string")
    if not isinstance(approved_by, str):
        raise TypeError(f"{where}.approved_by: must be a string")
    if not isinstance(bound_wave, str):
        raise TypeError(f"{where}.wave_id: must be a string")

    violations: list[Violation] = []
    if not _TOKEN_RE.match(token_id):
        violations.append(
            Violation(
                APPROVAL_MALFORMED_TOKEN,
                wave_id,
                "",
                f"token {token_id!r} does not match 'apr-' + 6-64 [a-z0-9-]",
            )
        )
    if approved_by != _HUMAN_APPROVER:
        violations.append(
            Violation(
                APPROVAL_NOT_HUMAN,
                wave_id,
                "",
                f"approved_by is {approved_by!r}, expected 'human'",
            )
        )
    if bound_wave != wave_id:
        violations.append(
            Violation(
                APPROVAL_WAVE_MISMATCH,
                wave_id,
                "",
                f"token is bound to wave {bound_wave!r}",
            )
        )
    if max_spend < total:
        violations.append(
            Violation(
                APPROVAL_INSUFFICIENT,
                wave_id,
                "",
                f"approved {max_spend} cents but wave spends {total} cents",
            )
        )
    if token_id in seen_tokens:
        violations.append(
            Violation(
                APPROVAL_TOKEN_REUSED,
                wave_id,
                "",
                f"token {token_id!r} already used by wave {seen_tokens[token_id]!r}",
            )
        )
    else:
        seen_tokens[token_id] = wave_id
    return violations


def validate_wave_dispatch_manifest(
    manifest: Mapping[str, Any], *, max_wave_budget_cents: int
) -> WaveDispatchReport:
    """Validate ``manifest`` and return a deterministic report.

    ``max_wave_budget_cents`` is the operator ceiling that no single wave's
    ``budget_cap_cents`` may exceed.  See the module docstring for the
    manifest shape and the split between raised errors and violations.
    """

    ceiling = _require_int(
        max_wave_budget_cents, "max_wave_budget_cents", minimum=1
    )
    data = _require_mapping(manifest, "manifest")
    manifest_id = _require_id(
        _require_key(data, "manifest_id", "manifest"), "manifest.manifest_id"
    )
    waves = _require_list(_require_key(data, "waves", "manifest"), "manifest.waves")
    if not waves:
        raise ValueError("manifest.waves: must contain at least one wave")

    violations: list[Violation] = []
    totals: list[tuple[str, int]] = []
    seen_waves: set[str] = set()
    seen_tasks: set[str] = set()
    seen_tokens: dict[str, str] = {}

    for wave_index, raw_wave in enumerate(waves):
        where = f"manifest.waves[{wave_index}]"
        wave = _require_mapping(raw_wave, where)
        wave_id = _require_id(_require_key(wave, "wave_id", where), f"{where}.wave_id")
        if wave_id in seen_waves:
            raise ValueError(f"{where}.wave_id: duplicate wave id {wave_id!r}")
        seen_waves.add(wave_id)

        cap = _require_int(
            _require_key(wave, "budget_cap_cents", where),
            f"{where}.budget_cap_cents",
            minimum=1,
        )
        raw_tasks = _require_list(_require_key(wave, "tasks", where), f"{where}.tasks")
        if not raw_tasks:
            raise ValueError(f"{where}.tasks: must contain at least one task")

        tasks: list[_Task] = []
        for task_index, raw_task in enumerate(raw_tasks):
            task = _parse_task(raw_task, f"{where}.tasks[{task_index}]")
            if task.task_id in seen_tasks:
                raise ValueError(
                    f"{where}.tasks[{task_index}].task_id: "
                    f"duplicate task id {task.task_id!r}"
                )
            seen_tasks.add(task.task_id)
            tasks.append(task)

        total = sum(task.budget_cents for task in tasks)
        totals.append((wave_id, total))

        if cap > ceiling:
            violations.append(
                Violation(
                    WAVE_CAP_ABOVE_CEILING,
                    wave_id,
                    "",
                    f"cap {cap} cents exceeds ceiling {ceiling} cents",
                )
            )
        if total > cap:
            violations.append(
                Violation(
                    BUDGET_CAP_EXCEEDED,
                    wave_id,
                    "",
                    f"tasks spend {total} cents over cap {cap} cents",
                )
            )
        violations.extend(_check_scopes(wave_id, tasks))
        violations.extend(
            _check_approval(
                wave.get("approval"), wave_id, total, f"{where}.approval", seen_tokens
            )
        )

    violations.sort(key=lambda v: (v.wave_id, v.task_id, v.code, v.detail))
    return WaveDispatchReport(manifest_id, tuple(totals), tuple(violations))


def render_report(report: WaveDispatchReport) -> str:
    """Render ``report`` as plain text suitable for posting externally."""

    status = "ready to dispatch" if report.ok else "blocked"
    lines = [f"Arbos wave dispatch manifest {report.manifest_id}: {status}"]
    for wave_id, total in report.wave_totals:
        lines.append(f"- {wave_id}: {total} cents")
    for violation in report.violations:
        target = f"{violation.wave_id}/{violation.task_id}".rstrip("/")
        lines.append(f"! {violation.code} [{target}]: {violation.detail}")
    lines.append("")
    lines.append("The Ormas team")
    return "\n".join(lines)
