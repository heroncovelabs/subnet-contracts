"""Deterministic multi-year appropriation variance tracking.

:func:`trackMultiYearAppropriationVariance` aggregates public appropriation
records by fiscal year and reports, for every fiscal year in ascending order,
the variance between the amount appropriated and the amount actually spent,
together with the running cumulative totals through that fiscal year.  Only
the recorded amounts are compared; no judgement about any person or policy
choice is made.

Only the Python standard library is used.  All money arithmetic is exact
:class:`decimal.Decimal` arithmetic carried out in an explicit local context,
and percentages are computed at a fixed 28-digit precision, so results never
depend on the caller's Decimal context and the inputs are never mutated.

Input
-----
``appropriations`` is an iterable (not a mapping, string or bytes) of
records.  Each record is a mapping, or an :class:`AppropriationVariance`
previously returned by this tracker, with:

``fiscal_year`` (required; aliases ``year``, ``fy``)
    Positive ``int`` (not ``bool``) or a string such as ``"2026"``,
    ``"FY2026"``, ``"FY 2026"``, ``"FY2025-26"`` or ``"FY2025-2026"``.  A
    two-year span is resolved to its ending year, so ``"FY2025-26"`` is
    fiscal year ``2026``.
``appropriated`` (required)
    The recorded appropriation for the line: a non-negative
    :class:`~decimal.Decimal`, ``int`` (not ``bool``) or decimal string such
    as ``"1250000.00"``, ``"$1,250,000"`` or ``" 500.50 "``.  Aliases:
    ``appropriated_amount``, ``appropriation``, ``appropriation_amount``,
    ``budgeted_amount``, ``budget``, ``budget_amount``.
``actual`` (optional, defaults to zero)
    The recorded actual amount spent against the appropriation, accepting
    the same amount forms and restricted to non-negative values.  Aliases:
    ``actual_amount``, ``actual_expenditure``, ``actual_spending``,
    ``expended``, ``expenditure``, ``expenditures``, ``spent``,
    ``spent_amount``, ``spending``.
``appropriation_id`` (optional)
    Line identifier, a non-blank string or ``int`` (not ``bool``).  Aliases:
    ``line_id``, ``id``, ``account_code``, ``code``.  When present, an
    identifier may appear only once within a fiscal year; the same identifier
    may recur in different fiscal years.

Several records may share a fiscal year; their amounts are summed.  When
more than one alias for the same field is present, the parsed values must
agree.  Floats, booleans, non-finite values, malformed strings, blank text
and negative amounts are rejected.  Unknown keys are ignored, so records may
carry extra public-record metadata.

Variance
--------
For every fiscal year present::

    variance     = actual - appropriated
    variance_pct = variance / appropriated * 100

A positive variance means recorded spending exceeded the appropriation; a
negative variance is appropriation left unspent.  ``variance_pct`` is
``None`` when the appropriation is zero.  Cumulative figures are running
totals over the fiscal years in ascending order ending with the current
year, and ``cumulative_variance_pct`` is::

    cumulative_variance / cumulative_appropriated * 100

which is ``None`` when the cumulative appropriation is zero.  Money values
are exact, unrounded :class:`~decimal.Decimal` values.

Output
------
The result is a dictionary with:

``fiscal_years``
    Tuple of the fiscal years present, ascending.
``variances``
    Tuple of :class:`AppropriationVariance`, one per fiscal year, in the
    same order as ``fiscal_years``.
``summary``
    Dictionary with ``fiscal_year_count``, ``record_count``,
    ``first_fiscal_year`` and ``last_fiscal_year`` (``None`` when there are
    no records), ``total_appropriated``, ``total_actual``,
    ``total_variance`` and ``total_variance_pct`` (the cumulative figures
    across every fiscal year), ``status_counts`` (fiscal years per variance
    status, every status in :data:`VARIANCE_STATUSES` order) and the fiscal
    year tuples ``overspent_years``, ``underspent_years`` and
    ``on_target_years``.

Validation
----------
Malformed input raises :class:`TypeError` for a wrong container or value
type and :class:`ValueError` for a missing field, blank text, invalid fiscal
year, negative amount or duplicated identifier within one fiscal year.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import (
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
    "STATUS_ON_TARGET",
    "STATUS_OVERSPENT",
    "STATUS_UNDERSPENT",
    "VARIANCE_STATUSES",
    "AppropriationVariance",
    "trackMultiYearAppropriationVariance",
]

STATUS_OVERSPENT = "overspent"
STATUS_UNDERSPENT = "underspent"
STATUS_ON_TARGET = "on_target"
VARIANCE_STATUSES: tuple[str, ...] = (
    STATUS_OVERSPENT,
    STATUS_UNDERSPENT,
    STATUS_ON_TARGET,
)

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)

# Money addition and subtraction must be exact even for large, mixed-scale
# amounts; unexpected rounding is an error rather than a silently wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Percentages may repeat, so they are not trapped as inexact.  A fixed
# precision keeps results deterministic regardless of the caller's context.
_PERCENT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

_FISCAL_YEAR_RE = re.compile(
    r"^(?:FY[\s-]*)?(\d{4})(?:\s*[-/]\s*(\d{2}|\d{4}))?$"
)

_YEAR_FIELDS = ("fiscal_year", "year", "fy")
_APPROPRIATED_FIELDS = (
    "appropriated",
    "appropriated_amount",
    "appropriation",
    "appropriation_amount",
    "budgeted_amount",
    "budget",
    "budget_amount",
)
_ACTUAL_FIELDS = (
    "actual",
    "actual_amount",
    "actual_expenditure",
    "actual_spending",
    "expended",
    "expenditure",
    "expenditures",
    "spent",
    "spent_amount",
    "spending",
)
_ID_FIELDS = ("appropriation_id", "line_id", "id", "account_code", "code")


@dataclass(frozen=True)
class AppropriationVariance:
    """The variance of one fiscal year, with running cumulative figures.

    ``appropriated`` is the total appropriated for the fiscal year and
    ``actual`` the total recorded actual spending against it, both exact
    :class:`~decimal.Decimal` values.  ``variance`` is ``actual -
    appropriated`` (positive when spending exceeded the appropriation) and
    ``variance_pct`` is the same difference as a percentage of
    ``appropriated`` (``None`` when the appropriation is zero).  The
    ``cumulative_*`` fields are the running totals from the earliest fiscal
    year present through this fiscal year, with the cumulative percentage
    computed from the cumulative totals (``None`` when the cumulative
    appropriation is zero).  ``record_count`` is the number of input records
    that contributed to the fiscal year.
    """

    fiscal_year: int
    appropriated: Decimal
    actual: Decimal
    variance: Decimal
    variance_pct: Decimal | None
    cumulative_appropriated: Decimal
    cumulative_actual: Decimal
    cumulative_variance: Decimal
    cumulative_variance_pct: Decimal | None
    record_count: int

    @property
    def status(self) -> str:
        """``"overspent"``, ``"underspent"`` or ``"on_target"``."""
        if self.variance > 0:
            return STATUS_OVERSPENT
        if self.variance < 0:
            return STATUS_UNDERSPENT
        return STATUS_ON_TARGET

    @property
    def overspent(self) -> bool:
        """True when recorded spending exceeded the appropriation."""
        return self.variance > 0

    @property
    def underspent(self) -> bool:
        """True when the appropriation was not fully spent."""
        return self.variance < 0

    @property
    def on_target(self) -> bool:
        """True when recorded spending equalled the appropriation."""
        return self.variance == 0

    def to_dict(self) -> dict[str, Any]:
        """Return a dictionary view of the variance record."""
        return {
            "fiscal_year": self.fiscal_year,
            "appropriated": self.appropriated,
            "actual": self.actual,
            "variance": self.variance,
            "variance_pct": self.variance_pct,
            "cumulative_appropriated": self.cumulative_appropriated,
            "cumulative_actual": self.cumulative_actual,
            "cumulative_variance": self.cumulative_variance,
            "cumulative_variance_pct": self.cumulative_variance_pct,
            "record_count": self.record_count,
            "status": self.status,
        }


# --- input normalization ----------------------------------------------------


def _fiscal_year(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{label}: must be an int or fiscal-year string")
    if isinstance(value, int):
        if value <= 0:
            raise ValueError(f"{label}: must be positive")
        return value
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be an int or fiscal-year string")
    text = value.strip().upper()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    match = _FISCAL_YEAR_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"{label}: {value!r} is not a valid fiscal year")
    start = int(match.group(1))
    span_end = match.group(2)
    if span_end is None:
        year = start
    elif len(span_end) == 2:
        # A two-digit ending year shares a century with the start year,
        # rolling over to the next century for spans such as "FY1999-00".
        year = start - start % 100 + int(span_end)
        if year <= start:
            year += 100
    else:
        year = int(span_end)
        if year <= start:
            raise ValueError(
                f"{label}: fiscal year range must end after it starts: {value!r}"
            )
    if year <= 0:
        raise ValueError(f"{label}: must be positive")
    return year


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = "".join(value.split()).replace(",", "").replace("$", "")
        if not text:
            raise ValueError(f"{label}: must not be blank")
        # Build the Decimal under the exact context so long strings are
        # parsed literally rather than rounded by the caller's context.
        with localcontext(_EXACT_CONTEXT):
            try:
                amount = Decimal(text)
            except InvalidOperation:
                raise ValueError(
                    f"{label}: {value!r} is not a valid decimal amount"
                ) from None
    else:
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must not be negative")
    # Canonicalize signed zero so equal amounts always render identically.
    return _ZERO if amount == 0 else amount


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{label}: must not contain control characters")
    return text


def _field_value(
    raw: Mapping[str, Any],
    fields: tuple[str, ...],
    label: str,
    parser: Any,
    *,
    required: bool,
    default: Any,
) -> Any:
    """Parse the first present alias, rejecting conflicting duplicates."""
    parsed: list[tuple[str, Any]] = []
    for name in fields:
        if name in raw:
            parsed.append((name, parser(raw[name], f"{label}.{name}")))
    if not parsed:
        if required:
            raise ValueError(f"{label}: missing {fields[0]}")
        return default
    first_name, first_value = parsed[0]
    for name, value in parsed[1:]:
        if value != first_value:
            raise ValueError(f"{label}.{name}: conflicts with {label}.{first_name}")
    return first_value


def _normalize_record(raw: Any, label: str) -> dict[str, Any]:
    if isinstance(raw, AppropriationVariance):
        return {
            "fiscal_year": _fiscal_year(raw.fiscal_year, f"{label}.fiscal_year"),
            "appropriated": _amount(raw.appropriated, f"{label}.appropriated"),
            "actual": _amount(raw.actual, f"{label}.actual"),
            "appropriation_id": None,
        }
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    for key in raw:
        if not isinstance(key, str):
            raise TypeError(f"{label}: keys must be strings, got {type(key).__name__}")
    fiscal_year = _field_value(
        raw, _YEAR_FIELDS, label, _fiscal_year, required=True, default=None
    )
    appropriated = _field_value(
        raw, _APPROPRIATED_FIELDS, label, _amount, required=True, default=None
    )
    actual = _field_value(
        raw, _ACTUAL_FIELDS, label, _amount, required=False, default=_ZERO
    )
    appropriation_id = None
    for name in _ID_FIELDS:
        if name in raw and raw[name] is not None:
            appropriation_id = _identifier(raw[name], f"{label}.{name}")
            break
    return {
        "fiscal_year": fiscal_year,
        "appropriated": appropriated,
        "actual": actual,
        "appropriation_id": appropriation_id,
    }


# --- engine -----------------------------------------------------------------


def _percentage(denominator: Decimal, numerator: Decimal) -> Decimal | None:
    if denominator == 0:
        return None
    with localcontext(_PERCENT_CONTEXT):
        return numerator / denominator * _HUNDRED


def trackMultiYearAppropriationVariance(appropriations: Any) -> dict[str, Any]:
    """Track appropriation variance across multiple fiscal years.

    ``appropriations`` is an iterable of appropriation records as documented
    in the module docstring; it may be empty.  Records are aggregated by
    fiscal year and reported in ascending fiscal-year order with per-year
    and running cumulative variance metrics.  See the module docstring for
    the input fields, the variance formulas and the returned dictionary.
    """
    if isinstance(appropriations, (str, bytes, bytearray, Mapping)):
        raise TypeError("appropriations: must be an iterable of appropriation records")
    try:
        iterator = iter(appropriations)
    except TypeError:
        raise TypeError(
            "appropriations: must be an iterable of appropriation records"
        ) from None

    buckets: dict[int, dict[str, Any]] = {}
    for index, raw in enumerate(iterator):
        label = f"appropriations[{index}]"
        record = _normalize_record(raw, label)
        fiscal_year = record["fiscal_year"]
        bucket = buckets.setdefault(
            fiscal_year,
            {
                "appropriated": _ZERO,
                "actual": _ZERO,
                "record_count": 0,
                "identifiers": set(),
            },
        )
        identifier = record["appropriation_id"]
        if identifier is not None:
            if identifier in bucket["identifiers"]:
                raise ValueError(
                    f"{label}: duplicate appropriation_id {identifier!r} for "
                    f"fiscal year {fiscal_year}"
                )
            bucket["identifiers"].add(identifier)
        with localcontext(_EXACT_CONTEXT):
            bucket["appropriated"] += record["appropriated"]
            bucket["actual"] += record["actual"]
        bucket["record_count"] += 1

    variances: list[AppropriationVariance] = []
    status_counts: dict[str, int] = dict.fromkeys(VARIANCE_STATUSES, 0)
    cumulative_appropriated = _ZERO
    cumulative_actual = _ZERO
    cumulative_variance = _ZERO
    record_count = 0
    with localcontext(_EXACT_CONTEXT):
        for fiscal_year in sorted(buckets):
            bucket = buckets[fiscal_year]
            cumulative_appropriated += bucket["appropriated"]
            cumulative_actual += bucket["actual"]
            variance = bucket["actual"] - bucket["appropriated"]
            cumulative_variance = cumulative_actual - cumulative_appropriated
            record_count += bucket["record_count"]
            item = AppropriationVariance(
                fiscal_year=fiscal_year,
                appropriated=bucket["appropriated"],
                actual=bucket["actual"],
                variance=variance,
                variance_pct=_percentage(bucket["appropriated"], variance),
                cumulative_appropriated=cumulative_appropriated,
                cumulative_actual=cumulative_actual,
                cumulative_variance=cumulative_variance,
                cumulative_variance_pct=_percentage(
                    cumulative_appropriated, cumulative_variance
                ),
                record_count=bucket["record_count"],
            )
            variances.append(item)
            status_counts[item.status] += 1

    total_appropriated = cumulative_appropriated
    total_actual = cumulative_actual
    total_variance = cumulative_variance
    overspent_years = tuple(
        item.fiscal_year for item in variances if item.status == STATUS_OVERSPENT
    )
    underspent_years = tuple(
        item.fiscal_year for item in variances if item.status == STATUS_UNDERSPENT
    )
    on_target_years = tuple(
        item.fiscal_year for item in variances if item.status == STATUS_ON_TARGET
    )

    return {
        "fiscal_years": tuple(item.fiscal_year for item in variances),
        "variances": tuple(variances),
        "summary": {
            "fiscal_year_count": len(variances),
            "record_count": record_count,
            "first_fiscal_year": variances[0].fiscal_year if variances else None,
            "last_fiscal_year": variances[-1].fiscal_year if variances else None,
            "total_appropriated": total_appropriated,
            "total_actual": total_actual,
            "total_variance": total_variance,
            "total_variance_pct": _percentage(total_appropriated, total_variance),
            "status_counts": status_counts,
            "overspent_years": overspent_years,
            "underspent_years": underspent_years,
            "on_target_years": on_target_years,
        },
    }
