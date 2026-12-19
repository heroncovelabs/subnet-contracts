"""Auto-updating per-resident-bundle RFC 5545 iCalendar subscription feeds.

A resident bundle selects the jurisdictions and topics a resident follows.
:func:`build_subscription_feed` filters a shared list of public events down to
that bundle and renders a ``VCALENDAR`` document that calendar clients can
subscribe to and poll (``REFRESH-INTERVAL`` / ``X-PUBLISHED-TTL``).

Events
------
Each event is a mapping with these keys:

``event_id`` (required)
    Stable source identifier.  Together with the jurisdiction it alone
    determines the UID, so a rescheduled event stays the same calendar entry.
``jurisdiction_id`` (required)
    Non-empty jurisdiction identifier, matched case-insensitively.
``title`` (required)
    Non-empty text used as the ``SUMMARY``.
``start`` (required)
    Timezone-aware :class:`datetime.datetime` or ISO-8601 string with an
    explicit offset (a trailing ``Z`` is accepted).
``topics`` (optional)
    Iterable of topic strings, matched case-insensitively.
``end`` (optional)
    Same format as ``start``; must be strictly later than ``start``.
``location`` / ``description`` (optional)
    Free text.
``url`` (optional)
    Absolute ``http``/``https`` URL of the official source.
``status`` (optional)
    One of :data:`EVENT_STATUSES`; defaults to ``"confirmed"``.

Sequence numbers
----------------
Every build returns a JSON-serialisable ``state`` mapping each UID to its
``SEQUENCE`` and a fingerprint of its schedule (start, end, location, status).
Passing the previous state back in increments ``SEQUENCE`` exactly when the
schedule changed, so clients replace the old instance instead of keeping a
stale copy.  Title or description edits alone do not bump the sequence.
Entries for events that drop out of the feed are carried forward so a
returning event never reuses a lower sequence number.

Determinism
-----------
All times are emitted in UTC, ``DTSTAMP`` comes from ``generated_at``, events
are sorted by start, jurisdiction and UID, lines end with CRLF and are folded
at 75 octets without splitting UTF-8 characters.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

__all__ = [
    "EVENT_STATUSES",
    "FeedResult",
    "ResidentBundle",
    "build_subscription_feed",
    "event_uid",
]

EVENT_STATUSES: tuple[str, ...] = ("confirmed", "tentative", "cancelled")

PRODID = "-//Sunlight on Government//Resident Subscription Feed//EN"
UID_DOMAIN = "sunlight.subnet-contracts"

_MAX_LINE_OCTETS = 75
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\"<>\\^`{|}]")


@dataclass(frozen=True)
class ResidentBundle:
    """A resident's selection of jurisdictions and topics.

    ``jurisdictions`` must be non-empty.  An empty ``topics`` selection means
    every topic in the selected jurisdictions.
    """

    bundle_id: str
    jurisdictions: frozenset[str]
    topics: frozenset[str] = frozenset()
    name: str | None = None

    def __post_init__(self) -> None:
        bundle_id = _clean_text(self.bundle_id, "bundle_id", required=True)
        jurisdictions = _normalize_keys(self.jurisdictions, "jurisdictions")
        if not jurisdictions:
            raise ValueError("bundle must select at least one jurisdiction")
        object.__setattr__(self, "bundle_id", bundle_id)
        object.__setattr__(self, "jurisdictions", jurisdictions)
        object.__setattr__(self, "topics", _normalize_keys(self.topics, "topics"))
        object.__setattr__(self, "name", _clean_text(self.name, "name", required=False))

    def matches(self, jurisdiction_id: str, topics: frozenset[str]) -> bool:
        if jurisdiction_id not in self.jurisdictions:
            return False
        return not self.topics or bool(self.topics & topics)


@dataclass(frozen=True)
class FeedResult:
    """Rendered calendar text plus the sequence state to persist."""

    ics: str
    state: dict[str, dict[str, Any]]
    uids: tuple[str, ...]


def _normalize_keys(values: Any, field: str) -> frozenset[str]:
    if values is None:
        return frozenset()
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Iterable):
        raise TypeError(f"{field} must be an iterable of strings")
    keys = set()
    for value in values:
        if not isinstance(value, str):
            raise TypeError(f"{field} must contain only strings")
        key = value.strip().lower()
        if not key:
            raise ValueError(f"{field} must not contain empty values")
        keys.add(key)
    return frozenset(keys)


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
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_utc(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


def _clean_text(value: Any, field: str, *, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        if required:
            raise ValueError(f"{field} must not be empty")
        return None
    if _FORBIDDEN_CONTROL.search(text):
        raise ValueError(f"{field} contains control characters")
    return text


def _validate_url(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if _URL_UNSAFE.search(value):
        raise ValueError(f"{field} contains characters not allowed in a URI: {value!r}")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{field} must be an absolute http(s) URL: {value!r}")
    return value


def _escape_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> list[str]:
    """Split one content line into RFC 5545 folded physical lines."""
    lines: list[str] = []
    current: list[str] = []
    size = 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > _MAX_LINE_OCTETS:
            lines.append("".join(current))
            current = [" "]
            size = 1
        current.append(char)
        size += width
    lines.append("".join(current))
    return lines


def event_uid(jurisdiction_id: str, event_id: str) -> str:
    """Return the deterministic UID for an event, shared by every bundle."""
    key = "\x1f".join((jurisdiction_id.strip().lower(), event_id.strip()))
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return f"{digest}@{UID_DOMAIN}"


def _schedule_fingerprint(event: Mapping[str, Any]) -> str:
    parts = (
        _format_utc(event["start"]),
        _format_utc(event["end"]) if event["end"] is not None else "",
        event["location"] or "",
        event["status"],
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _normalize_event(index: int, event: Any) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise TypeError(f"event {index} must be a mapping")
    for key in ("event_id", "jurisdiction_id", "title", "start"):
        if key not in event:
            raise ValueError(f"event {index} is missing {key!r}")

    event_id = _clean_text(event["event_id"], f"event {index} event_id", required=True)
    jurisdiction_id = _clean_text(
        event["jurisdiction_id"], f"event {index} jurisdiction_id", required=True
    ).lower()
    title = _clean_text(event["title"], f"event {index} title", required=True)
    start = _parse_timestamp(event["start"], f"event {index} start")
    end = None
    if event.get("end") is not None:
        end = _parse_timestamp(event["end"], f"event {index} end")
        if end <= start:
            raise ValueError(f"event {index}: end must be later than start")
    status = event.get("status", "confirmed")
    if status not in EVENT_STATUSES:
        raise ValueError(f"event {index}: status must be one of {', '.join(EVENT_STATUSES)}")
    url = event.get("url")
    if url is not None:
        url = _validate_url(url, f"event {index} url")

    normalized = {
        "uid": event_uid(jurisdiction_id, event_id),
        "jurisdiction_id": jurisdiction_id,
        "topics": _normalize_keys(event.get("topics"), f"event {index} topics"),
        "title": title,
        "start": start,
        "end": end,
        "location": _clean_text(event.get("location"), f"event {index} location", required=False),
        "description": _clean_text(
            event.get("description"), f"event {index} description", required=False
        ),
        "url": url,
        "status": status,
    }
    normalized["fingerprint"] = _schedule_fingerprint(normalized)
    return normalized


def _next_state(
    previous_state: Mapping[str, Mapping[str, Any]], events: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    state = {uid: dict(entry) for uid, entry in previous_state.items()}
    for event in events:
        prior = state.get(event["uid"])
        if prior is None:
            sequence = 0
        else:
            sequence = prior.get("sequence")
            if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
                raise ValueError(f"previous state for {event['uid']} has an invalid sequence")
            if prior.get("fingerprint") != event["fingerprint"]:
                sequence += 1
        state[event["uid"]] = {"sequence": sequence, "fingerprint": event["fingerprint"]}
    return dict(sorted(state.items()))


def _event_lines(event: Mapping[str, Any], sequence: int, dtstamp: str) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event['uid']}",
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART:{_format_utc(event['start'])}",
    ]
    if event["end"] is not None:
        lines.append(f"DTEND:{_format_utc(event['end'])}")
    lines.append(f"SUMMARY:{_escape_text(event['title'])}")
    if event["location"] is not None:
        lines.append(f"LOCATION:{_escape_text(event['location'])}")
    if event["description"] is not None:
        lines.append(f"DESCRIPTION:{_escape_text(event['description'])}")
    if event["url"] is not None:
        lines.append(f"URL:{event['url']}")
    if event["topics"]:
        lines.append("CATEGORIES:" + ",".join(_escape_text(t) for t in sorted(event["topics"])))
    lines += [
        f"X-SUNLIGHT-JURISDICTION:{_escape_text(event['jurisdiction_id'])}",
        f"STATUS:{event['status'].upper()}",
        "TRANSP:TRANSPARENT",
        "END:VEVENT",
    ]
    return lines


def build_subscription_feed(
    bundle: ResidentBundle,
    events: Iterable[Mapping[str, Any]],
    *,
    generated_at: Any,
    previous_state: Mapping[str, Mapping[str, Any]] | None = None,
    refresh_minutes: int = 60,
) -> FeedResult:
    """Render the subscription feed for ``bundle`` from the shared ``events``.

    Every event is validated, then only those in the bundle's jurisdictions
    and (when selected) topics are published.  ``previous_state`` is the
    ``state`` of the bundle's last build; omit it for the first build.
    Raises :class:`TypeError` or :class:`ValueError` for malformed input and
    :class:`ValueError` when two events resolve to the same UID.
    """
    if not isinstance(bundle, ResidentBundle):
        raise TypeError("bundle must be a ResidentBundle")
    if isinstance(events, (Mapping, str, bytes, bytearray)):
        raise TypeError("events must be an iterable of mappings")
    if not isinstance(refresh_minutes, int) or isinstance(refresh_minutes, bool) or refresh_minutes < 1:
        raise ValueError("refresh_minutes must be a positive integer")
    dtstamp = _format_utc(_parse_timestamp(generated_at, "generated_at"))

    normalized = [_normalize_event(index, event) for index, event in enumerate(events)]
    seen: set[str] = set()
    for event in normalized:
        if event["uid"] in seen:
            raise ValueError(f"duplicate event UID: {event['uid']}")
        seen.add(event["uid"])

    selected = [e for e in normalized if bundle.matches(e["jurisdiction_id"], e["topics"])]
    selected.sort(key=lambda e: (e["start"], e["jurisdiction_id"], e["uid"]))
    state = _next_state(previous_state or {}, selected)

    name = bundle.name or f"Sunlight on Government - {bundle.bundle_id}"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"NAME:{_escape_text(name)}",
        f"X-WR-CALNAME:{_escape_text(name)}",
        "X-WR-TIMEZONE:UTC",
        f"REFRESH-INTERVAL;VALUE=DURATION:PT{refresh_minutes}M",
        f"X-PUBLISHED-TTL:PT{refresh_minutes}M",
    ]
    for event in selected:
        lines += _event_lines(event, state[event["uid"]]["sequence"], dtstamp)
    lines.append("END:VCALENDAR")

    physical = [segment for line in lines for segment in _fold(line)]
    return FeedResult(
        ics="\r\n".join(physical) + "\r\n",
        state=state,
        uids=tuple(e["uid"] for e in selected),
    )
