"""Deterministic year-over-year budget line-item diff tables.

Compares the line items of two municipal or county budget books (for example
an FY2026 adopted budget against an FY2027 adopted budget) and renders the
result as HTML, Markdown or CSV.  Only the Python standard library is used;
dollar arithmetic is exact :class:`decimal.Decimal` arithmetic.

Input
-----
Each side is a sequence of line mappings::

    [
        {"line_id": "1100", "description": "Police", "amount": "1250000.00",
         "page": 42},
        {"line_id": "1200", "amount": 98000, "page": "B-7"},
    ]

``line_id`` is a non-blank string or integer and must be unique within a
side.  ``amount`` is a :class:`~decimal.Decimal`, an ``int`` (not ``bool``)
or a decimal string; floats, booleans, non-finite values and malformed
strings are rejected.  ``description`` (optional) is a string and ``page``
(optional) is the budget-book page citation: a positive integer or a
non-blank string such as ``"B-7"``.

Output
------
:func:`build_diff_table` returns ``prior_label``, ``current_label``, ``rows``
sorted by line ID and ``totals``.  Each row has ``line_id``,
``description``, ``status`` (``"changed"``, ``"unchanged"``, ``"new"`` or
``"removed"``), ``prior``, ``current``, ``delta``, ``percent``,
``prior_page`` and ``current_page``.  A side missing a line contributes
``Decimal(0)`` to the arithmetic and ``None`` as its page.

``percent`` is ``(current - prior) / abs(prior) * 100`` rounded half-even to
two decimal places, computed exactly with fractions so the result never
depends on the caller's decimal context.  It is ``None`` when the prior
amount is zero (including new lines).

:func:`render_html`, :func:`render_markdown` and :func:`render_csv` render a
table from :func:`build_diff_table` with a trailing totals row.  Dollar
amounts always show at least cents and keep any finer precision exactly.
"""
from __future__ import annotations

import csv
import html
import io
import re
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
from fractions import Fraction
from typing import Any

__all__ = ["build_diff_table", "render_csv", "render_html", "render_markdown"]

_ZERO = Decimal(0)
_CENT = Decimal("0.01")

# Money arithmetic must be exact even for large, mixed-scale amounts.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)

_MARKDOWN_SPECIAL = re.compile(r"([\\|`*_\[\]<>#])")
# Spreadsheet applications treat cells starting with these as formulas.
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


# --- input normalization ----------------------------------------------------


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal amount") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    # Canonicalize signed zero so equal amounts render identically.
    return _ZERO if amount == 0 else amount


