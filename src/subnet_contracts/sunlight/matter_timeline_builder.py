"""Chronological per-matter timelines from public legislative records (Sunlight on Government).

The builder groups dated public records (actions, amendments, hearings and
recorded votes) by matter and orders each matter's events chronologically.
Every event must cite at least one source document so that each timeline
entry can be traced back to the public record.  Vote events carry aggregate
tallies only; nothing is attributed to any individual.

Each record is a mapping such as::

    {"matter_id": "ORD-2026-014",
     "kind": "vote",
     "occurred_at": "2026-03-03T19:30:00-05:00",
     "description": "Council adopted on second reading",
     "sources": [{"title": "Minutes, March 3 2026",
                  "url": "https://city.example.gov/minutes/2026-03-03.pdf",
                  "page": 4}],
     "vote": {"yes": 5, "no": 2, "abstain": 0, "absent": 0,
              "result": "passed"}}

``occurred_at`` may be a :class:`datetime.datetime`, a :class:`datetime.date`
or an ISO 8601 string.  Timestamps without an offset (and bare dates, taken as
local midnight) are interpreted in the builder's local time zone.  Each event
reports both its UTC instant and its local wall-clock time and date.

Events are ordered by UTC instant, then by kind (action, amendment, hearing,
vote), then by input order, so the same input always yields the same output.
Records of one matter with the same kind, instant and description are merged
into one event whose citations are the de-duplicated union of their sources.
Only the Python standard library is used and every result is JSON-compatible
via ``to_dict()``.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timezone, tzinfo
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

__all__ = [
    "EVENT_KINDS",
    "SourceCitation",
    "VoteTally",
    "TimelineEvent",
    "MatterTimeline",
    "build_matter_timelines",
]

EVENT_KINDS = ("action", "amendment", "hearing", "vote")
_KIND_ORDER = {kind: index for index, kind in enumerate(EVENT_KINDS)}


@dataclass(frozen=True)
class SourceCitation:
    """A public source document supporting a timeline event."""

    title: str
    url: str
    page: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "url": self.url, "page": self.page}


@dataclass(frozen=True)
class VoteTally:
    """Aggregate counts of a recorded vote."""

    yes: int
    no: int
    abstain: int = 0
    absent: int = 0
    result: str | None = None

    @property
    def total(self) -> int:
        return self.yes + self.no + self.abstain + self.absent

    def to_dict(self) -> dict[str, Any]:
        return {
            "yes": self.yes,
            "no": self.no,
            "abstain": self.abstain,
            "absent": self.absent,
            "total": self.total,
            "result": self.result,
        }


@dataclass(frozen=True)
class TimelineEvent:
    """One dated event on a matter's timeline."""

    matter_id: str
    kind: str
    occurred_at_utc: datetime
    occurred_at_local: datetime
    description: str
    citations: tuple[SourceCitation, ...]
    vote: VoteTally | None = None

    @property
    def utc_date(self) -> date:
        return self.occurred_at_utc.date()

    @property
    def local_date(self) -> date:
        return self.occurred_at_local.date()

    def to_dict(self) -> dict[str, Any]:
        return {
            "matter_id": self.matter_id,
            "kind": self.kind,
            "occurred_at_utc": self.occurred_at_utc.isoformat().replace(
                "+00:00", "Z"
            ),
            "occurred_at_local": self.occurred_at_local.isoformat(),
            "utc_date": self.utc_date.isoformat(),
            "local_date": self.local_date.isoformat(),
            "description": self.description,
            "citations": [citation.to_dict() for citation in self.citations],
            "vote": self.vote.to_dict() if self.vote is not None else None,
        }


@dataclass(frozen=True)
class MatterTimeline:
    """All events of one matter in chronological order."""

    matter_id: str
    local_timezone: str
    events: tuple[TimelineEvent, ...]

    def events_of(self, kind: str) -> tuple[TimelineEvent, ...]:
        _check_kind(kind)
        return tuple(event for event in self.events if event.kind == kind)

    @property
    def counts(self) -> dict[str, int]:
        return {kind: len(self.events_of(kind)) for kind in EVENT_KINDS}

    def to_dict(self) -> dict[str, Any]:
        first = self.events[0] if self.events else None
        last = self.events[-1] if self.events else None
        return {
            "matter_id": self.matter_id,
            "local_timezone": self.local_timezone,
            "first_local_date": first.local_date.isoformat() if first else None,
            "last_local_date": last.local_date.isoformat() if last else None,
            "counts": self.counts,
            "events": [event.to_dict() for event in self.events],
        }


