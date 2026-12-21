"""Validate a neighbor-subnet Gamma pilot scope for Graded review.

A scope is a mapping with ``pilot_id``, ``repo_visibility`` ("public repo" or
"private repo"), ``license`` (SPDX identifier), and ``tasks`` (a list of
mappings with ``id`` and ``verification_command``).  Checks: bounded task
count, explicit verification commands, and license compatibility.

Deterministic, standard library only.  Signed: The Ormas team.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

PUBLIC_REPO = "public repo"
PRIVATE_REPO = "private repo"
VISIBILITIES = (PUBLIC_REPO, PRIVATE_REPO)

DEFAULT_MIN_TASKS = 1
DEFAULT_MAX_TASKS = 10

PUBLIC_LICENSES = frozenset(
    {"MIT", "APACHE-2.0", "BSD-2-CLAUSE", "BSD-3-CLAUSE", "ISC", "MPL-2.0", "UNLICENSE", "0BSD"}
)
PRIVATE_LICENSES = PUBLIC_LICENSES | frozenset({"PROPRIETARY"})

_PLACEHOLDERS = frozenset(
    {"tbd", "todo", "n/a", "na", "none", "null", "manual", "later", "-", "?", "pending"}
)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _command_error(command: Any) -> str | None:
    if not isinstance(command, str):
        return "verification_command must be a string"
    text = command.strip()
    if not text:
        return "verification_command must not be empty"
    if text.lower() in _PLACEHOLDERS:
        return "verification_command must be explicit, not a placeholder"
    if "\n" in text or "\r" in text:
        return "verification_command must be a single line"
    return None


def validate_pilot_scope(
    scope: Any,
    *,
    min_tasks: int = DEFAULT_MIN_TASKS,
    max_tasks: int = DEFAULT_MAX_TASKS,
    public_licenses: Iterable[str] = PUBLIC_LICENSES,
    private_licenses: Iterable[str] = PRIVATE_LICENSES,
) -> dict[str, Any]:
    """Return ``{"valid", "task_count", "errors"}`` for a pilot scope.

    Raises ``ValueError`` for invalid bounds.  Invalid scope content is
    reported in ``errors`` (sorted insertion order is deterministic).
    """
    if not _is_int(min_tasks) or not _is_int(max_tasks) or min_tasks < 0 or max_tasks < min_tasks:
        raise ValueError("invalid task bounds")
    public_set = {str(x).upper() for x in public_licenses}
    private_set = {str(x).upper() for x in private_licenses}

    errors: list[str] = []
    if not isinstance(scope, Mapping):
        return {"valid": False, "task_count": 0, "errors": ["scope must be a mapping"]}

    pilot_id = scope.get("pilot_id")
    if not isinstance(pilot_id, str) or not pilot_id.strip():
        errors.append("pilot_id must be a non-empty string")

    visibility = scope.get("repo_visibility")
    if visibility not in VISIBILITIES:
        errors.append("repo_visibility must be 'public repo' or 'private repo'")

    lic = scope.get("license")
    if not isinstance(lic, str) or not lic.strip():
        errors.append("license must be a non-empty string")
    elif visibility in VISIBILITIES:
        allowed = public_set if visibility == PUBLIC_REPO else private_set
        if lic.strip().upper() not in allowed:
            errors.append(f"license {lic.strip()!r} is not compatible with {visibility}")

    tasks = scope.get("tasks")
    count = 0
    if not isinstance(tasks, (list, tuple)):
        errors.append("tasks must be a list")
    else:
        count = len(tasks)
        if count < min_tasks:
            errors.append(f"task count {count} is below minimum {min_tasks}")
        if count > max_tasks:
            errors.append(f"task count {count} exceeds maximum {max_tasks}")
        seen: set[str] = set()
        for i, task in enumerate(tasks):
            if not isinstance(task, Mapping):
                errors.append(f"tasks[{i}] must be a mapping")
                continue
            tid = task.get("id")
            if not isinstance(tid, str) or not tid.strip():
                errors.append(f"tasks[{i}].id must be a non-empty string")
            elif tid in seen:
                errors.append(f"tasks[{i}].id {tid!r} is duplicated")
            else:
                seen.add(tid)
            err = _command_error(task.get("verification_command"))
            if err:
                errors.append(f"tasks[{i}].{err}")

    return {"valid": not errors, "task_count": count, "errors": errors}
