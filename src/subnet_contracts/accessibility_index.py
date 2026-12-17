"""5-Dimensional Public Record Accessibility Index ("Sunlight" metric).

The index measures how accessible a jurisdiction's public *records* are. It
never scores people or leaders: inputs are per-record observations and outputs
are per-dimension ratios over those records.

Each observation is a mapping describing one public record as observed by a
crawler. Recognised keys (all optional except where noted):

- ``verified`` (bool, required to count): only observations explicitly marked
  ``True`` contribute to any dimension.
- ``observed_at`` (ISO 8601 str): when the record was observed; sets the window.
- ``evidence_url`` (http/https str): public URL backing the observation.
- ``machine_readable`` (bool): record is published in a machine-readable form.
- ``publication_lag_days`` (non-negative number): days between the event and
  publication of the record; timely when ``<= TIMELINESS_THRESHOLD_DAYS``.
- ``change_history`` (str): one of ``"source_provided"``,
  ``"crawler_reconstructed"`` or ``"none"``. Only history provided by the
  source counts toward the score; reconstructed history is reported separately.
- ``structured_export`` (bool): record is available via a structured bulk
  export or API.
- ``complete`` (bool): record contains all fields its schema requires.

A missing or malformed value makes that observation *unknown* for the affected
dimension: it is excluded from both numerator and denominator. A dimension with
no known observations has ``status="unknown"`` and ``ratio=None`` -- unknown is
never scored as ``0.0``.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlsplit, urlunsplit

METHODOLOGY_VERSION = "sunlight.accessibility-index.v1"
TIMELINESS_THRESHOLD_DAYS = 30

DIMENSIONS = (
    "machine_readability",
    "timeliness",
    "change_history",
    "structured_exports",
    "completeness",
)

SOURCE_PROVIDED = "source_provided"
CRAWLER_RECONSTRUCTED = "crawler_reconstructed"
NO_HISTORY = "none"
CHANGE_HISTORY_VALUES = frozenset({SOURCE_PROVIDED, CRAWLER_RECONSTRUCTED, NO_HISTORY})

# Institutional jurisdiction kinds only: the index never targets individuals.
JURISDICTION_KINDS = frozenset({
    "country",
    "state",
    "province",
    "county",
    "municipality",
    "district",
    "school_district",
    "special_district",
    "agency",
    "court",
    "legislature",
})

Status = Literal["measured", "unknown"]


@dataclass(frozen=True)
class DimensionScore:
    name: str
    numerator: int
    denominator: int
    ratio: Optional[float]
    status: Status
    window_start: Optional[str]
    window_end: Optional[str]
    evidence_urls: tuple[str, ...]
    methodology_version: str = METHODOLOGY_VERSION


@dataclass(frozen=True)
class AccessibilityProfile:
    jurisdiction_id: str
    jurisdiction_kind: str
    dimensions: tuple[DimensionScore, ...]
    change_history_source_provided: int
    change_history_crawler_reconstructed: int
    methodology_version: str = METHODOLOGY_VERSION

    def dimension(self, name: str) -> DimensionScore:
        for score in self.dimensions:
            if score.name == name:
                return score
        raise KeyError(name)


def _strict_bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _is_timely(value: Any) -> Optional[bool]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value <= TIMELINESS_THRESHOLD_DAYS


def _has_source_history(value: Any) -> Optional[bool]:
    if not isinstance(value, str) or value not in CHANGE_HISTORY_VALUES:
        return None
    return value == SOURCE_PROVIDED


_DIMENSION_RULES: dict[str, tuple[str, Callable[[Any], Optional[bool]]]] = {
    "machine_readability": ("machine_readable", _strict_bool),
    "timeliness": ("publication_lag_days", _is_timely),
    "change_history": ("change_history", _has_source_history),
    "structured_exports": ("structured_export", _strict_bool),
    "completeness": ("complete", _strict_bool),
}


def _parse_timestamp(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _sanitize_url(value: Any) -> Optional[str]:
    """Return a public http(s) URL with credentials, query and fragment removed."""
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    netloc = parts.hostname if port is None else f"{parts.hostname}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, "", ""))


def _score_dimension(name: str, observations: list[Mapping[str, Any]]) -> DimensionScore:
    key, classify = _DIMENSION_RULES[name]
    numerator = denominator = 0
    timestamps: list[datetime] = []
    urls: set[str] = set()
    for obs in observations:
        outcome = classify(obs.get(key))
        if outcome is None:
            continue
        denominator += 1
        numerator += int(outcome)
        observed_at = _parse_timestamp(obs.get("observed_at"))
        if observed_at is not None:
            timestamps.append(observed_at)
        url = _sanitize_url(obs.get("evidence_url"))
        if url is not None:
            urls.add(url)

    if denominator == 0:
        return DimensionScore(name, 0, 0, None, "unknown", None, None, ())
    return DimensionScore(
        name=name,
        numerator=numerator,
        denominator=denominator,
        ratio=numerator / denominator,
        status="measured",
        window_start=min(timestamps).isoformat() if timestamps else None,
        window_end=max(timestamps).isoformat() if timestamps else None,
        evidence_urls=tuple(sorted(urls)),
    )


def compute_accessibility_profile(
    jurisdiction_id: str,
    jurisdiction_kind: str,
    observations: Iterable[Mapping[str, Any]],
) -> AccessibilityProfile:
    """Score all five accessibility dimensions for a jurisdiction's records."""
    if not isinstance(jurisdiction_id, str) or not jurisdiction_id.strip():
        raise ValueError("jurisdiction_id must be a non-empty string")
    if jurisdiction_kind not in JURISDICTION_KINDS:
        raise ValueError(f"jurisdiction_kind must be one of {sorted(JURISDICTION_KINDS)}")
    if observations is None or isinstance(observations, (str, bytes, Mapping)):
        raise TypeError("observations must be an iterable of mappings")

    verified: list[Mapping[str, Any]] = []
    for index, obs in enumerate(observations):
        if not isinstance(obs, Mapping):
            raise TypeError(f"observation at index {index} must be a mapping")
        if obs.get("verified") is True:
            verified.append(obs)

    history = [obs.get("change_history") for obs in verified]
    return AccessibilityProfile(
        jurisdiction_id=jurisdiction_id.strip(),
        jurisdiction_kind=jurisdiction_kind,
        dimensions=tuple(_score_dimension(name, verified) for name in DIMENSIONS),
        change_history_source_provided=history.count(SOURCE_PROVIDED),
        change_history_crawler_reconstructed=history.count(CRAWLER_RECONSTRUCTED),
    )
