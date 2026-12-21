"""SN3 Teutonic evaluation contract builder (pure stdlib, deterministic).

``build_eval_contract(suite, replay_commands, baseline_floors)`` wraps
deterministic replay commands and baseline pass-rate floors into canonical
Graded criteria for a public repo / private repo evaluation.

Inputs
------
``suite``
    Non-empty single-line string naming the evaluation suite.
``replay_commands``
    Non-empty sequence of non-empty single-line command strings.  Commands are
    stripped, de-duplicated and sorted.
``baseline_floors``
    Non-empty mapping of baseline name to minimum pass rate in the inclusive
    range 0..1 (``Decimal``, ``int``, finite ``float`` or numeric string; never
    ``bool``).  Floors are emitted as normalized decimal strings.

Wrong types raise ``TypeError``; invalid or missing values raise ``ValueError``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from .canonical_json import canonical_dumps, canonical_sha256

POLICY_VERSION = "graded-v0-shadow"
SIGNATURE = "The Ormas team"


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label} must not be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f"{label} must be a single line without control characters")
    return text


def _floor(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float, str)):
        raise TypeError(f"{label} must be a Decimal, int, float or numeric string")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"{label} is not a valid number") from exc
    if not number.is_finite():
        raise ValueError(f"{label} must be finite")
    if number < 0 or number > 1:
        raise ValueError(f"{label} must be within 0..1")
    if number == 0:
        return "0"
    text = format(number.normalize(), "f")
    return text


def build_eval_contract(
    suite: str,
    replay_commands: Sequence[str],
    baseline_floors: Mapping[str, Any],
) -> dict[str, Any]:
    """Return a canonical Graded evaluation contract dict.

    Result keys: ``policy_version``, ``suite``, ``criteria``, ``digest``,
    ``signed_by``.  Criteria are replay criteria (sorted by command) followed
    by baseline criteria (sorted by name), numbered ``C1``, ``C2``, ...
    ``digest`` is the SHA-256 of the canonical JSON of the other content keys.
    """
    suite_name = _text(suite, "suite")
    if isinstance(replay_commands, (str, bytes)) or not isinstance(replay_commands, Sequence):
        raise TypeError("replay_commands must be a sequence of strings")
    if not isinstance(baseline_floors, Mapping):
        raise TypeError("baseline_floors must be a mapping")
    commands = sorted({_text(c, "replay command") for c in replay_commands})
    if not commands:
        raise ValueError("replay_commands must not be empty")
    if not baseline_floors:
        raise ValueError("baseline_floors must not be empty")
    floors: dict[str, str] = {}
    for key, value in baseline_floors.items():
        name = _text(key, "baseline name")
        if name in floors:
            raise ValueError(f"duplicate baseline name: {name}")
        floors[name] = _floor(value, f"baseline floor for {name}")

    criteria: list[dict[str, str]] = []
    for command in commands:
        criteria.append(
            {
                "id": f"C{len(criteria) + 1}",
                "kind": "replay",
                "command": command,
                "requirement": f"Graded replay command exits with status 0: {command}",
            }
        )
    for name in sorted(floors):
        criteria.append(
            {
                "id": f"C{len(criteria) + 1}",
                "kind": "baseline_floor",
                "baseline": name,
                "min_pass_rate": floors[name],
                "requirement": (
                    f"Graded pass rate for baseline {name} is at least {floors[name]}"
                ),
            }
        )
    body = {"policy_version": POLICY_VERSION, "suite": suite_name, "criteria": criteria}
    return {**body, "digest": canonical_sha256(body), "signed_by": SIGNATURE}


def contract_json(contract: Mapping[str, Any]) -> str:
    """Return the canonical JSON text of a built contract."""
    return canonical_dumps(contract)


def verify_eval_contract(contract: Mapping[str, Any]) -> bool:
    """Return True when the contract's digest matches its content."""
    if not isinstance(contract, Mapping):
        raise TypeError("contract must be a mapping")
    try:
        body = {k: contract[k] for k in ("policy_version", "suite", "criteria")}
        return contract["digest"] == canonical_sha256(body)
    except KeyError as exc:
        raise ValueError(f"contract is missing key: {exc.args[0]}") from exc
