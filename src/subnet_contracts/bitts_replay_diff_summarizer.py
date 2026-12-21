"""Replay diff summarizer for Bitts / SN114 fixtures.

Compares expected and actual fixture outputs (JSON-like values keyed by
fixture name) between the public repo and private repo replay runs and ranks
deterministic failure causes for Graded review.  Pure standard library; no
clock, randomness or I/O.

Causes, in tie-break priority order: ``missing_fixture``,
``unexpected_fixture``, ``type_mismatch``, ``missing_key``, ``unexpected_key``,
``length_mismatch``, ``value_mismatch``.  Ranking is by count (descending),
then priority, then name.
"""
from __future__ import annotations

from typing import Any

__all__ = ["CAUSES", "diff_values", "summarize_replay_diff", "render_markdown"]

CAUSES: tuple[str, ...] = (
    "missing_fixture",
    "unexpected_fixture",
    "type_mismatch",
    "missing_key",
    "unexpected_key",
    "length_mismatch",
    "value_mismatch",
)

_SCALARS = (str, int, float, bool, type(None))


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    raise TypeError(f"unsupported value type: {type(value).__name__}")


def diff_values(expected: Any, actual: Any, path: str = "$") -> list[dict[str, str]]:
    """Return sorted difference records ``{"path", "cause"}`` for two values."""
    out: list[dict[str, str]] = []
    _walk(expected, actual, path, out)
    out.sort(key=lambda d: (d["path"], d["cause"]))
    return out


def _walk(exp: Any, act: Any, path: str, out: list[dict[str, str]]) -> None:
    et, at = _type_name(exp), _type_name(act)
    if et != at:
        out.append({"path": path, "cause": "type_mismatch"})
        return
    if et == "object":
        for key in exp:
            if not isinstance(key, str):
                raise TypeError("object keys must be strings")
        for key in act:
            if not isinstance(key, str):
                raise TypeError("object keys must be strings")
        for key in sorted(set(exp) | set(act)):
            sub = f"{path}.{key}"
            if key not in act:
                out.append({"path": sub, "cause": "missing_key"})
            elif key not in exp:
                out.append({"path": sub, "cause": "unexpected_key"})
            else:
                _walk(exp[key], act[key], sub, out)
    elif et == "array":
        if len(exp) != len(act):
            out.append({"path": path, "cause": "length_mismatch"})
            return
        for i, (e, a) in enumerate(zip(exp, act)):
            _walk(e, a, f"{path}[{i}]", out)
    elif exp != act:
        out.append({"path": path, "cause": "value_mismatch"})


def summarize_replay_diff(
    expected: dict[str, Any], actual: dict[str, Any]
) -> dict[str, Any]:
    """Compare fixture maps and return a deterministic summary.

    Raises ``TypeError`` if either input is not a dict with string keys or
    contains unsupported value types.
    """
    for name, value in (("expected", expected), ("actual", actual)):
        if not isinstance(value, dict):
            raise TypeError(f"{name} must be a dict of fixture name to output")
        if not all(isinstance(k, str) and k for k in value):
            raise TypeError(f"{name} fixture names must be non-empty strings")

    fixtures: list[dict[str, Any]] = []
    counts = {c: 0 for c in CAUSES}
    matched = 0
    for name in sorted(set(expected) | set(actual)):
        if name not in actual:
            diffs = [{"path": "$", "cause": "missing_fixture"}]
        elif name not in expected:
            diffs = [{"path": "$", "cause": "unexpected_fixture"}]
        else:
            diffs = diff_values(expected[name], actual[name])
        if not diffs:
            matched += 1
            continue
        for d in diffs:
            counts[d["cause"]] += 1
        fixtures.append({"fixture": name, "differences": diffs})

    ranked = sorted(
        ((c, n) for c, n in counts.items() if n),
        key=lambda cn: (-cn[1], CAUSES.index(cn[0]), cn[0]),
    )
    return {
        "status": "match" if not fixtures else "mismatch",
        "total_fixtures": matched + len(fixtures),
        "matched_fixtures": matched,
        "failed_fixtures": len(fixtures),
        "ranked_causes": [
            {"rank": i + 1, "cause": c, "count": n} for i, (c, n) in enumerate(ranked)
        ],
        "fixtures": fixtures,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    """Render a summary as Markdown, signed by The Ormas team."""
    lines = [
        "# Replay diff summary",
        "",
        f"Status: {summary['status']}",
        f"Fixtures: {summary['matched_fixtures']}/{summary['total_fixtures']} matched "
        "between public repo and private repo (Graded)",
        "",
        "## Ranked causes",
    ]
    if not summary["ranked_causes"]:
        lines.append("- none")
    for rc in summary["ranked_causes"]:
        lines.append(f"{rc['rank']}. {rc['cause']}: {rc['count']}")
    lines += ["", "## Failed fixtures"]
    if not summary["fixtures"]:
        lines.append("- none")
    for fx in summary["fixtures"]:
        for d in fx["differences"]:
            lines.append(f"- {fx['fixture']} {d['path']}: {d['cause']}")
    lines += ["", "The Ormas team", ""]
    return "\n".join(lines)
