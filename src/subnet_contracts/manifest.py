"""Versioned subnet capability manifest validation, hashing and breaking-change diffs.

A manifest is a JSON-compatible mapping describing what a subnet exposes::

    {
        "schema_version": "1.0.0",
        "netuid": 21,
        "capability_class": "inference",
        "auth_mode": "hotkey_signature",
        "endpoints": [{"name": "generate", "path": "/generate", "streaming": True}],
        "error_codes": ["RATE_LIMITED", "TIMEOUT"],
    }

Validation messages only name field paths and expectations; they never echo
field values, so a manifest that accidentally embeds credentials does not
leak them through error output.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MANIFEST_FIELDS = (
    "schema_version",
    "netuid",
    "capability_class",
    "auth_mode",
    "endpoints",
    "error_codes",
)
ENDPOINT_FIELDS = ("name", "path", "streaming")
AUTH_MODES = frozenset({"none", "hotkey_signature", "bearer_token", "mtls"})
NETUID_MIN = 0
NETUID_MAX = 65535
MAX_ENDPOINTS = 256
MAX_ERROR_CODES = 256
MAX_PATH_LENGTH = 256

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_CAPABILITY_CLASS_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_ENDPOINT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_ENDPOINT_PATH_RE = re.compile(r"^/[A-Za-z0-9_./{}-]*$")
_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# Only short snake_case keys (field-name shaped) are echoed in unknown-field errors.
_KEY_DISPLAY_RE = re.compile(r"^[a-z_][a-z0-9_]{0,31}$")


def _describe_key(key: Any) -> str:
    """Render an unknown key for an error message without echoing arbitrary content."""
    if isinstance(key, str) and _KEY_DISPLAY_RE.match(key):
        return repr(key)
    return "<unprintable key>"


def _is_str_matching(value: Any, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.match(value) is not None


def _check_unknown_keys(obj: dict, allowed: tuple[str, ...], where: str) -> list[str]:
    unknown = [key for key in obj if key not in allowed]
    names = sorted(_describe_key(key) for key in unknown)
    return [f"{where}: unknown field {name}" for name in names]


def _validate_endpoints(endpoints: Any) -> list[str]:
    if not isinstance(endpoints, list):
        return ["endpoints: must be a list"]
    if not endpoints:
        return ["endpoints: must contain at least one endpoint"]
    if len(endpoints) > MAX_ENDPOINTS:
        return [f"endpoints: must contain at most {MAX_ENDPOINTS} endpoints"]

    errors: list[str] = []
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    for index, endpoint in enumerate(endpoints):
        where = f"endpoints[{index}]"
        if not isinstance(endpoint, dict):
            errors.append(f"{where}: must be an object")
            continue
        errors.extend(_check_unknown_keys(endpoint, ENDPOINT_FIELDS, where))
        for field in ENDPOINT_FIELDS:
            if field not in endpoint:
                errors.append(f"{where}.{field}: is required")

        name = endpoint.get("name")
        if "name" in endpoint:
            if not _is_str_matching(name, _ENDPOINT_NAME_RE):
                errors.append(f"{where}.name: must be an identifier of 1-64 characters")
            elif name in seen_names:
                errors.append(f"{where}.name: duplicate endpoint name")
            else:
                seen_names.add(name)

        path = endpoint.get("path")
        if "path" in endpoint:
            if (
                not _is_str_matching(path, _ENDPOINT_PATH_RE)
                or len(path) > MAX_PATH_LENGTH
            ):
                errors.append(
                    f"{where}.path: must start with '/' and be at most "
                    f"{MAX_PATH_LENGTH} URL-safe characters"
                )
            elif path in seen_paths:
                errors.append(f"{where}.path: duplicate endpoint path")
            else:
                seen_paths.add(path)

        if "streaming" in endpoint and not isinstance(endpoint["streaming"], bool):
            errors.append(f"{where}.streaming: must be a boolean")
    return errors


def _validate_error_codes(error_codes: Any) -> list[str]:
    if not isinstance(error_codes, list):
        return ["error_codes: must be a list"]
    if len(error_codes) > MAX_ERROR_CODES:
        return [f"error_codes: must contain at most {MAX_ERROR_CODES} codes"]

    errors: list[str] = []
    seen: set[str] = set()
    for index, code in enumerate(error_codes):
        if not _is_str_matching(code, _ERROR_CODE_RE):
            errors.append(f"error_codes[{index}]: must be an UPPER_SNAKE_CASE identifier")
        elif code in seen:
            errors.append(f"error_codes[{index}]: duplicate error code")
        else:
            seen.add(code)
    return errors


def validate_manifest(doc: Any) -> list[str]:
    """Return a list of validation errors; an empty list means the manifest is valid."""
    if not isinstance(doc, dict):
        return ["manifest: must be an object"]

    errors = _check_unknown_keys(doc, MANIFEST_FIELDS, "manifest")
    for field in MANIFEST_FIELDS:
        if field not in doc:
            errors.append(f"{field}: is required")

    if "schema_version" in doc and not _is_str_matching(doc["schema_version"], _SEMVER_RE):
        errors.append("schema_version: must be a MAJOR.MINOR.PATCH version string")

    if "netuid" in doc:
        netuid = doc["netuid"]
        if isinstance(netuid, bool) or not isinstance(netuid, int):
            errors.append("netuid: must be an integer")
        elif not NETUID_MIN <= netuid <= NETUID_MAX:
            errors.append(f"netuid: must be between {NETUID_MIN} and {NETUID_MAX}")

    if "capability_class" in doc and not _is_str_matching(
        doc["capability_class"], _CAPABILITY_CLASS_RE
    ):
        errors.append("capability_class: must be a lowercase identifier of 1-64 characters")

    if "auth_mode" in doc and (
        not isinstance(doc["auth_mode"], str) or doc["auth_mode"] not in AUTH_MODES
    ):
        errors.append(f"auth_mode: must be one of {sorted(AUTH_MODES)}")

    if "endpoints" in doc:
        errors.extend(_validate_endpoints(doc["endpoints"]))
    if "error_codes" in doc:
        errors.extend(_validate_error_codes(doc["error_codes"]))
    return errors


def _require_valid(doc: Any, label: str) -> None:
    errors = validate_manifest(doc)
    if errors:
        raise ValueError(f"invalid {label}: " + "; ".join(errors))


def _normalize(doc: dict) -> dict:
    """Order set-like collections so equivalent manifests share one canonical form."""
    return {
        "schema_version": doc["schema_version"],
        "netuid": doc["netuid"],
        "capability_class": doc["capability_class"],
        "auth_mode": doc["auth_mode"],
        "endpoints": sorted(
            (
                {"name": ep["name"], "path": ep["path"], "streaming": ep["streaming"]}
                for ep in doc["endpoints"]
            ),
            key=lambda ep: ep["name"],
        ),
        "error_codes": sorted(doc["error_codes"]),
    }


def canonical_manifest_sha256(doc: Any) -> str:
    """Return the hex SHA-256 of the canonical JSON form of a valid manifest.

    Raises ValueError if the manifest is invalid.
    """
    _require_valid(doc, "manifest")
    canonical = json.dumps(
        _normalize(doc), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _change(field: str, change: str, breaking: bool, before: Any, after: Any) -> dict:
    return {
        "field": field,
        "change": change,
        "breaking": breaking,
        "before": before,
        "after": after,
    }


def diff_manifests(before: Any, after: Any) -> list[dict]:
    """Describe changes from ``before`` to ``after``, flagging client-breaking ones.

    Each entry has ``field``, ``change`` ("added", "removed" or "changed"),
    ``breaking``, ``before`` and ``after`` keys. Entries are sorted by field
    path. Removing endpoints or error codes, changing an endpoint's path or
    streaming flag, a schema major bump, and any netuid, capability_class or
    auth_mode change are breaking; additions are not. Raises ValueError if
    either manifest is invalid.
    """
    _require_valid(before, "before manifest")
    _require_valid(after, "after manifest")
    old, new = _normalize(before), _normalize(after)
    changes: list[dict] = []

    if old["schema_version"] != new["schema_version"]:
        old_major = old["schema_version"].split(".")[0]
        new_major = new["schema_version"].split(".")[0]
        changes.append(
            _change(
                "schema_version",
                "changed",
                old_major != new_major,
                old["schema_version"],
                new["schema_version"],
            )
        )

    for field in ("netuid", "capability_class", "auth_mode"):
        if old[field] != new[field]:
            changes.append(_change(field, "changed", True, old[field], new[field]))

    old_endpoints = {ep["name"]: ep for ep in old["endpoints"]}
    new_endpoints = {ep["name"]: ep for ep in new["endpoints"]}
    for name in sorted(old_endpoints.keys() | new_endpoints.keys()):
        prefix = f"endpoints.{name}"
        if name not in new_endpoints:
            changes.append(_change(prefix, "removed", True, old_endpoints[name], None))
        elif name not in old_endpoints:
            changes.append(_change(prefix, "added", False, None, new_endpoints[name]))
        else:
            for attr in ("path", "streaming"):
                was, now = old_endpoints[name][attr], new_endpoints[name][attr]
                if was != now:
                    changes.append(_change(f"{prefix}.{attr}", "changed", True, was, now))

    old_codes, new_codes = set(old["error_codes"]), set(new["error_codes"])
    for code in sorted(old_codes - new_codes):
        changes.append(_change(f"error_codes.{code}", "removed", True, code, None))
    for code in sorted(new_codes - old_codes):
        changes.append(_change(f"error_codes.{code}", "added", False, None, code))

    return sorted(changes, key=lambda entry: entry["field"])
