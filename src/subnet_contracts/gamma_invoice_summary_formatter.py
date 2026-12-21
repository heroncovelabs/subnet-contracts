"""Client-facing settlement summary formatter for Gamma tasks.

Each line item is a mapping with ``description`` (non-empty string),
``repo_kind`` (``"public repo"`` or ``"private repo"``), ``quantity``
(positive ``int``) and ``unit_amount_usd`` (non-negative ``Decimal``, ``int``
or decimal string; floats are rejected).  Optional ``graded`` (bool) marks a
line as Graded.  Any other key is ignored and never copied to the output, so
internal pricing data cannot leak.

Output is deterministic: rows keep input order and amounts use two decimals.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

__all__ = ["REPO_KINDS", "SIGNATURE", "build_summary", "format_json", "format_markdown"]

REPO_KINDS = ("public repo", "private repo")
SIGNATURE = "The Ormas team"
_CENT = Decimal("0.01")


def _money(value: Decimal) -> str:
    return format(value.quantize(_CENT, rounding=ROUND_HALF_EVEN), "f")


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(f"{label} must be an int, Decimal or decimal string")
    if not isinstance(value, (int, Decimal, str)):
        raise ValueError(f"{label} must be an int, Decimal or decimal string")
    try:
        d = Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation:
        raise ValueError(f"{label} is not a valid decimal") from None
    if not d.is_finite() or d < 0:
        raise ValueError(f"{label} must be finite and non-negative")
    return d


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return " ".join(value.split())


def build_summary(items: Iterable[Mapping[str, Any]], title: str = "Task settlement summary") -> dict[str, Any]:
    """Validate ``items`` and return a client-safe summary dict."""
    title = _text(title, "title")
    if isinstance(items, (str, bytes, Mapping)):
        raise ValueError("items must be an iterable of mappings")
    rows: list[dict[str, Any]] = []
    total = Decimal(0)
    for i, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ValueError(f"item {i} must be a mapping")
        desc = _text(item.get("description"), f"item {i} description")
        kind = item.get("repo_kind")
        if kind not in REPO_KINDS:
            raise ValueError(f"item {i} repo_kind must be one of {list(REPO_KINDS)}")
        qty = item.get("quantity")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise ValueError(f"item {i} quantity must be a positive int")
        unit = _amount(item.get("unit_amount_usd"), f"item {i} unit_amount_usd")
        graded = item.get("graded", False)
        if not isinstance(graded, bool):
            raise ValueError(f"item {i} graded must be a bool")
        line = (unit * qty).quantize(_CENT, rounding=ROUND_HALF_EVEN)
        total += line
        rows.append(
            {
                "description": desc,
                "repo": kind,
                "graded": graded,
                "quantity": qty,
                "unit_amount_usd": _money(unit),
                "line_total_usd": _money(line),
            }
        )
    return {
        "title": title,
        "items": rows,
        "item_count": len(rows),
        "total_usd": _money(total),
        "signed_by": SIGNATURE,
    }


def format_json(items: Iterable[Mapping[str, Any]], title: str = "Task settlement summary") -> str:
    """Return the summary as canonical JSON text."""
    return json.dumps(build_summary(items, title), indent=2, sort_keys=True, ensure_ascii=True)


def format_markdown(items: Iterable[Mapping[str, Any]], title: str = "Task settlement summary") -> str:
    """Return the summary as an itemized Markdown table."""
    s = build_summary(items, title)
    lines = [
        f"# {s['title']}",
        "",
        "| # | Description | Repo | Status | Qty | Unit (USD) | Total (USD) |",
        "|---|-------------|------|--------|----:|-----------:|------------:|",
    ]
    for n, r in enumerate(s["items"], 1):
        desc = r["description"].replace("\\", "\\\\").replace("|", "\\|")
        status = "Graded" if r["graded"] else "Pending"
        lines.append(
            f"| {n} | {desc} | {r['repo']} | {status} | {r['quantity']} "
            f"| {r['unit_amount_usd']} | {r['line_total_usd']} |"
        )
    lines += ["", f"**Total: {s['total_usd']} USD**", "", f"Signed, {SIGNATURE}", ""]
    return "\n".join(lines)
