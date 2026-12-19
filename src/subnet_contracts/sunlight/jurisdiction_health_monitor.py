"""Deterministic fetcher health monitor for the locked Sunlight pilot feeds.

The public entry point is :func:`monitor_jurisdiction_health`.  It folds the
recorded public-record fetch attempts for every jurisdiction on the locked
pilot roster (:data:`~subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`)
into one health row per feed, tracking three signals:

Freshness
    Age of the last successful (HTTP 2xx) fetch against the tier cadence of
    :data:`~subnet_contracts.sunlight.freshness_sla.TIER_CADENCE_HOURS`:
    ``"ok"`` within the cadence, ``"stale"`` within ``failing_multiplier``
    times the cadence, ``"failing"`` beyond that or with no success at all.
HTTP status history
    The most recent ``history_limit`` statuses in chronological order,
    per-class counts over all fetches and the number of consecutive non-2xx
    fetches at the end of the history.
Parser drift
    The parser warnings raised by the latest successful fetch and the number
    of consecutive successful fetches, ending with the latest, that raised
    any warning.

The overall ``health`` of a feed is ``"down"`` when freshness is
``"failing"``; ``"degraded"`` when freshness is ``"stale"``, the latest fetch
was not 2xx, or the latest successful fetch raised parser warnings; and
``"healthy"`` otherwise.  ``reasons`` lists every signal that contributed.

Fetch records
-------------
Each fetch is a mapping with ``jurisdiction_id``, ``fetched_at`` and
``http_status`` keys plus optional ``parser_warnings`` (a list of strings,
default empty).  ``http_status`` is an int in ``100..599`` or ``None`` for a
network-level failure (timeout, DNS, TLS).  ``fetched_at`` may be a
timezone-aware :class:`datetime.datetime` or an ISO-8601 string with an
explicit UTC offset (a trailing ``Z`` is accepted); naive timestamps and
fetches later than ``as_of`` are rejected.  Timestamps are reported as
``YYYY-MM-DDTHH:MM:SS[.ffffff]Z`` strings.  Fetches sharing a timestamp keep their
input order.  Only the standard library is used.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from fractions import Fraction
from typing import Any, Iterable, Mapping, Optional

from subnet_contracts.sunlight.freshness_sla import TIER_CADENCE_HOURS
from subnet_contracts.sunlight.pilot_roster import (
    PILOT_JURISDICTIONS,
    Jurisdiction,
    get_jurisdiction,
)

__all__ = ["HEALTH_LEVELS", "STATUS_CLASSES", "monitor_jurisdiction_health"]

STATUS_OK = "ok"
STATUS_STALE = "stale"
STATUS_FAILING = "failing"

HEALTH_HEALTHY = "healthy"
HEALTH_DEGRADED = "degraded"
HEALTH_DOWN = "down"
HEALTH_LEVELS = (HEALTH_HEALTHY, HEALTH_DEGRADED, HEALTH_DOWN)

STATUS_CLASSES = ("1xx", "2xx", "3xx", "4xx", "5xx", "network_error")

_MICROSECONDS_PER_HOUR = 3_600_000_000
_DEFAULT_HISTORY_LIMIT = 10


class _Fetch:
    __slots__ = ("fetched_at", "http_status", "parser_warnings")

    def __init__(self, fetched_at: datetime, http_status: Optional[int], parser_warnings: tuple[str, ...]):
        self.fetched_at = fetched_at
        self.http_status = http_status
        self.parser_warnings = parser_warnings

    @property
    def succeeded(self) -> bool:
        return self.http_status is not None and 200 <= self.http_status <= 299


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


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _microseconds_between(start: datetime, end: datetime) -> int:
    delta = end - start
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _validate_multiplier(value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("failing_multiplier must be an int or float")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("failing_multiplier must be finite")
    if value < 1:
        raise ValueError("failing_multiplier must be at least 1")
    return Fraction(value)


def _status_class(http_status: Optional[int]) -> str:
    if http_status is None:
        return "network_error"
    return f"{http_status // 100}xx"


def _validate_history_limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("history_limit must be an int")
    if value < 1:
        raise ValueError("history_limit must be at least 1")
    return value


def _parse_http_status(value: Any, index: int) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"fetch {index} http_status must be an int or None")
    if not 100 <= value <= 599:
        raise ValueError(f"fetch {index} http_status must be between 100 and 599")
    return value


def _parse_warnings(value: Any, index: int) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(value, Iterable):
        raise TypeError(f"fetch {index} parser_warnings must be a list of strings")
    warnings = tuple(value)
    for warning in warnings:
        if not isinstance(warning, str):
            raise TypeError(f"fetch {index} parser_warnings must be a list of strings")
    return warnings


def _collect_fetches(fetches: Iterable[Mapping[str, Any]], as_of: datetime) -> dict[str, list[_Fetch]]:
    if isinstance(fetches, (Mapping, str, bytes, bytearray)) or not isinstance(fetches, Iterable):
        raise TypeError("fetches must be an iterable of mappings")

    by_feed: dict[str, list[_Fetch]] = {}
    for index, fetch in enumerate(fetches):
        if not isinstance(fetch, Mapping):
            raise TypeError(f"fetch {index} must be a mapping")
        for key in ("jurisdiction_id", "fetched_at", "http_status"):
            if key not in fetch:
                raise ValueError(f"fetch {index} is missing {key!r}")
        jurisdiction_id = get_jurisdiction(fetch["jurisdiction_id"]).jurisdiction_id
        fetched_at = _parse_timestamp(fetch["fetched_at"], f"fetch {index} fetched_at")
        if fetched_at > as_of:
            raise ValueError(f"fetch {index} fetched_at is later than as_of")
        by_feed.setdefault(jurisdiction_id, []).append(
            _Fetch(
                fetched_at,
                _parse_http_status(fetch["http_status"], index),
                _parse_warnings(fetch.get("parser_warnings", ()), index),
            )
        )
    for history in by_feed.values():
        history.sort(key=lambda item: item.fetched_at)
    return by_feed


def _freshness(
    last_success: Optional[datetime], cadence_hours: int, as_of: datetime, multiplier: Fraction
) -> tuple[Optional[float], str]:
    if last_success is None:
        return None, STATUS_FAILING
    age = Fraction(_microseconds_between(last_success, as_of), _MICROSECONDS_PER_HOUR)
    if age <= cadence_hours:
        status = STATUS_OK
    elif age <= cadence_hours * multiplier:
        status = STATUS_STALE
    else:
        status = STATUS_FAILING
    return float(age), status


def _trailing_count(items: list[_Fetch], predicate) -> int:
    count = 0
    for item in reversed(items):
        if not predicate(item):
            break
        count += 1
    return count


def _evaluate_feed(
    jurisdiction: Jurisdiction,
    history: list[_Fetch],
    as_of: datetime,
    multiplier: Fraction,
    history_limit: int,
) -> dict[str, Any]:
    cadence_hours = TIER_CADENCE_HOURS[jurisdiction.tier]
    successes = [fetch for fetch in history if fetch.succeeded]
    last_fetch = history[-1] if history else None
    last_success = successes[-1] if successes else None

    age_hours, freshness = _freshness(
        last_success.fetched_at if last_success else None, cadence_hours, as_of, multiplier
    )
    status_counts = {status_class: 0 for status_class in STATUS_CLASSES}
    for fetch in history:
        status_counts[_status_class(fetch.http_status)] += 1
    consecutive_failures = _trailing_count(history, lambda fetch: not fetch.succeeded)
    drift_warnings = list(last_success.parser_warnings) if last_success else []
    drift_streak = _trailing_count(successes, lambda fetch: bool(fetch.parser_warnings))

    reasons = []
    if last_success is None:
        reasons.append("no successful fetch")
    elif freshness != STATUS_OK:
        reasons.append(f"freshness {freshness}")
    if consecutive_failures:
        reasons.append(f"{consecutive_failures} consecutive failed fetch(es)")
    if drift_warnings:
        reasons.append(f"parser drift on {drift_streak} consecutive successful fetch(es)")

    if freshness == STATUS_FAILING:
        health = HEALTH_DOWN
    elif reasons:
        health = HEALTH_DEGRADED
    else:
        health = HEALTH_HEALTHY

    return {
        "jurisdiction_id": jurisdiction.jurisdiction_id,
        "name": jurisdiction.name,
        "tier": jurisdiction.tier,
        "state": jurisdiction.state,
        "cadence_hours": cadence_hours,
        "last_fetch_at": _format_utc(last_fetch.fetched_at) if last_fetch else None,
        "last_success_at": _format_utc(last_success.fetched_at) if last_success else None,
        "age_hours": age_hours,
        "freshness": freshness,
        "fetch_count": len(history),
        "status_history": [fetch.http_status for fetch in history[-history_limit:]],
        "status_counts": status_counts,
        "consecutive_failures": consecutive_failures,
        "drift_warnings": drift_warnings,
        "drift_streak": drift_streak,
        "health": health,
        "reasons": reasons,
    }


def monitor_jurisdiction_health(
    fetches: Iterable[Mapping[str, Any]],
    *,
    as_of: Any,
    failing_multiplier: int | float = 2,
    history_limit: int = _DEFAULT_HISTORY_LIMIT,
) -> dict[str, Any]:
    """Report fetcher health for every locked pilot feed as of ``as_of``.

    Returns a dictionary with the normalized ``as_of`` string,
    ``failing_multiplier``, ``history_limit``, per-level ``counts`` over
    :data:`HEALTH_LEVELS`, and ``feeds``: one row per pilot jurisdiction in
    canonical roster order.  Each row carries ``jurisdiction_id``, ``name``,
    ``tier``, ``state``, ``cadence_hours``, ``last_fetch_at``,
    ``last_success_at``, ``age_hours``, ``freshness``, ``fetch_count``,
    ``status_history`` (``None`` marks a network error), ``status_counts``
    over :data:`STATUS_CLASSES`, ``consecutive_failures``,
    ``drift_warnings``, ``drift_streak``, ``health`` and ``reasons``.

    Raises :class:`KeyError` for a fetch of a jurisdiction not on the roster.
    """
    multiplier = _validate_multiplier(failing_multiplier)
    limit = _validate_history_limit(history_limit)
    moment = _parse_timestamp(as_of, "as_of")
    by_feed = _collect_fetches(fetches, moment)

    feeds = [
        _evaluate_feed(jurisdiction, by_feed.get(jurisdiction.jurisdiction_id, []), moment, multiplier, limit)
        for jurisdiction in PILOT_JURISDICTIONS
    ]
    counts = {level: 0 for level in HEALTH_LEVELS}
    for feed in feeds:
        counts[feed["health"]] += 1

    return {
        "as_of": _format_utc(moment),
        "failing_multiplier": failing_multiplier,
        "history_limit": limit,
        "counts": counts,
        "feeds": feeds,
    }
