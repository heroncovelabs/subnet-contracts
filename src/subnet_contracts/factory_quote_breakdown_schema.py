"""Two-layer quote schema separating Graded marketplace pricing from factory work.

The public entry points are :func:`validate_quote_breakdown` and
:func:`render_quote_breakdown`.

Quote shape
-----------
A quote breakdown is a mapping with two layers::

    {
        "currency": "USD",
        "repo_visibility": "public",
        "marketplace": [
            {
                "line_id": "mkt-1",
                "description": "Graded task: add parser tests",
                "provider_amount": "12.50",
                "quoted_amount": "12.50",
            },
        ],
        "factory": [
            {
                "line_id": "fac-1",
                "description": "Software Factory orchestration: task planning",
                "amount": "3.00",
            },
        ],
    }

``repo_visibility`` is ``"public"`` for a public repo or ``"private"`` for a
private repo.

The ``marketplace`` layer is required and holds at least one direct Graded
marketplace line.  These lines are zero-markup: ``quoted_amount`` must equal
``provider_amount`` exactly, so the buyer pays what the Graded marketplace
charges and nothing more.

The ``factory`` layer is optional (it may be omitted, ``None`` or empty) and
holds Software Factory orchestration line items, each with a single ``amount``.

Both layers are strict: unknown keys are rejected so that no extra pricing
fields can be smuggled into either layer, and a line belongs to exactly one
layer (``line_id`` values are unique across the whole quote).  Amounts may be a
:class:`decimal.Decimal`, an ``int`` or a decimal string; floats and bools are
rejected.  Amounts must be finite and non-negative.  All arithmetic is exact
and inputs are never mutated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = [
    "REPO_VISIBILITIES",
    "SIGNATURE",
    "render_quote_breakdown",
    "validate_quote_breakdown",
]

REPO_VISIBILITIES = ("private", "public")
SIGNATURE = "The Ormas team"

_TOP_LEVEL_KEYS = frozenset({"currency", "repo_visibility", "marketplace", "factory"})
_MARKETPLACE_KEYS = frozenset({"line_id", "description", "provider_amount", "quoted_amount"})
_FACTORY_KEYS = frozenset({"line_id", "description", "amount"})

# Large enough that summing finite Decimals never rounds; the Inexact trap
# turns any unexpected rounding into an error instead of a wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)


def _validate_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    if not value.strip():
        raise ValueError(f"{label}: must be non-empty")
    return value.strip()


def _validate_amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must be >= 0")
    # Fold -0 into +0 while keeping the declared scale.
    return amount.copy_abs()


def _check_keys(line: Mapping, allowed: frozenset, label: str) -> None:
    unknown = sorted(str(key) for key in line if key not in allowed)
    if unknown:
        raise ValueError(f"{label}: unknown keys {unknown}")
    missing = sorted(key for key in allowed if key not in line)
    if missing:
        raise ValueError(f"{label}: missing keys {missing}")


def _validate_lines(value: Any, label: str) -> Sequence:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise TypeError(f"{label}: must be a sequence of line mappings")
    for index, line in enumerate(value):
        if not isinstance(line, Mapping):
            raise TypeError(f"{label}[{index}]: must be a mapping")
    return value


def _validate_marketplace_line(line: Mapping, label: str) -> dict:
    _check_keys(line, _MARKETPLACE_KEYS, label)
    provider_amount = _validate_amount(line["provider_amount"], f"{label}.provider_amount")
    quoted_amount = _validate_amount(line["quoted_amount"], f"{label}.quoted_amount")
    if quoted_amount != provider_amount:
        raise ValueError(
            f"{label}: Graded marketplace lines are zero-markup; quoted_amount "
            f"{quoted_amount} must equal provider_amount {provider_amount}"
        )
    return {
        "line_id": _validate_text(line["line_id"], f"{label}.line_id"),
        "description": _validate_text(line["description"], f"{label}.description"),
        "amount": quoted_amount,
    }


def _validate_factory_line(line: Mapping, label: str) -> dict:
    _check_keys(line, _FACTORY_KEYS, label)
    return {
        "line_id": _validate_text(line["line_id"], f"{label}.line_id"),
        "description": _validate_text(line["description"], f"{label}.description"),
        "amount": _validate_amount(line["amount"], f"{label}.amount"),
    }


def _subtotal(lines: list) -> Decimal:
    with localcontext(_EXACT_CONTEXT):
        return sum((line["amount"] for line in lines), Decimal(0))


def validate_quote_breakdown(quote: Any) -> dict:
    """Validate *quote* and return a normalized two-layer breakdown.

    The result has ``currency``, ``repo_visibility``, ``marketplace``,
    ``factory`` and ``total`` keys.  Each layer is a mapping with ``lines``
    (input order preserved; every line has ``line_id``, ``description`` and a
    :class:`decimal.Decimal` ``amount``) and an exact ``subtotal``.  ``total``
    is the sum of both subtotals.  Raises ``TypeError`` or ``ValueError``
    describing the first problem found.
    """

    if not isinstance(quote, Mapping):
        raise TypeError("quote: must be a mapping")
    unknown = sorted(str(key) for key in quote if key not in _TOP_LEVEL_KEYS)
    if unknown:
        raise ValueError(f"quote: unknown keys {unknown}")
    for key in ("currency", "repo_visibility", "marketplace"):
        if key not in quote:
            raise ValueError(f"quote: missing {key}")

    currency = _validate_text(quote["currency"], "currency")
    repo_visibility = quote["repo_visibility"]
    if repo_visibility not in REPO_VISIBILITIES:
        raise ValueError(
            "repo_visibility: must be 'public' (public repo) or 'private' (private repo)"
        )

    raw_marketplace = _validate_lines(quote["marketplace"], "marketplace")
    if not raw_marketplace:
        raise ValueError("marketplace: must contain at least one Graded marketplace line")
    marketplace = [
        _validate_marketplace_line(line, f"marketplace[{index}]")
        for index, line in enumerate(raw_marketplace)
    ]

    raw_factory = quote.get("factory")
    factory = []
    if raw_factory is not None:
        factory = [
            _validate_factory_line(line, f"factory[{index}]")
            for index, line in enumerate(_validate_lines(raw_factory, "factory"))
        ]

    seen: set = set()
    for line in marketplace + factory:
        if line["line_id"] in seen:
            raise ValueError(f"line_id: duplicate {line['line_id']!r} across layers")
        seen.add(line["line_id"])

    marketplace_subtotal = _subtotal(marketplace)
    factory_subtotal = _subtotal(factory)
    with localcontext(_EXACT_CONTEXT):
        total = marketplace_subtotal + factory_subtotal
    return {
        "currency": currency,
        "repo_visibility": repo_visibility,
        "marketplace": {"lines": marketplace, "subtotal": marketplace_subtotal},
        "factory": {"lines": factory, "subtotal": factory_subtotal},
        "total": total,
    }


def render_quote_breakdown(quote: Any) -> str:
    """Render *quote* as deterministic plain text signed by the Ormas team.

    The quote is validated first, so invalid input raises exactly as in
    :func:`validate_quote_breakdown`.
    """

    breakdown = validate_quote_breakdown(quote)
    currency = breakdown["currency"]
    out = [f"Quote breakdown for a {breakdown['repo_visibility']} repo ({currency})", ""]
    out.append("Graded marketplace (zero markup):")
    for line in breakdown["marketplace"]["lines"]:
        out.append(f"  {line['line_id']}  {line['description']}  {line['amount']}")
    out.append(f"  Subtotal: {breakdown['marketplace']['subtotal']}")
    out.append("")
    out.append("Software Factory orchestration (optional):")
    if breakdown["factory"]["lines"]:
        for line in breakdown["factory"]["lines"]:
            out.append(f"  {line['line_id']}  {line['description']}  {line['amount']}")
    else:
        out.append("  (none)")
    out.append(f"  Subtotal: {breakdown['factory']['subtotal']}")
    out.append("")
    out.append(f"Total: {breakdown['total']} {currency}")
    out.append("")
    out.append(f"-- {SIGNATURE}")
    return "\n".join(out) + "\n"
