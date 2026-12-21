"""Post-pilot subnet return-on-investment scorecard over pilot delivery records.

The public entry point is :func:`render_pilot_roi_scorecard`.  It accepts the
pilot delivery records of a subnet pilot together with the pilot budget (in
US dollars) and returns a deterministic Markdown scorecard summarizing:

* the number of delivery records and how many were accepted,
* the median turnaround, in whole hours, from delivery submission to
  acceptance across accepted deliveries, and
* the spend settled against the pilot budget, as settled spend, the budget
  amount, utilization as a percentage, and the budget position.

Only the Python standard library is used.  No wall-clock time, randomness or
network access is consulted: every timestamp and amount is supplied by the
caller, so equal inputs always render byte-identical output.

Delivery records
----------------
``deliveries`` is an iterable (not a string, bytes or mapping) of mappings.
Each delivery mapping has:

``status`` (required)
    Non-empty string; surrounding whitespace is stripped and the value is
    compared case-insensitively.  A delivery is *accepted* when the normalized
    status is ``"accepted"``.
``submitted_at`` and ``accepted_at`` (required on accepted deliveries)
    Timestamps: a ``datetime`` or an ISO-8601 string with a ``T`` separator.
    Both must be timezone-aware after parsing.  A ``datetime`` is accepted
    only when it carries an offset (naive ``datetime`` values are rejected);
    a string must include a UTC ``Z`` or an explicit numeric offset.  ``Z``
    and ``z`` suffixes and offsets are honoured, and any aware value is
    normalized to UTC before subtraction.  ``accepted_at`` must be greater
    than or equal to ``submitted_at``.  These keys are ignored on non-accepted
    deliveries.
``settled_usd`` (optional)
    Settled spend for the delivery.  When present and not ``None`` it must be
    a finite, non-negative :class:`decimal.Decimal`, ``int`` (but not
    ``bool``) or decimal string, expressed in whole cents (at most two
    significant fractional digits, so ``"1.500"`` is accepted and ``"1.005"``
    is rejected).  A delivery carrying a non-null ``settled_usd`` counts as
    settled regardless of its status, and every settled amount counts toward
    settled spend.

Unrelated keys (hotkeys, operator identifiers, prompts, extra descriptive
fields, model or provider names, ...) are ignored and never copied into the
output.  Inputs are never mutated, and the rendered text depends only on the
multiset of deliveries, never on their input order.

Budget
------
``pilot_budget_usd`` is a required keyword argument with the same amount
rules as ``settled_usd`` and must be strictly positive.

Summary
-------
:func:`summarize_pilot_deliveries` returns the JSON-compatible mapping that
:func:`render_pilot_roi_scorecard` renders, with exactly these keys, in this
order:

``delivery_count``
    Number of delivery records.
``accepted_count``
    Number of accepted deliveries.
``accepted_subnet_share_pct``
    ``accepted_count / delivery_count * 100`` rounded half-even to four
    decimal places (``0.0000`` when there are no deliveries).
``median_turnaround_hours``
    Nearest-integer median of the exact turnaround of accepted deliveries,
    in hours (the mean of the two middle values for an even count, rounded
    half-even); ``None`` when no delivery was accepted.  Turnaround for each
    accepted delivery is ``accepted_at - submitted_at`` kept as an exact
    duration until the median is taken, so per-delivery rounding never
    accumulates.
``settled_usd``, ``pilot_budget_usd``
    Exact :class:`decimal.Decimal` totals (a ``Decimal`` zero when nothing
    settled).
``budget_utilization_pct``
    ``settled_usd / pilot_budget_usd * 100`` rounded half-even to two decimal
    places.
``under_budget``
    True when ``settled_usd <= pilot_budget_usd``.

The mapping holds counts, amounts and durations only: it never includes a
delivery status, a timestamp, a personal name or a model or provider name.

Terminology
-----------
The rendered scorecard uses the "public repo" / "private repo" / "Graded"
vocabulary consistently: a *public repo* is the published delivery artifact
of the subnet contract, a *private repo* is an unpublished delivery artifact,
and *Graded* describes a delivery that has been accepted and evaluated.  The
external summary in the rendered text is signed ``The Ormas team``; the text
stays within counts, durations and settled amounts, with no personal names,
no model or provider names and no internal pricing details.  The scorecard
reports read-only informational analytics only.

Markdown layout
---------------
The rendered text has exactly this structure::

    # Subnet Pilot ROI Scorecard

    Post-pilot summary of accepted deliveries, median turnaround and settled
    spend against the pilot budget.

    | Metric | Value |
    | --- | --- |
    | Deliveries | 3 |
    | Accepted deliveries | 1 |
    | Accepted share | 33.3333% |
    | Median turnaround | 12 h |
    | Settled spend | $1.50 |
    | Pilot budget | $2.00 |
    | Budget utilized | 75.00% |
    | Budget position | under budget |
    | Basis | public repo, private repo, Graded |

    Read-only informational analytics; verify every value against the source
    delivery records before relying on it.

    The Ormas team

There is no trailing newline.  ``Budget position`` is ``under budget`` when
``settled_usd <= pilot_budget_usd`` and ``over budget`` otherwise.  With no
deliveries the delivery rows read ``0``, ``0`` and ``0.0000%``; with no
accepted deliveries the median turnaround row reads ``n/a``.  Amounts render
as ``$`` followed by the canonical decimal string; turnaround renders as an
integer with the suffix `` h``.

Exceptions
----------
Wrong container or value types raise :class:`TypeError`; invalid values
(blank status, malformed or naive timestamps, ``accepted_at`` before
``submitted_at``, negative or non-cent amounts, a non-positive budget, missing
required keys, and collections passed as strings or mappings) raise
:class:`ValueError` describing the first offending field found.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = [
    "ACCEPTED_STATUS",
    "SIGNATURE",
    "SUBMISSION_BASIS",
    "SUMMARY_KEYS",
    "render_pilot_roi_scorecard",
    "summarize_pilot_deliveries",
]

#: Normalized status of an accepted delivery.
ACCEPTED_STATUS = "accepted"

#: Attribution used for the externally visible summary.
SIGNATURE = "The Ormas team"

#: Artifact terminology applied to deliveries.
SUBMISSION_BASIS = "public repo, private repo, Graded"

#: Keys of the summary mapping, in rendering order.
SUMMARY_KEYS: tuple[str, ...] = (
    "delivery_count",
    "accepted_count",
    "accepted_subnet_share_pct",
    "median_turnaround_hours",
    "settled_usd",
    "pilot_budget_usd",
    "budget_utilization_pct",
    "under_budget",
)

# Accepted share is a ratio of counts and may not terminate (1/3), so it is
# rounded half-even to this fixed scale.  Every amount is exact.
_SHARE_QUANTUM = Decimal("0.0001")

# Budget utilization is a ratio of amounts and may not terminate (1/3).
_UTILIZATION_QUANTUM = Decimal("0.01")

_CENT = Decimal("0.01")
_HUNDRED = Decimal(100)
_SECONDS_PER_HOUR = Decimal(3600)
_SECONDS_PER_DAY = Decimal(86400)
_MICROSECONDS_PER_SECOND = Decimal(1_000_000)

# Large enough that summing finite Decimals never rounds.  Only sums and
# products run under this context, so no Inexact trap is needed.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

# The ratios (accepted share, budget utilization and turnaround in hours)
# divide by a count, a budget or 3600 that need not be a factor of the
# numerator.  ``prec`` is bounded so the division terminates in a few extra
# digits before the explicit quantize applies the single half-even rounding
# step; ``MAX_PREC`` would make the quotient arbitrarily long.
_RATIO_CONTEXT = Context(
    prec=100,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)


def _validate_status(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    status = value.strip().lower()
    if not status:
        raise ValueError(f"{label}: must be non-empty")
    return status


def _validate_amount(value: Any, label: str) -> Decimal:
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
    # Fold -0 into +0 while keeping the declared scale.
    amount = amount.copy_abs()
    # Whole cents only: at most two significant fractional digits.  The
    # quantize runs under the wide exact context so large finite amounts do
    # not trip the default 28-digit precision.
    with localcontext(_EXACT_CONTEXT):
        cents = amount.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    if amount != cents:
        raise ValueError(f"{label}: must be expressed in whole cents")
    return amount


def _validate_budget(value: Any, label: str) -> Decimal:
    budget = _validate_amount(value, label)
    if budget <= 0:
        raise ValueError(f"{label}: must be > 0")
    return budget


def _parse_timestamp(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label}: must be a non-empty ISO-8601 timestamp")
        if "T" not in text and "t" not in text:
            raise ValueError(f"{label}: must be an ISO-8601 timestamp with a T separator")
        # ``datetime.fromisoformat`` accepts a trailing ``Z`` but not a
        # lowercase separator/zone suffix; normalize both before parsing.
        normalized = text.replace("t", "T", 1)
        if normalized.endswith(("z", "Z")):
            normalized = normalized[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            raise ValueError(f"{label}: not a valid ISO-8601 timestamp") from None
    else:
        raise TypeError(f"{label}: must be a datetime or ISO-8601 string")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label}: must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _turnaround_seconds(delivery: Mapping[str, Any], label: str) -> Decimal:
    for key in ("submitted_at", "accepted_at"):
        if key not in delivery:
            raise ValueError(f"{label}: missing {key}")
    submitted = _parse_timestamp(delivery["submitted_at"], f"{label}.submitted_at")
    accepted = _parse_timestamp(delivery["accepted_at"], f"{label}.accepted_at")
    delta = accepted - submitted
    seconds = (
        Decimal(delta.days) * _SECONDS_PER_DAY
        + Decimal(delta.seconds)
        + Decimal(delta.microseconds) / _MICROSECONDS_PER_SECOND
    )
    if seconds < 0:
        raise ValueError(f"{label}: accepted_at must be >= submitted_at")
    return seconds


def _canonical_decimal(amount: Decimal) -> str:
    """Render a Decimal as a fixed-point string with no trailing zeros."""
    text = format(amount, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _median(ordered: list[Decimal]) -> Decimal:
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def summarize_pilot_deliveries(
    deliveries: Iterable[Mapping[str, Any]],
    *,
    pilot_budget_usd: Any,
) -> dict[str, Any]:
    """Summarize ``deliveries`` against ``pilot_budget_usd``.

    Returns a fresh dict with exactly the keys in :data:`SUMMARY_KEYS`, in
    order.  Raises :class:`TypeError` or :class:`ValueError` describing the
    first invalid field found in the budget or the deliveries.
    """
    budget = _validate_budget(pilot_budget_usd, "pilot_budget_usd")
    if isinstance(deliveries, (str, bytes, bytearray, Mapping)) or not isinstance(
        deliveries, Iterable
    ):
        raise TypeError("deliveries: must be an iterable of mappings")

    delivery_count = 0
    accepted_count = 0
    accepted_turnarounds_seconds: list[Decimal] = []
    settled_amounts: list[Decimal] = []
    for index, delivery in enumerate(deliveries):
        label = f"deliveries[{index}]"
        if not isinstance(delivery, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        delivery_count += 1
        if "status" not in delivery:
            raise ValueError(f"{label}: missing status")
        status = _validate_status(delivery["status"], f"{label}.status")
        if status == ACCEPTED_STATUS:
            accepted_count += 1
            accepted_turnarounds_seconds.append(_turnaround_seconds(delivery, label))
        settled = delivery.get("settled_usd")
        if settled is not None:
            settled_amounts.append(_validate_amount(settled, f"{label}.settled_usd"))

    with localcontext(_EXACT_CONTEXT):
        settled_total = sum(settled_amounts, Decimal(0))

    # Turnaround ratios are taken under the bounded context so a sub-second
    # remainder (e.g. 0.5s / 3600) cannot produce an arbitrarily long quotient;
    # the median is then rounded half-even to whole hours.
    with localcontext(_RATIO_CONTEXT):
        turnaround_hours = [
            seconds / _SECONDS_PER_HOUR for seconds in accepted_turnarounds_seconds
        ]
        # Sort by (value, scale) so equal values of different scale (1 vs
        # 1.0) never make the reported median depend on input order.
        turnaround_hours.sort(key=lambda hours: (hours, hours.as_tuple().exponent))
        median_hours = None
        if turnaround_hours:
            median_hours = _median(turnaround_hours).quantize(
                Decimal(1), rounding=ROUND_HALF_EVEN
            )

    accepted_share = Decimal("0.0000")
    if delivery_count:
        with localcontext(_EXACT_CONTEXT):
            accepted_pct = Decimal(accepted_count) * _HUNDRED
        with localcontext(_RATIO_CONTEXT):
            accepted_share = (accepted_pct / Decimal(delivery_count)).quantize(
                _SHARE_QUANTUM, rounding=ROUND_HALF_EVEN
            )

    # Multiply under the wide exact context so a large settled total cannot
    # overflow the default 28-digit precision; divide under the bounded
    # ratio context; quantize the quotient to the two-place utilization.
    with localcontext(_EXACT_CONTEXT):
        settled_pct = settled_total * _HUNDRED
    with localcontext(_RATIO_CONTEXT):
        utilization = (settled_pct / budget).quantize(
            _UTILIZATION_QUANTUM, rounding=ROUND_HALF_EVEN
        )

    return {
        "delivery_count": delivery_count,
        "accepted_count": accepted_count,
        "accepted_subnet_share_pct": accepted_share,
        "median_turnaround_hours": median_hours,
        "settled_usd": settled_total,
        "pilot_budget_usd": budget,
        "budget_utilization_pct": utilization,
        "under_budget": settled_total <= budget,
    }


def _format_amount(amount: Decimal) -> str:
    return "$" + _canonical_decimal(amount)


def render_pilot_roi_scorecard(
    deliveries: Iterable[Mapping[str, Any]],
    *,
    pilot_budget_usd: Any,
) -> str:
    """Render a deterministic Markdown post-pilot ROI scorecard.

    See the module docstring for the delivery record shape, the amount and
    timestamp rules, the summary fields and the exact Markdown layout.  The
    text is signed ``The Ormas team`` and uses only "public repo", "private
    repo" and "Graded" terminology; it stays within counts, durations and
    settled amounts, with no personal names, no model or provider names and
    no internal pricing details.
    """
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd=pilot_budget_usd)
    median = summary["median_turnaround_hours"]
    median_text = "n/a" if median is None else f"{int(median)} h"
    rows = (
        ("Deliveries", str(summary["delivery_count"])),
        ("Accepted deliveries", str(summary["accepted_count"])),
        ("Accepted share", f"{summary['accepted_subnet_share_pct']}%"),
        ("Median turnaround", median_text),
        ("Settled spend", _format_amount(summary["settled_usd"])),
        ("Pilot budget", _format_amount(summary["pilot_budget_usd"])),
        ("Budget utilized", f"{summary['budget_utilization_pct']}%"),
        (
            "Budget position",
            "under budget" if summary["under_budget"] else "over budget",
        ),
        ("Basis", SUBMISSION_BASIS),
    )
    lines = [
        "# Subnet Pilot ROI Scorecard",
        "",
        "Post-pilot summary of accepted deliveries, median turnaround and settled "
        "spend against the pilot budget.",
        "",
        "| Metric | Value |",
        "| --- | --- |",
    ]
    lines.extend(f"| {name} | {value} |" for name, value in rows)
    lines.append("")
    lines.append(
        "Read-only informational analytics; verify every value against the "
        "source delivery records before relying on it."
    )
    lines.append("")
    lines.append(SIGNATURE)
    return "\n".join(lines)
