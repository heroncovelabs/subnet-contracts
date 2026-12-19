"""Data-freshness and coverage banners for Sunlight on Government sources.

A banner tells a reader how much to trust the *absence* of records.  An empty
feed can mean two very different things:

* the source was fetched recently and successfully and genuinely had no new
  postings (``"verified_no_new_postings"``); or
* the source could not be fetched, or was last fetched too long ago, so the
  absence of records says nothing about the public body's activity
  (``"unavailable"`` / ``"stale"``).

The banners never equate missing records with inactivity: only a fresh,
successful fetch whose latest attempt also succeeded can produce a
"no new postings" message.

Source records
--------------
Each source is a mapping with:

* ``source_id`` (required, non-empty string);
* ``label`` (optional display name, defaults to ``source_id``);
* ``last_success_at`` (timestamp of the latest successful fetch, or ``None``);
* ``last_failure_at`` (timestamp of the latest failed fetch, or ``None``);
* ``new_postings`` (non-negative int counted by the latest successful fetch;
  required when ``last_success_at`` is set).

Timestamps are timezone-aware :class:`datetime.datetime` values or ISO-8601
strings with an explicit offset (a trailing ``Z`` is accepted).  Naive
timestamps and timestamps later than ``as_of`` are rejected.

Classification
--------------
States are evaluated in order:

1. ``"unavailable"`` - no successful fetch ever, or the latest attempt failed;
2. ``"stale"`` - the latest success is older than ``max_age_hours``;
3. ``"new_postings"`` - fresh success with at least one new posting;
4. ``"verified_no_new_postings"`` - fresh success with zero new postings.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional

__all__ = [
    "STATE_NEW_POSTINGS",
    "STATE_STALE",
    "STATE_UNAVAILABLE",
    "STATE_VERIFIED_NO_NEW_POSTINGS",
    "STATES",
    "CoverageBanner",
    "FreshnessBanner",
    "render_coverage_banner",
    "render_freshness_banner",
]

STATE_NEW_POSTINGS = "new_postings"
STATE_VERIFIED_NO_NEW_POSTINGS = "verified_no_new_postings"
STATE_STALE = "stale"
STATE_UNAVAILABLE = "unavailable"
STATES = (STATE_NEW_POSTINGS, STATE_VERIFIED_NO_NEW_POSTINGS, STATE_STALE, STATE_UNAVAILABLE)

_VERIFIED_STATES = (STATE_NEW_POSTINGS, STATE_VERIFIED_NO_NEW_POSTINGS)
_SEVERITY = {
    STATE_NEW_POSTINGS: "info",
    STATE_VERIFIED_NO_NEW_POSTINGS: "info",
    STATE_STALE: "warning",
    STATE_UNAVAILABLE: "error",
}
_NOT_INACTIVITY = "Missing records from this source do not indicate inactivity."
_COVERAGE_NOT_INACTIVITY = (
    "Missing records from stale or unavailable sources do not indicate inactivity."
)

DEFAULT_MAX_AGE_HOURS = 24


@dataclass(frozen=True)
class FreshnessBanner:
    """Banner describing the freshness of a single source."""

    source_id: str
    label: str
    state: str
    severity: str
    headline: str
    detail: str
    last_success_at: Optional[str]
    last_failure_at: Optional[str]
    new_postings: Optional[int]

    @property
    def text(self) -> str:
        return f"[{self.severity.upper()}] {self.headline} {self.detail}"


@dataclass(frozen=True)
class CoverageBanner:
    """Aggregate banner describing coverage across many sources."""

    total: int
    counts: Mapping[str, int]
    severity: str
    headline: str
    detail: str
    banners: tuple[FreshnessBanner, ...]

    @property
    def text(self) -> str:
        lines = [f"[{self.severity.upper()}] {self.headline} {self.detail}".rstrip()]
        lines.extend(f"- {banner.text}" for banner in self.banners)
        return "\n".join(lines)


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


def _parse_optional_timestamp(value: Any, field: str, as_of: datetime) -> Optional[datetime]:
    if value is None:
        return None
    parsed = _parse_timestamp(value, field)
    if parsed > as_of:
        raise ValueError(f"{field} is later than as_of")
    return parsed


def _validate_max_age(value: Any) -> timedelta:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("max_age_hours must be an int or float")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("max_age_hours must be finite")
    if value <= 0:
        raise ValueError("max_age_hours must be positive")
    return timedelta(hours=value)


def _format_utc(moment: Optional[datetime]) -> Optional[str]:
    if moment is None:
        return None
    return moment.isoformat().replace("+00:00", "Z")


def _format_age(age: timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    if hours < 1:
        return "less than 1 hour"
    if hours < 48:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    return f"{hours // 24} days"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _build_banner(source: Any, as_of: datetime, max_age: timedelta, where: str) -> FreshnessBanner:
    if not isinstance(source, Mapping):
        raise TypeError(f"{where} must be a mapping")
    source_id = source.get("source_id")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError(f"{where} source_id must be a non-empty string")
    label = source.get("label", source_id)
    if not isinstance(label, str) or not label.strip():
        raise ValueError(f"{where} label must be a non-empty string")

    last_success = _parse_optional_timestamp(
        source.get("last_success_at"), f"{where} last_success_at", as_of
    )
    last_failure = _parse_optional_timestamp(
        source.get("last_failure_at"), f"{where} last_failure_at", as_of
    )
    new_postings = source.get("new_postings")
    if last_success is not None:
        if isinstance(new_postings, bool) or not isinstance(new_postings, int):
            raise TypeError(f"{where} new_postings must be an int when last_success_at is set")
        if new_postings < 0:
            raise ValueError(f"{where} new_postings must be non-negative")
    elif new_postings is not None:
        raise ValueError(f"{where} new_postings requires last_success_at")

    if last_success is None:
        state = STATE_UNAVAILABLE
        headline = f"{label}: source fetch unavailable."
        detail = f"No successful fetch has been recorded. {_NOT_INACTIVITY}"
    elif last_failure is not None and last_failure > last_success:
        state = STATE_UNAVAILABLE
        headline = f"{label}: source fetch unavailable."
        detail = (
            f"The latest fetch failed at {_format_utc(last_failure)}; last successful fetch was "
            f"{_format_utc(last_success)}. {_NOT_INACTIVITY}"
        )
    elif as_of - last_success > max_age:
        state = STATE_STALE
        headline = f"{label}: data is stale."
        detail = (
            f"Last successful fetch was {_format_age(as_of - last_success)} ago at "
            f"{_format_utc(last_success)}. {_NOT_INACTIVITY}"
        )
    elif new_postings:
        state = STATE_NEW_POSTINGS
        headline = f"{label}: {_plural(new_postings, 'new posting')}."
        detail = f"Verified by a successful fetch at {_format_utc(last_success)}."
    else:
        state = STATE_VERIFIED_NO_NEW_POSTINGS
        headline = f"{label}: verified no new postings."
        detail = f"Source was fetched successfully at {_format_utc(last_success)} and had no new postings."

    return FreshnessBanner(
        source_id=source_id,
        label=label,
        state=state,
        severity=_SEVERITY[state],
        headline=headline,
        detail=detail,
        last_success_at=_format_utc(last_success),
        last_failure_at=_format_utc(last_failure),
        new_postings=new_postings,
    )


def render_freshness_banner(
    source: Mapping[str, Any],
    *,
    as_of: Any,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> FreshnessBanner:
    """Classify one source and render its freshness banner."""
    as_of_dt = _parse_timestamp(as_of, "as_of")
    return _build_banner(source, as_of_dt, _validate_max_age(max_age_hours), "source")


def render_coverage_banner(
    sources: Iterable[Mapping[str, Any]],
    *,
    as_of: Any,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> CoverageBanner:
    """Render per-source banners plus an aggregate coverage summary.

    Banners are ordered by ``source_id``; duplicate ids are rejected.
    """
    if isinstance(sources, (Mapping, str, bytes, bytearray)):
        raise TypeError("sources must be an iterable of mappings")
    as_of_dt = _parse_timestamp(as_of, "as_of")
    max_age = _validate_max_age(max_age_hours)

    banners: list[FreshnessBanner] = []
    seen: set[str] = set()
    for index, source in enumerate(sources):
        banner = _build_banner(source, as_of_dt, max_age, f"source {index}")
        if banner.source_id in seen:
            raise ValueError(f"duplicate source_id {banner.source_id!r}")
        seen.add(banner.source_id)
        banners.append(banner)
    banners.sort(key=lambda banner: banner.source_id)

    counts = {state: 0 for state in STATES}
    for banner in banners:
        counts[banner.state] += 1
    total = len(banners)
    verified = counts[STATE_NEW_POSTINGS] + counts[STATE_VERIFIED_NO_NEW_POSTINGS]

    if total == 0:
        severity = "error"
        headline = "Coverage: no sources configured."
        detail = "No data can be verified; an empty feed does not indicate inactivity."
    else:
        severity = (
            "error" if counts[STATE_UNAVAILABLE] else "warning" if counts[STATE_STALE] else "info"
        )
        headline = f"Coverage: {verified} of {_plural(total, 'source')} verified current."
        parts = [
            f"{counts[STATE_NEW_POSTINGS]} with new postings",
            f"{counts[STATE_VERIFIED_NO_NEW_POSTINGS]} verified no new postings",
            f"{counts[STATE_STALE]} stale",
            f"{counts[STATE_UNAVAILABLE]} unavailable",
        ]
        detail = "; ".join(parts) + "."
        if verified < total:
            detail += f" {_COVERAGE_NOT_INACTIVITY}"

    return CoverageBanner(
        total=total,
        counts=MappingProxyType(counts),
        severity=severity,
        headline=headline,
        detail=detail,
        banners=tuple(banners),
    )
