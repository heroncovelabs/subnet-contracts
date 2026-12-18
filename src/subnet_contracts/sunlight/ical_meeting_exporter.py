"""RFC 5545 ``.ics`` export for board meetings, hearings and RuleClock deadlines.

The public entry point is :func:`export_ical`.  It combines three kinds of
public schedule records into one ``VCALENDAR`` document:

- municipal board meetings and public hearings, given as mappings with
  ``body``, ``title`` and ``start`` (required) and optional ``end``,
  ``location``, ``url``, ``description`` and ``event_id``;
- federal comment deadlines, given as records produced by
  :func:`subnet_contracts.sunlight.federal_ruleclock.normalize_federal_rule`
  (``source``, ``document_id``, ``title``, ``comment_close_utc`` and the
  optional ``agencies`` and ``docket_ids``).  Rules without a comment close
  instant have no deadline and are skipped.

Determinism
-----------
Times are emitted in UTC (``YYYYMMDDTHHMMSSZ``), so no ``VTIMEZONE`` is
needed.  ``DTSTAMP`` comes from the caller's ``generated_at``, never the wall
clock.  UIDs are SHA-256 digests of the event kind and its stable source
identity: the body and ``event_id`` when given (so a rescheduled meeting keeps
its calendar entry), otherwise body, start and title; for a rule deadline the
source and document id.  Events are sorted by start, kind and UID.  Lines end
with CRLF and are folded at 75 octets without splitting UTF-8 characters.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlsplit

__all__ = ["escape_text", "export_ical", "fold_line"]

PRODID = "-//Sunlight on Government//Meeting Exporter//EN"
UID_DOMAIN = "sunlight.subnet-contracts"
DEFAULT_CALENDAR_NAME = "Sunlight on Government - Meetings and Deadlines"

_MAX_LINE_OCTETS = 75
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\"<>\\^`{|}]")

_KIND_LABELS = {
    "meeting": "Board meeting",
    "hearing": "Public hearing",
    "rule_deadline": "Federal comment deadline",
}
_RULE_URLS = {
    "federal_register": "https://www.federalregister.gov/d/{}",
    "regulations_gov": "https://www.regulations.gov/document/{}",
}


def escape_text(text: str) -> str:
    """Escape a TEXT property value (RFC 5545 section 3.3.11)."""
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold_line(line: str) -> list[str]:
    """Split one content line into physical lines of at most 75 octets.

    Continuation lines start with a single space, which counts toward the
    limit.  Multi-byte UTF-8 characters are never split.
    """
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


def _parse_timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{field} is not a valid ISO-8601 timestamp: {value!r}") from None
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


def _clean_list(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise TypeError(f"{field} must be a list of strings")
    return sorted({_clean_text(item, field, required=True) for item in value})


def _validate_url(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if _URL_UNSAFE.search(value):
        raise ValueError(f"{field} contains characters not allowed in a URI: {value!r}")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{field} must be an absolute http(s) URL: {value!r}")
    return value


def _make_uid(*parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]
    return f"{digest}@{UID_DOMAIN}"


def _normalize_public_event(kind: str, index: int, event: Any) -> dict[str, Any]:
    label = f"{kind} {index}"
    if not isinstance(event, Mapping):
        raise TypeError(f"{label} must be a mapping")
    for key in ("body", "title", "start"):
        if key not in event:
            raise ValueError(f"{label} is missing {key!r}")
    body = _clean_text(event["body"], f"{label} body", required=True)
    title = _clean_text(event["title"], f"{label} title", required=True)
    start = _parse_timestamp(event["start"], f"{label} start")
    end = None
    if event.get("end") is not None:
        end = _parse_timestamp(event["end"], f"{label} end")
        if end <= start:
            raise ValueError(f"{label}: end must be later than start")
    event_id = _clean_text(event.get("event_id"), f"{label} event_id", required=False)
    if event_id is not None:
        uid = _make_uid(kind, "id", body, event_id)
    else:
        uid = _make_uid(kind, "auto", body, _format_utc(start), title)
    url = _validate_url(event.get("url"), f"{label} url")
    details = [f"Body: {body}", f"Type: {_KIND_LABELS[kind]}"]
    extra = _clean_text(event.get("description"), f"{label} description", required=False)
    if extra is not None:
        details.append(extra)
    if url is not None:
        details.append(f"Official agenda: {url}")
    return {
        "uid": uid,
        "kind": kind,
        "summary": title,
        "start": start,
        "end": end,
        "location": _clean_text(event.get("location"), f"{label} location", required=False),
        "url": url,
        "description": "\n".join(details),
    }


def _normalize_rule_deadline(index: int, rule: Any) -> dict[str, Any] | None:
    label = f"rule_deadline {index}"
    if not isinstance(rule, Mapping):
        raise TypeError(f"{label} must be a mapping")
    if rule.get("comment_close_utc") is None:
        return None
    source = rule.get("source")
    if source not in _RULE_URLS:
        raise ValueError(f"{label}: source must be one of {', '.join(sorted(_RULE_URLS))}")
    document_id = _clean_text(rule.get("document_id"), f"{label} document_id", required=True)
    title = _clean_text(rule.get("title"), f"{label} title", required=True)
    close = _parse_timestamp(rule["comment_close_utc"], f"{label} comment_close_utc")
    agencies = _clean_list(rule.get("agencies"), f"{label} agencies")
    docket_ids = _clean_list(rule.get("docket_ids"), f"{label} docket_ids")
    url = _RULE_URLS[source].format(quote(document_id, safe=""))
    details = [f"Document: {document_id}"]
    if agencies:
        details.append(f"Agencies: {', '.join(agencies)}")
    if docket_ids:
        details.append(f"Dockets: {', '.join(docket_ids)}")
    details.append(f"Comment period closes: {_format_utc(close)}")
    details.append(f"Source: {url}")
    return {
        "uid": _make_uid("rule_deadline", source, document_id),
        "kind": "rule_deadline",
        "summary": f"Comment deadline: {title}",
        "start": close,
        "end": None,
        "location": None,
        "url": url,
        "description": "\n".join(details),
    }


def _event_lines(event: Mapping[str, Any], dtstamp: str) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event['uid']}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART:{_format_utc(event['start'])}",
    ]
    if event["end"] is not None:
        lines.append(f"DTEND:{_format_utc(event['end'])}")
    lines.append(f"SUMMARY:{escape_text(event['summary'])}")
    if event["location"] is not None:
        lines.append(f"LOCATION:{escape_text(event['location'])}")
    lines.append(f"DESCRIPTION:{escape_text(event['description'])}")
    if event["url"] is not None:
        lines.append(f"URL:{event['url']}")
    lines += [
        f"CATEGORIES:{escape_text(_KIND_LABELS[event['kind']])}",
        f"X-SUNLIGHT-EVENT-KIND:{event['kind']}",
        "STATUS:CONFIRMED",
        "TRANSP:TRANSPARENT",
        "END:VEVENT",
    ]
    return lines


def _as_list(value: Any, field: str) -> list[Any]:
    if isinstance(value, (Mapping, str, bytes, bytearray)) or not isinstance(value, Iterable):
        raise TypeError(f"{field} must be an iterable of mappings")
    return list(value)


def export_ical(
    meetings: Iterable[Mapping[str, Any]] = (),
    hearings: Iterable[Mapping[str, Any]] = (),
    rule_deadlines: Iterable[Mapping[str, Any]] = (),
    *,
    generated_at: datetime | str,
    calendar_name: str = DEFAULT_CALENDAR_NAME,
) -> str:
    """Render meetings, hearings and RuleClock deadlines as an ``.ics`` document.

    ``generated_at`` (timezone-aware datetime or ISO-8601 string with an
    offset) is used as every event's ``DTSTAMP`` so identical input always
    yields identical output.  Raises :class:`TypeError` or
    :class:`ValueError` for malformed records and :class:`ValueError` when two
    events resolve to the same UID.  Returns text with CRLF line endings.
    """
    dtstamp = _format_utc(_parse_timestamp(generated_at, "generated_at"))
    name = _clean_text(calendar_name, "calendar_name", required=True)

    events = [
        _normalize_public_event("meeting", index, event)
        for index, event in enumerate(_as_list(meetings, "meetings"))
    ]
    events += [
        _normalize_public_event("hearing", index, event)
        for index, event in enumerate(_as_list(hearings, "hearings"))
    ]
    for index, rule in enumerate(_as_list(rule_deadlines, "rule_deadlines")):
        deadline = _normalize_rule_deadline(index, rule)
        if deadline is not None:
            events.append(deadline)

    seen: set[str] = set()
    for event in events:
        if event["uid"] in seen:
            raise ValueError(f"duplicate event UID: {event['uid']}")
        seen.add(event["uid"])
    events.sort(key=lambda e: (e["start"], e["kind"], e["uid"]))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_text(name)}",
        "X-WR-TIMEZONE:UTC",
    ]
    for event in events:
        lines += _event_lines(event, dtstamp)
    lines.append("END:VCALENDAR")

    physical = [segment for line in lines for segment in fold_line(line)]
    return "\r\n".join(physical) + "\r\n"
