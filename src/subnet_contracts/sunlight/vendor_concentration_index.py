"""Deterministic vendor concentration analysis for public contract awards.

The public entry point is :func:`build_vendor_concentration_index`.  It turns
an iterable of :class:`VendorAward` records for one agency into an exact,
JSON-friendly concentration report using only the Python standard library.
:func:`render_vendor_concentration_report` renders a report as deterministic,
escaped Markdown.

Only the recorded award amounts are measured; vendor names are reported as
recorded and no judgement is made about any vendor, recipient or agency.
Vendor share and the Herfindahl-Hirschman index (HHI) are fractions of the
agency's net award total.  HHI is reported on the conventional 0-to-10,000
scale and computed from exact integer cents with half-up rounding, so results
never depend on the caller's Decimal context.  Monetary strings use two
decimals, shares four and HHI two.

Negative awards (de-obligations) are kept and reduce the agency and vendor
totals.  When the net total is zero, concentration is not meaningful: HHI is
``"0.00"`` and every share is ``"0.0000"``.  Labels are objective, rule-based
strings derived from the computed figures.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "REPORT_TITLE",
    "VendorAward",
    "build_vendor_concentration_index",
    "render_vendor_concentration_report",
]

REPORT_TITLE = "Vendor Concentration Report"

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must be a non-empty string")
    return text


def _optional_text(value: Any, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _amount(value: Any, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise TypeError(
            f"{field} must be a Decimal, int or string, not {type(value).__name__}"
        )
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "").removeprefix("$")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{field} is not a number: {value!r}") from None
    else:
        raise TypeError(
            f"{field} must be a Decimal, int or string, not {type(value).__name__}"
        )
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite")
    if amount != amount.quantize(_CENT):
        raise ValueError(f"{field} must be a whole number of cents")
    return amount.quantize(_CENT)


def _format_ratio(numerator: int, denominator: int, digits: int) -> str:
    """Format ``numerator / denominator`` rounded half-up to ``digits`` places."""
    if denominator == 0:
        raise ValueError("denominator must not be zero")
    scale = 10**digits
    sign = "-" if (numerator < 0) != (denominator < 0) else ""
    quotient, remainder = divmod(abs(numerator) * scale, abs(denominator))
    if 2 * remainder >= abs(denominator):
        quotient += 1
    if digits == 0:
        return f"{sign}{quotient}"
    text = str(quotient).rjust(digits + 1, "0")
    return f"{sign}{text[:-digits]}.{text[-digits:]}"


def _cents(value: Decimal) -> int:
    """Return an exact integer number of cents for a cent-quantized Decimal."""
    return int(value * 100)


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}{whole}.{fraction:02d}"


@dataclass(frozen=True)
class VendorAward:
    """One contract award attributed to an agency and a vendor.

    Fields are validated and normalized on construction: text is
    whitespace-collapsed and ``amount`` becomes a cent-quantized
    :class:`~decimal.Decimal`.  Negative amounts are kept because
    de-obligations are legitimate spending records.
    """

    award_id: str
    agency: str
    vendor: str
    amount: Decimal
    description: str | None = None

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        set_field(self, "award_id", _text(self.award_id, "award_id"))
        set_field(self, "agency", _text(self.agency, "agency"))
        set_field(self, "vendor", _text(self.vendor, "vendor"))
        set_field(self, "amount", _amount(self.amount, "amount"))
        set_field(self, "description", _optional_text(self.description, "description"))


def _ordered_vendors(totals: Mapping[str, int], total: int) -> list[str]:
    if total > 0:
        return sorted(totals, key=lambda vendor: (-totals[vendor], vendor))
    if total < 0:
        return sorted(totals, key=lambda vendor: (totals[vendor], vendor))
    return sorted(totals)


def _hhi(totals: Mapping[str, int], total: int) -> str:
    if total == 0 or not totals:
        return _format_ratio(0, 1, 2)
    squared = sum(amount * amount for amount in totals.values()) * 10000
    return _format_ratio(squared, total * total, 2)


def _labels(
    total: int, hhi: str, top_vendor_share: str, award_count: int, vendor_count: int
) -> list[str]:
    labels: set[str] = set()
    if award_count == 0:
        labels.add("no_awards")
    if total == 0:
        labels.add("no_total_amount")
    if vendor_count == 1:
        labels.add("single_vendor")
    if total != 0:
        hhi_value = Decimal(hhi)
        if hhi_value >= Decimal("2500"):
            labels.add("highly_concentrated")
        elif hhi_value >= Decimal("1500"):
            labels.add("moderately_concentrated")
        else:
            labels.add("unconcentrated")
        if Decimal(top_vendor_share) > Decimal("0.5"):
            labels.add("majority_vendor")
    return sorted(labels)


def build_vendor_concentration_index(awards: Iterable[VendorAward]) -> dict[str, Any]:
    """Compute vendor concentration metrics for one agency's contract awards.

    ``awards`` must be an iterable of :class:`VendorAward` records (a mapping,
    string, bytes or other non-iterable is rejected).  Every record must name
    the same agency, matched ignoring case and repeated whitespace, and carry
    a unique ``award_id``.  Returns a JSON-friendly dictionary:

    ``agency``
        The agency name as normalized on the first award (``None`` if empty).
    ``award_count``, ``vendor_count``
        Number of awards and distinct vendors.
    ``total_amount``
        Net total of all awards as a two-decimal string.
    ``hhi``
        Herfindahl-Hirschman index on the conventional 0-to-10,000 scale as a
        two-decimal string; ``"0.00"`` when the net total is zero.
    ``top_vendor`` and ``top_vendor_share``
        Highest-share vendor and its share as a four-decimal string
        (``None`` and ``"0.0000"`` when there are no awards).  Ties break by
        vendor name.
    ``vendors``
        Rows ordered by share descending (ascending when the net total is
        negative; ties by vendor name), each with ``vendor``, ``award_count``,
        ``total_amount``, ``share`` (four decimals) and ``share_pct`` (0-100,
        two decimals).
    ``labels``
        Sorted rule labels: ``no_awards``, ``no_total_amount``,
        ``single_vendor``, ``unconcentrated`` (HHI < 1500),
        ``moderately_concentrated`` (1500 <= HHI < 2500),
        ``highly_concentrated`` (HHI >= 2500), and ``majority_vendor``
        (top share above 50%).
    ``report``
        Deterministic Markdown report from
        :func:`render_vendor_concentration_report`.

    Raises :class:`TypeError` for malformed input and :class:`ValueError` for
    duplicate award ids or awards from more than one agency.
    """
    if isinstance(awards, (Mapping, str, bytes, bytearray)):
        raise TypeError("awards must be an iterable of VendorAward")
    try:
        items = list(awards)
    except TypeError:
        raise TypeError("awards must be an iterable of VendorAward") from None

    seen_ids: set[str] = set()
    agency: str | None = None
    agency_key: str | None = None
    for index, award in enumerate(items):
        if not isinstance(award, VendorAward):
            raise TypeError(
                f"award {index} must be a VendorAward, not {type(award).__name__}"
            )
        if award.award_id in seen_ids:
            raise ValueError(f"award {index}: duplicate award_id {award.award_id!r}")
        seen_ids.add(award.award_id)
        key = award.agency.casefold()
        if agency_key is None:
            agency_key = key
            agency = award.agency
        elif key != agency_key:
            raise ValueError(
                f"award {index}: agency {award.agency!r} does not match {agency!r}"
            )

    totals: dict[str, int] = {}
    counts: dict[str, int] = {}
    total = 0
    for award in items:
        amount = _cents(award.amount)
        totals[award.vendor] = totals.get(award.vendor, 0) + amount
        counts[award.vendor] = counts.get(award.vendor, 0) + 1
        total += amount

    ordered = _ordered_vendors(totals, total)
    vendor_rows: list[dict[str, Any]] = []
    for vendor in ordered:
        if total == 0:
            share = _format_ratio(0, 1, 4)
            share_pct = _format_ratio(0, 1, 2)
        else:
            share = _format_ratio(totals[vendor], total, 4)
            share_pct = _format_ratio(totals[vendor] * 100, total, 2)
        vendor_rows.append(
            {
                "vendor": vendor,
                "award_count": counts[vendor],
                "total_amount": _money(totals[vendor]),
                "share": share,
                "share_pct": share_pct,
            }
        )

    top_vendor = ordered[0] if ordered else None
    top_vendor_share = vendor_rows[0]["share"] if vendor_rows else _format_ratio(0, 1, 4)
    hhi = _hhi(totals, total)
    result: dict[str, Any] = {
        "agency": agency,
        "award_count": len(items),
        "vendor_count": len(totals),
        "total_amount": _money(total),
        "hhi": hhi,
        "top_vendor": top_vendor,
        "top_vendor_share": top_vendor_share,
        "labels": _labels(total, hhi, top_vendor_share, len(items), len(totals)),
        "vendors": vendor_rows,
    }
    result["report"] = render_vendor_concentration_report(result)
    return result


def _escaped(value: Any) -> str:
    text = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def render_vendor_concentration_report(index: Mapping[str, Any]) -> str:
    """Render a concentration index as deterministic, escaped Markdown.

    ``index`` must be a mapping shaped like the dictionary returned by
    :func:`build_vendor_concentration_index`; no values are recomputed and
    vendor rows keep the index order.  Agency and vendor text is escaped for
    Markdown and the result always ends with a newline.
    """
    if not isinstance(index, Mapping):
        raise TypeError("index must be a mapping")
    lines = [
        f"# {REPORT_TITLE}",
        "",
        f"Agency: {_escaped(index['agency']) if index['agency'] is not None else 'none'}",
        "",
        f"- Awards: {index['award_count']}",
        f"- Vendors: {index['vendor_count']}",
        f"- Total amount: ${index['total_amount']}",
        f"- HHI: {index['hhi']}",
        (
            "- Top vendor: "
            + (_escaped(index["top_vendor"]) if index["top_vendor"] is not None else "none")
            + f" ({index['top_vendor_share']})"
        ),
        f"- Labels: {', '.join(index['labels']) if index['labels'] else 'none'}",
        "",
    ]
    if not index["vendors"]:
        lines.append("No vendors recorded.")
        return "\n".join(lines) + "\n"
    lines += [
        "| Vendor | Awards | Total amount | Share | Share % |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in index["vendors"]:
        lines.append(
            f"| {_escaped(row['vendor'])} | {row['award_count']} "
            f"| ${row['total_amount']} | {row['share']} | {row['share_pct']}% |"
        )
    return "\n".join(lines) + "\n"
