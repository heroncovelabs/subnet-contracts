"""Public Record Accessibility Audit across jurisdictions ("Sunlight" metric).

The audit measures how accessible a jurisdiction's public *records* are. It
never scores people or leaders: inputs are per-record observations and outputs
are 0-100 scores per dimension, each backed by citations to the observed
records.

Each record is a mapping with these keys (all optional except where noted):

- ``record_id`` (non-empty str, required): identifier unique per jurisdiction.
- ``evidence_url`` (http/https str, required to count): public URL backing the
  observation. Records without a valid evidence URL are excluded, so every
  score is traceable to cited evidence.
- ``observed_at`` (ISO 8601 str): when the record was observed.
- ``format`` (str): publication format. Structured data formats score 1.0,
  text-bearing documents 0.5 and image-only formats 0.0.
- ``notice_published_at`` and ``event_at`` (ISO 8601 str): when advance notice
  of an event was published and when the event took place. Lead time scores
  linearly up to ``ADVANCE_NOTICE_TARGET_HOURS``; notice after the event is 0.
- ``url_checks`` (non-empty sequence of HTTP status ints): repeated fetches of
  the record's original URL; the score is the share of ``2xx`` responses.
- ``archive_status`` (str): ``"permanent"`` (1.0), ``"time_limited"`` (0.5) or
  ``"none"`` (0.0).
- ``attachments_referenced`` / ``attachments_available`` (ints): attachments
  the record cites versus attachments actually retrievable. Records citing no
  attachments are not applicable to that dimension.

A missing or malformed value makes the record *unknown* for that dimension: it
is excluded from the dimension's average. A dimension with no measured records
has ``status="unknown"`` and ``score=None`` -- unknown is never scored as 0.
The overall score is the mean of the measured dimensions.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlsplit, urlunsplit

__all__ = [
    "ADVANCE_NOTICE_TARGET_HOURS",
    "DIMENSIONS",
    "METHODOLOGY_VERSION",
    "AccessibilityAudit",
    "Citation",
    "ComparisonEntry",
    "DimensionResult",
    "compare_jurisdictions",
    "score_record_accessibility",
]

METHODOLOGY_VERSION = "sunlight.accessibility-audit.v1"
ADVANCE_NOTICE_TARGET_HOURS = 72

DIMENSIONS = (
    "machine_readability",
    "advance_notice_lead_time",
    "url_stability",
    "archive_permanence",
    "attachment_completeness",
)

STRUCTURED_FORMATS = frozenset({"csv", "geojson", "json", "ods", "rdf", "tsv", "xlsx", "xml"})
TEXT_FORMATS = frozenset({"docx", "html", "odt", "pdf", "txt"})
IMAGE_FORMATS = frozenset({"gif", "jpeg", "jpg", "png", "scanned_pdf", "tiff"})

ARCHIVE_POINTS = {"permanent": 1.0, "time_limited": 0.5, "none": 0.0}

Status = Literal["measured", "unknown"]


@dataclass(frozen=True)
class Citation:
    record_id: str
    evidence_url: str
    observed_at: Optional[str]
    detail: str


@dataclass(frozen=True)
class DimensionResult:
    name: str
    score: Optional[float]
    status: Status
    records_measured: int
    citations: tuple[Citation, ...]


@dataclass(frozen=True)
class AccessibilityAudit:
    jurisdiction_id: str
    overall_score: Optional[float]
    dimensions: tuple[DimensionResult, ...]
    records_considered: int
    records_excluded: int
    methodology_version: str = METHODOLOGY_VERSION

    def dimension(self, name: str) -> DimensionResult:
        for result in self.dimensions:
            if result.name == name:
                return result
        raise KeyError(name)


@dataclass(frozen=True)
class ComparisonEntry:
    rank: int
    jurisdiction_id: str
    overall_score: Optional[float]
    dimension_scores: tuple[tuple[str, Optional[float]], ...]


# Each rule returns (points in [0, 1], citation detail) or None when unknown.
Measurement = Optional[tuple[float, str]]


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def _machine_readability(record: Mapping[str, Any]) -> Measurement:
    value = record.get("format")
    if not isinstance(value, str):
        return None
    fmt = value.strip().lower()
    if fmt in STRUCTURED_FORMATS:
        points = 1.0
    elif fmt in TEXT_FORMATS:
        points = 0.5
    elif fmt in IMAGE_FORMATS:
        points = 0.0
    else:
        return None
    return points, f"format={fmt}"


def _advance_notice_lead_time(record: Mapping[str, Any]) -> Measurement:
    published = _parse_timestamp(record.get("notice_published_at"))
    event = _parse_timestamp(record.get("event_at"))
    if published is None or event is None:
        return None
    lead_hours = (event - published).total_seconds() / 3600
    points = min(max(lead_hours / ADVANCE_NOTICE_TARGET_HOURS, 0.0), 1.0)
    return points, f"lead_hours={lead_hours:g}"


def _url_stability(record: Mapping[str, Any]) -> Measurement:
    checks = record.get("url_checks")
    if not isinstance(checks, Sequence) or isinstance(checks, (str, bytes)) or not checks:
        return None
    if not all(_is_int(status) and 100 <= status <= 599 for status in checks):
        return None
    ok = sum(1 for status in checks if 200 <= status <= 299)
    return ok / len(checks), f"2xx_checks={ok}/{len(checks)}"


def _archive_permanence(record: Mapping[str, Any]) -> Measurement:
    value = record.get("archive_status")
    if not isinstance(value, str) or value not in ARCHIVE_POINTS:
        return None
    return ARCHIVE_POINTS[value], f"archive_status={value}"


def _attachment_completeness(record: Mapping[str, Any]) -> Measurement:
    referenced = record.get("attachments_referenced")
    available = record.get("attachments_available")
    if not (_is_int(referenced) and _is_int(available)):
        return None
    if referenced < 1 or not 0 <= available <= referenced:
        return None
    return available / referenced, f"attachments_available={available}/{referenced}"


_DIMENSION_RULES: dict[str, Callable[[Mapping[str, Any]], Measurement]] = {
    "machine_readability": _machine_readability,
    "advance_notice_lead_time": _advance_notice_lead_time,
    "url_stability": _url_stability,
    "archive_permanence": _archive_permanence,
    "attachment_completeness": _attachment_completeness,
}


def _to_score(points: float) -> float:
    return round(points * 100, 2)


def _score_dimension(
    name: str, records: list[tuple[str, str, Optional[str], Mapping[str, Any]]]
) -> tuple[DimensionResult, Optional[float]]:
    rule = _DIMENSION_RULES[name]
    points: list[float] = []
    citations: list[Citation] = []
    for record_id, url, observed_at, record in records:
        measurement = rule(record)
        if measurement is None:
            continue
        value, detail = measurement
        points.append(value)
        citations.append(Citation(record_id, url, observed_at, detail))

    if not points:
        return DimensionResult(name, None, "unknown", 0, ()), None
    mean = math.fsum(points) / len(points)
    result = DimensionResult(name, _to_score(mean), "measured", len(points), tuple(citations))
    return result, mean


def score_record_accessibility(
    jurisdiction_id: str, records: Iterable[Mapping[str, Any]]
) -> AccessibilityAudit:
    """Score the five accessibility dimensions for a jurisdiction's records."""
    if not isinstance(jurisdiction_id, str) or not jurisdiction_id.strip():
        raise ValueError("jurisdiction_id must be a non-empty string")
    if records is None or isinstance(records, (str, bytes, Mapping)):
        raise TypeError("records must be an iterable of mappings")

    cited: list[tuple[str, str, Optional[str], Mapping[str, Any]]] = []
    seen: set[str] = set()
    excluded = 0
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise TypeError(f"record at index {index} must be a mapping")
        record_id = record.get("record_id")
        if not isinstance(record_id, str) or not record_id.strip():
            raise ValueError(f"record at index {index} needs a non-empty record_id")
        record_id = record_id.strip()
        if record_id in seen:
            raise ValueError(f"duplicate record_id {record_id!r}")
        seen.add(record_id)
        url = _sanitize_url(record.get("evidence_url"))
        if url is None:
            excluded += 1
            continue
        observed = _parse_timestamp(record.get("observed_at"))
        cited.append((record_id, url, observed.isoformat() if observed else None, record))
    cited.sort(key=lambda item: item[0])

    results: list[DimensionResult] = []
    means: list[float] = []
    for name in DIMENSIONS:
        result, mean = _score_dimension(name, cited)
        results.append(result)
        if mean is not None:
            means.append(mean)

    overall = _to_score(math.fsum(means) / len(means)) if means else None
    return AccessibilityAudit(
        jurisdiction_id=jurisdiction_id.strip(),
        overall_score=overall,
        dimensions=tuple(results),
        records_considered=len(cited),
        records_excluded=excluded,
    )


