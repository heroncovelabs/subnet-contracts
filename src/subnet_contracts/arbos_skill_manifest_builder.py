"""Deterministic skill manifest builder for the Arbos Bot Bridge.

A raw skill spec is a mapping with these fields:

- ``skill_id``: lowercase identifier (``[a-z][a-z0-9_-]{0,63}``);
- ``version``: ``MAJOR.MINOR.PATCH``;
- ``repo_visibility``: ``"public repo"`` or ``"private repo"``;
- ``read_scopes`` / ``write_scopes``: sequences of ``<resource>:read`` and
  ``<resource>:write`` scope strings respectively;
- ``endpoints``: non-empty sequence of endpoint mappings with ``name``,
  ``method``, ``path``, ``scope`` and an optional ``spend`` mapping of
  ``amount`` (positive integer) and ``unit``.

Scope declarations are strict: safe methods (GET, HEAD) must bind a declared
read scope, mutating methods must bind a declared write scope, and every
declared scope must be used by at least one endpoint. Spend is only allowed on
mutating endpoints and each one yields a spend-approval prompt signed by
"The Ormas team".

The emitted manifest is a canonical, JSON-compatible dict whose content does
not depend on the ordering of the input, carrying the ``Graded`` review label
and a SHA-256 digest over its canonical JSON body.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from .canonical_json import canonical_sha256

__all__ = [
    "EndpointBinding",
    "SpendApproval",
    "build_skill_manifest",
]

MANIFEST_SCHEMA = "arbos-skill-manifest/v1"
REVIEW_LABEL = "Graded"
SIGNATURE = "The Ormas team"
REPO_VISIBILITIES = ("public repo", "private repo")
READ_METHODS = frozenset({"GET", "HEAD"})
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_SPEC_FIELDS = frozenset(
    {"skill_id", "version", "repo_visibility", "read_scopes", "write_scopes", "endpoints"}
)
_ENDPOINT_REQUIRED = frozenset({"name", "method", "path", "scope"})
_ENDPOINT_FIELDS = _ENDPOINT_REQUIRED | {"spend"}
_SPEND_FIELDS = frozenset({"amount", "unit"})

_SKILL_ID_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_VERSION_RE = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_SCOPE_RE = re.compile(r"[a-z][a-z0-9_.-]{0,63}:(read|write)")
_PATH_SEGMENT_RE = re.compile(r"[A-Za-z0-9_.~-]+|\{[a-z][a-z0-9_]*\}")
_UNIT_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{0,15}")


@dataclass(frozen=True)
class SpendApproval:
    endpoint: str
    amount: int
    unit: str
    prompt: str


@dataclass(frozen=True)
class EndpointBinding:
    name: str
    method: str
    path: str
    scope: str
    access: str
    spend: dict[str, int | str] | None


def _check_fields(raw: Any, label: str, required: frozenset[str], allowed: frozenset[str]) -> None:
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    missing = sorted(required - raw.keys())
    if missing:
        raise ValueError(f"{label}: missing fields {missing}")
    unknown = sorted(str(key) for key in raw.keys() - allowed)
    if unknown:
        raise ValueError(f"{label}: unknown fields {unknown}")


def _matching(value: Any, pattern: re.Pattern[str], label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{label}: invalid value {value!r}")
    return value


def _sequence(value: Any, label: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{label}: must be a sequence")
    return value


def _scopes(value: Any, label: str, access: str) -> tuple[str, ...]:
    scopes: set[str] = set()
    for item in _sequence(value, label):
        scope = _matching(item, _SCOPE_RE, label)
        if not scope.endswith(f":{access}"):
            raise ValueError(f"{label}: {scope!r} is not a {access} scope")
        if scope in scopes:
            raise ValueError(f"{label}: duplicate scope {scope!r}")
        scopes.add(scope)
    return tuple(sorted(scopes))


def _path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.startswith("/"):
        raise ValueError(f"{label}: must be an absolute path starting with '/'")
    if value == "/":
        return value
    segments = value[1:].split("/")
    for segment in segments:
        if segment in (".", "..") or not _PATH_SEGMENT_RE.fullmatch(segment):
            raise ValueError(f"{label}: invalid path segment {segment!r}")
    return value


def _spend(value: Any, label: str) -> dict[str, int | str]:
    _check_fields(value, label, _SPEND_FIELDS, _SPEND_FIELDS)
    amount = value["amount"]
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError(f"{label}.amount: must be a positive integer")
    return {"amount": amount, "unit": _matching(value["unit"], _UNIT_RE, f"{label}.unit")}


def _endpoint(raw: Any, index: int) -> EndpointBinding:
    label = f"endpoints[{index}]"
    _check_fields(raw, label, _ENDPOINT_REQUIRED, _ENDPOINT_FIELDS)
    name = _matching(raw["name"], _NAME_RE, f"{label}.name")
    method = raw["method"]
    if not isinstance(method, str) or method not in READ_METHODS | WRITE_METHODS:
        raise ValueError(f"{label}.method: unsupported method {method!r}")
    access = "read" if method in READ_METHODS else "write"
    scope = _matching(raw["scope"], _SCOPE_RE, f"{label}.scope")
    if not scope.endswith(f":{access}"):
        raise ValueError(f"{label}.scope: {method} endpoints must bind a {access} scope")
    spend = None
    if raw.get("spend") is not None:
        if access != "write":
            raise ValueError(f"{label}.spend: only write endpoints may spend")
        spend = _spend(raw["spend"], f"{label}.spend")
    return EndpointBinding(
        name=name,
        method=method,
        path=_path(raw["path"], f"{label}.path"),
        scope=scope,
        access=access,
        spend=spend,
    )


def _spend_approval(
    skill_id: str,
    repo_visibility: str,
    binding: EndpointBinding,
    spend: dict[str, int | str],
) -> SpendApproval:
    amount = int(spend["amount"])
    unit = str(spend["unit"])
    prompt = (
        f"Skill '{skill_id}' requests approval to spend {amount} {unit} via "
        f"'{binding.name}' ({binding.method} {binding.path}) on the {repo_visibility}. "
        f"Reply 'approve' or 'deny'. - {SIGNATURE}"
    )
    return SpendApproval(endpoint=binding.name, amount=amount, unit=unit, prompt=prompt)


def build_skill_manifest(spec: Any) -> dict[str, Any]:
    """Validate a raw skill spec and return its deterministic manifest dict.

    Raises TypeError when the spec or a nested record is not a mapping and
    ValueError for any other invalid input.
    """
    _check_fields(spec, "spec", _SPEC_FIELDS, _SPEC_FIELDS)
    skill_id = _matching(spec["skill_id"], _SKILL_ID_RE, "skill_id")
    version = _matching(spec["version"], _VERSION_RE, "version")
    repo_visibility = spec["repo_visibility"]
    if repo_visibility not in REPO_VISIBILITIES:
        raise ValueError(f"repo_visibility: must be one of {list(REPO_VISIBILITIES)}")
    read_scopes = _scopes(spec["read_scopes"], "read_scopes", "read")
    write_scopes = _scopes(spec["write_scopes"], "write_scopes", "write")

    raw_endpoints = _sequence(spec["endpoints"], "endpoints")
    if not raw_endpoints:
        raise ValueError("endpoints: must not be empty")
    bindings = [_endpoint(raw, index) for index, raw in enumerate(raw_endpoints)]

    names: set[str] = set()
    routes: set[tuple[str, str]] = set()
    declared = set(read_scopes) | set(write_scopes)
    for binding in bindings:
        if binding.name in names:
            raise ValueError(f"endpoints: duplicate name {binding.name!r}")
        if (binding.method, binding.path) in routes:
            raise ValueError(f"endpoints: duplicate route {binding.method} {binding.path}")
        if binding.scope not in declared:
            raise ValueError(f"endpoints.{binding.name}: undeclared scope {binding.scope!r}")
        names.add(binding.name)
        routes.add((binding.method, binding.path))
    unused = sorted(declared - {binding.scope for binding in bindings})
    if unused:
        raise ValueError(f"scopes: declared but unused {unused}")

    bindings.sort(key=lambda binding: binding.name)
    approvals = [
        _spend_approval(skill_id, repo_visibility, binding, binding.spend)
        for binding in bindings
        if binding.spend is not None
    ]
    body: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "skill_id": skill_id,
        "version": version,
        "repo_visibility": repo_visibility,
        "review": REVIEW_LABEL,
        "signed_by": SIGNATURE,
        "scopes": {"read": list(read_scopes), "write": list(write_scopes)},
        "endpoints": [asdict(binding) for binding in bindings],
        "spend_approvals": [asdict(approval) for approval in approvals],
    }
    return {**body, "manifest_sha256": canonical_sha256(body)}
