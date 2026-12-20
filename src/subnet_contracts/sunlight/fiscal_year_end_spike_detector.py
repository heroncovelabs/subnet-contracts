"""Detect award obligations clustered at the end of a fiscal year.

The public entry points are :class:`FiscalYearSpikeRecord` and
:func:`detectFiscalYearEndSpikes`.  Awards are grouped by agency and fiscal
year; within each group the average monthly obligation in the final months of
the fiscal year (the *end window*) is compared with the average monthly
obligation over the remaining months (the *baseline*).  Groups whose ratio
reaches the configured threshold are reported.  Only the recorded figures are
measured; no judgement about the agency, the recipients or any official is
made.

Awards
------
``awards`` is an iterable of mappings, each with a required ``amount`` and
``date`` and optional:

* ``award_id`` -- a unique identifier, carried into records;
* ``agency`` -- the awarding agency; awards are grouped by it (missing or
  blank agencies form their own ``None`` group).

Amounts may be :class:`int`, :class:`decimal.Decimal` or strings such as
``"1250000"`` or ``"$1,250,000.00"``.  Floats and booleans are rejected
because their representation is inexact, and amounts must not be negative.
Dates are :class:`datetime.date` values (a :class:`datetime.datetime` is
reduced to its date) or ISO ``"YYYY-MM-DD"`` strings.

Options
-------
``options`` is ``None`` (all defaults) or a mapping with any of:

* ``fiscal_year_start_month`` (default ``10``) -- the calendar month on which
  the fiscal year begins.  A fiscal year is labelled by the calendar year in
  which it ends, so with the default October 2023 falls in fiscal year 2024.
* ``end_window_months`` (default ``1``) -- how many final months of the
  fiscal year form the end window, from ``1`` to ``11``.
* ``ratio_threshold`` (default ``2``) -- a group is flagged when the end
  window's monthly average is at least this multiple of the baseline monthly
  average.  Must be positive.
* ``min_baseline_months`` (default ``3``) -- the minimum number of baseline
  months with at least one award needed before a group is assessed; sparser
  groups are skipped rather than compared against a thin baseline.

Monthly averages divide by the full number of window or baseline months, so a
month without awards counts as a zero-obligation month.  Unknown option keys
raise :class:`ValueError`.

Results
-------
:func:`detectFiscalYearEndSpikes` returns a tuple of
:class:`FiscalYearSpikeRecord` ordered by fiscal year and then agency (the
``None`` agency first).  The threshold comparison is made by exact
cross-multiplication of :class:`~decimal.Decimal` values under a fixed
context, so the result never depends on the caller's decimal context.  Money
is reported as strings quantized to cents and the ratio to hundredths, both
rounded half-up.  Inputs are never mutated.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = [
    "DEFAULT_END_WINDOW_MONTHS",
    "DEFAULT_FISCAL_YEAR_START_MONTH",
    "DEFAULT_MIN_BASELINE_MONTHS",
    "DEFAULT_RATIO_THRESHOLD",
    "FiscalYearSpikeRecord",
    "detectFiscalYearEndSpikes",
]

DEFAULT_FISCAL_YEAR_START_MONTH = 10
DEFAULT_END_WINDOW_MONTHS = 1
DEFAULT_RATIO_THRESHOLD = Decimal("2")
DEFAULT_MIN_BASELINE_MONTHS = 3

_MONTHS_PER_YEAR = 12
_ZERO = Decimal(0)
_CENTS = Decimal("0.01")

# Totals and threshold products must be exact; unexpected rounding is an
# error rather than a silently wrong comparison.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Reported averages and ratios may repeat, so they use a fixed finite precision.
_REPORT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

_OPTION_KEYS = (
    "fiscal_year_start_month",
    "end_window_months",
    "ratio_threshold",
    "min_baseline_months",
)


@dataclass(frozen=True)
class FiscalYearSpikeRecord:
    """One agency's fiscal year whose end-window obligations spiked.

    ``window_start`` and ``window_end`` are the ISO dates bounding the end
    window (inclusive).  ``window_total`` and ``baseline_total`` are the summed
    obligations inside and outside the window; the ``*_monthly_average``
    fields divide those by the number of months in each span.  ``ratio`` is
    ``window_monthly_average / baseline_monthly_average``.
    ``window_award_ids`` lists the identified awards in the window, in input
    order, while ``window_award_count`` counts every award in the window.
    """

    fiscal_year: int
    agency: str | None
    window_start: str
    window_end: str
    window_total: str
    window_monthly_average: str
    baseline_total: str
    baseline_monthly_average: str
    ratio: str
    window_award_count: int
    window_award_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fiscal_year": self.fiscal_year,
            "agency": self.agency,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "window_total": self.window_total,
            "window_monthly_average": self.window_monthly_average,
            "baseline_total": self.baseline_total,
            "baseline_monthly_average": self.baseline_monthly_average,
            "ratio": self.ratio,
            "window_award_count": self.window_award_count,
            "window_award_ids": list(self.window_award_ids),
        }


@dataclass(frozen=True)
class _Options:
    start_month: int
    window_months: int
    ratio_threshold: Decimal
    min_baseline_months: int


def _parse_amount(value: Any, field: str) -> Decimal:
    """Parse an exact decimal amount; floats and booleans are rejected."""

    if isinstance(value, (bool, float)):
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = "".join(value.replace(",", "").replace("$", "").split())
        with localcontext(_EXACT_CONTEXT):
            try:
                amount = Decimal(text)
            except InvalidOperation:
                raise ValueError(f"{field} is not a valid amount: {value!r}") from None
    else:
        raise TypeError(f"{field} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite: {value!r}")
    return _ZERO if amount == 0 else amount


def _parse_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} is not an ISO date: {value!r}") from None
    raise TypeError(f"{field} must be a date or ISO date string, got {type(value).__name__}")


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string")
    return " ".join(str(value).split()) or None


def _int_option(options: Mapping[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"options.{key} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"options.{key} must be between {low} and {high}")
    return value


def _parse_options(options: Any) -> _Options:
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        raise TypeError("options must be a mapping or None")
    unknown = sorted(str(key) for key in options if key not in _OPTION_KEYS)
    if unknown:
        raise ValueError(f"unknown option keys: {', '.join(unknown)}")

    start_month = _int_option(
        options, "fiscal_year_start_month", DEFAULT_FISCAL_YEAR_START_MONTH, 1, _MONTHS_PER_YEAR
    )
    window_months = _int_option(
        options, "end_window_months", DEFAULT_END_WINDOW_MONTHS, 1, _MONTHS_PER_YEAR - 1
    )
    min_baseline_months = _int_option(
        options,
        "min_baseline_months",
        DEFAULT_MIN_BASELINE_MONTHS,
        0,
        _MONTHS_PER_YEAR - window_months,
    )
    ratio_threshold = _parse_amount(
        options.get("ratio_threshold", DEFAULT_RATIO_THRESHOLD), "options.ratio_threshold"
    )
    if ratio_threshold <= 0:
        raise ValueError("options.ratio_threshold must be positive")
    return _Options(start_month, window_months, ratio_threshold, min_baseline_months)


def _fiscal_position(day: date, start_month: int) -> tuple[int, int]:
    """Return ``(fiscal_year, fiscal_month)`` with ``fiscal_month`` in 1..12."""

    fiscal_month = (day.month - start_month) % _MONTHS_PER_YEAR + 1
    fiscal_year = day.year + 1 if start_month != 1 and day.month >= start_month else day.year
    return fiscal_year, fiscal_month


def _month_start(fiscal_year: int, fiscal_month: int, start_month: int) -> date:
    """Return the first calendar day of ``fiscal_month`` in ``fiscal_year``."""

    first_year = fiscal_year if start_month == 1 else fiscal_year - 1
    months = (start_month - 1) + (fiscal_month - 1)
    return date(first_year + months // _MONTHS_PER_YEAR, months % _MONTHS_PER_YEAR + 1, 1)


def _money(amount: Decimal) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str(amount.quantize(_CENTS, rounding=ROUND_HALF_UP))


def _quotient(numerator: Decimal, denominator: Decimal) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str((numerator / denominator).quantize(_CENTS, rounding=ROUND_HALF_UP))


def _parse_awards(awards: Any) -> list[dict[str, Any]]:
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")
    parsed = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(awards):
        if not isinstance(raw, Mapping):
            raise TypeError(f"awards[{index}] must be a mapping, got {type(raw).__name__}")
        for key in ("amount", "date"):
            if raw.get(key) is None:
                raise ValueError(f"awards[{index}] must include {key!r}")
        amount = _parse_amount(raw["amount"], f"awards[{index}].amount")
        if amount < 0:
            raise ValueError(f"awards[{index}].amount must not be negative")
        award_id = _optional_text(raw.get("award_id"), f"awards[{index}].award_id")
        if award_id is not None:
            if award_id in seen_ids:
                raise ValueError(f"awards[{index}]: duplicate award_id {award_id!r}")
            seen_ids.add(award_id)
        parsed.append(
            {
                "amount": amount,
                "date": _parse_date(raw["date"], f"awards[{index}].date"),
                "award_id": award_id,
                "agency": _optional_text(raw.get("agency"), f"awards[{index}].agency"),
            }
        )
    return parsed


def _assess_group(
    fiscal_year: int,
    agency: str | None,
    members: list[tuple[int, dict[str, Any]]],
    options: _Options,
) -> FiscalYearSpikeRecord | None:
    first_window_month = _MONTHS_PER_YEAR - options.window_months + 1
    baseline_months = _MONTHS_PER_YEAR - options.window_months
    window = [award for month, award in members if month >= first_window_month]
    baseline = [award for month, award in members if month < first_window_month]
    active_baseline_months = {month for month, _ in members if month < first_window_month}
    if len(active_baseline_months) < options.min_baseline_months:
        return None

    with localcontext(_EXACT_CONTEXT):
        window_total = sum((award["amount"] for award in window), _ZERO)
        baseline_total = sum((award["amount"] for award in baseline), _ZERO)
        if baseline_total == 0 or window_total == 0:
            return None
        # window_total / window_months >= threshold * baseline_total / baseline_months,
        # cross-multiplied so the decision is exact at the threshold.
        spiked = (
            window_total * baseline_months
            >= options.ratio_threshold * baseline_total * options.window_months
        )
        if not spiked:
            return None
        ratio_numerator = window_total * baseline_months
        ratio_denominator = baseline_total * options.window_months

    window_start = _month_start(fiscal_year, first_window_month, options.start_month)
    next_year_start = _month_start(fiscal_year + 1, 1, options.start_month)
    return FiscalYearSpikeRecord(
        fiscal_year=fiscal_year,
        agency=agency,
        window_start=window_start.isoformat(),
        window_end=(next_year_start - timedelta(days=1)).isoformat(),
        window_total=_money(window_total),
        window_monthly_average=_quotient(window_total, Decimal(options.window_months)),
        baseline_total=_money(baseline_total),
        baseline_monthly_average=_quotient(baseline_total, Decimal(baseline_months)),
        ratio=_quotient(ratio_numerator, ratio_denominator),
        window_award_count=len(window),
        window_award_ids=tuple(award["award_id"] for award in window if award["award_id"] is not None),
    )


def detectFiscalYearEndSpikes(
    awards: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[FiscalYearSpikeRecord, ...]:
    """Return the agency fiscal years whose end-window obligations spiked.

    ``awards`` is an iterable of award mappings and ``options`` an optional
    mapping of ``fiscal_year_start_month``, ``end_window_months``,
    ``ratio_threshold`` and ``min_baseline_months`` (see the module
    docstring).  A group is flagged when its end-window monthly average is at
    least ``ratio_threshold`` times its baseline monthly average; groups with
    no baseline or no end-window obligations are never flagged.  Returns a
    tuple of :class:`FiscalYearSpikeRecord` ordered by fiscal year then agency.
    """

    parsed_options = _parse_options(options)
    groups: dict[tuple[int, str | None], list[tuple[int, dict[str, Any]]]] = {}
    for award in _parse_awards(awards):
        fiscal_year, fiscal_month = _fiscal_position(award["date"], parsed_options.start_month)
        groups.setdefault((fiscal_year, award["agency"]), []).append((fiscal_month, award))

    records = []
    for fiscal_year, agency in sorted(groups, key=lambda key: (key[0], key[1] is not None, key[1] or "")):
        record = _assess_group(fiscal_year, agency, groups[(fiscal_year, agency)], parsed_options)
        if record is not None:
            records.append(record)
    return tuple(records)
