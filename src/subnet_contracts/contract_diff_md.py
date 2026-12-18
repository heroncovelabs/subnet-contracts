"""Deterministic markdown rendering of capability contract diffs.

``render_manifest_diff_markdown`` consumes a JSON-compatible diff mapping::

    {
        "from_version": "1.4.0",
        "to_version": "2.0.0",
        "added": ["embed", {"name": "rerank", "description": "Cross-encoder"}],
        "removed": [{"name": "classify", "breaking": True}],
        "changed": [
            {"name": "endpoints.generate.path", "before": "/gen",
             "after": "/generate", "breaking": True},
        ],
        "breaking": ["Clients calling /gen must switch to /generate."],
        "migration_steps": ["Update the generate endpoint path.", "Drop classify."],
    }

Every key is optional. Capability entries are either a name string or a
mapping with a ``name`` (or ``field``, as produced by
:func:`subnet_contracts.manifest.diff_manifests`) plus optional
``description`` and ``breaking`` keys; changed entries may also carry
``before`` and ``after`` values. Added, removed and changed entries are
sorted by name; breaking alerts and migration steps keep their given order.

All untrusted text is collapsed to a single line and markdown-escaped. Only
the Python standard library is used.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["render_manifest_diff_markdown"]

_ALLOWED_KEYS = frozenset(
    {"from_version", "to_version", "added", "removed", "changed", "breaking", "migration_steps"}
)
_CAPABILITY_SECTIONS = (
    ("added", "Added capabilities"),
    ("removed", "Removed capabilities"),
    ("changed", "Changed capabilities"),
)
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def _escape(value: Any) -> str:
    """Collapse whitespace and escape markdown control characters."""
    text = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def _format_value(value: Any) -> str:
    if isinstance(value, str):
        return _escape(value)
    return _escape(json.dumps(value, sort_keys=True, ensure_ascii=False))


def _non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value


def _list(diff: Mapping, key: str) -> list:
    value = diff.get(key, [])
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{key}: must be a list")
    return list(value)


def _entry(item: Any, label: str) -> dict:
    """Normalize a capability entry to ``name``/``description``/``breaking``/values."""
    if isinstance(item, str):
        return {"name": _non_empty_str(item, label), "description": None, "breaking": False}
    if not isinstance(item, Mapping):
        raise ValueError(f"{label}: must be a string or an object")
    name = item.get("name", item.get("field"))
    description = item.get("description")
    if description is not None:
        description = _non_empty_str(description, f"{label}.description")
    breaking = item.get("breaking", False)
    if not isinstance(breaking, bool):
        raise ValueError(f"{label}.breaking: must be a boolean")
    entry = {
        "name": _non_empty_str(name, f"{label}.name"),
        "description": description,
        "breaking": breaking,
    }
    for side in ("before", "after"):
        if side in item:
            entry[side] = item[side]
    return entry


def _render_entry(entry: dict) -> str:
    line = f"- {_escape(entry['name'])}"
    if "before" in entry or "after" in entry:
        before = _format_value(entry["before"]) if "before" in entry else "(unset)"
        after = _format_value(entry["after"]) if "after" in entry else "(unset)"
        line += f": {before} → {after}"
    if entry["description"] is not None:
        line += f" — {_escape(entry['description'])}"
    if entry["breaking"]:
        line += " **(breaking)**"
    return line


def render_manifest_diff_markdown(diff_dict: Any, *, title: str = "Contract Diff") -> str:
    """Render a capability contract diff as deterministic markdown.

    Raises TypeError if ``diff_dict`` is not a mapping and ValueError for
    unknown keys or malformed entries. Error messages name the offending key
    without echoing its value.
    """
    if not isinstance(diff_dict, Mapping):
        raise TypeError("diff_dict: must be a mapping")
    if not set(diff_dict) <= _ALLOWED_KEYS:
        raise ValueError("diff_dict: unsupported keys present")
    _non_empty_str(title, "title")

    sections = {
        key: sorted(
            (_entry(item, f"{key}[{index}]") for index, item in enumerate(_list(diff_dict, key))),
            key=lambda entry: entry["name"],
        )
        for key, _ in _CAPABILITY_SECTIONS
    }
    alerts = [
        _non_empty_str(alert, f"breaking[{index}]")
        for index, alert in enumerate(_list(diff_dict, "breaking"))
    ]
    steps = [
        _non_empty_str(step, f"migration_steps[{index}]")
        for index, step in enumerate(_list(diff_dict, "migration_steps"))
    ]

    lines = [f"# {_escape(title)}", ""]
    versions = [
        f"{label}: {_escape(_non_empty_str(diff_dict[key], key))}"
        for key, label in (("from_version", "From"), ("to_version", "To"))
        if key in diff_dict
    ]
    if versions:
        lines += [" | ".join(versions), ""]
    lines += [
        f"- Added: {len(sections['added'])}",
        f"- Removed: {len(sections['removed'])}",
        f"- Changed: {len(sections['changed'])}",
        f"- Breaking alerts: {len(alerts)}",
        "",
    ]

    if alerts:
        noun = "change" if len(alerts) == 1 else "changes"
        lines += [
            "## Breaking changes",
            "",
            "> [!WARNING]",
            f"> {len(alerts)} breaking {noun} may require client updates.",
            "",
        ]
        lines += [f"- {_escape(alert)}" for alert in alerts]
        lines.append("")

    for key, heading in _CAPABILITY_SECTIONS:
        if sections[key]:
            lines += [f"## {heading}", ""]
            lines += [_render_entry(entry) for entry in sections[key]]
            lines.append("")

    if steps:
        lines += ["## Migration steps", ""]
        lines += [f"{number}. {_escape(step)}" for number, step in enumerate(steps, 1)]
        lines.append("")

    if not alerts and not steps and not any(sections.values()):
        lines += ["No contract changes.", ""]

    return "\n".join(lines)
