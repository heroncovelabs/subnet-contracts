"""Deterministic capture-freshness audit for Sunlight on Government sources.

The public entry point is :func:`evaluate_source_freshness`.  It audits the
recorded scraper/source capture attempts for every pilot jurisdiction against
the cadence of its tier and emits a source health table.  Only capture
timestamps are measured; no judgement about any public body is made.

Cadences
--------
``federal`` and ``state`` sources are expected to be captured daily (every 24
hours); ``local`` (municipal and county) sources weekly (every 168 hours).

Classification
--------------
The age of a source is ``as_of - last successful capture``, measured exactly
in microseconds.  The status is:

* ``"ok"`` when the age is at most the tier cadence;
* ``"stale"`` when the age exceeds the cadence but is at most
  ``failing_multiplier`` times the cadence;
* ``"failing"`` when the age exceeds ``failing_multiplier`` times the cadence,
  or when the source has no successful capture at all.

Capture records
---------------
Each capture is a mapping with ``jurisdiction_id`` and ``captured_at`` keys
plus an optional boolean ``success`` (default ``True``).  ``captured_at`` may
be a timezone-aware :class:`datetime.datetime` or an ISO-8601 string with an
explicit UTC offset (a trailing ``Z`` is accepted).  Naive timestamps and
captures later than ``as_of`` are rejected.  Timestamps are reported as
``YYYY-MM-DDTHH:MM:SS[.ffffff]Z`` strings.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from fractions import Fraction
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional

from subnet_contracts.sunlight.pilot_roster import (
    PILOT_JURISDICTIONS,
    Jurisdiction,
    get_jurisdiction,
)

__all__ = ["TIER_CADENCE_HOURS", "evaluate_source_freshness"]

STATUS_OK = "ok"
STATUS_STALE = "stale"
STATUS_FAILING = "failing"
STATUSES = (STATUS_OK, STATUS_STALE, STATUS_FAILING)

TIER_CADENCE_HOURS: Mapping[str, int] = MappingProxyType(
    {"federal": 24, "state": 24, "local": 168}
)

_MICROSECONDS_PER_HOUR = 3_600_000_000
_TABLE_HEADER = ("JURISDICTION", "TIER", "CADENCE_H", "LAST_SUCCESS", "AGE_H", "FAILURES", "STATUS")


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


def _validate_multiplier(value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("failing_multiplier must be an int or float")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("failing_multiplier must be finite")
    if value < 1:
        raise ValueError("failing_multiplier must be at least 1")
    return Fraction(value)


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _microseconds_between(start: datetime, end: datetime) -> int:
    delta = end - start
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _collect_captures(
    captures: Iterable[Mapping[str, Any]], as_of: datetime
) -> dict[str, list[tuple[datetime, bool]]]:
    if isinstance(captures, Mapping) or isinstance(captures, (str, bytes, bytearray)):
        raise TypeError("captures must be an iterable of mappings")

    by_source: dict[str, list[tuple[datetime, bool]]] = {}
    for index, capture in enumerate(captures):
        if not isinstance(capture, Mapping):
            raise TypeError(f"capture {index} must be a mapping")
        for key in ("jurisdiction_id", "captured_at"):
            if key not in capture:
                raise ValueError(f"capture {index} is missing {key!r}")
        jurisdiction_id = get_jurisdiction(capture["jurisdiction_id"]).jurisdiction_id
        captured = _parse_timestamp(capture["captured_at"], f"capture {index} captured_at")
        if captured > as_of:
            raise ValueError(f"capture {index} captured_at is later than as_of")
        success = capture.get("success", True)
        if not isinstance(success, bool):
            raise TypeError(f"capture {index} success must be a bool")
        by_source.setdefault(jurisdiction_id, []).append((captured, success))
    return by_source


def _evaluate_source(
    jurisdiction: Jurisdiction,
    attempts: list[tuple[datetime, bool]],
    as_of: datetime,
    multiplier: Fraction,
) -> dict[str, Any]:
    cadence_hours = TIER_CADENCE_HOURS[jurisdiction.tier]
    successes = [captured for captured, success in attempts if success]
    last_success: Optional[datetime] = max(successes) if successes else None
    failures_since_success = sum(
        1
        for captured, success in attempts
        if not success and (last_success is None or captured > last_success)
    )

    if last_success is None:
        age_hours = None
        status = STATUS_FAILING
    else:
        age = Fraction(_microseconds_between(last_success, as_of), _MICROSECONDS_PER_HOUR)
        age_hours = float(age)
        if age <= cadence_hours:
            status = STATUS_OK
        elif age <= cadence_hours * multiplier:
            status = STATUS_STALE
        else:
            status = STATUS_FAILING

    return {
        "jurisdiction_id": jurisdiction.jurisdiction_id,
        "name": jurisdiction.name,
        "tier": jurisdiction.tier,
        "cadence_hours": cadence_hours,
        "last_success_at": _format_utc(last_success) if last_success else None,
        "age_hours": age_hours,
        "failures_since_success": failures_since_success,
        "status": status,
    }


def _render_table(rows: list[dict[str, Any]]) -> str:
    lines = [_TABLE_HEADER]
    for row in rows:
        lines.append(
            (
                row["jurisdiction_id"],
                row["tier"],
                str(row["cadence_hours"]),
                row["last_success_at"] or "-",
                "-" if row["age_hours"] is None else f"{row['age_hours']:.2f}",
                str(row["failures_since_success"]),
                row["status"],
            )
        )
    widths = [max(len(line[column]) for line in lines) for column in range(len(_TABLE_HEADER))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip()
        for line in lines
    )


def evaluate_source_freshness(
    captures: Iterable[Mapping[str, Any]],
    *,
    as_of: Any,
    failing_multiplier: int | float = 2,
) -> dict[str, Any]:
    """Audit capture freshness for every pilot jurisdiction as of ``as_of``.

    Returns a dictionary with the normalized ``as_of`` string,
    ``failing_multiplier``, per-status ``counts``, one ``rows`` entry per
    pilot jurisdiction in canonical roster order, and ``table``, a plain-text
    fixed-width source health table of those rows.  Each row carries
    ``jurisdiction_id``, ``name``, ``tier``, ``cadence_hours``,
    ``last_success_at`` (``None`` if never captured), ``age_hours``,
    ``failures_since_success`` and ``status``.

    Raises :class:`KeyError` for a capture of a jurisdiction not on the roster.
    """
    multiplier = _validate_multiplier(failing_multiplier)
    moment = _parse_timestamp(as_of, "as_of")
    by_source = _collect_captures(captures, moment)

    rows = [
        _evaluate_source(jurisdiction, by_source.get(jurisdiction.jurisdiction_id, []), moment, multiplier)
        for jurisdiction in PILOT_JURISDICTIONS
    ]
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[row["status"]] += 1

    return {
        "as_of": _format_utc(moment),
        "failing_multiplier": failing_multiplier,
        "counts": counts,
        "rows": rows,
        "table": _render_table(rows),
    }
