"""Deterministic change badges between consecutive meeting postings.

The public entry points are :func:`compare_postings` and
:func:`badges_for_postings`.  They compare two (or a sequence of) postings of
the same public meeting and emit short, factual badges describing what
changed.  Badges state only recorded facts; they carry no commentary or
judgement about the body or its members.

Postings
--------
A posting is a mapping with:

* ``posted_at`` -- when this version of the notice/agenda was published;
* ``meeting_start`` -- the scheduled meeting start;
* ``location`` -- optional free-text location (``None`` when not stated);
* ``items`` -- optional sequence of agenda item mappings, each with a unique
  non-empty string ``item_id`` and an optional ``title``.

Timestamps may be timezone-aware :class:`datetime.datetime` values or ISO-8601
strings with an explicit UTC offset (a trailing ``Z`` is accepted).  Naive
values are rejected.  Timestamps are reported as ``YYYY-MM-DDTHH:MM:SSZ``
strings in UTC.

Badges
------
Each badge is a dictionary with a ``kind`` and a factual ``label``:

* ``"rescheduled_time"`` -- the meeting start instant changed;
* ``"rescheduled_location"`` -- the location text changed (whitespace is
  collapsed before comparing; case is significant);
* ``"item_added"`` -- an agenda item appears that was not in the previous
  posting, with ``hours_before_meeting`` measured from the current posting's
  ``posted_at`` to its ``meeting_start`` (negative when posted afterwards),
  rounded to two decimals;
* ``"item_removed"`` -- an agenda item from the previous posting is gone.

Badges are ordered: time, location, added items (current posting order),
removed items (previous posting order).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

__all__ = ["badges_for_postings", "compare_postings"]

KIND_TIME = "rescheduled_time"
KIND_LOCATION = "rescheduled_location"
KIND_ITEM_ADDED = "item_added"
KIND_ITEM_REMOVED = "item_removed"

_NOT_STATED = "(not stated)"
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


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _normalize_location(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string or None")
    collapsed = " ".join(value.split())
    return collapsed or None


def _hours_between(start: datetime, end: datetime) -> float:
    delta = end - start
    micro = (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds
    return round(micro / _MICROSECONDS_PER_HOUR, 2)


def _parse_items(value: Any, field: str) -> dict[str, str | None]:
    if value is None:
        return {}
    if isinstance(value, (Mapping, str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be a sequence of mappings")
    items: dict[str, str | None] = {}
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise TypeError(f"{field}[{index}] must be a mapping")
        item_id = item.get("item_id")
        if not isinstance(item_id, str) or not item_id.strip():
            raise ValueError(f"{field}[{index}] must have a non-empty string item_id")
        item_id = item_id.strip()
        if item_id in items:
            raise ValueError(f"{field} has duplicate item_id {item_id!r}")
        title = item.get("title")
        if title is not None and not isinstance(title, str):
            raise TypeError(f"{field}[{index}].title must be a string or None")
        items[item_id] = (" ".join(title.split()) or None) if title is not None else None
    return items


def _parse_posting(posting: Any, name: str) -> dict[str, Any]:
    if not isinstance(posting, Mapping):
        raise TypeError(f"{name} must be a mapping")
    for key in ("posted_at", "meeting_start"):
        if key not in posting:
            raise ValueError(f"{name} is missing {key!r}")
    return {
        "posted_at": _parse_timestamp(posting["posted_at"], f"{name}.posted_at"),
        "meeting_start": _parse_timestamp(posting["meeting_start"], f"{name}.meeting_start"),
        "location": _normalize_location(posting.get("location"), f"{name}.location"),
        "items": _parse_items(posting.get("items"), f"{name}.items"),
    }


def _item_name(item_id: str, title: str | None) -> str:
    return f"{item_id} {title}" if title else item_id


def _compare_parsed(previous: dict[str, Any], current: dict[str, Any]) -> list[dict[str, Any]]:
    if current["posted_at"] < previous["posted_at"]:
        raise ValueError("current posting must not be posted before the previous posting")

    badges: list[dict[str, Any]] = []

    if previous["meeting_start"] != current["meeting_start"]:
        before = _format_utc(previous["meeting_start"])
        after = _format_utc(current["meeting_start"])
        badges.append(
            {
                "kind": KIND_TIME,
                "previous": before,
                "current": after,
                "label": f"Time changed: {before} -> {after}",
            }
        )

    if previous["location"] != current["location"]:
        badges.append(
            {
                "kind": KIND_LOCATION,
                "previous": previous["location"],
                "current": current["location"],
                "label": (
                    f"Location changed: {previous['location'] or _NOT_STATED}"
                    f" -> {current['location'] or _NOT_STATED}"
                ),
            }
        )

    old_items = previous["items"]
    new_items = current["items"]
    hours = _hours_between(current["posted_at"], current["meeting_start"])
    for item_id, title in new_items.items():
        if item_id not in old_items:
            badges.append(
                {
                    "kind": KIND_ITEM_ADDED,
                    "item_id": item_id,
                    "title": title,
                    "posted_at": _format_utc(current["posted_at"]),
                    "hours_before_meeting": hours,
                    "label": f"Item added {hours:.2f} hours before meeting: {_item_name(item_id, title)}",
                }
            )
    for item_id, title in old_items.items():
        if item_id not in new_items:
            badges.append(
                {
                    "kind": KIND_ITEM_REMOVED,
                    "item_id": item_id,
                    "title": title,
                    "label": f"Item removed: {_item_name(item_id, title)}",
                }
            )
    return badges


def compare_postings(previous: Mapping[str, Any], current: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the change badges between two consecutive postings.

    Raises :class:`ValueError` when ``current`` was posted before ``previous``
    or a posting is malformed, and :class:`TypeError` for wrongly typed input.
    """
    return _compare_parsed(_parse_posting(previous, "previous"), _parse_posting(current, "current"))


def badges_for_postings(postings: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Compare each consecutive pair of postings in order.

    Returns one entry per pair with ``from_index``, ``to_index``, the current
    posting's normalized ``posted_at`` and its ``badges`` (possibly empty).
    Fewer than two postings yield an empty list.
    """
    if isinstance(postings, (Mapping, str, bytes, bytearray)):
        raise TypeError("postings must be an iterable of mappings")
    parsed = [_parse_posting(posting, f"postings[{index}]") for index, posting in enumerate(postings)]
    return [
        {
            "from_index": index - 1,
            "to_index": index,
            "posted_at": _format_utc(parsed[index]["posted_at"]),
            "badges": _compare_parsed(parsed[index - 1], parsed[index]),
        }
        for index in range(1, len(parsed))
    ]
