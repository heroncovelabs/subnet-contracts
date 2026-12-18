"""Neutral plain-English explanations of agenda changes (Sunlight on Government).

The public entry point is :func:`explain_agenda_change`.  It turns one
structured change record into a short, strictly factual English summary.  The
summary only restates values present in the record (identifiers, titles, file
digests, timestamps and measured durations); it never guesses at reasons,
intent or consequences and contains no evaluative language about the body or
its members.

A change record is a mapping with a ``change_type`` and type-specific fields:

* ``"added"`` / ``"removed"``: ``item_id`` (required), optional ``title`` and
  ``meeting_id``;
* ``"exhibit_replaced"``: ``item_id``, ``exhibit_name``, ``previous_sha256``
  and ``current_sha256`` (64 hexadecimal characters each), optional
  ``meeting_id``;
* ``"notice_lead_time"``: ``published_at`` and ``meeting_start`` (timezone-aware
  ISO-8601 strings or datetimes), optional ``minimum_hours`` (default 24) and
  ``meeting_id``.  Measurement is delegated to
  :func:`subnet_contracts.sunlight.notice_lead_time.evaluate_notice_lead_time`.

The result is a JSON-compatible dict with ``change_type``, ``item_id``,
``meeting_id``, ``summary`` and a ``facts`` mapping holding the normalized
values the summary was built from.  Only the Python standard library is used
and output is deterministic.
"""

from __future__ import annotations

import math
import string
from collections.abc import Mapping
from typing import Any

from subnet_contracts.sunlight.notice_lead_time import evaluate_notice_lead_time

__all__ = ["CHANGE_TYPES", "explain_agenda_change"]

CHANGE_ADDED = "added"
CHANGE_REMOVED = "removed"
CHANGE_EXHIBIT_REPLACED = "exhibit_replaced"
CHANGE_NOTICE_LEAD_TIME = "notice_lead_time"
CHANGE_TYPES = (
    CHANGE_ADDED,
    CHANGE_REMOVED,
    CHANGE_EXHIBIT_REPLACED,
    CHANGE_NOTICE_LEAD_TIME,
)

_SHA256_LENGTH = 64


def _require(change_item: Mapping[str, Any], field: str) -> Any:
    if change_item.get(field) is None:
        raise ValueError(f"{field} is required for change_type {change_item['change_type']!r}")
    return change_item[field]


def _identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _optional_identifier(change_item: Mapping[str, Any], field: str) -> str | None:
    value = change_item.get(field)
    return None if value is None else _identifier(value, field)


def _optional_text(change_item: Mapping[str, Any], field: str) -> str | None:
    value = change_item.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = " ".join(value.split())
    return text or None


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a hexadecimal string")
    digest = value.strip().lower()
    if len(digest) != _SHA256_LENGTH or any(char not in string.hexdigits for char in digest):
        raise ValueError(f"{field} must be a 64-character hexadecimal SHA-256 digest")
    return digest


def _item_phrase(item_id: str, title: str | None) -> str:
    phrase = f"Agenda item {item_id}"
    return f'{phrase} ("{title}")' if title else phrase


def _meeting_suffix(meeting_id: str | None) -> str:
    return f" for meeting {meeting_id}" if meeting_id else ""


def _plural(count: int, unit: str) -> str:
    return f"{count} {unit}" if count == 1 else f"{count} {unit}s"


def _format_duration(hours: float) -> str:
    """Render a non-negative duration in whole hours and minutes, rounded down."""
    total_minutes = math.floor(round(hours * 60, 6))
    if total_minutes == 0:
        return "less than 1 minute" if hours > 0 else "0 minutes"
    whole_hours, minutes = divmod(total_minutes, 60)
    parts = []
    if whole_hours:
        parts.append(_plural(whole_hours, "hour"))
    if minutes:
        parts.append(_plural(minutes, "minute"))
    return " ".join(parts)


def _explain_listing(change_item: Mapping[str, Any], change_type: str) -> dict[str, Any]:
    item_id = _identifier(_require(change_item, "item_id"), "item_id")
    title = _optional_text(change_item, "title")
    meeting_id = _optional_identifier(change_item, "meeting_id")
    verb = "added to" if change_type == CHANGE_ADDED else "removed from"
    summary = f"{_item_phrase(item_id, title)} was {verb} the agenda{_meeting_suffix(meeting_id)}."
    return {
        "change_type": change_type,
        "item_id": item_id,
        "meeting_id": meeting_id,
        "summary": summary,
        "facts": {"title": title},
    }


