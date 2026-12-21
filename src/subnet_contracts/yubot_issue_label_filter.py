"""Deterministic issue label and complexity filter for Yubot.

:func:`select_graded_candidates` picks a bounded list of public repo issues
that are suitable for Graded work, and skips issues that are manual-only.

Issue mapping fields (all optional except ``number``):

* ``number``: positive int (bool rejected).
* ``labels``: list of label names (str) or mappings with a ``name`` key.
* ``complexity``: int 1..10; if absent it is read from a ``complexity:N``
  label.
* ``repo_visibility``: ``"public"`` or ``"private"`` (default ``"public"``).
  Only public repo issues are selected.
* ``state``: ``"open"`` (default) or anything else (skipped).

Label matching is case-insensitive and ignores surrounding whitespace.
Selection is deterministic: eligible issues are ordered by ascending
complexity, then ascending number, and truncated to ``limit``.  Inputs are
never mutated and no clock, network or randomness is used.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

MANUAL_ONLY_LABELS = frozenset({"manual-only", "manual", "needs-human", "no-automation"})
GRADED_LABELS = frozenset({"graded", "yubot:graded"})
COMPLEXITY_PREFIX = "complexity:"
MIN_COMPLEXITY = 1
MAX_COMPLEXITY = 10
DEFAULT_LIMIT = 10
MAX_LIMIT = 100


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    return value


def normalize_labels(labels: Any) -> List[str]:
    """Return sorted unique lowercase label names."""
    if labels is None:
        return []
    if isinstance(labels, (str, bytes)) or not isinstance(labels, Iterable):
        raise TypeError("labels must be a list of labels")
    out = set()
    for item in labels:
        if isinstance(item, Mapping):
            item = item.get("name")
        if not isinstance(item, str):
            raise TypeError("each label must be a string or a mapping with a string name")
        name = item.strip().lower()
        if name:
            out.add(name)
    return sorted(out)


def issue_complexity(issue: Mapping[str, Any]) -> Optional[int]:
    """Return the issue complexity, or None when absent or out of range."""
    value = issue.get("complexity")
    if value is None:
        for label in normalize_labels(issue.get("labels")):
            if label.startswith(COMPLEXITY_PREFIX):
                text = label[len(COMPLEXITY_PREFIX):].strip()
                if text.isascii() and text.isdigit():
                    value = int(text)
                    break
    if value is None:
        return None
    value = _int(value, "complexity")
    if value < MIN_COMPLEXITY or value > MAX_COMPLEXITY:
        return None
    return value


def classify_issue(issue: Mapping[str, Any], min_complexity: int = MIN_COMPLEXITY,
                   max_complexity: int = MAX_COMPLEXITY) -> Dict[str, Any]:
    """Classify one issue; returns number, eligible, reason and complexity."""
    if not isinstance(issue, Mapping):
        raise TypeError("issue must be a mapping")
    number = _int(issue.get("number"), "number")
    if number <= 0:
        raise ValueError("number must be positive")
    labels = normalize_labels(issue.get("labels"))
    complexity = issue_complexity(issue)

    def result(eligible: bool, reason: str) -> Dict[str, Any]:
        return {"number": number, "eligible": eligible, "reason": reason,
                "complexity": complexity}

    visibility = str(issue.get("repo_visibility", "public")).strip().lower()
    if visibility != "public":
        return result(False, "not_public_repo")
    if str(issue.get("state", "open")).strip().lower() != "open":
        return result(False, "not_open")
    if MANUAL_ONLY_LABELS.intersection(labels):
        return result(False, "manual_only")
    if not GRADED_LABELS.intersection(labels):
        return result(False, "not_graded")
    if complexity is None:
        return result(False, "missing_complexity")
    if complexity < min_complexity or complexity > max_complexity:
        return result(False, "complexity_out_of_range")
    return result(True, "eligible")


def select_graded_candidates(issues: Iterable[Mapping[str, Any]], limit: int = DEFAULT_LIMIT,
                             min_complexity: int = MIN_COMPLEXITY,
                             max_complexity: int = MAX_COMPLEXITY) -> Dict[str, Any]:
    """Select up to ``limit`` Graded public repo candidates.

    Returns ``{"selected": [...], "skipped": [...], "limit": limit}`` where
    ``selected`` holds issue numbers in selection order and ``skipped`` holds
    ``{"number", "reason"}`` entries in input order (issues dropped by the
    bound use reason ``over_limit``).  Duplicate numbers keep the first one.
    """
    limit = _int(limit, "limit")
    if limit < 0 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be between 0 and {MAX_LIMIT}")
    min_complexity = _int(min_complexity, "min_complexity")
    max_complexity = _int(max_complexity, "max_complexity")
    if min_complexity > max_complexity:
        raise ValueError("min_complexity must not exceed max_complexity")
    if isinstance(issues, (str, bytes, Mapping)) or not isinstance(issues, Iterable):
        raise TypeError("issues must be an iterable of mappings")

    seen = set()
    skipped: List[Dict[str, Any]] = []
    eligible: List[Dict[str, Any]] = []
    for issue in issues:
        info = classify_issue(issue, min_complexity, max_complexity)
        if info["number"] in seen:
            skipped.append({"number": info["number"], "reason": "duplicate"})
            continue
        seen.add(info["number"])
        if info["eligible"]:
            eligible.append(info)
        else:
            skipped.append({"number": info["number"], "reason": info["reason"]})
    ranked = sorted(eligible, key=lambda i: (i["complexity"], i["number"]))
    for info in ranked[limit:]:
        skipped.append({"number": info["number"], "reason": "over_limit"})
    return {"selected": [i["number"] for i in ranked[:limit]], "skipped": skipped,
            "limit": limit}
