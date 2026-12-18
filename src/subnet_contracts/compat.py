"""Producer/consumer compatibility checks for versioned subnet capabilities.

A producer manifest declares what a subnet currently ships::

    {
        "version": "1.4.0",
        "input_schemas": {"prompt": "1.2.0"},
        "output_schemas": {"completion": "2.0.1"},
        "capabilities": ["generate", "embed"],
        "deprecated_capabilities": ["embed"],
    }

Consumer requirements declare what a client depends on, as semver ranges::

    {
        "version_range": ">=1.2.0 <2.0.0",
        "input_schemas": {"prompt": "^1.0.0"},
        "output_schemas": {"completion": "~2.0.0"},
        "capabilities": ["generate"],
    }

Only the producer ``version`` is required; omitted sections are empty and an
omitted ``version_range`` accepts any version. A range is one or more
``||``-separated alternatives; each alternative is a whitespace-separated list
of comparators (``=``, ``==``, ``>``, ``>=``, ``<``, ``<=``, ``^``, ``~`` or a
bare ``MAJOR.MINOR.PATCH`` for an exact match) that must all hold. ``*`` or an
empty alternative matches any version.

Malformed input raises ValueError naming the offending field path without
echoing its value.
"""
from __future__ import annotations

import operator
from typing import Any, Callable

from .manifest import _ENDPOINT_NAME_RE, _SEMVER_RE, _check_unknown_keys

Version = tuple[int, int, int]
Comparator = tuple[str, Version]
Range = list[list[Comparator]]

PRODUCER_FIELDS = (
    "version",
    "input_schemas",
    "output_schemas",
    "capabilities",
    "deprecated_capabilities",
)
CONSUMER_FIELDS = ("version_range", "input_schemas", "output_schemas", "capabilities")
SCHEMA_SECTIONS = ("input_schemas", "output_schemas")

# Two-character operators come first so ">=" is not read as ">" followed by "=1.0.0".
_OPERATORS = (">=", "<=", "==", ">", "<", "=", "^", "~")
_CHECKS: dict[str, Callable[[Version, Version], bool]] = {
    "==": operator.eq,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}


def _parse_version(text: Any, where: str) -> Version:
    if not isinstance(text, str) or not _SEMVER_RE.match(text):
        raise ValueError(f"{where}: must be a MAJOR.MINOR.PATCH version string")
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def _caret_upper_bound(version: Version) -> Version:
    """Exclusive upper bound of ``^version``: the left-most non-zero part may not change."""
    major, minor, patch = version
    if major:
        return major + 1, 0, 0
    if minor:
        return 0, minor + 1, 0
    return 0, 0, patch + 1


def _parse_comparator(token: str, where: str) -> list[Comparator]:
    for op in _OPERATORS:
        if token.startswith(op):
            body = token[len(op):]
            break
    else:
        op, body = "==", token
    if not _SEMVER_RE.match(body):
        raise ValueError(f"{where}: must be a semver range such as '^1.2.0' or '>=1.0.0 <2.0.0'")
    version = _parse_version(body, where)
    if op == "^":
        return [(">=", version), ("<", _caret_upper_bound(version))]
    if op == "~":
        return [(">=", version), ("<", (version[0], version[1] + 1, 0))]
    return [("==" if op == "=" else op, version)]


def _parse_range(text: Any, where: str) -> Range:
    if not isinstance(text, str):
        raise ValueError(f"{where}: must be a semver range string")
    alternatives: Range = []
    for alternative in text.split("||"):
        tokens = alternative.split()
        if tokens == ["*"]:
            tokens = []
        comparators: list[Comparator] = []
        for token in tokens:
            comparators.extend(_parse_comparator(token, where))
        alternatives.append(comparators)
    return alternatives


def _satisfies(version: Version, version_range: Range) -> bool:
    return any(
        all(_CHECKS[op](version, bound) for op, bound in comparators)
        for comparators in version_range
    )


def _format_version(version: Version) -> str:
    return ".".join(str(part) for part in version)


def _require_object(doc: Any, allowed: tuple[str, ...], label: str) -> None:
    if not isinstance(doc, dict):
        raise ValueError(f"{label}: must be an object")
    errors = _check_unknown_keys(doc, allowed, label)
    if errors:
        raise ValueError("; ".join(errors))


def _check_name(name: Any, where: str) -> str:
    if not isinstance(name, str) or not _ENDPOINT_NAME_RE.match(name):
        raise ValueError(f"{where}: names must be identifiers of 1-64 characters")
    return name


def _parse_names(doc: dict, field: str) -> set[str]:
    names = doc.get(field, [])
    if not isinstance(names, list):
        raise ValueError(f"{field}: must be a list")
    return {_check_name(name, field) for name in names}


def _parse_schemas(doc: dict, field: str, parse: Callable[[Any, str], Any]) -> dict[str, Any]:
    schemas = doc.get(field, {})
    if not isinstance(schemas, dict):
        raise ValueError(f"{field}: must be an object")
    return {
        _check_name(name, field): parse(value, f"{field}.{name}")
        for name, value in schemas.items()
    }


def check_manifest_compatibility(producer_manifest: Any, consumer_requirements: Any) -> dict:
    """Report whether a producer manifest satisfies a consumer's requirements.

    Returns ``{"compatible": bool, "breaking_changes": [...], "warnings": [...]}``.
    Breaking changes are a producer version outside ``version_range``, a
    required input/output schema that is missing or whose version is outside
    its range, and a required capability the producer no longer offers.
    Warnings flag required capabilities the producer has deprecated and
    pre-1.0 producer versions. Both lists are sorted, so equal inputs always
    give equal results. Raises ValueError if either document is malformed.
    """
    _require_object(producer_manifest, PRODUCER_FIELDS, "producer_manifest")
    _require_object(consumer_requirements, CONSUMER_FIELDS, "consumer_requirements")
    if "version" not in producer_manifest:
        raise ValueError("version: is required")

    version = _parse_version(producer_manifest["version"], "version")
    version_range = consumer_requirements.get("version_range", "*")
    breaking: list[str] = []
    warnings: list[str] = []

    if not _satisfies(version, _parse_range(version_range, "version_range")):
        breaking.append(
            f"version: producer version {_format_version(version)} does not satisfy "
            f"required range '{version_range}'"
        )
    if version[0] == 0:
        warnings.append(
            f"version: producer version {_format_version(version)} is pre-1.0 "
            "and may break compatibility in any release"
        )

    for section in SCHEMA_SECTIONS:
        provided = _parse_schemas(producer_manifest, section, _parse_version)
        required_ranges = consumer_requirements.get(section, {})
        required = _parse_schemas(consumer_requirements, section, _parse_range)
        for name, schema_range in required.items():
            if name not in provided:
                breaking.append(f"{section}.{name}: required schema is not provided by producer")
            elif not _satisfies(provided[name], schema_range):
                breaking.append(
                    f"{section}.{name}: producer schema version "
                    f"{_format_version(provided[name])} does not satisfy required range "
                    f"'{required_ranges[name]}'"
                )

    capabilities = _parse_names(producer_manifest, "capabilities")
    deprecated = _parse_names(producer_manifest, "deprecated_capabilities")
    for name in _parse_names(consumer_requirements, "capabilities"):
        if name not in capabilities:
            breaking.append(f"capabilities.{name}: required capability was removed by producer")
        elif name in deprecated:
            warnings.append(f"capabilities.{name}: required capability is deprecated by producer")

    return {
        "compatible": not breaking,
        "breaking_changes": sorted(breaking),
        "warnings": sorted(warnings),
    }
