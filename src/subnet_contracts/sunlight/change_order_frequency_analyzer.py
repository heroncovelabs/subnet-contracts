"""Analyze how often public change orders are issued against each contract.

The public entry points are :class:`ChangeOrderFrequencyReport` and
:func:`analyzeChangeOrderFrequency`.  Given a flat iterable of change-order
records, the analyzer groups them by contract, counts the orders per
contract, assigns each contract a frequency band and flags contracts whose
count is an outlier relative to the other contracts in the same input.

The analyzer measures the recorded figures only.  It reports objective,
rule-based findings and makes no judgement about the jurisdiction, the
vendor or any official.

Change orders
-------------
Each change order is a mapping with a required ``contract_id`` (a string or
integer identifier) and optional:

* ``change_order_id`` (aliases: ``order_id``, ``id``) -- must be unique
  within its contract, so a duplicated record cannot inflate the count;
* ``effective_date`` (alias: ``date``) -- an ISO ``YYYY-MM-DD`` string or
  :class:`~datetime.date`, used to report the first and last order dates.

Frequency bands
---------------
Each contract's change-order count falls into one band:

* ``"low"`` -- at most :data:`LOW_BAND_MAX` (2) orders;
* ``"moderate"`` -- at most :data:`MODERATE_BAND_MAX` (5) orders;
* ``"high"`` -- more than :data:`MODERATE_BAND_MAX` orders.

Outliers
--------
A contract is flagged as an outlier when its count strictly exceeds
:data:`OUTLIER_FACTOR` (2) times the median count across all contracts in
the input.  The comparison is exact integer arithmetic, so a half-integer
median never introduces rounding.  With a single contract the median equals
its own count, so it is never an outlier.

Output
------
``analyzeChangeOrderFrequency`` returns a tuple of
:class:`ChangeOrderFrequencyReport`, one per contract, sorted by
``contract_id``.  Shares of the total are percentages as strings quantized to
hundredths, rounded half-up.  Malformed input raises :class:`TypeError`
(wrong type) or :class:`ValueError` (invalid value, missing ``contract_id``,
duplicate change-order identifier).  Inputs are never mutated and the result
is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

__all__ = [
    "LOW_BAND_MAX",
    "MODERATE_BAND_MAX",
    "OUTLIER_FACTOR",
    "ChangeOrderFrequencyReport",
    "analyzeChangeOrderFrequency",
]

LOW_BAND_MAX = 2
MODERATE_BAND_MAX = 5
OUTLIER_FACTOR = 2

_PERCENT_QUANTUM = Decimal("0.01")
_ORDER_ID_FIELDS = ("change_order_id", "order_id", "id")
_ORDER_DATE_FIELDS = ("effective_date", "date")


@dataclass(frozen=True)
class ChangeOrderFrequencyReport:
    """Change-order frequency for one contract.

    ``change_order_count`` is the number of orders recorded for the contract
    and ``share_pct`` is that count as a percentage of all orders in the
    input.  ``first_date`` and ``last_date`` are ISO dates of the earliest
    and latest dated orders, or ``None`` when no order carried a date.
    ``median_count`` is the median count across all contracts, the baseline
    used for ``is_outlier``.
    """

    contract_id: str
    change_order_count: int
    share_pct: str
    first_date: str | None
    last_date: str | None
    frequency_band: str
    median_count: str
    is_outlier: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "change_order_count": self.change_order_count,
            "share_pct": self.share_pct,
            "first_date": self.first_date,
            "last_date": self.last_date,
            "frequency_band": self.frequency_band,
            "median_count": self.median_count,
            "is_outlier": self.is_outlier,
        }


def _clean_identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{field} must not contain control characters")
    return text


def _first_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping:
            return name, mapping[name]
    return None, None


def _parse_date(value: Any, field: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{field} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{field} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _frequency_band(count: int) -> str:
    if count <= LOW_BAND_MAX:
        return "low"
    if count <= MODERATE_BAND_MAX:
        return "moderate"
    return "high"


def _twice_median(counts: list[int]) -> int:
    """Twice the median of ``counts``, which keeps half-integer medians exact."""

    ordered = sorted(counts)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return 2 * ordered[middle]
    return ordered[middle - 1] + ordered[middle]


def _format_median(twice_median: int) -> str:
    whole, half = divmod(twice_median, 2)
    return f"{whole}.5" if half else str(whole)


def _percent(part: int, whole: int) -> str:
    return str((Decimal(part) * 100 / Decimal(whole)).quantize(_PERCENT_QUANTUM, rounding=ROUND_HALF_UP))


def analyzeChangeOrderFrequency(
    changeOrders: Iterable[Mapping[str, Any]],
) -> tuple[ChangeOrderFrequencyReport, ...]:
    """Return one :class:`ChangeOrderFrequencyReport` per contract.

    ``changeOrders`` is an iterable of change-order mappings, each with a
    ``contract_id`` and optional ``change_order_id`` and ``effective_date``
    (see the module docstring).  Reports are sorted by ``contract_id``; an
    empty input yields an empty tuple.
    """

    if isinstance(changeOrders, (Mapping, str, bytes, bytearray)) or not isinstance(
        changeOrders, Iterable
    ):
        raise TypeError("changeOrders must be an iterable of mappings")

    counts: dict[str, int] = {}
    dates: dict[str, list[date]] = {}
    seen_ids: set[tuple[str, str]] = set()
    for index, raw in enumerate(changeOrders):
        if not isinstance(raw, Mapping):
            raise TypeError(f"changeOrders[{index}] must be a mapping, got {type(raw).__name__}")
        if raw.get("contract_id") is None:
            raise ValueError(f"changeOrders[{index}] must include 'contract_id'")
        contract_id = _clean_identifier(raw["contract_id"], f"changeOrders[{index}].contract_id")

        id_field, id_value = _first_present(raw, _ORDER_ID_FIELDS)
        if id_field is not None and id_value is not None:
            order_id = _clean_identifier(id_value, f"changeOrders[{index}].{id_field}")
            if (contract_id, order_id) in seen_ids:
                raise ValueError(
                    f"changeOrders[{index}]: duplicate change_order_id {order_id!r} "
                    f"for contract {contract_id!r}"
                )
            seen_ids.add((contract_id, order_id))

        date_field, date_value = _first_present(raw, _ORDER_DATE_FIELDS)
        effective_date = (
            None if date_field is None else _parse_date(date_value, f"changeOrders[{index}].{date_field}")
        )

        counts[contract_id] = counts.get(contract_id, 0) + 1
        contract_dates = dates.setdefault(contract_id, [])
        if effective_date is not None:
            contract_dates.append(effective_date)

    if not counts:
        return ()

    total = sum(counts.values())
    twice_median = _twice_median(list(counts.values()))
    median_text = _format_median(twice_median)
    reports = []
    for contract_id in sorted(counts):
        count = counts[contract_id]
        contract_dates = dates[contract_id]
        reports.append(
            ChangeOrderFrequencyReport(
                contract_id=contract_id,
                change_order_count=count,
                share_pct=_percent(count, total),
                first_date=min(contract_dates).isoformat() if contract_dates else None,
                last_date=max(contract_dates).isoformat() if contract_dates else None,
                frequency_band=_frequency_band(count),
                median_count=median_text,
                # count > factor * median, scaled by two to stay in integers.
                is_outlier=2 * count > OUTLIER_FACTOR * twice_median,
            )
        )
    return tuple(reports)
