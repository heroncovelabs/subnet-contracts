"""Deterministic installation manifests for Arbos Bot Bridge skills.

The public entry points are :func:`build_installer_plan`,
:func:`render_manifest_json` and :func:`render_install_markdown`.

Spec shape
----------
A skill spec is a mapping with exactly these keys (``env_vars`` and
``scopes`` are optional)::

    {
        "skill_id": "weather-digest",
        "version": "1.4.0",
        "source": "public repo",
        "env_vars": ["WEATHER_API_BASE_URL"],
        "scopes": ["feeds:read"],
    }

``skill_id`` is a lowercase slug, ``version`` is ``MAJOR.MINOR.PATCH`` and
``source`` is either ``"public repo"`` or ``"private repo"``.  Env var names
are upper-case identifiers and scopes are ``resource:action`` pairs.

The plan only ever carries env var *names*, never values: unknown spec keys
(such as a ``secrets`` or ``values`` mapping) are rejected, and the name and
scope grammars cannot hold ``=`` or whitespace, so a ``NAME=value`` pair is
rejected too.  Every skill needs the bridge base env vars and scopes; a
private repo source additionally needs a repository read token and scope.
Duplicates within a spec list are rejected; overlap with the base
requirements is merged.  Names and scopes are sorted, so equal specs produce
byte-identical manifests.  Inputs are never mutated.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "InstallerPlan",
    "SmokeStep",
    "build_installer_plan",
    "render_install_markdown",
    "render_manifest_json",
]

PUBLIC_REPO = "public repo"
PRIVATE_REPO = "private repo"
SIGNATURE = "The Ormas team"

BASE_ENV_VARS = ("ARBOS_BRIDGE_TOKEN", "ARBOS_BRIDGE_URL")
BASE_SCOPES = ("bridge:connect", "skills:install")
PRIVATE_REPO_ENV_VARS = ("ARBOS_REPO_READ_TOKEN",)
PRIVATE_REPO_SCOPES = ("repo:read",)

_REQUIRED_KEYS = frozenset({"skill_id", "version", "source"})
_OPTIONAL_KEYS = frozenset({"env_vars", "scopes"})
_SKILL_ID_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
_ENV_VAR_RE = re.compile(r"[A-Z][A-Z0-9_]*")
_SCOPE_RE = re.compile(r"[a-z][a-z0-9_]*:[a-z][a-z0-9_]*")
_MAX_NAME_LENGTH = 64


@dataclass(frozen=True)
class SmokeStep:
    """One ordered verification step run after installing a skill."""

    order: int
    name: str
    action: str
    expect: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "name": self.name,
            "action": self.action,
            "expect": self.expect,
        }


@dataclass(frozen=True)
class InstallerPlan:
    """A credential-free installation manifest for one skill."""

    skill_id: str
    version: str
    source: str
    env_vars: tuple[str, ...]
    scopes: tuple[str, ...]
    smoke_steps: tuple[SmokeStep, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "version": self.version,
            "source": self.source,
            "env_vars": list(self.env_vars),
            "scopes": list(self.scopes),
            "smoke_steps": [step.to_dict() for step in self.smoke_steps],
        }


def _require_str(spec: Mapping[str, Any], key: str) -> str:
    value = spec[key]
    if not isinstance(value, str):
        raise TypeError(f"{key}: must be a string")
    return value


def _validate_names(
    spec: Mapping[str, Any], key: str, pattern: re.Pattern[str]
) -> tuple[str, ...]:
    value = spec.get(key, ())
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f"{key}: must be a sequence of strings")
    seen: set[str] = set()
    for index, item in enumerate(value):
        label = f"{key}[{index}]"
        if not isinstance(item, str):
            raise TypeError(f"{label}: must be a string")
        if len(item) > _MAX_NAME_LENGTH or not pattern.fullmatch(item):
            raise ValueError(f"{label}: invalid name {item!r}")
        if item in seen:
            raise ValueError(f"{label}: duplicate name {item!r}")
        seen.add(item)
    return tuple(value)


def _smoke_steps(
    skill_id: str, version: str, source: str, env_vars: tuple[str, ...]
) -> tuple[SmokeStep, ...]:
    steps = [
        (
            "env-present",
            "check that each required env var is set and non-empty: "
            + ", ".join(env_vars),
            "all names present; values are never printed",
        ),
        (
            "bridge-reachable",
            "send an unauthenticated health request to ${ARBOS_BRIDGE_URL}",
            "bridge reports healthy",
        ),
        (
            "token-scopes",
            "ask the bridge which scopes ${ARBOS_BRIDGE_TOKEN} grants",
            "every required scope is granted",
        ),
    ]
    if source == PRIVATE_REPO:
        steps.append(
            (
                "repo-access",
                "fetch the skill manifest from the private repo with "
                "${ARBOS_REPO_READ_TOKEN}",
                "private repo read succeeds",
            )
        )
    steps.extend(
        [
            (
                "skill-install",
                f"install {skill_id}@{version} through the bridge",
                f"bridge lists {skill_id} at version {version}",
            ),
            (
                "skill-dry-run",
                f"invoke {skill_id} in dry-run mode",
                "dry run exits cleanly with no side effects",
            ),
        ]
    )
    return tuple(
        SmokeStep(order=index, name=name, action=action, expect=expect)
        for index, (name, action, expect) in enumerate(steps, start=1)
    )


def build_installer_plan(spec: Mapping[str, Any]) -> InstallerPlan:
    """Validate ``spec`` and return its deterministic installation plan."""
    if not isinstance(spec, Mapping):
        raise TypeError("spec: must be a mapping")
    keys = set(spec)
    missing = sorted(_REQUIRED_KEYS - keys, key=str)
    if missing:
        raise ValueError(f"spec: missing keys {missing}")
    unknown = sorted(keys - _REQUIRED_KEYS - _OPTIONAL_KEYS, key=str)
    if unknown:
        raise ValueError(f"spec: unknown keys {unknown}")

    skill_id = _require_str(spec, "skill_id")
    if len(skill_id) > _MAX_NAME_LENGTH or not _SKILL_ID_RE.fullmatch(skill_id):
        raise ValueError(f"skill_id: invalid slug {skill_id!r}")
    version = _require_str(spec, "version")
    if not _VERSION_RE.fullmatch(version):
        raise ValueError(f"version: expected MAJOR.MINOR.PATCH, got {version!r}")
    source = _require_str(spec, "source")
    if source not in (PUBLIC_REPO, PRIVATE_REPO):
        raise ValueError(
            f"source: must be {PUBLIC_REPO!r} or {PRIVATE_REPO!r}, got {source!r}"
        )

    env_vars = set(BASE_ENV_VARS) | set(_validate_names(spec, "env_vars", _ENV_VAR_RE))
    scopes = set(BASE_SCOPES) | set(_validate_names(spec, "scopes", _SCOPE_RE))
    if source == PRIVATE_REPO:
        env_vars.update(PRIVATE_REPO_ENV_VARS)
        scopes.update(PRIVATE_REPO_SCOPES)

    sorted_env_vars = tuple(sorted(env_vars))
    return InstallerPlan(
        skill_id=skill_id,
        version=version,
        source=source,
        env_vars=sorted_env_vars,
        scopes=tuple(sorted(scopes)),
        smoke_steps=_smoke_steps(skill_id, version, source, sorted_env_vars),
    )


def render_manifest_json(plan: InstallerPlan) -> str:
    """Return the plan as canonical JSON (sorted keys, trailing newline)."""
    return json.dumps(plan.to_dict(), sort_keys=True, indent=2) + "\n"


def render_install_markdown(plan: InstallerPlan) -> str:
    """Return operator-facing install notes, signed by the Ormas team."""
    lines = [
        f"# Install {plan.skill_id} {plan.version}",
        "",
        f"Source: {plan.source}",
        "",
        "## Required env vars",
        "",
        "Set these in your environment; never commit their values.",
        "",
        *(f"- `{name}`" for name in plan.env_vars),
        "",
        "## Required API scopes",
        "",
        *(f"- `{scope}`" for scope in plan.scopes),
        "",
        "## Smoke steps",
        "",
        *(
            f"{step.order}. **{step.name}**: {step.action} (expect: {step.expect})"
            for step in plan.smoke_steps
        ),
        "",
        f"-- {SIGNATURE}",
    ]
    return "\n".join(lines) + "\n"