def build_matter_timelines(
    records: Iterable[Mapping[str, Any]], local_tz: tzinfo | str = "UTC"
) -> tuple[MatterTimeline, ...]:
    """Build one chronological timeline per matter, ordered by matter id.

    ``local_tz`` is a :class:`datetime.tzinfo` or an IANA zone name.  Raises
    :class:`ValueError` for malformed records.
    """
    if local_tz == "UTC":
        # Avoid requiring IANA tz data for the default zone.
        zone: tzinfo = timezone.utc
    else:
        zone = ZoneInfo(local_tz) if isinstance(local_tz, str) else local_tz
    zone_label = local_tz if isinstance(local_tz, str) else _zone_label(zone)

    # (matter, kind, instant, description) -> [first index, event fields]
    merged: dict[tuple[str, str, datetime, str], list[Any]] = {}
    for index, record in enumerate(records):
        matter_id = _required_text(record, "matter_id", index)
        kind = _required_text(record, "kind", index).lower()
        try:
            _check_kind(kind)
        except ValueError as exc:
            raise ValueError(f"record {index}: {exc}") from None
        instant = _to_utc(record.get("occurred_at"), zone, index)
        description = _required_text(record, "description", index)
        citations = _parse_sources(record.get("sources"), index)
        vote = _parse_vote(record.get("vote"), kind, index)

        key = (matter_id, kind, instant, description)
        if key not in merged:
            merged[key] = [index, citations, vote]
            continue
        entry = merged[key]
        if vote is not None and entry[2] is not None and vote != entry[2]:
            raise ValueError(
                f"record {index}: conflicting vote tally for duplicate event"
            )
        entry[1] = _union(entry[1], citations)
        entry[2] = entry[2] if entry[2] is not None else vote

    by_matter: dict[str, list[tuple[tuple[Any, ...], TimelineEvent]]] = {}
    for (matter_id, kind, instant, description), entry in merged.items():
        first_index, citations, vote = entry
        event = TimelineEvent(
            matter_id=matter_id,
            kind=kind,
            occurred_at_utc=instant,
            occurred_at_local=instant.astimezone(zone),
            description=description,
            citations=citations,
            vote=vote,
        )
        sort_key = (instant, _KIND_ORDER[kind], first_index)
        by_matter.setdefault(matter_id, []).append((sort_key, event))

    return tuple(
        MatterTimeline(
            matter_id=matter_id,
            local_timezone=zone_label,
            events=tuple(event for _, event in sorted(items, key=lambda i: i[0])),
        )
        for matter_id, items in sorted(by_matter.items())
    )


def _check_kind(kind: str) -> None:
    if kind not in _KIND_ORDER:
        raise ValueError(
            f"unknown event kind {kind!r}; expected one of {', '.join(EVENT_KINDS)}"
        )


def _zone_label(zone: tzinfo) -> str:
    key = getattr(zone, "key", None)
    if key:
        return key
    return zone.tzname(datetime(2000, 1, 1)) or str(zone)


def _required_text(record: Mapping[str, Any], field: str, index: int) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"record {index}: {field!r} must be a non-empty string")
    return value.strip()


def _to_utc(value: Any, zone: tzinfo, index: int) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            value = (
                datetime.fromisoformat(text)
                if "T" in text or " " in text
                else date.fromisoformat(text)
            )
        except ValueError:
            raise ValueError(
                f"record {index}: invalid occurred_at {value!r}"
            ) from None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time())
    else:
        raise ValueError(
            f"record {index}: occurred_at must be a date, datetime or ISO string"
        )
    if moment.tzinfo is None or moment.utcoffset() is None:
        moment = moment.replace(tzinfo=zone)
    return moment.astimezone(timezone.utc)


def _parse_sources(value: Any, index: int) -> tuple[SourceCitation, ...]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"record {index}: 'sources' must be a list of citations")
    citations: list[SourceCitation] = []
    for source in value:
        if isinstance(source, SourceCitation):
            citation = source
        elif isinstance(source, Mapping):
            page = source.get("page")
            citation = SourceCitation(
                title=str(source.get("title") or "").strip(),
                url=str(source.get("url") or "").strip(),
                page=page,
            )
        else:
            raise ValueError(f"record {index}: each source must be a mapping")
        _check_citation(citation, index)
        citations.append(citation)
    if not citations:
        raise ValueError(f"record {index}: at least one source citation is required")
    return _union((), tuple(citations))


def _check_citation(citation: SourceCitation, index: int) -> None:
    if not citation.title:
        raise ValueError(f"record {index}: source title is required")
    parts = urlsplit(citation.url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(
            f"record {index}: source url must be absolute http(s): {citation.url!r}"
        )
    page = citation.page
    if page is not None and (
        isinstance(page, bool) or not isinstance(page, int) or page < 1
    ):
        raise ValueError(f"record {index}: source page must be a positive integer")


def _union(
    existing: tuple[SourceCitation, ...], extra: tuple[SourceCitation, ...]
) -> tuple[SourceCitation, ...]:
    seen = {(c.url, c.page) for c in existing}
    combined = list(existing)
    for citation in extra:
        if (citation.url, citation.page) not in seen:
            seen.add((citation.url, citation.page))
            combined.append(citation)
    return tuple(combined)


def _parse_vote(value: Any, kind: str, index: int) -> VoteTally | None:
    if kind != "vote":
        if value is not None:
            raise ValueError(f"record {index}: only 'vote' events carry a tally")
        return None
    if not isinstance(value, Mapping):
        raise ValueError(f"record {index}: 'vote' events require a vote tally")
    counts: dict[str, int] = {}
    for field in ("yes", "no", "abstain", "absent"):
        count = value.get(field, 0)
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError(
                f"record {index}: vote {field!r} must be a non-negative integer"
            )
        counts[field] = count
    result = value.get("result")
    if result is not None and (not isinstance(result, str) or not result.strip()):
        raise ValueError(f"record {index}: vote 'result' must be a non-empty string")
    return VoteTally(result=result.strip() if result else None, **counts)
