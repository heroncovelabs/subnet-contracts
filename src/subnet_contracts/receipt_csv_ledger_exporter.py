"""Deterministic CSV and JSON accounting export of settled Graded receipts.

Receipt shape (extra keys are ignored and never copied to the output)::

    {"receipt_id": "r-1", "tier": "gold", "status": "settled",
     "settled_at": "2026-03-01T12:00:00Z", "settled_usd": "1.25"}

Only receipts whose ``status`` is ``"settled"`` (case-insensitive) are
exported; others are skipped.  Settled receipts must carry a valid
``settled_at`` (ISO 8601 date or datetime; naive values are read as UTC) and a
finite, non-negative ``settled_usd`` (Decimal, int or decimal string; floats
are rejected).  Rows are sorted by ``(settled_at, receipt_id)`` so output does
not depend on input order.  Pure standard library, no I/O.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "CSV_COLUMNS",
    "SETTLED_STATUS",
    "export_ledger_csv",
    "export_ledger_json",
    "build_ledger_rows",
]

SETTLED_STATUS = "settled"
CSV_COLUMNS = ("receipt_id", "tier", "settled_at", "settled_usd")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
_TIER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _parse_moment(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day)
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: not an ISO 8601 date or datetime") from None
    else:
        raise TypeError(f"{label}: must be a date, datetime or ISO string")
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _parse_bound(value: Any, label: str, *, end: bool) -> datetime | None:
    """Return an inclusive UTC bound; date-only values cover the whole day."""
    if value is None:
        return None
    date_only = isinstance(value, date) and not isinstance(value, datetime)
    if isinstance(value, str):
        text = value.strip()
        date_only = len(text) == 10
    moment = _parse_moment(value, label)
    if date_only and end:
        return moment + timedelta(days=1) - timedelta(microseconds=1)
    return moment


def _parse_amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    try:
        amount = Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation:
        raise ValueError(f"{label}: not a valid decimal string") from None
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must be >= 0")
    return amount.copy_abs()


def _format_amount(amount: Decimal) -> str:
    return format(amount, "f")


def build_ledger_rows(
    receipts: Iterable[Mapping[str, Any]],
    *,
    start: Any = None,
    end: Any = None,
    tiers: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Validate, filter and sort settled receipts into ledger rows.

    ``start`` and ``end`` are inclusive; a date-only ``end`` includes that
    whole UTC day.  ``tiers`` limits rows to those tiers (case-insensitive);
    an empty collection matches nothing.  Each row has the keys in
    :data:`CSV_COLUMNS` with ``settled_at`` as UTC ``YYYY-MM-DDTHH:MM:SSZ``
    text and ``settled_usd`` as a Decimal.
    """
    if isinstance(receipts, (str, bytes, bytearray, Mapping)) or not isinstance(
        receipts, Iterable
    ):
        raise TypeError("receipts: must be an iterable of mappings")
    lower = _parse_bound(start, "start", end=False)
    upper = _parse_bound(end, "end", end=True)
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("start must not be after end")

    tier_filter: set[str] | None = None
    if tiers is not None:
        if isinstance(tiers, (str, bytes)) or not isinstance(tiers, Iterable):
            raise TypeError("tiers: must be an iterable of strings")
        tier_filter = set()
        for tier in tiers:
            if not isinstance(tier, str):
                raise TypeError("tiers: entries must be strings")
            name = tier.strip().lower()
            if not _TIER_RE.match(name):
                raise ValueError(f"tiers: invalid tier {tier!r}")
            tier_filter.add(name)

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, receipt in enumerate(receipts):
        label = f"receipts[{index}]"
        if not isinstance(receipt, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        status = receipt.get("status")
        if not isinstance(status, str) or not status.strip():
            raise ValueError(f"{label}.status: must be a non-empty string")
        if status.strip().lower() != SETTLED_STATUS:
            continue

        receipt_id = receipt.get("receipt_id")
        if not isinstance(receipt_id, str) or not _ID_RE.match(receipt_id):
            raise ValueError(f"{label}.receipt_id: missing or invalid")
        if receipt_id in seen:
            raise ValueError(f"{label}.receipt_id: duplicate {receipt_id!r}")
        seen.add(receipt_id)

        tier = receipt.get("tier")
        if not isinstance(tier, str) or not _TIER_RE.match(tier.strip().lower()):
            raise ValueError(f"{label}.tier: missing or invalid")
        tier = tier.strip().lower()

        if receipt.get("settled_at") is None:
            raise ValueError(f"{label}.settled_at: missing")
        moment = _parse_moment(receipt["settled_at"], f"{label}.settled_at")
        if receipt.get("settled_usd") is None:
            raise ValueError(f"{label}.settled_usd: missing")
        amount = _parse_amount(receipt["settled_usd"], f"{label}.settled_usd")

        if lower is not None and moment < lower:
            continue
        if upper is not None and moment > upper:
            continue
        if tier_filter is not None and tier not in tier_filter:
            continue
        rows.append(
            {
                "receipt_id": receipt_id,
                "tier": tier,
                "settled_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "settled_usd": amount,
            }
        )
    rows.sort(key=lambda row: (row["settled_at"], row["receipt_id"]))
    return rows


def export_ledger_csv(
    receipts: Iterable[Mapping[str, Any]],
    *,
    start: Any = None,
    end: Any = None,
    tiers: Iterable[str] | None = None,
) -> str:
    """Return the ledger as CSV text with a header row and ``\\n`` endings."""
    rows = build_ledger_rows(receipts, start=start, end=end, tiers=tiers)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow(
            [
                row["receipt_id"],
                row["tier"],
                row["settled_at"],
                _format_amount(row["settled_usd"]),
            ]
        )
    return buffer.getvalue()


def export_ledger_json(
    receipts: Iterable[Mapping[str, Any]],
    *,
    start: Any = None,
    end: Any = None,
    tiers: Iterable[str] | None = None,
) -> str:
    """Return the ledger as JSON text with rows, per-tier and overall totals.

    Amounts are exact decimal strings; keys are sorted and output is
    byte-stable for equal input.
    """
    rows = build_ledger_rows(receipts, start=start, end=end, tiers=tiers)
    total = Decimal(0)
    tier_totals: dict[str, Decimal] = {}
    for row in rows:
        total += row["settled_usd"]
        tier_totals[row["tier"]] = (
            tier_totals.get(row["tier"], Decimal(0)) + row["settled_usd"]
        )
    document = {
        "columns": list(CSV_COLUMNS),
        "row_count": len(rows),
        "rows": [
            {**row, "settled_usd": _format_amount(row["settled_usd"])} for row in rows
        ],
        "tier_totals_usd": {
            tier: _format_amount(value) for tier, value in sorted(tier_totals.items())
        },
        "total_usd": _format_amount(total),
    }
    return json.dumps(document, sort_keys=True, indent=2) + "\n"
