"""Version-pin verification for partner skills before dispatch.

A pin records exactly which partner skill release a public repo or private
repo consumer was built and Graded against::

    {
        "skill": "search",
        "version": "1.4.0",
        "manifest_sha256": "<64 lowercase hex characters>",
        "openapi": {...},  # the OpenAPI 3.x document the consumer was built against
    }

Before a request is dispatched, :func:`verify_version_pin` checks that the
partner's skill manifest bytes still hash to the pinned SHA-256 digest and that
the OpenAPI document the partner serves now is backwards compatible with the
pinned one. Compatibility is deliberately thin: it covers the OpenAPI dialect,
the ``info.version`` release, removed operations, newly required parameters or
request bodies, and removed success responses. Parameters given as ``$ref``
are not resolved and are rejected as malformed.

Malformed input raises ValueError naming the offending field path without
echoing its value. Problems are returned sorted, so equal inputs always give
equal results.

The Ormas team
"""
from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any

Version = tuple[int, int, int]

PIN_FIELDS = ("skill", "version", "manifest_sha256", "openapi")
HTTP_METHODS = ("delete", "get", "head", "options", "patch", "post", "put", "trace")
PARAMETER_LOCATIONS = ("cookie", "header", "path", "query")

_SKILL_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_OPENAPI_RE = re.compile(r"3\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class PinVerdict:
    """Outcome of a pin check; ``dispatchable`` is true only when no problems were found."""

    skill: str
    version: str
    problems: tuple[str, ...]

    @property
    def dispatchable(self) -> bool:
        return not self.problems


def manifest_sha256(manifest: bytes) -> str:
    """Return the lowercase hex SHA-256 digest of raw manifest bytes."""
    if not isinstance(manifest, (bytes, bytearray)):
        raise ValueError("manifest: must be bytes")
    return hashlib.sha256(manifest).hexdigest()


def _parse_version(text: Any, where: str) -> Version:
    if not isinstance(text, str) or not _SEMVER_RE.fullmatch(text):
        raise ValueError(f"{where}: must be a MAJOR.MINOR.PATCH version string")
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def _require_dict(value: Any, where: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{where}: must be an object")
    return value


def _openapi_dialect(doc: Any, label: str) -> str:
    _require_dict(doc, label)
    dialect = doc.get("openapi")
    if not isinstance(dialect, str) or not _OPENAPI_RE.fullmatch(dialect):
        raise ValueError(f"{label}.openapi: must be an OpenAPI 3.x version string")
    return ".".join(dialect.split(".")[:2])


def _parameters(raw: Any, where: str) -> dict[tuple[str, str], bool]:
    """Map ``(location, name)`` to whether the parameter is required."""
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise ValueError(f"{where}: must be a list")
    params: dict[tuple[str, str], bool] = {}
    for index, param in enumerate(raw):
        item = f"{where}[{index}]"
        _require_dict(param, item)
        name, location = param.get("name"), param.get("in")
        if not isinstance(name, str) or not name:
            raise ValueError(f"{item}.name: must be a non-empty string")
        if location not in PARAMETER_LOCATIONS:
            raise ValueError(f"{item}.in: must be one of {', '.join(PARAMETER_LOCATIONS)}")
        required = param.get("required", location == "path")
        if not isinstance(required, bool):
            raise ValueError(f"{item}.required: must be a boolean")
        params[(location, name)] = required
    return params


def _operations(doc: dict, label: str) -> dict[tuple[str, str], dict]:
    """Flatten ``paths`` into ``(path, method)`` keyed operation summaries."""
    paths = _require_dict(doc.get("paths"), f"{label}.paths")
    operations: dict[tuple[str, str], dict] = {}
    for path, item in paths.items():
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError(f"{label}.paths: keys must be strings starting with '/'")
        where = f"{label}.paths.{path}"
        _require_dict(item, where)
        shared = _parameters(item.get("parameters"), f"{where}.parameters")
        for method in HTTP_METHODS:
            if method not in item:
                continue
            op_where = f"{where}.{method}"
            operation = _require_dict(item[method], op_where)
            params = {**shared, **_parameters(operation.get("parameters"), f"{op_where}.parameters")}
            body = operation.get("requestBody")
            if body is not None:
                _require_dict(body, f"{op_where}.requestBody")
            body_required = body is not None and body.get("required", False) is True
            responses = _require_dict(operation.get("responses", {}), f"{op_where}.responses")
            success = {str(code) for code in responses if str(code).startswith("2")}
            operations[(path, method)] = {
                "params": params,
                "body_required": body_required,
                "success": success,
            }
    return operations


def check_openapi_compatibility(pinned: Any, live: Any) -> list[str]:
    """List breaking changes from the ``pinned`` OpenAPI document to the ``live`` one.

    Breaking changes are a different ``openapi`` major.minor dialect, a live
    ``info.version`` that is older than or a different major release from the
    pinned one, a removed operation, a parameter or request body that became
    required, and a removed 2xx response. An empty list means compatible.
    Raises ValueError if either document is malformed.
    """
    pinned_dialect = _openapi_dialect(pinned, "pinned")
    live_dialect = _openapi_dialect(live, "live")
    pinned_version = _parse_version(
        _require_dict(pinned.get("info"), "pinned.info").get("version"), "pinned.info.version"
    )
    live_version = _parse_version(
        _require_dict(live.get("info"), "live.info").get("version"), "live.info.version"
    )
    pinned_ops = _operations(pinned, "pinned")
    live_ops = _operations(live, "live")

    breaking: list[str] = []
    if pinned_dialect != live_dialect:
        breaking.append(f"openapi: dialect changed from {pinned_dialect} to {live_dialect}")
    if live_version[0] != pinned_version[0]:
        breaking.append("info.version: live major release differs from pinned")
    elif live_version < pinned_version:
        breaking.append("info.version: live release is older than pinned")

    for (path, method), old in pinned_ops.items():
        label = f"{method.upper()} {path}"
        new = live_ops.get((path, method))
        if new is None:
            breaking.append(f"{label}: operation removed")
            continue
        for (location, name), required in new["params"].items():
            if required and not old["params"].get((location, name), False):
                breaking.append(f"{label}: parameter {location}.{name} is now required")
        if new["body_required"] and not old["body_required"]:
            breaking.append(f"{label}: request body is now required")
        for code in old["success"] - new["success"]:
            breaking.append(f"{label}: success response {code} removed")
    return sorted(breaking)


def verify_version_pin(pin: Any, manifest: bytes, live_openapi: Any) -> PinVerdict:
    """Verify a partner skill pin against its current manifest and OpenAPI document.

    The manifest digest is compared in constant time. Returns a
    :class:`PinVerdict` whose ``problems`` combine a checksum mismatch with
    any breaking OpenAPI changes. Raises ValueError if the pin or either
    document is malformed.
    """
    _require_dict(pin, "pin")
    unknown = sorted(str(key) for key in pin if key not in PIN_FIELDS)
    if unknown:
        raise ValueError(f"pin: unknown fields {', '.join(unknown)}")
    missing = [field for field in PIN_FIELDS if field not in pin]
    if missing:
        raise ValueError(f"pin: missing fields {', '.join(missing)}")
    skill = pin["skill"]
    if not isinstance(skill, str) or not _SKILL_RE.fullmatch(skill):
        raise ValueError("pin.skill: must be a lowercase identifier of 1-64 characters")
    _parse_version(pin["version"], "pin.version")
    expected = pin["manifest_sha256"]
    if not isinstance(expected, str) or not _SHA256_RE.fullmatch(expected):
        raise ValueError("pin.manifest_sha256: must be 64 lowercase hex characters")

    problems: list[str] = []
    if not hmac.compare_digest(manifest_sha256(manifest), expected):
        problems.append("manifest_sha256: manifest checksum does not match pin")
    problems.extend(check_openapi_compatibility(pin["openapi"], live_openapi))
    return PinVerdict(skill=skill, version=pin["version"], problems=tuple(sorted(problems)))
