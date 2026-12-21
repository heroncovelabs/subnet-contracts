"""Offline partner connector smoke harness (standard library only).

The harness exercises the three connector behaviours that must hold before a
partner connector is switched on, using only in-memory mock fixtures and with
no filesystem reads, network calls or environment lookups:

1. **Quote parsing** -- :func:`parse_quote` turns a raw partner quote payload
   into a typed :class:`Quote`.  Amounts may be ``int``, :class:`~decimal.Decimal`
   or strings such as ``"125.50"`` or ``"$1,250.00"``.  Accounting-negative
   parenthesized amounts such as ``"(25.00)"`` parse as negative and are
   rejected because a quote amount must not be negative.  Floats are rejected
   because their binary representation is inexact.  All arithmetic uses
   :class:`~decimal.Decimal`.
2. **Ceiling refusal** -- :func:`evaluate_quote` compares a parsed quote with a
   :class:`Ceiling` and returns a refusal whenever the amount exceeds the
   ceiling.  The ceiling is an inclusive upper bound: a quote equal to the
   ceiling is accepted.
3. **Disposition serialization** -- :func:`serialize_disposition` renders a
   :class:`Disposition` as deterministic JSON text with sorted keys, a stable
   two-space layout and a trailing newline, so the same
   :func:`run_partner_connector_smoke` inputs always yield byte-identical
   output.

The report produced by :func:`run_partner_connector_smoke` records the outcome
of each scratch case as ``"pass"`` or ``"fail"`` and never raises for a
malformed fixture; malformed inputs raise ``TypeError`` (wrong type) or
``ValueError`` (wrong value) from the individual functions, while the bundled
:data:`MOCK_PARTNER_FIXTURES` always pass.

Terminology used throughout: ``public repo`` for the public fixture set,
``private repo`` for payloads that are confined to the partner's private
repository, and ``Graded`` for the graded scratch cases.  The report is purely
deterministic smoke evidence and carries no judgement about any partner, and
the fixture content is synthetic: it names no individuals and no models.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

__all__ = [
    "MOCK_PARTNER_FIXTURES",
    "SCHEMA_VERSION",
    "TERMINOLOGY",
    "Ceiling",
    "Disposition",
    "Quote",
    "SmokeReport",
    "evaluate_quote",
    "parse_quote",
    "run_partner_connector_smoke",
    "serialize_disposition",
    "serialize_report",
]

SCHEMA_VERSION = 1
"""Schema version stamped on every serialized disposition and report."""

TERMINOLOGY: tuple[str, ...] = ("public repo", "private repo", "Graded")
"""The vocabulary allowed in smoke fixtures and fixture labels."""

_CENTS = Decimal("0.01")


# --- typed records -------------------------------------------------------


@dataclass(frozen=True)
class Quote:
    """One validated partner quote.

    ``amount`` is quantized to cents (half-up) and refused when negative.
    """

    quote_id: str
    partner: str
    amount: Decimal
    currency: str = "USD"


@dataclass(frozen=True)
class Ceiling:
    """An inclusive spending ceiling for a partner connector."""

    partner: str
    limit: Decimal
    currency: str = "USD"


@dataclass(frozen=True)
class Disposition:
    """The decision recorded for one smoke case.

    ``disposition`` is one of ``"accept"``, ``"refuse"`` or ``"error"``.
    ``reason`` is ``None`` unless the case produced a refusal or an error.
    """

    case_id: str
    quote_id: str | None
    disposition: str
    reason: str | None
    amount: str | None
    ceiling: str | None
    source: str


@dataclass(frozen=True)
class SmokeReport:
    """Deterministic outcome of one smoke run."""

    schema_version: int
    terminology: tuple[str, ...]
    fixture_count: int
    pass_count: int
    fail_count: int
    dispositions: tuple[Disposition, ...]


# --- normalization helpers ----------------------------------------------


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, not {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must not be empty")
    return text


def _parse_decimal(value: Any, field: str) -> Decimal:
    """Parse a non-float money value into a finite Decimal."""
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{field} must be an int, Decimal or string, not {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "").replace(" ", "")
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1].strip()
        if not text:
            raise ValueError(f"{field} must not be empty")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{field} is not a valid amount: {value!r}") from None
        if negative:
            amount = -amount
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, not {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return amount


def _round_cents(amount: Decimal) -> Decimal:
    """Quantize ``amount`` to cents, rounding half-up."""
    return amount.quantize(_CENTS, rounding=ROUND_HALF_UP)


def _money(amount: Decimal) -> str:
    return str(_round_cents(amount))


def _currency(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, not {type(value).__name__}")
    code = value.strip().upper()
    if len(code) != 3 or not code.isalpha():
        raise ValueError(f"{field} must be a three-letter currency code: {value!r}")
    return code


# --- public entry points ------------------------------------------------


def parse_quote(raw: Mapping[str, Any]) -> Quote:
    """Validate and normalize one raw partner quote mapping.

    ``raw`` must provide ``quote_id``, ``partner`` and ``amount``.  The
    optional ``currency`` defaults to ``"USD"``.  ``amount`` must be a
    non-negative ``int``, :class:`~decimal.Decimal` or string; it is rounded
    half-up to cents.  Floats, booleans, unknown types and negative amounts
    are rejected, with ``TypeError`` for the wrong type and ``ValueError`` for
    the wrong value.
    """
    if not isinstance(raw, Mapping):
        raise TypeError(f"raw quote must be a mapping, not {type(raw).__name__}")
    for key in ("quote_id", "partner", "amount"):
        if key not in raw:
            raise ValueError(f"raw quote is missing {key!r}")

    quote_id = _require_text(raw["quote_id"], "quote_id")
    partner = _require_text(raw["partner"], "partner")
    currency = _currency(raw.get("currency", "USD"), "currency")
    amount = _parse_decimal(raw["amount"], "amount")
    if amount < 0:
        raise ValueError(f"amount must not be negative: {raw['amount']!r}")
    return Quote(
        quote_id=quote_id,
        partner=partner,
        amount=_round_cents(amount),
        currency=currency,
    )


def evaluate_quote(quote: Quote, ceiling: Ceiling) -> Disposition:
    """Decide whether ``quote`` is within ``ceiling``.

    The ceiling is inclusive: a quote exactly equal to the ceiling is
    accepted.  A quote from a different partner or in a different currency
    than the ceiling is refused, as is a quote strictly above the ceiling.
    """
    if not isinstance(quote, Quote):
        raise TypeError(f"quote must be a Quote, not {type(quote).__name__}")
    if not isinstance(ceiling, Ceiling):
        raise TypeError(f"ceiling must be a Ceiling, not {type(ceiling).__name__}")
    if not isinstance(ceiling.limit, Decimal) or not ceiling.limit.is_finite():
        raise TypeError("ceiling.limit must be a finite Decimal")
    if ceiling.limit < 0:
        raise ValueError("ceiling.limit must not be negative")
    if quote.partner != ceiling.partner:
        reason = "partner_mismatch"
        decision = "refuse"
    elif quote.currency != ceiling.currency:
        reason = "currency_mismatch"
        decision = "refuse"
    elif quote.amount > ceiling.limit:
        reason = "exceeds_ceiling"
        decision = "refuse"
    else:
        reason = None
        decision = "accept"
    return Disposition(
        case_id="",
        quote_id=quote.quote_id,
        disposition=decision,
        reason=reason,
        amount=_money(quote.amount),
        ceiling=_money(ceiling.limit),
        source="",
    )


def serialize_disposition(disposition: Disposition) -> str:
    """Serialize ``disposition`` to deterministic JSON text.

    Keys are emitted in sorted order with a stable two-space layout and a
    trailing newline, so equal dispositions always serialize to identical
    bytes.  The text round-trips through :func:`json.loads`.
    """
    if not isinstance(disposition, Disposition):
        raise TypeError(f"disposition must be a Disposition, not {type(disposition).__name__}")
    payload = {
        "amount": disposition.amount,
        "case_id": disposition.case_id,
        "ceiling": disposition.ceiling,
        "disposition": disposition.disposition,
        "quote_id": disposition.quote_id,
        "reason": disposition.reason,
        "schema_version": SCHEMA_VERSION,
        "source": disposition.source,
    }
    return json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def serialize_report(report: SmokeReport) -> str:
    """Serialize ``report`` to deterministic JSON text.

    The output lists ``terminology``, ``fixture_count``, ``pass_count``,
    ``fail_count`` and ``dispositions`` in sorted key order and ends with a
    newline.
    """
    if not isinstance(report, SmokeReport):
        raise TypeError(f"report must be a SmokeReport, not {type(report).__name__}")
    payload = {
        "dispositions": [
            json.loads(serialize_disposition(disposition)) for disposition in report.dispositions
        ],
        "fail_count": report.fail_count,
        "fixture_count": report.fixture_count,
        "pass_count": report.pass_count,
        "schema_version": report.schema_version,
        "terminology": list(report.terminology),
    }
    return json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _evaluate_case(raw: Mapping[str, Any]) -> Disposition:
    """Evaluate one fixture case into a disposition, never raising."""
    case_id = str(raw.get("case_id", "")).strip() or "<missing>"
    source = str(raw.get("source", "")).strip()
    raw_ceiling = raw.get("ceiling")
    ceiling_text: str | None = None
    if isinstance(raw_ceiling, Mapping):
        try:
            ceiling_value = _parse_decimal(raw_ceiling.get("limit", 0), "ceiling.limit")
            ceiling_text = _money(ceiling_value)
        except (TypeError, ValueError):
            ceiling_text = None
    elif raw_ceiling is not None:
        try:
            ceiling_text = _money(_parse_decimal(raw_ceiling, "ceiling"))
        except (TypeError, ValueError):
            ceiling_text = None

    try:
        quote = parse_quote(raw.get("quote", {}))
    except (TypeError, ValueError) as exc:
        return Disposition(
            case_id=case_id,
            quote_id=None,
            disposition="error",
            reason=str(exc),
            amount=None,
            ceiling=ceiling_text,
            source=source,
        )

    if not isinstance(raw_ceiling, Mapping):
        return Disposition(
            case_id=case_id,
            quote_id=quote.quote_id,
            disposition="error",
            reason="case is missing a ceiling mapping",
            amount=_money(quote.amount),
            ceiling=ceiling_text,
            source=source,
        )

    try:
        ceiling = Ceiling(
            partner=_require_text(raw_ceiling["partner"], "ceiling.partner"),
            limit=_parse_decimal(raw_ceiling["limit"], "ceiling.limit"),
            currency=_currency(raw_ceiling.get("currency", quote.currency), "ceiling.currency"),
        )
        if ceiling.limit < 0:
            raise ValueError("ceiling.limit must not be negative")
        outcome = evaluate_quote(quote, ceiling)
    except (TypeError, ValueError, KeyError) as exc:
        return Disposition(
            case_id=case_id,
            quote_id=quote.quote_id,
            disposition="error",
            reason=str(exc),
            amount=_money(quote.amount),
            ceiling=ceiling_text,
            source=source,
        )
    return Disposition(
        case_id=case_id,
        quote_id=outcome.quote_id,
        disposition=outcome.disposition,
        reason=outcome.reason,
        amount=outcome.amount,
        ceiling=outcome.ceiling,
        source=source,
    )


# --- mock fixture set ----------------------------------------------------

MOCK_PARTNER_FIXTURES: tuple[Mapping[str, Any], ...] = (
    {
        "case_id": "public-repo-parse-ok",
        "source": "public repo",
        "expect": "accept",
        "quote": {
            "quote_id": "Q-1001",
            "partner": "Partner A",
            "amount": "$1,250.50",
            "currency": "USD",
        },
        "ceiling": {"partner": "Partner A", "limit": "2000.00", "currency": "USD"},
    },
    {
        "case_id": "public-repo-ceiling-equal",
        "source": "public repo",
        "expect": "accept",
        "quote": {"quote_id": "Q-1002", "partner": "Partner A", "amount": "2000.00"},
        "ceiling": {"partner": "Partner A", "limit": "2000.00"},
    },
    {
        "case_id": "public-repo-ceiling-refused",
        "source": "public repo",
        "expect": "refuse",
        "quote": {"quote_id": "Q-1003", "partner": "Partner A", "amount": "2000.01"},
        "ceiling": {"partner": "Partner A", "limit": "2000.00"},
    },
    {
        "case_id": "private-repo-amount-error",
        "source": "private repo",
        "expect": "error",
        "quote": {"quote_id": "Q-2001", "partner": "Partner B", "amount": "(94400.00)"},
        "ceiling": {"partner": "Partner B", "limit": "100000.00"},
    },
    {
        "case_id": "private-repo-accept",
        "source": "private repo",
        "expect": "accept",
        "quote": {"quote_id": "Q-2002", "partner": "Partner B", "amount": "94,400.00"},
        "ceiling": {"partner": "Partner B", "limit": "100000.00"},
    },
    {
        "case_id": "Graded-float-error",
        "source": "Graded",
        "expect": "error",
        "quote": {"quote_id": "Q-3001", "partner": "Partner C", "amount": 12.5},
        "ceiling": {"partner": "Partner C", "limit": "100.00"},
    },
    {
        "case_id": "Graded-partner-refused",
        "source": "Graded",
        "expect": "refuse",
        "quote": {"quote_id": "Q-3002", "partner": "Partner C", "amount": "50.00"},
        "ceiling": {"partner": "Partner D", "limit": "100.00"},
    },
)


def run_partner_connector_smoke(
    fixtures: Sequence[Mapping[str, Any]] = MOCK_PARTNER_FIXTURES,
) -> SmokeReport:
    """Run every fixture case and return a deterministic :class:`SmokeReport`.

    Each fixture is a mapping with ``case_id``, ``source`` (one of
    ``"public repo"``, ``"private repo"`` or ``"Graded"``), ``quote`` and
    ``ceiling``.  Cases whose outcome matches the fixture's ``expect`` field
    (``"accept"``, ``"refuse"`` or ``"error"``) count as passing; cases that
    disagree with their expectation, or that carry no expectation, count as
    failing.  The ordering of ``dispositions`` follows the fixture order.

    Malformed fixtures never raise: a bad quote or ceiling is recorded as an
    ``"error"`` disposition with a human-readable reason.
    """
    if isinstance(fixtures, (str, bytes, bytearray)) or not isinstance(fixtures, Sequence):
        raise TypeError("fixtures must be a sequence of mappings")

    dispositions: list[Disposition] = []
    pass_count = 0
    fail_count = 0
    for index, raw in enumerate(fixtures):
        if not isinstance(raw, Mapping):
            raw = {"case_id": f"<fixture {index}>", "source": "", "quote": {}, "ceiling": {}}
        disposition = _evaluate_case(raw)
        dispositions.append(disposition)
        expected = raw.get("expect")
        if expected is not None and disposition.disposition == expected:
            pass_count += 1
        else:
            fail_count += 1

    return SmokeReport(
        schema_version=SCHEMA_VERSION,
        terminology=TERMINOLOGY,
        fixture_count=len(dispositions),
        pass_count=pass_count,
        fail_count=fail_count,
        dispositions=tuple(dispositions),
    )
