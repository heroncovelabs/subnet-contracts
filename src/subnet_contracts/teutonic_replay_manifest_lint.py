"""Lint SN3 Teutonic replay manifests before a Graded replay is accepted.

A replay manifest describes how to re-run a Teutonic evaluation so that a
public repo reviewer obtains byte-identical results to the private repo run::

    {
      "schema_version": "sn3.teutonic-replay-manifest.v1",
      "netuid": 3,
      "runs": [
        {
          "id": "eval-001",
          "seed": 1234,
          "fixtures": [
            {"path": "fixtures/batch.jsonl", "sha256": "<64 hex>", "immutable": true}
          ],
          "command": ["python", "-m", "teutonic.replay", "--seed", "1234", "--deterministic"]
        }
      ]
    }

:func:`lint_replay_manifest` checks three properties of every run:

* **Pinned seeds** - ``seed`` is an integer in ``[0, 2**32)`` and the command
  passes exactly that value via ``--seed N`` or ``--seed=N``.
* **Immutable fixture checksums** - every fixture has a safe relative POSIX
  path, a lowercase SHA-256 digest and ``"immutable": true``; when fixture
  bytes are supplied, their digests must match.
* **Deterministic command flags** - the command is a non-empty list of
  strings, carries ``--deterministic`` and none of the flags that reintroduce
  nondeterminism.

The linter never raises on malformed manifest content: every problem becomes
a :class:`LintFinding` and findings are sorted, so the same manifest always
produces the same :class:`LintReport`.  Only a wrongly typed
``fixture_contents`` argument (a programming error) raises ``TypeError``.
The module uses only the standard library.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "FORBIDDEN_FLAGS",
    "MAX_SEED",
    "REQUIRED_FLAGS",
    "REPLAY_MANIFEST_SCHEMA",
    "SN3_NETUID",
    "LintFinding",
    "LintReport",
    "lint_replay_manifest",
]

REPLAY_MANIFEST_SCHEMA = "sn3.teutonic-replay-manifest.v1"
SN3_NETUID = 3
MAX_SEED = 2**32 - 1
REQUIRED_FLAGS = ("--deterministic",)
FORBIDDEN_FLAGS = (
    "--nondeterministic",
    "--no-deterministic",
    "--shuffle",
    "--random-seed",
)

_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_SEED_FLAG = "--seed"


@dataclass(frozen=True, order=True)
class LintFinding:
    """One problem found in a manifest, located by a dotted ``path``."""

    path: str
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


@dataclass(frozen=True)
class LintReport:
    """Sorted findings for one manifest; ``ok`` is true when there are none."""

    findings: tuple[LintFinding, ...]

    @property
    def ok(self) -> bool:
        return not self.findings

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(finding.code for finding in self.findings)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "findings": [f.to_dict() for f in self.findings]}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _safe_relative_path(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _lint_seed(run: Mapping[str, Any], where: str, out: list[LintFinding]) -> int | None:
    if "seed" not in run or run["seed"] is None:
        out.append(LintFinding(f"{where}.seed", "seed.missing", "seed must be pinned"))
        return None
    seed = run["seed"]
    if not _is_int(seed):
        out.append(LintFinding(f"{where}.seed", "seed.type", "seed must be an integer"))
        return None
    if not 0 <= seed <= MAX_SEED:
        out.append(
            LintFinding(f"{where}.seed", "seed.range", f"seed must be within [0, {MAX_SEED}]")
        )
        return None
    return seed


def _command_seeds(command: list[str]) -> list[str | None]:
    """Return every value passed to ``--seed`` (``None`` when the value is absent)."""
    seeds: list[str | None] = []
    for index, arg in enumerate(command):
        if arg == _SEED_FLAG:
            seeds.append(command[index + 1] if index + 1 < len(command) else None)
        elif arg.startswith(_SEED_FLAG + "="):
            seeds.append(arg[len(_SEED_FLAG) + 1 :])
    return seeds


def _lint_command(
    run: Mapping[str, Any], where: str, seed: int | None, out: list[LintFinding]
) -> None:
    path = f"{where}.command"
    command = run.get("command")
    if not isinstance(command, list) or not command:
        out.append(LintFinding(path, "command.type", "command must be a non-empty list"))
        return
    if not all(isinstance(arg, str) and arg for arg in command):
        out.append(
            LintFinding(path, "command.argument", "command arguments must be non-empty strings")
        )
        return
    for flag in REQUIRED_FLAGS:
        if flag not in command:
            out.append(LintFinding(path, "command.flag_missing", f"command must include {flag}"))
    for flag in FORBIDDEN_FLAGS:
        if any(arg == flag or arg.startswith(flag + "=") for arg in command):
            out.append(LintFinding(path, "command.flag_forbidden", f"command must not include {flag}"))
    seeds = _command_seeds(command)
    if not seeds:
        out.append(LintFinding(path, "command.seed_missing", "command must pass --seed"))
    elif len(seeds) > 1:
        out.append(LintFinding(path, "command.seed_repeated", "command must pass --seed once"))
    elif seed is not None and seeds[0] != str(seed):
        out.append(
            LintFinding(path, "command.seed_mismatch", f"command --seed must equal pinned seed {seed}")
        )


def _lint_fixtures(
    run: Mapping[str, Any],
    where: str,
    contents: Mapping[str, bytes] | None,
    out: list[LintFinding],
) -> None:
    fixtures = run.get("fixtures")
    if not isinstance(fixtures, list) or not fixtures:
        out.append(
            LintFinding(f"{where}.fixtures", "fixtures.type", "fixtures must be a non-empty list")
        )
        return
    seen: set[str] = set()
    for index, fixture in enumerate(fixtures):
        loc = f"{where}.fixtures[{index}]"
        if not isinstance(fixture, Mapping):
            out.append(LintFinding(loc, "fixture.type", "fixture must be an object"))
            continue
        path = fixture.get("path")
        if not isinstance(path, str) or not _safe_relative_path(path):
            out.append(
                LintFinding(f"{loc}.path", "fixture.path", "path must be a safe relative POSIX path")
            )
            path = None
        elif path in seen:
            out.append(LintFinding(f"{loc}.path", "fixture.duplicate", f"duplicate fixture {path}"))
        else:
            seen.add(path)
        if fixture.get("immutable") is not True:
            out.append(
                LintFinding(f"{loc}.immutable", "fixture.mutable", "fixture must be immutable")
            )
        digest = fixture.get("sha256")
        if not isinstance(digest, str) or not _HEX_DIGEST.fullmatch(digest):
            out.append(
                LintFinding(
                    f"{loc}.sha256", "fixture.checksum", "sha256 must be 64 lowercase hex characters"
                )
            )
            continue
        if contents is None or path is None:
            continue
        if path not in contents:
            out.append(
                LintFinding(f"{loc}.path", "fixture.content_missing", f"no content for {path}")
            )
        elif not hmac.compare_digest(hashlib.sha256(contents[path]).hexdigest(), digest):
            out.append(
                LintFinding(
                    f"{loc}.sha256", "fixture.checksum_mismatch", f"content of {path} does not match"
                )
            )


def _check_contents(fixture_contents: Mapping[str, bytes] | None) -> Mapping[str, bytes] | None:
    if fixture_contents is None:
        return None
    if not isinstance(fixture_contents, Mapping):
        raise TypeError("fixture_contents must be a mapping of path to bytes")
    for key, value in fixture_contents.items():
        if not isinstance(key, str) or not isinstance(value, (bytes, bytearray)):
            raise TypeError("fixture_contents must map str paths to bytes")
    return fixture_contents


def lint_replay_manifest(
    manifest: Any, fixture_contents: Mapping[str, bytes] | None = None
) -> LintReport:
    """Lint ``manifest`` and return a deterministic :class:`LintReport`.

    ``fixture_contents`` optionally maps fixture paths to their bytes; when
    given, each declared ``sha256`` is verified against the actual content.
    """
    contents = _check_contents(fixture_contents)
    out: list[LintFinding] = []
    if not isinstance(manifest, Mapping):
        out.append(LintFinding("$", "manifest.type", "manifest must be an object"))
        return LintReport(tuple(out))
    if manifest.get("schema_version") != REPLAY_MANIFEST_SCHEMA:
        out.append(
            LintFinding(
                "$.schema_version", "manifest.schema", f"schema_version must be {REPLAY_MANIFEST_SCHEMA}"
            )
        )
    netuid = manifest.get("netuid")
    if not _is_int(netuid) or netuid != SN3_NETUID:
        out.append(LintFinding("$.netuid", "manifest.netuid", f"netuid must be {SN3_NETUID}"))
    runs = manifest.get("runs")
    if not isinstance(runs, list) or not runs:
        out.append(LintFinding("$.runs", "manifest.runs", "runs must be a non-empty list"))
        return LintReport(tuple(sorted(out)))
    seen_ids: set[str] = set()
    for index, run in enumerate(runs):
        where = f"$.runs[{index}]"
        if not isinstance(run, Mapping):
            out.append(LintFinding(where, "run.type", "run must be an object"))
            continue
        run_id = run.get("id")
        if not isinstance(run_id, str) or not run_id.strip():
            out.append(LintFinding(f"{where}.id", "run.id", "id must be a non-empty string"))
        elif run_id in seen_ids:
            out.append(LintFinding(f"{where}.id", "run.duplicate", f"duplicate run id {run_id}"))
        else:
            seen_ids.add(run_id)
        seed = _lint_seed(run, where, out)
        _lint_command(run, where, seed, out)
        _lint_fixtures(run, where, contents, out)
    return LintReport(tuple(sorted(out)))
