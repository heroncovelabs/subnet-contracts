"""Deterministic Yubot quote confirmation cards for human-in-the-loop approval.

Before Yubot starts paid work it shows a person a confirmation card.  The card
states the task scope, the exact verification command that will decide
acceptance, and the maximum spend the person is authorizing.  Work only begins
once the person replies with the card's confirmation phrase.

The public entry points are :func:`build_quote_confirmation_card`, which
validates the inputs and returns an immutable :class:`QuoteConfirmationCard`,
and :func:`is_confirmed`, which checks a human reply against a card.

Rules
-----
* ``job_id`` is a non-empty string of letters, digits, ``_`` or ``-``.
* ``repo_visibility`` is exactly ``"public repo"`` or ``"private repo"``.
* ``scope_summary`` and ``verification_command`` are non-empty, single-line
  strings; surrounding whitespace is stripped.
* ``allowed_paths`` is a non-empty sequence (not a bare string) of unique,
  relative, single-line paths.  Order is preserved as given.
* ``max_spend`` is a :class:`decimal.Decimal`, ``int`` or decimal string that
  is finite, strictly positive and has at most two decimal places.  Floats and
  bools are rejected because they cannot state an exact amount.
* ``currency`` is a three-letter upper-case code.
* ``graded`` must be a ``bool``; Graded jobs are labelled as such on the card.

Rendering is pure and deterministic: identical inputs always produce identical
text and dictionaries.  External text is signed "The Ormas team".
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

__all__ = [
    "REPO_VISIBILITIES",
    "SIGNATURE",
    "QuoteConfirmationCard",
    "build_quote_confirmation_card",
    "is_confirmed",
]

REPO_VISIBILITIES: tuple[str, ...] = ("public repo", "private repo")
SIGNATURE = "The Ormas team"

_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]+")
_CURRENCY_RE = re.compile(r"[A-Z]{3}")
_CENT = Decimal("0.01")


@dataclass(frozen=True)
class QuoteConfirmationCard:
    """An immutable, validated quote awaiting human confirmation."""

    job_id: str
    repo_visibility: str
    scope_summary: str
    allowed_paths: tuple[str, ...]
    verification_command: str
    max_spend: Decimal
    currency: str
    graded: bool

    @property
    def confirmation_phrase(self) -> str:
        """The exact reply that authorizes the quoted work."""
        return f"CONFIRM {self.job_id}"

    @property
    def max_spend_display(self) -> str:
        """The maximum authorized spend formatted with two decimal places."""
        return f"{self.max_spend:.2f} {self.currency}"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible dictionary view of the card."""
        return {
            "job_id": self.job_id,
            "repo_visibility": self.repo_visibility,
            "graded": self.graded,
            "scope_summary": self.scope_summary,
            "allowed_paths": list(self.allowed_paths),
            "verification_command": self.verification_command,
            "max_spend": f"{self.max_spend:.2f}",
            "currency": self.currency,
            "confirmation_phrase": self.confirmation_phrase,
            "signature": SIGNATURE,
        }

    def render_text(self) -> str:
        """Render the card as plain text for display to a person."""
        job_kind = "Graded job" if self.graded else "Job"
        lines = [
            f"Yubot quote confirmation: {job_kind} {self.job_id}",
            f"Repository: {self.repo_visibility}",
            "",
            "Task scope:",
            f"  {self.scope_summary}",
            "Files that may change:",
            *(f"  - {path}" for path in self.allowed_paths),
            "",
            "Verification command:",
            f"  {self.verification_command}",
            "",
            f"Maximum authorized spend: {self.max_spend_display}",
            "",
            "No work starts and nothing is charged until you confirm.",
            f"To approve, reply exactly: {self.confirmation_phrase}",
            "",
            f"-- {SIGNATURE}",
        ]
        return "\n".join(lines) + "\n"


def _single_line(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must not be empty")
    if "\n" in text or "\r" in text:
        raise ValueError(f"{label}: must be a single line")
    return text


def _validate_job_id(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("job_id: must be a string")
    if not _JOB_ID_RE.fullmatch(value):
        raise ValueError("job_id: must be non-empty letters, digits, '_' or '-'")
    return value


def _validate_visibility(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("repo_visibility: must be a string")
    if value not in REPO_VISIBILITIES:
        raise ValueError("repo_visibility: must be 'public repo' or 'private repo'")
    return value


def _validate_paths(value: Any) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("allowed_paths: must be a sequence of strings")
    if not value:
        raise ValueError("allowed_paths: must not be empty")
    paths: list[str] = []
    for index, raw in enumerate(value):
        label = f"allowed_paths[{index}]"
        path = _single_line(raw, label)
        if path.startswith("/") or ".." in path.split("/"):
            raise ValueError(f"{label}: must be a relative path inside the repo")
        if path in paths:
            raise ValueError(f"{label}: duplicate path {path!r}")
        paths.append(path)
    return tuple(paths)


def _validate_spend(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError("max_spend: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError("max_spend: not a valid decimal string") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError("max_spend: must be finite")
    if amount <= 0:
        raise ValueError("max_spend: must be > 0")
    try:
        cents = amount.quantize(_CENT, rounding=ROUND_DOWN)
    except InvalidOperation:
        raise ValueError("max_spend: too large to state to the cent") from None
    if amount != cents:
        raise ValueError("max_spend: must have at most two decimal places")
    return cents


def _validate_currency(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("currency: must be a string")
    if not _CURRENCY_RE.fullmatch(value):
        raise ValueError("currency: must be a three-letter upper-case code")
    return value


def build_quote_confirmation_card(
    *,
    job_id: str,
    repo_visibility: str,
    scope_summary: str,
    allowed_paths: Sequence[str],
    verification_command: str,
    max_spend: Decimal | int | str,
    currency: str = "USD",
    graded: bool = False,
) -> QuoteConfirmationCard:
    """Validate the quote inputs and return a confirmation card.

    Raises ``TypeError`` for values of the wrong type and ``ValueError`` for
    values of the right type that break the rules in the module docstring.
    """
    if not isinstance(graded, bool):
        raise TypeError("graded: must be a bool")
    return QuoteConfirmationCard(
        job_id=_validate_job_id(job_id),
        repo_visibility=_validate_visibility(repo_visibility),
        scope_summary=_single_line(scope_summary, "scope_summary"),
        allowed_paths=_validate_paths(allowed_paths),
        verification_command=_single_line(verification_command, "verification_command"),
        max_spend=_validate_spend(max_spend),
        currency=_validate_currency(currency),
        graded=graded,
    )


def is_confirmed(card: QuoteConfirmationCard, reply: str) -> bool:
    """Return True only if ``reply`` is the card's exact confirmation phrase.

    Surrounding whitespace is ignored; case and inner spacing must match so an
    approval is never inferred from a loose or partial reply.
    """
    if not isinstance(card, QuoteConfirmationCard):
        raise TypeError("card: must be a QuoteConfirmationCard")
    if not isinstance(reply, str):
        raise TypeError("reply: must be a string")
    return reply.strip() == card.confirmation_phrase
