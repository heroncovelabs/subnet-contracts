"""Convert browser-check manifests into deterministic Graded acceptance criteria.

A manifest is a mapping::

    {"name": "Login page", "steps": [{"action": "open", "target": "/login"}, ...]}

Supported actions and the fields they need:

* ``open`` / ``assert_url`` / ``assert_visible`` / ``assert_hidden`` /
  ``click``: ``target`` (non-empty string)
* ``type`` / ``assert_text``: ``target`` and ``value`` (strings)

Each step yields one criterion with id ``C1``, ``C2``, ... in step order.
Output is stable: the same manifest always yields the same text.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

_TARGET_ONLY = {
    "open": "The page {target} opens successfully in the public repo build.",
    "click": "Clicking {target} succeeds.",
    "assert_url": "The current URL matches {target}.",
    "assert_visible": "{target} is visible.",
    "assert_hidden": "{target} is not visible.",
}
_TARGET_VALUE = {
    "type": "Typing {value} into {target} succeeds.",
    "assert_text": "{target} shows the text {value}.",
}
SUPPORTED_ACTIONS = tuple(sorted({**_TARGET_ONLY, **_TARGET_VALUE}))


class ManifestError(ValueError):
    """Raised when a manifest is structurally invalid."""


@dataclass(frozen=True)
class Criterion:
    """One Graded acceptance criterion."""

    id: str
    step: int
    action: str
    text: str


def _text(step: Mapping[str, Any], key: str, index: int) -> str:
    val = step.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ManifestError(f"step {index}: '{key}' must be a non-empty string")
    return val.strip()


def convert_manifest(manifest: Mapping[str, Any]) -> list[Criterion]:
    """Translate a manifest into ordered Graded acceptance criteria."""
    if not isinstance(manifest, Mapping):
        raise ManifestError("manifest must be a mapping")
    name = manifest.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ManifestError("'name' must be a non-empty string")
    steps = manifest.get("steps")
    if isinstance(steps, (str, bytes)) or not isinstance(steps, Sequence) or not steps:
        raise ManifestError("'steps' must be a non-empty list")
    out: list[Criterion] = []
    for i, step in enumerate(steps, start=1):
        if not isinstance(step, Mapping):
            raise ManifestError(f"step {i}: must be a mapping")
        action = step.get("action")
        if not isinstance(action, str) or (
            action not in _TARGET_ONLY and action not in _TARGET_VALUE
        ):
            raise ManifestError(f"step {i}: unsupported action {action!r}")
        target = _text(step, "target", i)
        if action in _TARGET_ONLY:
            text = _TARGET_ONLY[action].format(target=target)
        else:
            value = _text(step, "value", i)
            text = _TARGET_VALUE[action].format(target=target, value=repr(value))
        out.append(Criterion(f"C{i}", i, action, text))
    return out


def render_markdown(manifest: Mapping[str, Any]) -> str:
    """Render the criteria as a Markdown checklist signed by The Ormas team."""
    criteria = convert_manifest(manifest)
    lines = [f"# Graded criteria: {manifest['name'].strip()}", ""]
    lines += [f"- [ ] {c.id}: {c.text}" for c in criteria]
    lines += ["", "The Ormas team"]
    return "\n".join(lines) + "\n"
