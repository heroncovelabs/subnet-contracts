"""Deterministic diff of two capability sets with breaking-change flags.

A capability set maps capability names to ``MAJOR.MINOR.PATCH`` versions::

    {"generate": "1.4.0", "embed": "0.3.1"}

``diff_capability_sets(before_caps, after_caps)`` classifies every name::

    {
        "added": [{"name": "rerank", "version": "1.0.0"}],
        "removed": [{"name": "embed", "version": "0.3.1"}],
        "upgraded": [{"name": "generate", "before": "1.4.0", "after": "2.0.0",
                      "level": "major", "breaking": True}],
        "downgraded": [],
        "unchanged": ["search"],
        "breaking": True,
        "breaking_changes": ["embed", "generate"],
    }

Breaking rules (consumers of ``before_caps`` may stop working):

- a removed capability is always breaking;
- a downgraded capability is always breaking;
- an upgrade is breaking when it leaves the caret (``^``) range of the old
  version: the major part changes, or the minor part changes while major is
  0, or the patch part changes while major and minor are 0;
- an added capability is never breaking.

Every list is sorted by capability name, so the result depends only on the
contents of the inputs, never on their iteration order. Malformed input raises
TypeError or ValueError naming the offending side and capability without
echoing its value.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .manifest import _SEMVER_RE

__all__ = ["diff_capability_sets"]

Version = tuple[int, int, int]


def _parse_caps(caps: Any, side: str) -> dict[str, Version]:
    if not isinstance(caps, Mapping):
        raise TypeError(f"{side}: must be a mapping of capability name to version")
    parsed: dict[str, Version] = {}
    for name, version in caps.items():
        if not isinstance(name, str) or not name:
            raise ValueError(f"{side}: capability names must be non-empty strings")
        if not isinstance(version, str) or not _SEMVER_RE.match(version):
            raise ValueError(f"{side}.{name}: must be a MAJOR.MINOR.PATCH version string")
        major, minor, patch = (int(part) for part in version.split("."))
        parsed[name] = (major, minor, patch)
    return parsed


def _format(version: Version) -> str:
    return ".".join(str(part) for part in version)


def _change_level(old: Version, new: Version) -> str:
    """Name the most significant version part that differs between ``old`` and ``new``."""
    for level, a, b in zip(("major", "minor", "patch"), old, new):
        if a != b:
            return level
    raise AssertionError("versions are equal")


def _upgrade_is_breaking(old: Version, new: Version) -> bool:
    """True when ``new`` falls outside the caret range ``^old``."""
    major, minor, _ = old
    if major:
        return new[0] != major
    if minor:
        return new[:2] != old[:2]
    return new != old


def diff_capability_sets(before_caps: Any, after_caps: Any) -> dict:
    """Classify capabilities as added, removed, upgraded, downgraded or unchanged.

    See the module docstring for the result shape and breaking rules.
    """
    before = _parse_caps(before_caps, "before_caps")
    after = _parse_caps(after_caps, "after_caps")

    added: list[dict] = []
    removed: list[dict] = []
    upgraded: list[dict] = []
    downgraded: list[dict] = []
    unchanged: list[str] = []
    breaking_changes: list[str] = []

    for name in sorted(before.keys() | after.keys()):
        if name not in before:
            added.append({"name": name, "version": _format(after[name])})
            continue
        if name not in after:
            removed.append({"name": name, "version": _format(before[name])})
            breaking_changes.append(name)
            continue

        old, new = before[name], after[name]
        if old == new:
            unchanged.append(name)
            continue

        is_upgrade = new > old
        breaking = _upgrade_is_breaking(old, new) if is_upgrade else True
        entry = {
            "name": name,
            "before": _format(old),
            "after": _format(new),
            "level": _change_level(old, new),
            "breaking": breaking,
        }
        (upgraded if is_upgrade else downgraded).append(entry)
        if breaking:
            breaking_changes.append(name)

    return {
        "added": added,
        "removed": removed,
        "upgraded": upgraded,
        "downgraded": downgraded,
        "unchanged": unchanged,
        "breaking": bool(breaking_changes),
        "breaking_changes": breaking_changes,
    }
