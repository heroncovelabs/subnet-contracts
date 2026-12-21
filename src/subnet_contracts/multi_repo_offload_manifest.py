"""Multi-repo offload manifest validator for candidate Graded tasks.

A manifest is a list of partner repo entries::

    {"repo": "partner-a", "visibility": "public repo",
     "tasks": [{"task_id": "t1", "path": "src/a.py"}]}

``visibility`` is ``"public repo"`` or ``"private repo"``.  Invariants:

* repo names are unique (case-insensitive);
* task ids are unique within the whole manifest;
* task paths are unique across the whole manifest after normalisation
  (backslashes to ``/``, ``.`` segments and duplicate slashes removed,
  case-folded); paths must be relative and must not contain ``..``.

Pure standard library, deterministic, inputs are never mutated.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

VISIBILITIES = ("public repo", "private repo")


def normalize_path(path: str) -> str:
    """Return the canonical form of a task path, or raise ValueError/TypeError."""
    if not isinstance(path, str):
        raise TypeError("path must be a string")
    text = path.strip().replace("\\", "/")
    if not text:
        raise ValueError("path must not be empty")
    if text.startswith("/"):
        raise ValueError("path must be relative")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts:
        raise ValueError("path must not be empty")
    if ".." in parts:
        raise ValueError("path must not contain '..'")
    return "/".join(parts).casefold()


def _nonempty_str(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label} must not be empty")
    return text


def validate_manifest(repos: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validate a manifest and aggregate Graded tasks across repos.

    Raises TypeError for wrongly typed input. Invariant violations are
    returned as sorted ``errors`` strings; ``valid`` is True when none exist.
    """
    if isinstance(repos, (str, bytes)) or not isinstance(repos, Sequence):
        raise TypeError("repos must be a sequence of mappings")
    errors: List[str] = []
    seen_repos: Dict[str, str] = {}
    seen_ids: Dict[str, str] = {}
    seen_paths: Dict[str, str] = {}
    per_repo: Dict[str, int] = {}
    tasks_out: List[Dict[str, str]] = []
    counts = {"public repo": 0, "private repo": 0}

    for entry in repos:
        if not isinstance(entry, Mapping):
            raise TypeError("each repo entry must be a mapping")
        name = _nonempty_str(entry.get("repo"), "repo")
        visibility = entry.get("visibility")
        if visibility not in VISIBILITIES:
            raise ValueError(
                f"visibility for {name} must be 'public repo' or 'private repo'"
            )
        tasks = entry.get("tasks")
        if isinstance(tasks, (str, bytes)) or not isinstance(tasks, Sequence):
            raise TypeError(f"tasks for {name} must be a sequence")
        key = name.casefold()
        if key in seen_repos:
            errors.append(f"duplicate repo: {name}")
        else:
            seen_repos[key] = name
        counts[visibility] += 1
        per_repo[name] = per_repo.get(name, 0) + len(tasks)
        for task in tasks:
            if not isinstance(task, Mapping):
                raise TypeError(f"task in {name} must be a mapping")
            task_id = _nonempty_str(task.get("task_id"), "task_id")
            norm = normalize_path(task.get("path"))  # type: ignore[arg-type]
            if task_id in seen_ids:
                errors.append(
                    f"duplicate task_id: {task_id} ({seen_ids[task_id]} and {name})"
                )
            else:
                seen_ids[task_id] = name
            if norm in seen_paths:
                errors.append(
                    f"duplicate path: {norm} ({seen_paths[norm]} and {name})"
                )
            else:
                seen_paths[norm] = name
            tasks_out.append({"repo": name, "task_id": task_id, "path": norm})

    tasks_out.sort(key=lambda t: (t["repo"], t["path"], t["task_id"]))
    errors.sort()
    return {
        "valid": not errors,
        "errors": errors,
        "repo_count": len(repos),
        "public_repo_count": counts["public repo"],
        "private_repo_count": counts["private repo"],
        "graded_task_count": len(tasks_out),
        "tasks_per_repo": dict(sorted(per_repo.items())),
        "tasks": tasks_out,
    }
