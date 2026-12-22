"""Read-only cross-agency shared-vendor anomaly summary exporter.

:func:`export_anomalies` turns an iterable of :class:`Contract` records into
deterministic JSON text listing the vendors that appear in at least
``agency_threshold`` distinct agencies.  The figures are read-only
informational analytics only: "anomaly" names this selection rule and is not a
judgement about any vendor or agency.

``total_gamma`` is the vendor's sum over all of its contracts and
``share_pct`` is that sum as a percentage (0-100) of the net total of *all*
input contracts, including those of vendors that are not selected.  It is
``0.0`` when that net total is zero.  Both are computed exactly and rounded
half-up (away from zero) to two decimals.  Negative amounts (de-obligations)
are kept, so a share can be negative or exceed 100.

Text is whitespace-collapsed.  Agencies are compared ignoring case; vendor
identifiers are case-sensitive.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

__all__ = ["SCHEMA_VERSION", "Contract", "export_anomalies"]

SCHEMA_VERSION = 1


def _text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must be a non-empty string")
    return text


@dataclass(frozen=True)
class Contract:
    """One contract amount attributed to a vendor and an agency."""

    vendor_id: str
    agency: str
    amount_gamma: int | float | Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "vendor_id", _text(self.vendor_id, "vendor_id"))
        object.__setattr__(self, "agency", _text(self.agency, "agency"))
        amount = self.amount_gamma
        if isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal)):
            raise TypeError("amount_gamma must be an int, float or Decimal")
        if isinstance(amount, (float, Decimal)) and not math.isfinite(amount):
            raise ValueError("amount_gamma must be finite")


def _exact(amount: int | float | Decimal) -> Fraction:
    # A float means its shortest decimal form (0.1), not its binary expansion.
    return Fraction(repr(amount) if isinstance(amount, float) else amount)


def _round2(value: Fraction) -> float:
    cents = math.floor(abs(value) * 100 + Fraction(1, 2))
    return (-cents if value < 0 else cents) / 100


def export_anomalies(
    contracts: Iterable[Contract], agency_threshold: int = 2
) -> str:
    """Return the shared-vendor anomaly summary as deterministic JSON text.

    The object holds ``schema_version``, ``vendor_count`` (number of selected
    vendors) and ``vendors``, sorted ascending by ``vendor_id``, each with
    ``vendor_id``, ``agency_count``, ``total_gamma`` and ``share_pct``.  The
    output does not depend on input order.

    Raises :class:`TypeError` for a non-:class:`Contract` item or a
    non-integer threshold and :class:`ValueError` for a threshold below 1.
    """
    if isinstance(agency_threshold, bool) or not isinstance(agency_threshold, int):
        raise TypeError("agency_threshold must be an int")
    if agency_threshold < 1:
        raise ValueError("agency_threshold must be at least 1")

    agencies: dict[str, set[str]] = {}
    totals: dict[str, Fraction] = {}
    grand_total = Fraction(0)
    for contract in contracts:
        if not isinstance(contract, Contract):
            raise TypeError("contracts must contain only Contract records")
        amount = _exact(contract.amount_gamma)
        vendor = contract.vendor_id
        agencies.setdefault(vendor, set()).add(contract.agency.casefold())
        totals[vendor] = totals.get(vendor, Fraction(0)) + amount
        grand_total += amount

    vendors = [
        {
            "vendor_id": vendor,
            "agency_count": len(agencies[vendor]),
            "total_gamma": _round2(totals[vendor]),
            "share_pct": _round2(totals[vendor] * 100 / grand_total)
            if grand_total
            else 0.0,
        }
        for vendor in sorted(agencies)
        if len(agencies[vendor]) >= agency_threshold
    ]
    return json.dumps(
        {
            "schema_version": SCHEMA_VERSION,
            "vendor_count": len(vendors),
            "vendors": vendors,
        },
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
