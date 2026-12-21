"""Scope linter for partner connector API keys in a multi-tenant deployment.

A connector manifest is a mapping of the form::

    {
        "connector_id": "billing-sync",
        "tenant_id": "tenant-a",
        "requested_scopes": ["artifacts:read", "receipts:read"],
        "required_scopes": ["artifacts:read"],
        "config": {"endpoint": "https://partner.example/hook"},
    }

Scopes use the ``resource:action`` grammar. The linter checks that a
connector requests the minimal set of scopes it needs and never holds
privileged credentials:

* ``MALFORMED_SCOPE`` - a scope does not match the grammar.
* ``FORBIDDEN_SCOPE`` - a scope targets a privileged resource (``admin`` or
  ``validator``).
* ``WILDCARD_SCOPE`` - a scope uses ``*`` instead of a concrete value.
* ``UNKNOWN_SCOPE`` - a scope is not in the partner scope catalog.
* ``MISSING_SCOPE`` - a required scope is not requested.
* ``EXCESS_SCOPE`` - a requested scope is not required.
* ``DUPLICATE_SCOPE`` - a scope is requested more than once.
* ``EMBEDDED_PRIVILEGED_TOKEN`` - the config holds an admin or validator
  token, either by token prefix or by a privileged credential key name.
* ``DUPLICATE_CONNECTOR`` - two manifests share a tenant and connector id
  (reported by :func:`lint_connectors`).

Findings never echo token values, and reports are sorted deterministically so
they can be attached as Graded evidence in the public repo without leaking
private repo material. Structural errors in the manifest (wrong types, missing
ids) raise ``TypeError`` or ``ValueError``; questionable scope or config
content is reported as findings.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DEFAULT_PARTNER_SCOPES",
    "FORBIDDEN_RESOURCES",
    "PRIVILEGED_TOKEN_PREFIXES",
    "ScopeFinding",
    "ScopeLintReport",
    "lint_connector",
    "lint_connectors",
]

DEFAULT_PARTNER_SCOPES: frozenset[str] = frozenset(
    {
        "artifacts:read",
        "artifacts:write",
        "envelopes:read",
        "manifests:read",
        "receipts:read",
        "webhooks:read",
        "webhooks:write",
    }
)
FORBIDDEN_RESOURCES: frozenset[str] = frozenset({"admin", "validator"})
PRIVILEGED_TOKEN_PREFIXES: tuple[str, ...] = ("ormas_admin_", "ormas_validator_")

ERROR = "error"
WARNING = "warning"

_SCOPE = re.compile(r"(?P<resource>[a-z][a-z0-9_-]*|\*):(?P<action>[a-z][a-z0-9_-]*|\*)")
_KEY_PARTS = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")
_CREDENTIAL_WORDS = frozenset({"token", "key", "secret", "password", "credential", "credentials"})


@dataclass(frozen=True, order=True)
class ScopeFinding:
    """A single lint finding; ``path`` locates the offending manifest entry."""

    path: str
    code: str
    severity: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message": self.message,
            "path": self.path,
            "severity": self.severity,
        }


@dataclass(frozen=True)
class ScopeLintReport:
    """Lint outcome for one connector manifest."""

    tenant_id: str
    connector_id: str
    findings: tuple[ScopeFinding, ...]

    @property
    def ok(self) -> bool:
        """True when no finding has ``error`` severity."""
        return all(finding.severity != ERROR for finding in self.findings)

    def codes(self) -> tuple[str, ...]:
        return tuple(finding.code for finding in self.findings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "findings": [finding.to_dict() for finding in self.findings],
            "ok": self.ok,
            "tenant_id": self.tenant_id,
        }


def _require_id(manifest: Mapping[str, Any], name: str) -> str:
    value = manifest.get(name)
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    if not value.strip():
        raise ValueError(f"{name} must not be empty")
    return value


def _require_scope_list(manifest: Mapping[str, Any], name: str) -> list[str]:
    value = manifest.get(name)
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise TypeError(f"{name} must be a list of str")
    for index, scope in enumerate(value):
        if not isinstance(scope, str):
            raise TypeError(f"{name}[{index}] must be a str")
    return list(value)


def _catalog(allowed_scopes: Iterable[str] | None) -> frozenset[str]:
    if allowed_scopes is None:
        return DEFAULT_PARTNER_SCOPES
    if isinstance(allowed_scopes, (str, bytes)):
        raise TypeError("allowed_scopes must be an iterable of str")
    catalog = frozenset(allowed_scopes)
    for scope in catalog:
        if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
            raise ValueError(f"allowed_scopes contains an invalid scope: {scope!r}")
        if scope.partition(":")[0] in FORBIDDEN_RESOURCES or "*" in scope:
            raise ValueError(f"allowed_scopes must not grant privileged scope {scope!r}")
    return catalog


def _scope_findings(path: str, scope: str, catalog: frozenset[str]) -> list[ScopeFinding]:
    match = _SCOPE.fullmatch(scope)
    if match is None:
        return [ScopeFinding(path, "MALFORMED_SCOPE", ERROR, f"scope {scope!r} is not resource:action")]
    findings: list[ScopeFinding] = []
    resource = match.group("resource")
    if resource in FORBIDDEN_RESOURCES:
        findings.append(
            ScopeFinding(path, "FORBIDDEN_SCOPE", ERROR, f"scope {scope!r} targets privileged resource {resource!r}")
        )
    if "*" in scope:
        findings.append(ScopeFinding(path, "WILDCARD_SCOPE", ERROR, f"scope {scope!r} uses a wildcard"))
    if not findings and scope not in catalog:
        findings.append(ScopeFinding(path, "UNKNOWN_SCOPE", ERROR, f"scope {scope!r} is not in the partner catalog"))
    return findings


def _is_privileged_key(key: str) -> bool:
    words = {word.lower() for word in _KEY_PARTS.findall(key)}
    return bool(words & FORBIDDEN_RESOURCES) and bool(words & _CREDENTIAL_WORDS)


def _token_findings(path: str, value: Any) -> list[ScopeFinding]:
    """Recursively scan config ``value`` for admin or validator credentials."""
    findings: list[ScopeFinding] = []
    if isinstance(value, Mapping):
        for key in sorted(value, key=str):
            child_path = f"{path}.{key}"
            child = value[key]
            if isinstance(key, str) and _is_privileged_key(key) and isinstance(child, str) and child:
                findings.append(
                    ScopeFinding(child_path, "EMBEDDED_PRIVILEGED_TOKEN", ERROR, "privileged credential key holds a value")
                )
            else:
                findings.extend(_token_findings(child_path, child))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            findings.extend(_token_findings(f"{path}[{index}]", item))
    elif isinstance(value, str) and value.strip().lower().startswith(PRIVILEGED_TOKEN_PREFIXES):
        findings.append(
            ScopeFinding(path, "EMBEDDED_PRIVILEGED_TOKEN", ERROR, "value looks like an admin or validator token")
        )
    return findings


def lint_connector(
    manifest: Mapping[str, Any], *, allowed_scopes: Iterable[str] | None = None
) -> ScopeLintReport:
    """Lint one connector manifest against the partner scope catalog."""
    if not isinstance(manifest, Mapping):
        raise TypeError("manifest must be a mapping")
    tenant_id = _require_id(manifest, "tenant_id")
    connector_id = _require_id(manifest, "connector_id")
    requested = _require_scope_list(manifest, "requested_scopes")
    required = _require_scope_list(manifest, "required_scopes")
    config = manifest.get("config", {})
    if not isinstance(config, Mapping):
        raise TypeError("config must be a mapping")
    catalog = _catalog(allowed_scopes)

    findings: list[ScopeFinding] = []
    seen: set[str] = set()
    required_set = set(required)
    for index, scope in enumerate(requested):
        path = f"requested_scopes[{index}]"
        if scope in seen:
            findings.append(ScopeFinding(path, "DUPLICATE_SCOPE", WARNING, f"scope {scope!r} is requested more than once"))
            continue
        seen.add(scope)
        scope_findings = _scope_findings(path, scope, catalog)
        findings.extend(scope_findings)
        if not scope_findings and scope not in required_set:
            findings.append(ScopeFinding(path, "EXCESS_SCOPE", WARNING, f"scope {scope!r} is not required"))
    for index, scope in enumerate(required):
        if scope not in seen:
            findings.append(
                ScopeFinding(f"required_scopes[{index}]", "MISSING_SCOPE", ERROR, f"scope {scope!r} is required but not requested")
            )
    findings.extend(_token_findings("config", config))
    return ScopeLintReport(tenant_id, connector_id, tuple(sorted(findings)))


def lint_connectors(
    manifests: Iterable[Mapping[str, Any]], *, allowed_scopes: Iterable[str] | None = None
) -> tuple[ScopeLintReport, ...]:
    """Lint many manifests, sorted by tenant then connector id.

    A manifest whose ``(tenant_id, connector_id)`` repeats an earlier one gets
    a ``DUPLICATE_CONNECTOR`` error; the same connector id under different
    tenants is allowed.
    """
    if isinstance(manifests, (str, bytes, Mapping)):
        raise TypeError("manifests must be an iterable of mappings")
    reports: list[ScopeLintReport] = []
    seen: set[tuple[str, str]] = set()
    for manifest in manifests:
        report = lint_connector(manifest, allowed_scopes=allowed_scopes)
        identity = (report.tenant_id, report.connector_id)
        if identity in seen:
            duplicate = ScopeFinding(
                "connector_id", "DUPLICATE_CONNECTOR", ERROR, f"connector {report.connector_id!r} is already defined for this tenant"
            )
            report = ScopeLintReport(report.tenant_id, report.connector_id, tuple(sorted((*report.findings, duplicate))))
        seen.add(identity)
        reports.append(report)
    return tuple(sorted(reports, key=lambda report: (report.tenant_id, report.connector_id)))
