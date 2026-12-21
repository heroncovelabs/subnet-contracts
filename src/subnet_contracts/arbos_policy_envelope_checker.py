"""Fail-closed spend-policy envelope validator for Arbos task quotes.

A policy envelope bounds what one task may spend.  :func:`check_quote`
validates a Graded quote for a public repo against an envelope and returns a
:class:`Decision`.  Any malformed, missing, or ambiguous input is refused with
a stable refusal code; nothing is ever approved by default.

Envelope fields (mapping):
    ``task_id``                 non-empty string
    ``ceiling_usd``             per-task ceiling (Decimal, int, or decimal string)
    ``expires_at``              timezone-aware ISO-8601 string or datetime
    ``allowed_repo_prefixes``   non-empty list of repo path prefixes

Quote fields (mapping):
    ``task_id``      must equal the envelope task id
    ``amount_usd``   quoted amount (same rules as the ceiling)
    ``repo``         repo path, e.g. ``"org/project"``
    ``visibility``   must be ``"public repo"``
    ``acceptance``   must be ``"Graded"``

Amounts reject floats and bools, must be finite, positive, and whole cents.
Prefixes match on path-segment boundaries, so ``org/app`` allows
``org/app`` and ``org/app/sub`` but not ``org/app-private``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

__all__ = [
    "ACCEPTANCE_GRADED",
    "VISIBILITY_PUBLIC",
    "REFUSAL_CODES",
    "Decision",
    "check_quote",
    "validate_envelope",
]

ACCEPTANCE_GRADED = "Graded"
VISIBILITY_PUBLIC = "public repo"

REFUSAL_CODES = (
    "ENVELOPE_MALFORMED",
    "ENVELOPE_TASK_ID_INVALID",
    "ENVELOPE_CEILING_INVALID",
    "ENVELOPE_EXPIRY_INVALID",
    "ENVELOPE_PREFIXES_INVALID",
    "QUOTE_MALFORMED",
    "QUOTE_TASK_MISMATCH",
    "QUOTE_AMOUNT_INVALID",
    "QUOTE_NOT_GRADED",
    "QUOTE_NOT_PUBLIC_REPO",
    "QUOTE_REPO_INVALID",
    "QUOTE_REPO_NOT_ALLOWED",
    "ENVELOPE_EXPIRED",
    "CEILING_EXCEEDED",
    "NOW_INVALID",
)

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class Decision:
    """Outcome of a check; ``allowed`` is True only with no refusal code."""

    allowed: bool
    code: str
    detail: str


def _refuse(code: str, detail: str) -> Decision:
    return Decision(False, code, detail)


def _parse_amount(value: Any) -> Decimal | None:
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        if value != value.strip() or not value:
            return None
        try:
            amount = Decimal(value)
        except InvalidOperation:
            return None
    else:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    try:
        if amount != amount.quantize(_CENT):
            return None
    except InvalidOperation:
        return None
    return amount


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value[:-1] + "+00:00" if value.endswith("Z") else value
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _valid_repo(value: Any) -> bool:
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    if value.startswith("/") or value.endswith("/") or "\\" in value:
        return False
    return all(seg and seg not in (".", "..") for seg in value.split("/"))


def _repo_allowed(repo: str, prefixes: list[str]) -> bool:
    for prefix in prefixes:
        if repo == prefix or repo.startswith(prefix + "/"):
            return True
    return False


def validate_envelope(envelope: Any) -> Decision:
    """Check envelope structure only; returns ``allowed=True`` if well formed."""
    if not isinstance(envelope, Mapping):
        return _refuse("ENVELOPE_MALFORMED", "envelope must be a mapping")
    task_id = envelope.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip() or task_id != task_id.strip():
        return _refuse("ENVELOPE_TASK_ID_INVALID", "task_id must be a non-empty string")
    if _parse_amount(envelope.get("ceiling_usd")) is None:
        return _refuse("ENVELOPE_CEILING_INVALID", "ceiling_usd must be a positive cent amount")
    if _parse_time(envelope.get("expires_at")) is None:
        return _refuse("ENVELOPE_EXPIRY_INVALID", "expires_at must be timezone-aware")
    prefixes = envelope.get("allowed_repo_prefixes")
    if (
        not isinstance(prefixes, (list, tuple))
        or not prefixes
        or not all(_valid_repo(p) for p in prefixes)
    ):
        return _refuse(
            "ENVELOPE_PREFIXES_INVALID",
            "allowed_repo_prefixes must be a non-empty list of repo path prefixes",
        )
    return Decision(True, "", "envelope well formed")


def check_quote(envelope: Any, quote: Any, now: Any) -> Decision:
    """Validate a Graded public repo quote against an envelope at ``now``.

    ``now`` must be a timezone-aware datetime or ISO-8601 string; it is never
    read from the clock, so results are deterministic.
    """
    env = validate_envelope(envelope)
    if not env.allowed:
        return env
    if not isinstance(quote, Mapping):
        return _refuse("QUOTE_MALFORMED", "quote must be a mapping")
    current = _parse_time(now)
    if current is None:
        return _refuse("NOW_INVALID", "now must be timezone-aware")
    if quote.get("task_id") != envelope["task_id"]:
        return _refuse("QUOTE_TASK_MISMATCH", "quote task_id differs from envelope")
    if quote.get("acceptance") != ACCEPTANCE_GRADED:
        return _refuse("QUOTE_NOT_GRADED", "only Graded quotes are accepted")
    if quote.get("visibility") != VISIBILITY_PUBLIC:
        return _refuse("QUOTE_NOT_PUBLIC_REPO", "only public repo quotes are accepted")
    amount = _parse_amount(quote.get("amount_usd"))
    if amount is None:
        return _refuse("QUOTE_AMOUNT_INVALID", "amount_usd must be a positive cent amount")
    repo = quote.get("repo")
    if not _valid_repo(repo):
        return _refuse("QUOTE_REPO_INVALID", "repo must be a clean relative path")
    expires = _parse_time(envelope["expires_at"])
    if current >= expires:
        return _refuse("ENVELOPE_EXPIRED", "envelope expired")
    if not _repo_allowed(repo, list(envelope["allowed_repo_prefixes"])):
        return _refuse("QUOTE_REPO_NOT_ALLOWED", "repo is outside allowed prefixes")
    if amount > _parse_amount(envelope["ceiling_usd"]):
        return _refuse("CEILING_EXCEEDED", "amount exceeds per-task ceiling")
    return Decision(True, "", "within envelope")
