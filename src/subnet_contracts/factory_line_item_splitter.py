"""Split client invoice line items into Graded settlements and factory charges.

The public entry points are :func:`split_invoice_lines` and
:func:`render_invoice_summary`.

A client invoice mixes two kinds of line item:

* ``"graded_settlement"`` -- work settled through the Graded marketplace.
  These lines are passed through at zero markup: each one carries the
  ``settled_usd`` paid out through the marketplace and the ``billed_usd``
  charged to the client, and the two must be equal.
* ``"factory_orchestration"`` -- optional Software Factory orchestration
  charges.  They carry a single ``amount_usd`` and are only accepted when the
  client has opted in to the Software Factory.

Every line names the repo it was performed for as ``"public repo"`` or
``"private repo"``.  Amounts may be a :class:`decimal.Decimal`, an ``int`` or a
decimal string; floats and bools are rejected.  Amounts must be finite,
non-negative and expressed in whole cents.

Output is deterministic: lines are ordered by ``item_id`` within each section
and all totals are exact Decimals with two decimal places.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "FACTORY_ORCHESTRATION",
    "GRADED_SETTLEMENT",
    "PRIVATE_REPO",
    "PUBLIC_REPO",
    "InvoiceLine",
    "InvoiceSplit",
    "SIGNATURE",
    "render_invoice_summary",
    "split_invoice_lines",
]

GRADED_SETTLEMENT = "graded_settlement"
FACTORY_ORCHESTRATION = "factory_orchestration"
PUBLIC_REPO = "public repo"
PRIVATE_REPO = "private repo"
SIGNATURE = "The Ormas team"

_KINDS = (GRADED_SETTLEMENT, FACTORY_ORCHESTRATION)
_REPOS = (PUBLIC_REPO, PRIVATE_REPO)
_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class InvoiceLine:
    """A validated invoice line; ``amount_usd`` is what the client is billed."""

    item_id: str
    kind: str
    repo: str
    description: str
    amount_usd: Decimal


@dataclass(frozen=True)
class InvoiceSplit:
    """Invoice lines separated into Graded settlements and factory charges."""

    graded_lines: tuple[InvoiceLine, ...]
    factory_lines: tuple[InvoiceLine, ...]
    graded_total_usd: Decimal
    factory_total_usd: Decimal
    invoice_total_usd: Decimal
    totals_by_repo: tuple[tuple[str, Decimal], ...]


def _parse_amount(value: Any, label: str) -> Decimal:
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
    try:
        cents = amount.quantize(_CENT)
    except InvalidOperation:
        raise ValueError(f"{label}: amount is too large") from None
    if cents != amount:
        raise ValueError(f"{label}: must be a whole number of cents")
    # Fold -0 into +0.
    return cents.copy_abs()


def _require_text(item: Mapping[str, Any], key: str, label: str) -> str:
    if key not in item:
        raise ValueError(f"{label}: missing required field {key!r}")
    value = item[key]
    if not isinstance(value, str):
        raise TypeError(f"{label}: {key!r} must be a string")
    if not value.strip():
        raise ValueError(f"{label}: {key!r} must not be empty")
    return value.strip()


def _require_amount(item: Mapping[str, Any], key: str, label: str) -> Decimal:
    if key not in item:
        raise ValueError(f"{label}: missing required field {key!r}")
    return _parse_amount(item[key], f"{label}.{key}")


def _parse_line(item: Any, index: int) -> InvoiceLine:
    label = f"line[{index}]"
    if not isinstance(item, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    item_id = _require_text(item, "item_id", label)
    label = f"line {item_id!r}"
    kind = _require_text(item, "kind", label)
    if kind not in _KINDS:
        raise ValueError(f"{label}: kind must be one of {', '.join(_KINDS)}")
    repo = _require_text(item, "repo", label)
    if repo not in _REPOS:
        raise ValueError(f"{label}: repo must be {PUBLIC_REPO!r} or {PRIVATE_REPO!r}")
    description = _require_text(item, "description", label)

    if kind == GRADED_SETTLEMENT:
        if "amount_usd" in item:
            raise ValueError(
                f"{label}: Graded settlements use settled_usd/billed_usd, not amount_usd"
            )
        settled = _require_amount(item, "settled_usd", label)
        billed = _require_amount(item, "billed_usd", label)
        if billed != settled:
            raise ValueError(
                f"{label}: Graded settlements are billed at zero markup; "
                f"billed_usd {billed} != settled_usd {settled}"
            )
        amount = billed
    else:
        if "settled_usd" in item or "billed_usd" in item:
            raise ValueError(
                f"{label}: factory orchestration charges use amount_usd only"
            )
        amount = _require_amount(item, "amount_usd", label)

    return InvoiceLine(
        item_id=item_id,
        kind=kind,
        repo=repo,
        description=description,
        amount_usd=amount,
    )


def _total(lines: Iterable[InvoiceLine]) -> Decimal:
    return sum((line.amount_usd for line in lines), _ZERO)


def split_invoice_lines(
    items: Iterable[Mapping[str, Any]],
    *,
    factory_opt_in: bool = False,
) -> InvoiceSplit:
    """Validate ``items`` and separate them into Graded and factory sections.

    ``factory_opt_in`` records whether the client chose the optional Software
    Factory; without it any ``"factory_orchestration"`` line is rejected.

    Raises ``TypeError`` or ``ValueError`` for malformed items, duplicate
    ``item_id`` values, Graded settlements billed above or below their settled
    amount, and factory charges on an invoice that has not opted in.
    """
    if not isinstance(factory_opt_in, bool):
        raise TypeError("factory_opt_in: must be a bool")
    if isinstance(items, (str, bytes, Mapping)):
        raise TypeError("items: must be an iterable of line-item mappings")

    lines: list[InvoiceLine] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        line = _parse_line(item, index)
        if line.item_id in seen:
            raise ValueError(f"duplicate item_id {line.item_id!r}")
        seen.add(line.item_id)
        lines.append(line)

    lines.sort(key=lambda line: line.item_id)
    graded = tuple(line for line in lines if line.kind == GRADED_SETTLEMENT)
    factory = tuple(line for line in lines if line.kind == FACTORY_ORCHESTRATION)
    if factory and not factory_opt_in:
        raise ValueError(
            "factory orchestration charges require factory_opt_in=True: "
            + ", ".join(line.item_id for line in factory)
        )

    graded_total = _total(graded)
    factory_total = _total(factory)
    totals_by_repo = tuple(
        (repo, _total(line for line in lines if line.repo == repo)) for repo in _REPOS
    )
    return InvoiceSplit(
        graded_lines=graded,
        factory_lines=factory,
        graded_total_usd=graded_total,
        factory_total_usd=factory_total,
        invoice_total_usd=graded_total + factory_total,
        totals_by_repo=totals_by_repo,
    )


def _render_section(title: str, lines: tuple[InvoiceLine, ...], total: Decimal) -> list[str]:
    out = [title]
    if not lines:
        out.append("  (none)")
    for line in lines:
        out.append(
            f"  {line.item_id}  [{line.repo}]  {line.description}  ${line.amount_usd}"
        )
    out.append(f"  Subtotal: ${total}")
    return out


def render_invoice_summary(split: InvoiceSplit) -> str:
    """Render a client-facing plain-text summary signed by the Ormas team."""
    if not isinstance(split, InvoiceSplit):
        raise TypeError("split: must be an InvoiceSplit")
    out = _render_section(
        "Graded marketplace settlements (zero markup)",
        split.graded_lines,
        split.graded_total_usd,
    )
    out.append("")
    out.extend(
        _render_section(
            "Software Factory orchestration (optional)",
            split.factory_lines,
            split.factory_total_usd,
        )
    )
    out.append("")
    for repo, total in split.totals_by_repo:
        out.append(f"Total for {repo} work: ${total}")
    out.append(f"Invoice total: ${split.invoice_total_usd}")
    out.append("")
    out.append(f"-- {SIGNATURE}")
    return "\n".join(out) + "\n"
