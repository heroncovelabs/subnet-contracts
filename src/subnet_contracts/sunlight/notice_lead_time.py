"""Deterministic open-meetings advance-notice lead time measurement.

The public entry points are :func:`evaluate_notice_lead_time` and
:func:`summarize_notice_compliance`.  They measure the time between the
official publication of a meeting agenda and the scheduled meeting start, and
classify it against a configurable statutory minimum (for example 24, 48 or 72
hours).  Only the recorded timestamps are measured; no judgement about the
body or its members is made.

Timestamps
----------
Timestamps may be timezone-aware :class:`datetime.datetime` values or ISO-8601
strings carrying an explicit UTC offset (a trailing ``Z`` is accepted).  Naive
values are rejected because their instant is ambiguous.  All values are
normalized to UTC and reported as ``YYYY-MM-DDTHH:MM:SS[.ffffff]Z`` strings.

Classification
--------------
The lead time is ``meeting_start - published_at`` measured exactly in
microseconds.  The status is:

* ``"post_hoc"`` when the agenda was published after the meeting start;
* ``"met"`` when the lead time is at least ``minimum_hours``;
* ``"late"`` otherwise (published before the start, but with too little notice).

Comparisons against ``minimum_hours`` use exact rational arithmetic, so a lead
time of exactly the minimum is ``"met"``.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from fractions import Fraction
from typing import Any, Iterable, Mapping

__all__ = ["evaluate_notice_lead_time", "summarize_notice_compliance"]

STATUS_MET = "met"
STATUS_LATE = "late"
STATUS_POST_HOC = "post_hoc"
STATUSES = (STATUS_MET, STATUS_LATE, STATUS_POST_HOC)

_MICROSECONDS_PER_HOUR = 3_600_000_000


def _parse_timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{field} is not a valid ISO-8601 timestamp: {value!r}") from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise TypeError(f"{field} must be a datetime or ISO-8601 string, got {type(value).__name__}")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset: {value!r}")
    return parsed.astimezone(timezone.utc)


def _validate_minimum_hours(value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("minimum_hours must be an int or float")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("minimum_hours must be finite")
    if value < 0:
        raise ValueError("minimum_hours must not be negative")
    return Fraction(value)


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _microseconds_between(start: datetime, end: datetime) -> int:
    delta = end - start
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def evaluate_notice_lead_time(
    published_at: Any,
    meeting_start: Any,
    *,
    minimum_hours: int | float = 24,
    meeting_id: Any = None,
) -> dict[str, Any]:
    """Measure the notice lead time for one meeting and classify it.

    Returns a dictionary with ``meeting_id``, normalized ``published_at`` and
    ``meeting_start`` strings, ``minimum_hours``, ``lead_time_hours`` (negative
    for post-hoc publication), ``shortfall_hours`` (hours missing to reach the
    minimum, ``0.0`` when met) and ``status``.
    """
    minimum = _validate_minimum_hours(minimum_hours)
    published = _parse_timestamp(published_at, "published_at")
    start = _parse_timestamp(meeting_start, "meeting_start")

    lead_us = _microseconds_between(published, start)
    lead = Fraction(lead_us, _MICROSECONDS_PER_HOUR)

    if published > start:
        status = STATUS_POST_HOC
    elif lead >= minimum:
        status = STATUS_MET
    else:
        status = STATUS_LATE

    return {
        "meeting_id": meeting_id,
        "published_at": _format_utc(published),
        "meeting_start": _format_utc(start),
        "minimum_hours": minimum_hours,
        "lead_time_hours": float(lead),
        "shortfall_hours": float(max(minimum - lead, Fraction(0))),
        "status": status,
    }


def summarize_notice_compliance(
    records: Iterable[Mapping[str, Any]],
    *,
    minimum_hours: int | float = 24,
) -> dict[str, Any]:
    """Evaluate many meetings and aggregate the results.

    Each record is a mapping with ``published_at`` and ``meeting_start`` keys,
    plus optional ``meeting_id`` and a per-record ``minimum_hours`` override.
    Results keep the input order.  ``compliance_rate`` is the fraction of
    ``"met"`` meetings rounded to six decimals, or ``None`` for no records.
    """
    if isinstance(records, Mapping) or isinstance(records, (str, bytes, bytearray)):
        raise TypeError("records must be an iterable of mappings")

    results = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise TypeError(f"record {index} must be a mapping")
        for key in ("published_at", "meeting_start"):
            if key not in record:
                raise ValueError(f"record {index} is missing {key!r}")
        results.append(
            evaluate_notice_lead_time(
                record["published_at"],
                record["meeting_start"],
                minimum_hours=record.get("minimum_hours", minimum_hours),
                meeting_id=record.get("meeting_id"),
            )
        )

    counts = {status: 0 for status in STATUSES}
    for result in results:
        counts[result["status"]] += 1
    lead_times = [result["lead_time_hours"] for result in results]
    total = len(results)

    return {
        "total": total,
        "counts": counts,
        "compliance_rate": round(counts[STATUS_MET] / total, 6) if total else None,
        "min_lead_time_hours": min(lead_times) if lead_times else None,
        "max_lead_time_hours": max(lead_times) if lead_times else None,
        "results": results,
    }
