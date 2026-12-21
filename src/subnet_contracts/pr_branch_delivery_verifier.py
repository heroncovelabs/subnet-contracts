"""Client-side verifier for delivered PR branch metadata.

Checks three things, deterministically and without touching git or the network:

* base commit ancestry: the expected base commit is the declared base and is
  reachable from the head commit through the supplied commit graph;
* allowed path compliance: every changed path is inside the allowed paths
  (an empty allowed list means no restriction) and not in the immutable paths;
* acceptance verdict status: the verdict is for the same head commit and its
  status satisfies the required level (Graded deliveries need "accepted").

Metadata shape (plain dict)::

    {"base_commit": "<sha>", "head_commit": "<sha>",
     "commits": [{"sha": "<sha>", "parents": ["<sha>", ...]}, ...],
     "changed_paths": ["a/b.py", ...],
     "verdict": {"status": "accepted", "head_commit": "<sha>"}}

Public repo and private repo deliveries share the same metadata shape.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

REJECTED_STATUSES = frozenset({"rejected", "failed", "error"})


@dataclass(frozen=True)
class DeliveryVerdict:
    ok: bool
    errors: tuple = ()
    base_ancestry_ok: bool = False
    paths_ok: bool = False
    verdict_ok: bool = False
    violating_paths: tuple = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "base_ancestry_ok": self.base_ancestry_ok,
            "paths_ok": self.paths_ok,
            "verdict_ok": self.verdict_ok,
            "violating_paths": list(self.violating_paths),
        }


def normalize_path(path: Any) -> str:
    """Normalize a repo-relative path; raise ValueError if unsafe."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a non-empty string")
    p = path.strip().replace("\\", "/")
    if p.startswith("/") or (len(p) > 1 and p[1] == ":"):
        raise ValueError(f"absolute path not allowed: {path!r}")
    parts = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise ValueError(f"path traversal not allowed: {path!r}")
        parts.append(seg)
    if not parts:
        raise ValueError(f"empty path: {path!r}")
    return "/".join(parts)


def path_matches(path: str, rule: str) -> bool:
    """True if ``path`` equals ``rule`` or lies under directory ``rule``."""
    return path == rule or path.startswith(rule.rstrip("/") + "/")


def is_ancestor(graph: Mapping[str, Iterable[str]], ancestor: str, head: str) -> bool:
    """Whether ``ancestor`` is reachable from ``head`` (a commit is its own ancestor)."""
    seen = set()
    stack = [head]
    while stack:
        cur = stack.pop()
        if cur == ancestor:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(graph.get(cur, ()))
    return False


def _graph(commits: Any) -> dict:
    if not isinstance(commits, (list, tuple)):
        raise ValueError("commits must be a list")
    graph = {}
    for c in commits:
        if not isinstance(c, Mapping) or not isinstance(c.get("sha"), str) or not c["sha"]:
            raise ValueError("each commit needs a string sha")
        parents = c.get("parents", [])
        if not isinstance(parents, (list, tuple)) or not all(isinstance(x, str) for x in parents):
            raise ValueError("commit parents must be a list of strings")
        graph[c["sha"]] = tuple(parents)
    return graph


def verify_pr_branch_delivery(
    metadata: Any,
    expected_base_commit: str,
    allowed_paths: Iterable[str] = (),
    immutable_paths: Iterable[str] = (),
    required_status: str = "accepted",
) -> DeliveryVerdict:
    """Verify delivered PR branch metadata; never raises on bad metadata."""
    errors = []
    if not isinstance(metadata, Mapping):
        return DeliveryVerdict(False, ("metadata must be a mapping",))

    # Ancestry
    ancestry_ok = False
    base = metadata.get("base_commit")
    head = metadata.get("head_commit")
    if not isinstance(base, str) or not base:
        errors.append("missing base_commit")
    elif not isinstance(head, str) or not head:
        errors.append("missing head_commit")
    elif base != expected_base_commit:
        errors.append("base_commit does not match expected base commit")
    else:
        try:
            graph = _graph(metadata.get("commits", []))
        except ValueError as exc:
            errors.append(str(exc))
        else:
            if is_ancestor(graph, base, head):
                ancestry_ok = True
            else:
                errors.append("base commit is not an ancestor of head commit")

    # Paths
    paths_ok = False
    violating = []
    try:
        allowed = [normalize_path(p) for p in allowed_paths]
        immutable = [normalize_path(p) for p in immutable_paths]
    except ValueError as exc:
        allowed, immutable = [], []
        errors.append(f"invalid path rule: {exc}")
    else:
        changed = metadata.get("changed_paths")
        if not isinstance(changed, (list, tuple)):
            errors.append("changed_paths must be a list")
        else:
            bad_input = False
            for raw in changed:
                try:
                    p = normalize_path(raw)
                except ValueError as exc:
                    errors.append(f"invalid changed path: {exc}")
                    bad_input = True
                    continue
                if any(path_matches(p, r) for r in immutable) or (
                    allowed and not any(path_matches(p, r) for r in allowed)
                ):
                    violating.append(p)
            if violating:
                errors.append(
                    "changed paths outside allowed policy: " + ", ".join(sorted(set(violating)))
                )
            paths_ok = not violating and not bad_input

    # Verdict
    verdict_ok = False
    verdict = metadata.get("verdict")
    if not isinstance(verdict, Mapping):
        errors.append("missing verdict")
    else:
        status = verdict.get("status")
        status = status.strip().lower() if isinstance(status, str) else None
        if status is None:
            errors.append("verdict status missing")
        elif verdict.get("head_commit") != head:
            errors.append("verdict head_commit does not match head commit")
        elif status in REJECTED_STATUSES:
            errors.append(f"verdict status is {status}")
        elif status != required_status.strip().lower():
            errors.append(f"verdict status {status} does not satisfy {required_status}")
        else:
            verdict_ok = True

    return DeliveryVerdict(
        ok=not errors,
        errors=tuple(errors),
        base_ancestry_ok=ancestry_ok,
        paths_ok=paths_ok,
        verdict_ok=verdict_ok,
        violating_paths=tuple(sorted(set(violating))),
    )