def _explain_exhibit(change_item: Mapping[str, Any]) -> dict[str, Any]:
    item_id = _identifier(_require(change_item, "item_id"), "item_id")
    exhibit_name = _optional_text(change_item, "exhibit_name")
    if exhibit_name is None:
        raise ValueError(f"exhibit_name is required for change_type {CHANGE_EXHIBIT_REPLACED!r}")
    meeting_id = _optional_identifier(change_item, "meeting_id")
    previous = _sha256(_require(change_item, "previous_sha256"), "previous_sha256")
    current = _sha256(_require(change_item, "current_sha256"), "current_sha256")
    if previous == current:
        raise ValueError("previous_sha256 and current_sha256 are identical; no replacement is recorded")
    summary = (
        f'The exhibit "{exhibit_name}" on agenda item {item_id}{_meeting_suffix(meeting_id)} '
        f"was replaced with a file of different content. "
        f"Previous SHA-256: {previous}. Current SHA-256: {current}."
    )
    return {
        "change_type": CHANGE_EXHIBIT_REPLACED,
        "item_id": item_id,
        "meeting_id": meeting_id,
        "summary": summary,
        "facts": {
            "exhibit_name": exhibit_name,
            "previous_sha256": previous,
            "current_sha256": current,
        },
    }


def _explain_notice(change_item: Mapping[str, Any]) -> dict[str, Any]:
    meeting_id = _optional_identifier(change_item, "meeting_id")
    minimum_hours = change_item.get("minimum_hours", 24)
    result = evaluate_notice_lead_time(
        _require(change_item, "published_at"),
        _require(change_item, "meeting_start"),
        minimum_hours=minimum_hours,
        meeting_id=meeting_id,
    )
    status = result["status"]
    lead = result["lead_time_hours"]
    minimum = _format_duration(result["minimum_hours"])
    subject = f"The agenda{_meeting_suffix(meeting_id)}"
    if status == "post_hoc":
        timing = f"{_format_duration(-lead)} after"
        finding = (
            f"The minimum notice period is {minimum}; "
            "the agenda was not published before the meeting start."
        )
    else:
        timing = f"{_format_duration(lead)} before"
        if status == "met":
            finding = f"The minimum notice period is {minimum}; the recorded lead time meets it."
        else:
            shortfall = _format_duration(result["shortfall_hours"])
            finding = (
                f"The minimum notice period is {minimum}; "
                f"the recorded lead time is {shortfall} shorter than the minimum."
            )
    summary = (
        f"{subject} was published at {result['published_at']}, {timing} "
        f"the scheduled meeting start at {result['meeting_start']}. {finding}"
    )
    return {
        "change_type": CHANGE_NOTICE_LEAD_TIME,
        "item_id": None,
        "meeting_id": meeting_id,
        "summary": summary,
        "facts": {
            "published_at": result["published_at"],
            "meeting_start": result["meeting_start"],
            "minimum_hours": result["minimum_hours"],
            "lead_time_hours": lead,
            "shortfall_hours": result["shortfall_hours"],
            "status": status,
        },
    }


def explain_agenda_change(change_item: Mapping[str, Any]) -> dict[str, Any]:
    """Return a neutral, factual plain-English explanation of one agenda change.

    Raises ``TypeError`` for a non-mapping record or wrongly typed fields and
    ``ValueError`` for an unknown ``change_type`` or missing/invalid values.
    """
    if not isinstance(change_item, Mapping):
        raise TypeError("change_item must be a mapping")
    change_type = change_item.get("change_type")
    if change_type not in CHANGE_TYPES:
        raise ValueError(f"change_type must be one of {', '.join(CHANGE_TYPES)}; got {change_type!r}")
    if change_type == CHANGE_EXHIBIT_REPLACED:
        return _explain_exhibit(change_item)
    if change_type == CHANGE_NOTICE_LEAD_TIME:
        return _explain_notice(change_item)
    return _explain_listing(change_item, change_type)