def _page(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a positive integer or string")
    if isinstance(value, int):
        if value < 1:
            raise ValueError(f"{label}: must be a positive page number")
        return str(value)
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _description(value: Any, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    return " ".join(value.split())


def _label(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{name}: must not be blank")
    return text


def _normalize_side(value: Any, label: str) -> dict[str, dict[str, Any]]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise TypeError(f"{label}: must be a sequence of budget lines")
    records: dict[str, dict[str, Any]] = {}
    for index, entry in enumerate(value):
        entry_label = f"{label}[{index}]"
        if not isinstance(entry, Mapping):
            raise TypeError(f"{entry_label}: must be a mapping")
        if "line_id" not in entry:
            raise ValueError(f"{entry_label}: missing line_id")
        line_id = _identifier(entry["line_id"], f"{entry_label}.line_id")
        if line_id in records:
            raise ValueError(f"{label}: duplicate line ID {line_id!r}")
        if "amount" not in entry:
            raise ValueError(f"{entry_label}: missing amount")
        records[line_id] = {
            "amount": _amount(entry["amount"], f"{entry_label}.amount"),
            "description": _description(
                entry.get("description"), f"{entry_label}.description"
            ),
            "page": _page(entry.get("page"), f"{entry_label}.page"),
        }
    return records


# --- arithmetic -------------------------------------------------------------


def _percent(prior: Decimal, delta: Decimal) -> Decimal | None:
    if prior == 0:
        return None
    # round() on a Fraction is exact and rounds half to even.
    hundredths = round(Fraction(delta) * 10000 / Fraction(prior.copy_abs()))
    return Decimal(f"{hundredths}E-2")


def build_diff_table(
    prior: Any,
    current: Any,
    *,
    prior_label: str = "Prior year",
    current_label: str = "Current year",
) -> dict[str, Any]:
    """Diff two budget years line by line.

    ``prior`` and ``current`` are sequences of line mappings as documented in
    the module docstring.  The labels name the amount columns when rendered,
    for example ``"FY2026"`` and ``"FY2027"``.  Inputs are never mutated.
    """
    labels = (
        _label(prior_label, "prior_label"),
        _label(current_label, "current_label"),
    )
    old = _normalize_side(prior, "prior")
    new = _normalize_side(current, "current")

    rows: list[dict[str, Any]] = []
    with localcontext(_EXACT_CONTEXT):
        for line_id in sorted(old.keys() | new.keys()):
            before = old.get(line_id)
            after = new.get(line_id)
            prior_amount = _ZERO if before is None else before["amount"]
            current_amount = _ZERO if after is None else after["amount"]
            if before is None:
                status = "new"
            elif after is None:
                status = "removed"
            elif prior_amount == current_amount:
                status = "unchanged"
            else:
                status = "changed"
            # Prefer the current year's wording, falling back to the prior's.
            descriptions = [
                record["description"]
                for record in (after, before)
                if record is not None and record["description"]
            ]
            description = descriptions[0] if descriptions else ""
            delta = current_amount - prior_amount
            rows.append(
                {
                    "line_id": line_id,
                    "description": description,
                    "status": status,
                    "prior": prior_amount,
                    "current": current_amount,
                    "delta": delta,
                    "percent": _percent(prior_amount, delta),
                    "prior_page": None if before is None else before["page"],
                    "current_page": None if after is None else after["page"],
                }
            )
        prior_total = sum((row["prior"] for row in rows), _ZERO)
        current_total = sum((row["current"] for row in rows), _ZERO)
        total_delta = current_total - prior_total

    return {
        "prior_label": labels[0],
        "current_label": labels[1],
        "rows": rows,
        "totals": {
            "prior": prior_total,
            "current": current_total,
            "delta": total_delta,
            "percent": _percent(prior_total, total_delta),
        },
    }


# --- formatting -------------------------------------------------------------


def _plain_money(amount: Decimal) -> str:
    """Exact fixed-point text with at least two decimal places."""
    if amount.as_tuple().exponent > -2:
        with localcontext(_EXACT_CONTEXT):
            amount = amount.quantize(_CENT)
    return format(amount, "f")


def _display_money(amount: Decimal, *, signed: bool = False) -> str:
    whole, _, fraction = _plain_money(amount.copy_abs()).partition(".")
    text = f"${int(whole):,}.{fraction}"
    if amount < 0:
        return "-" + text
    if signed and amount > 0:
        return "+" + text
    return text


def _display_percent(percent: Decimal | None) -> str:
    if percent is None:
        return "n/a"
    sign = "+" if percent > 0 else ""
    return f"{sign}{format(percent, 'f')}%"


def _display_page(page: str | None) -> str:
    return "" if page is None else f"p. {page}"


def _headers(table: Mapping[str, Any]) -> list[str]:
    return [
        "Line",
        "Description",
        "Status",
        table["prior_label"],
        table["current_label"],
        "Change ($)",
        "Change (%)",
        f"{table['prior_label']} page",
        f"{table['current_label']} page",
    ]


def _display_cells(table: Mapping[str, Any]) -> tuple[list[list[str]], list[str]]:
    """Human-readable body rows and totals row shared by HTML and Markdown."""
    body = [
        [
            row["line_id"],
            row["description"],
            row["status"],
            _display_money(row["prior"]),
            _display_money(row["current"]),
            _display_money(row["delta"], signed=True),
            _display_percent(row["percent"]),
            _display_page(row["prior_page"]),
            _display_page(row["current_page"]),
        ]
        for row in table["rows"]
    ]
    totals = table["totals"]
    footer = [
        "Total",
        "",
        "",
        _display_money(totals["prior"]),
        _display_money(totals["current"]),
        _display_money(totals["delta"], signed=True),
        _display_percent(totals["percent"]),
        "",
        "",
    ]
    return body, footer


# --- renderers --------------------------------------------------------------


def render_html(table: Mapping[str, Any]) -> str:
    """Render a diff table as an escaped, accessible HTML ``<table>``."""
    body, footer = _display_cells(table)
    lines = ['<table class="budget-line-diff">', "<thead>", "<tr>"]
    lines.extend(
        f'<th scope="col">{html.escape(header)}</th>' for header in _headers(table)
    )
    lines.extend(["</tr>", "</thead>", "<tbody>"])
    for row, cells in zip(table["rows"], body):
        lines.append(f'<tr class="status-{html.escape(row["status"])}">')
        lines.append(f'<th scope="row">{html.escape(cells[0])}</th>')
        lines.extend(f"<td>{html.escape(cell)}</td>" for cell in cells[1:])
        lines.append("</tr>")
    lines.extend(["</tbody>", "<tfoot>", "<tr>"])
    lines.append(f'<th scope="row">{html.escape(footer[0])}</th>')
    lines.extend(f"<td>{html.escape(cell)}</td>" for cell in footer[1:])
    lines.extend(["</tr>", "</tfoot>", "</table>"])
    return "\n".join(lines) + "\n"


def _markdown_cell(text: str) -> str:
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def _markdown_row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(_markdown_cell(cell) for cell in cells) + " |"


def render_markdown(table: Mapping[str, Any]) -> str:
    """Render a diff table as a GitHub-flavored Markdown table."""
    body, footer = _display_cells(table)
    headers = _headers(table)
    # Amount, change and percent columns are right-aligned.
    alignment = ["---", "---", "---", "---:", "---:", "---:", "---:", "---", "---"]
    lines = [_markdown_row(headers), "| " + " | ".join(alignment) + " |"]
    lines.extend(_markdown_row(cells) for cells in body)
    lines.append(_markdown_row(footer))
    return "\n".join(lines) + "\n"


def _csv_text(text: str) -> str:
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def render_csv(table: Mapping[str, Any]) -> str:
    """Render a diff table as CSV with plain machine-readable numbers.

    Amounts are exact fixed-point strings without currency symbols or
    grouping, percentages omit the ``%`` sign and are empty when undefined,
    and page cells hold the raw citation.  Text cells that a spreadsheet
    would evaluate as formulas are prefixed with an apostrophe.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([_csv_text(header) for header in _headers(table)])
    for row in table["rows"]:
        writer.writerow(
            [
                _csv_text(row["line_id"]),
                _csv_text(row["description"]),
                row["status"],
                _plain_money(row["prior"]),
                _plain_money(row["current"]),
                _plain_money(row["delta"]),
                "" if row["percent"] is None else format(row["percent"], "f"),
                _csv_text(row["prior_page"] or ""),
                _csv_text(row["current_page"] or ""),
            ]
        )
    totals = table["totals"]
    writer.writerow(
        [
            "Total",
            "",
            "",
            _plain_money(totals["prior"]),
            _plain_money(totals["current"]),
            _plain_money(totals["delta"]),
            "" if totals["percent"] is None else format(totals["percent"], "f"),
            "",
            "",
        ]
    )
    return buffer.getvalue()
