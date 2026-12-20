"""Deterministic detection of likely split purchases in procurement awards.

The public entry point is :func:`flagSplitPurchases`.  A split purchase is a
single requirement broken into several smaller awards so that each one stays
under a competitive-bidding threshold.  This module flags groups of awards to
the same vendor that are each below the threshold, fall within a short window
of one another, and together sum above the threshold.  Only the recorded
figures are measured; no judgement about any vendor or official is made.

Awards
------
Each award is a mapping with:

* ``vendor`` -- non-empty vendor name.  Names are grouped case-insensitively
  with surrounding and repeated internal whitespace ignored;
* ``amount`` -- finite, non-negative real number (including
  :class:`~decimal.Decimal`) or numeric string; booleans are rejected;
* ``date`` -- :class:`~datetime.date`, :class:`~datetime.datetime` or ISO
  ``YYYY-MM-DD`` string;
* ``id`` -- optional identifier, defaulting to the award's position in the
  input as a string.

Options
-------
``options`` is a mapping with:

* ``threshold`` -- required, positive amount.  Only awards strictly below it
  are considered, and a group is flagged when its total is strictly above it;
* ``window_days`` -- maximum number of days between the first and last award
  of a group, default ``30``;
* ``min_awards`` -- minimum number of awards in a flagged group, default ``2``
  (and never less than ``2``).

Aggregation
-----------
Amounts are summed as :class:`~decimal.Decimal` so totals do not depend on
input order.  Per vendor, awards are ordered by ``(date, id, amount)`` and
scanned from the earliest: the window starting at the current award takes
every later award within ``window_days``; if it qualifies it is flagged and
the scan resumes after it, otherwise the scan moves to the next award.  Flags
therefore never share an award and are returned sorted by vendor key, start
date and award ids.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from numbers import Real
from typing import Any, Iterable, Mapping

__all__ = ["SplitPurchaseFlag", "flagSplitPurchases"]

DEFAULT_OPTIONS: dict[str, Any] = {"window_days": 30, "min_awards": 2}
_OPTION_KEYS = frozenset({"threshold", *DEFAULT_OPTIONS})


@dataclass(frozen=True)
class SplitPurchaseFlag:
    """One group of sub-threshold awards to a vendor that sums above it."""

    vendor: str
    award_ids: tuple[str, ...]
    award_count: int
    total_amount: Decimal
    threshold: Decimal
    excess_amount: Decimal
    start_date: date
    end_date: date
    span_days: int


@dataclass(frozen=True)
class _Award:
    vendor_key: str
    vendor: str
    award_id: str
    amount: Decimal
    awarded_on: date


def _parse_amount(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise TypeError(f"{field} must be a real number, got bool")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{field} must be numeric: {value!r}") from None
    elif isinstance(value, Real):
        if not math.isfinite(float(value)):
            raise ValueError(f"{field} must be finite: {value!r}")
        amount = Decimal(str(value))
    else:
        raise TypeError(f"{field} must be a real number, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    if amount < 0:
        raise ValueError(f"{field} must not be negative: {value!r}")
    return amount


def _parse_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} must be an ISO date: {value!r}") from None
    raise TypeError(f"{field} must be a date or ISO string, got {type(value).__name__}")


def _parse_award(index: int, award: Any) -> _Award:
    if not isinstance(award, Mapping):
        raise TypeError(f"awards[{index}] must be a mapping")
    for key in ("vendor", "amount", "date"):
        if key not in award:
            raise ValueError(f"awards[{index}] must include {key!r}")

    vendor = award["vendor"]
    if not isinstance(vendor, str) or not vendor.strip():
        raise ValueError(f"awards[{index}].vendor must be a non-empty string")
    vendor = " ".join(vendor.split())

    award_id = award.get("id", str(index))
    if isinstance(award_id, bool) or not isinstance(award_id, (str, int)):
        raise TypeError(f"awards[{index}].id must be a string or int")

    return _Award(
        vendor_key=vendor.casefold(),
        vendor=vendor,
        award_id=str(award_id),
        amount=_parse_amount(award["amount"], f"awards[{index}].amount"),
        awarded_on=_parse_date(award["date"], f"awards[{index}].date"),
    )


def _parse_count(value: Any, field: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int")
    if value < minimum:
        raise ValueError(f"{field} must be at least {minimum}: {value!r}")
    return value


def _parse_options(options: Any) -> tuple[Decimal, int, int]:
    if not isinstance(options, Mapping):
        raise TypeError("options must be a mapping")
    unknown = sorted(set(options) - _OPTION_KEYS)
    if unknown:
        raise ValueError(f"unknown option keys: {unknown}")
    if "threshold" not in options:
        raise ValueError("options must include 'threshold'")

    merged = {**DEFAULT_OPTIONS, **options}
    threshold = _parse_amount(merged["threshold"], "options.threshold")
    if threshold == 0:
        raise ValueError("options.threshold must be positive")
    window_days = _parse_count(merged["window_days"], "options.window_days", 0)
    min_awards = _parse_count(merged["min_awards"], "options.min_awards", 0)
    return threshold, window_days, max(min_awards, 2)


def _build_flag(group: list[_Award], threshold: Decimal) -> SplitPurchaseFlag:
    total = sum((award.amount for award in group), Decimal(0))
    start, end = group[0].awarded_on, group[-1].awarded_on
    return SplitPurchaseFlag(
        vendor=min(award.vendor for award in group),
        award_ids=tuple(award.award_id for award in group),
        award_count=len(group),
        total_amount=total,
        threshold=threshold,
        excess_amount=total - threshold,
        start_date=start,
        end_date=end,
        span_days=(end - start).days,
    )


def _flag_vendor(
    awards: list[_Award], threshold: Decimal, window_days: int, min_awards: int
) -> list[SplitPurchaseFlag]:
    flags = []
    start = 0
    while start < len(awards):
        end = start
        while (
            end + 1 < len(awards)
            and (awards[end + 1].awarded_on - awards[start].awarded_on).days <= window_days
        ):
            end += 1
        group = awards[start : end + 1]
        if len(group) >= min_awards and sum((a.amount for a in group), Decimal(0)) > threshold:
            flags.append(_build_flag(group, threshold))
            start = end + 1
        else:
            start += 1
    return flags


def flagSplitPurchases(
    awards: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any],
) -> list[SplitPurchaseFlag]:
    """Flag groups of sub-threshold awards to one vendor that sum above it."""
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")
    parsed = [_parse_award(index, award) for index, award in enumerate(awards)]
    threshold, window_days, min_awards = _parse_options(options)

    by_vendor: dict[str, list[_Award]] = {}
    for award in parsed:
        if award.amount < threshold:
            by_vendor.setdefault(award.vendor_key, []).append(award)

    flags = []
    for vendor_key in sorted(by_vendor):
        ordered = sorted(
            by_vendor[vendor_key], key=lambda a: (a.awarded_on, a.award_id, a.amount)
        )
        flags.extend(_flag_vendor(ordered, threshold, window_days, min_awards))
    return flags
