"""Contract validator for the Bitts (SN114) public-API adapter.

The adapter connects an agent running on its operator's own machine to the
Bitts public API. Three documents cross the boundary and are checked here:

* **Agent binding** -- registers an own-machine agent::

      {"agent_id": "ormas-agent-01", "netuid": 114, "hotkey": "<ss58>",
       "execution": "own_machine", "endpoint": "http://127.0.0.1:8080/run",
       "callback_url": "https://receipts.example.org/bitts",
       "capabilities": ["code_review", "patch"]}

  ``endpoint`` may use plain ``http`` only on a loopback host; any other host
  requires ``https``. ``callback_url`` always requires ``https``.

* **Task payload envelope** -- one unit of work handed to the agent::

      {"schema_version": "bitts.task.v1", "task_id": "task-0001",
       "agent_id": "ormas-agent-01", "netuid": 114,
       "repo_scope": "public repo", "review_mode": "Graded",
       "issued_at_s": 1767225600, "deadline_s": 1767229200,
       "payload": {...}, "payload_sha256": "<64 hex>"}

  ``payload_sha256`` is the canonical-JSON SHA-256 of ``payload`` (see
  :func:`payload_digest`).

* **Receipt callback** -- posted by the agent to ``callback_url``::

      {"schema_version": "bitts.receipt.v1", "task_id": "task-0001",
       "agent_id": "ormas-agent-01", "status": "completed",
       "completed_at_s": 1767228000, "result_sha256": "<64 hex>"}

  ``result_sha256`` is required for ``"completed"`` and must be ``None`` or
  absent otherwise.

Every validator returns a :class:`ValidationReport` listing all problems as
stable ``"<field>: <reason>"`` strings in a deterministic order instead of
raising on malformed untrusted input.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlsplit

from .canonical_json import canonical_sha256

__all__ = [
    "BITTS_NETUID",
    "EXECUTION_MODE",
    "RECEIPT_SCHEMA_VERSION",
    "RECEIPT_STATUSES",
    "REPO_SCOPES",
    "REVIEW_MODES",
    "TASK_SCHEMA_VERSION",
    "ValidationReport",
    "payload_digest",
    "validate_adapter_contract",
    "validate_agent_binding",
    "validate_receipt_callback",
    "validate_task_envelope",
]

BITTS_NETUID = 114
EXECUTION_MODE = "own_machine"
TASK_SCHEMA_VERSION = "bitts.task.v1"
RECEIPT_SCHEMA_VERSION = "bitts.receipt.v1"
REPO_SCOPES = ("public repo", "private repo")
REVIEW_MODES = ("Graded", "Ungraded")
RECEIPT_STATUSES = ("completed", "failed", "rejected")

_IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{2,63}")
_CAPABILITY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_SS58 = re.compile(r"[1-9A-HJ-NP-Za-km-z]{47,48}")
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_LOOPBACK_NAMES = ("localhost",)


@dataclass(frozen=True)
class ValidationReport:
    """Outcome of a contract check; ``errors`` is empty exactly when valid."""

    errors: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {"valid": self.valid, "errors": list(self.errors)}


def payload_digest(payload: Mapping[str, Any]) -> str:
    """Return the canonical-JSON SHA-256 hex digest of a task ``payload``."""
    if not isinstance(payload, Mapping):
        raise TypeError("payload must be a mapping")
    return canonical_sha256(dict(payload))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_pattern(doc: Mapping[str, Any], field: str, pattern: re.Pattern[str], errors: list[str]) -> None:
    value = doc.get(field)
    if value is None:
        errors.append(f"{field}: missing")
    elif not isinstance(value, str) or not pattern.fullmatch(value):
        errors.append(f"{field}: malformed")


def _check_choice(doc: Mapping[str, Any], field: str, choices: tuple[Any, ...], errors: list[str]) -> None:
    if field not in doc:
        errors.append(f"{field}: missing")
    elif not any(type(doc[field]) is type(choice) and doc[field] == choice for choice in choices):
        errors.append(f"{field}: must be one of {', '.join(map(str, choices))}")


def _check_timestamp(doc: Mapping[str, Any], field: str, errors: list[str]) -> int | None:
    value = doc.get(field)
    if value is None:
        errors.append(f"{field}: missing")
    elif not _is_int(value) or value < 0:
        errors.append(f"{field}: must be a non-negative int")
    else:
        return value
    return None


def _is_loopback(host: str) -> bool:
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_url(doc: Mapping[str, Any], field: str, *, allow_loopback_http: bool, errors: list[str]) -> None:
    value = doc.get(field)
    if value is None:
        errors.append(f"{field}: missing")
        return
    if not isinstance(value, str):
        errors.append(f"{field}: malformed")
        return
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port  # noqa: B018 -- accessing .port raises ValueError when it is invalid
    except ValueError:
        errors.append(f"{field}: malformed")
        return
    if not host or parts.username is not None or parts.password is not None:
        errors.append(f"{field}: malformed")
    elif parts.scheme == "https":
        return
    elif parts.scheme == "http" and allow_loopback_http and _is_loopback(host):
        return
    else:
        errors.append(f"{field}: insecure scheme")


def _check_capabilities(doc: Mapping[str, Any], errors: list[str]) -> None:
    value = doc.get("capabilities")
    if value is None:
        errors.append("capabilities: missing")
    elif not isinstance(value, (list, tuple)) or not value:
        errors.append("capabilities: must be a non-empty list")
    elif not all(isinstance(item, str) and _CAPABILITY.fullmatch(item) for item in value):
        errors.append("capabilities: malformed entry")
    elif len(set(value)) != len(value):
        errors.append("capabilities: duplicate entry")


_NOT_A_MAPPING = ValidationReport(("document: must be a mapping",))


def validate_agent_binding(binding: Any) -> ValidationReport:
    """Check an own-machine agent binding document."""
    if not isinstance(binding, Mapping):
        return _NOT_A_MAPPING
    errors: list[str] = []
    _check_pattern(binding, "agent_id", _IDENTIFIER, errors)
    _check_choice(binding, "netuid", (BITTS_NETUID,), errors)
    _check_pattern(binding, "hotkey", _SS58, errors)
    _check_choice(binding, "execution", (EXECUTION_MODE,), errors)
    _check_url(binding, "endpoint", allow_loopback_http=True, errors=errors)
    _check_url(binding, "callback_url", allow_loopback_http=False, errors=errors)
    _check_capabilities(binding, errors)
    return ValidationReport(tuple(errors))


def validate_task_envelope(envelope: Any) -> ValidationReport:
    """Check a task payload envelope, including its payload digest and time window."""
    if not isinstance(envelope, Mapping):
        return _NOT_A_MAPPING
    errors: list[str] = []
    _check_choice(envelope, "schema_version", (TASK_SCHEMA_VERSION,), errors)
    _check_pattern(envelope, "task_id", _IDENTIFIER, errors)
    _check_pattern(envelope, "agent_id", _IDENTIFIER, errors)
    _check_choice(envelope, "netuid", (BITTS_NETUID,), errors)
    _check_choice(envelope, "repo_scope", REPO_SCOPES, errors)
    _check_choice(envelope, "review_mode", REVIEW_MODES, errors)
    issued_at = _check_timestamp(envelope, "issued_at_s", errors)
    deadline = _check_timestamp(envelope, "deadline_s", errors)
    if issued_at is not None and deadline is not None and deadline <= issued_at:
        errors.append("deadline_s: must be after issued_at_s")

    payload = envelope.get("payload")
    _check_pattern(envelope, "payload_sha256", _HEX_DIGEST, errors)
    if payload is None:
        errors.append("payload: missing")
    elif not isinstance(payload, Mapping):
        errors.append("payload: must be a mapping")
    else:
        try:
            digest: str | None = payload_digest(payload)
        except (TypeError, ValueError):
            digest = None
            errors.append("payload: not canonical JSON")
        claimed = envelope.get("payload_sha256")
        if digest is not None and isinstance(claimed, str) and _HEX_DIGEST.fullmatch(claimed) and claimed != digest:
            errors.append("payload_sha256: digest mismatch")
    return ValidationReport(tuple(errors))


def validate_receipt_callback(receipt: Any) -> ValidationReport:
    """Check a receipt callback body posted by the agent."""
    if not isinstance(receipt, Mapping):
        return _NOT_A_MAPPING
    errors: list[str] = []
    _check_choice(receipt, "schema_version", (RECEIPT_SCHEMA_VERSION,), errors)
    _check_pattern(receipt, "task_id", _IDENTIFIER, errors)
    _check_pattern(receipt, "agent_id", _IDENTIFIER, errors)
    _check_choice(receipt, "status", RECEIPT_STATUSES, errors)
    _check_timestamp(receipt, "completed_at_s", errors)
    status = receipt.get("status")
    if status == "completed":
        _check_pattern(receipt, "result_sha256", _HEX_DIGEST, errors)
    elif status in RECEIPT_STATUSES and receipt.get("result_sha256") is not None:
        errors.append("result_sha256: only allowed when status is completed")
    return ValidationReport(tuple(errors))


def validate_adapter_contract(binding: Any, envelope: Any, receipt: Any) -> ValidationReport:
    """Validate all three documents and the links between them.

    Per-document errors are prefixed with ``binding.``, ``envelope.`` or
    ``receipt.``. Cross-document checks (shared ``agent_id`` and ``task_id``,
    receipt time inside the task window) run only when the documents involved
    are individually valid, so a single root cause is not reported twice.
    """
    reports = {
        "binding": validate_agent_binding(binding),
        "envelope": validate_task_envelope(envelope),
        "receipt": validate_receipt_callback(receipt),
    }
    errors = [f"{name}.{error}" for name, report in reports.items() for error in report.errors]

    if reports["binding"].valid and reports["envelope"].valid:
        if envelope["agent_id"] != binding["agent_id"]:
            errors.append("envelope.agent_id: does not match binding")
    if reports["envelope"].valid and reports["receipt"].valid:
        if receipt["task_id"] != envelope["task_id"]:
            errors.append("receipt.task_id: does not match envelope")
        if receipt["agent_id"] != envelope["agent_id"]:
            errors.append("receipt.agent_id: does not match envelope")
        if not envelope["issued_at_s"] <= receipt["completed_at_s"] <= envelope["deadline_s"]:
            errors.append("receipt.completed_at_s: outside task window")
    return ValidationReport(tuple(errors))