def compare_jurisdictions(
    records_by_jurisdiction: Mapping[str, Iterable[Mapping[str, Any]]],
) -> tuple[ComparisonEntry, ...]:
    """Rank jurisdictions by overall score, highest first.

    Ties share a rank (competition ranking: 1, 1, 3) and are ordered by
    jurisdiction id. Jurisdictions with no measured dimension come last with
    ``rank=0`` because they cannot be ranked.
    """
    if not isinstance(records_by_jurisdiction, Mapping):
        raise TypeError("records_by_jurisdiction must be a mapping")

    audits = [
        score_record_accessibility(jurisdiction_id, records)
        for jurisdiction_id, records in records_by_jurisdiction.items()
    ]
    ids = [audit.jurisdiction_id for audit in audits]
    if len(set(ids)) != len(ids):
        raise ValueError("jurisdiction ids must be unique after trimming whitespace")

    scored = sorted(
        (audit for audit in audits if audit.overall_score is not None),
        key=lambda audit: (-audit.overall_score, audit.jurisdiction_id),
    )
    unscored = sorted(
        (audit for audit in audits if audit.overall_score is None),
        key=lambda audit: audit.jurisdiction_id,
    )

    entries: list[ComparisonEntry] = []
    for position, audit in enumerate(scored + unscored, start=1):
        if audit.overall_score is None:
            rank = 0
        elif entries and entries[-1].overall_score == audit.overall_score:
            rank = entries[-1].rank
        else:
            rank = position
        entries.append(
            ComparisonEntry(
                rank=rank,
                jurisdiction_id=audit.jurisdiction_id,
                overall_score=audit.overall_score,
                dimension_scores=tuple((d.name, d.score) for d in audit.dimensions),
            )
        )
    return tuple(entries)
