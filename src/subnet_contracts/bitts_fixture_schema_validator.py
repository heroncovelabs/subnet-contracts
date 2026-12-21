"""Schema validator for Bitts (SN114) task fixtures.

A task fixture is a JSON-compatible mapping with exactly these fields:

- ``fixture_id``: lowercase slug (``[a-z0-9][a-z0-9._-]*``, at most 128 chars);
- ``schema_version``: the integer ``1``;
- ``netuid``: the integer ``114``;
- ``repo_visibility``: ``"public repo"`` or ``"private repo"``;
- ``created_at``: ISO 8601 UTC timestamp ending in ``Z``;
- ``task``: non-empty mapping describing the Graded task;
- ``verification``: mapping with exactly ``command``, ``timeout_s`` and ``env``;
- ``fixture_sha256``: lowercase hex SHA-256 of the canonical JSON of the
  fixture with the ``fixture_sha256`` field removed.

The verification command must be reproducible: an argv list executed
directly (no shell interpreter, no shell metacharacters), with no network
fetchers and no host-specific absolute or home-relative paths.

Validation never raises for malformed input; every problem is reported as a
``FixtureIssue`` and issues are sorted so reports are deterministic.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .canonical_json import canonical_sha256

__all__ = [
    "FixtureIssue",
    "FixtureReport",
    "compute_fixture_sha256",
    "validate_fixture",
]

SCHEMA_VERSION = 1
NETUID = 114
REPO_VISIBILITIES = ("public repo", "private repo")
REQUIRED_FIELDS = (
    "created_at",
    "fixture_id",
    "fixture_sha256",
    "netuid",
    "repo_visibility",
    "schema_version",
    "task",
    "verification",
)
VERIFICATION_FIELDS = ("command", "env", "timeout_s")
MAX_TIMEOUT_S = 3600
MAX_COMMAND_ARGS = 64

_FIXTURE_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ENV_KEY = re.compile(r"[A-Z_][A-Z0-9_]*")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z")
_SHELL_METACHARACTERS = frozenset(";|&`$<>")
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh"})
_NETWORK_FETCHERS = frozenset({"curl", "wget"})


@dataclass(frozen=True, order=True)
class FixtureIssue:
    path: str
    message: str


@dataclass(frozen=True)
class FixtureReport:
    fixture_id: str | None
    issues: tuple[FixtureIssue, ...]

    @property
    def valid(self) -> bool:
        return not self.issues


def compute_fixture_sha256(fixture: Mapping[str, Any]) -> str:
    """Return the canonical SHA-256 of ``fixture`` excluding ``fixture_sha256``.

    Raises TypeError or ValueError when the remaining fields are not
    canonical-JSON serializable.
    """
    body = {key: value for key, value in fixture.items() if key != "fixture_sha256"}
    return canonical_sha256(body)


def _has_control_chars(text: str) -> bool:
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in text)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return "must be an ISO 8601 UTC timestamp ending in Z"
    try:
        datetime.fromisoformat(value[:-1])
    except ValueError:
        return "must be a valid calendar timestamp"
    return None


def _check_command(command: Any) -> list[FixtureIssue]:
    path = "verification.command"
    if not isinstance(command, list) or not command:
        return [FixtureIssue(path, "must be a non-empty argv list")]
    if len(command) > MAX_COMMAND_ARGS:
        return [FixtureIssue(path, f"must have at most {MAX_COMMAND_ARGS} arguments")]
    issues: list[FixtureIssue] = []
    for index, arg in enumerate(command):
        arg_path = f"{path}[{index}]"
        if not isinstance(arg, str) or not arg:
            issues.append(FixtureIssue(arg_path, "must be a non-empty string"))
            continue
        if _has_control_chars(arg):
            issues.append(FixtureIssue(arg_path, "must not contain control characters"))
        if _SHELL_METACHARACTERS.intersection(arg):
            issues.append(FixtureIssue(arg_path, "must not contain shell metacharacters"))
        if arg.startswith(("/", "~")):
            issues.append(FixtureIssue(arg_path, "must not reference a host-specific path"))
    program = command[0]
    if isinstance(program, str):
        name = program.rsplit("/", 1)[-1]
        if name in _SHELLS:
            issues.append(FixtureIssue(f"{path}[0]", "must not invoke a shell interpreter"))
        elif name in _NETWORK_FETCHERS:
            issues.append(FixtureIssue(f"{path}[0]", "must not invoke a network fetcher"))
    return issues


def _check_env(env: Any) -> list[FixtureIssue]:
    path = "verification.env"
    if not isinstance(env, Mapping):
        return [FixtureIssue(path, "must be a mapping of variable name to value")]
    issues: list[FixtureIssue] = []
    for key, value in env.items():
        if not isinstance(key, str) or not _ENV_KEY.fullmatch(key):
            issues.append(FixtureIssue(path, f"invalid variable name {key!r}"))
            continue
        if not isinstance(value, str) or _has_control_chars(value):
            issues.append(
                FixtureIssue(f"{path}.{key}", "must be a string without control characters")
            )
    return issues


def _check_verification(verification: Any) -> list[FixtureIssue]:
    if not isinstance(verification, Mapping):
        return [FixtureIssue("verification", "must be a mapping")]
    issues: list[FixtureIssue] = []
    for key in sorted(set(VERIFICATION_FIELDS) - verification.keys()):
        issues.append(FixtureIssue(f"verification.{key}", "missing required field"))
    for key in sorted(str(key) for key in verification.keys() - set(VERIFICATION_FIELDS)):
        issues.append(FixtureIssue(f"verification.{key}", "unknown field"))
    if "command" in verification:
        issues.extend(_check_command(verification["command"]))
    if "env" in verification:
        issues.extend(_check_env(verification["env"]))
    if "timeout_s" in verification:
        timeout = verification["timeout_s"]
        if not _is_int(timeout) or not 1 <= timeout <= MAX_TIMEOUT_S:
            issues.append(
                FixtureIssue(
                    "verification.timeout_s",
                    f"must be an integer between 1 and {MAX_TIMEOUT_S}",
                )
            )
    return issues


def _check_metadata(fixture: Mapping[Any, Any]) -> list[FixtureIssue]:
    issues: list[FixtureIssue] = []
    fixture_id = fixture.get("fixture_id")
    if "fixture_id" in fixture and (
        not isinstance(fixture_id, str) or not _FIXTURE_ID.fullmatch(fixture_id)
    ):
        issues.append(FixtureIssue("fixture_id", "must be a lowercase slug of 1-128 chars"))
    if "schema_version" in fixture and (
        not _is_int(fixture["schema_version"]) or fixture["schema_version"] != SCHEMA_VERSION
    ):
        issues.append(FixtureIssue("schema_version", f"must be {SCHEMA_VERSION}"))
    if "netuid" in fixture and (not _is_int(fixture["netuid"]) or fixture["netuid"] != NETUID):
        issues.append(FixtureIssue("netuid", f"must be {NETUID}"))
    if "repo_visibility" in fixture and fixture["repo_visibility"] not in REPO_VISIBILITIES:
        issues.append(FixtureIssue("repo_visibility", "must be 'public repo' or 'private repo'"))
    if "created_at" in fixture:
        problem = _check_timestamp(fixture["created_at"])
        if problem:
            issues.append(FixtureIssue("created_at", problem))
    if "task" in fixture and (not isinstance(fixture["task"], Mapping) or not fixture["task"]):
        issues.append(FixtureIssue("task", "must be a non-empty mapping"))
    if "verification" in fixture:
        issues.extend(_check_verification(fixture["verification"]))
    return issues


def _check_hash(fixture: Mapping[Any, Any]) -> list[FixtureIssue]:
    declared = fixture.get("fixture_sha256")
    if not isinstance(declared, str) or not _SHA256.fullmatch(declared):
        return [FixtureIssue("fixture_sha256", "must be 64 lowercase hex characters")]
    try:
        actual = compute_fixture_sha256(fixture)
    except (TypeError, ValueError):
        return [FixtureIssue("fixture_sha256", "fixture body is not canonical JSON")]
    if actual != declared:
        return [FixtureIssue("fixture_sha256", f"mismatch: computed {actual}")]
    return []


def validate_fixture(fixture: Any) -> FixtureReport:
    """Validate a Bitts task fixture and return a deterministic report."""
    if not isinstance(fixture, Mapping):
        return FixtureReport(None, (FixtureIssue("$", "fixture must be a mapping"),))
    issues: list[FixtureIssue] = []
    for key in sorted(set(REQUIRED_FIELDS) - fixture.keys()):
        issues.append(FixtureIssue(key, "missing required field"))
    for key in sorted(str(key) for key in fixture.keys() - set(REQUIRED_FIELDS)):
        issues.append(FixtureIssue(key, "unknown field"))
    issues.extend(_check_metadata(fixture))
    if "fixture_sha256" in fixture:
        issues.extend(_check_hash(fixture))
    fixture_id = fixture.get("fixture_id")
    return FixtureReport(
        fixture_id if isinstance(fixture_id, str) else None,
        tuple(sorted(set(issues))),
    )
