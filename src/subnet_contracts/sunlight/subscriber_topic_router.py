"""Route daily public-record diffs to resident subscribers as digests.

The public entry point is :func:`route_digests`.  It matches one day's
public-record diffs against resident jurisdiction and topic subscriptions and
returns one email/RSS digest per subscriber who has something new to read.
Only record metadata is inspected; no person is scored or named.

Inputs
------
``diffs`` is an iterable of mappings with ``diff_id``, ``record_id``,
``jurisdiction_id``, ``change_type`` (``"added"``, ``"amended"`` or
``"removed"``), ``published_on`` (ISO date string or :class:`datetime.date`),
``topics``, optional ``title`` and ``url``, and ``verified``.

``subscribers`` is an iterable of mappings with ``subscriber_id``,
``channel`` (``"email"`` or ``"rss"``), a non-empty ``jurisdiction_ids``,
and optional ``topics`` (empty or missing = every topic), ``muted_topics``
and ``active`` (default ``True``).  Topics are compared case-insensitively
with surrounding and repeated whitespace ignored.

``already_sent`` is an iterable of ``(subscriber_id, diff_id)`` pairs that
earlier digests delivered.

Zero-noise rules
----------------
A diff reaches a subscriber only when all of the following hold:

* its ``verified`` value is exactly ``True``;
* it was published on ``digest_date``;
* its jurisdiction is one of the subscriber's jurisdictions;
* it shares at least one topic with the subscriber (any topic when the
  subscriber has none) and none of its topics is muted;
* the pair was not in ``already_sent`` and the subscriber is active.

Diffs repeating a ``diff_id`` are collapsed to one, chosen by canonical JSON
ordering so the result never depends on input order.  Subscribers with no
matching diff receive no digest at all.

Output
------
A list of digests sorted by ``subscriber_id``; each has ``digest_id``
(SHA-256 of the subscriber id, date and item ids), ``subscriber_id``,
``channel``, ``digest_date`` (ISO date) and ``items``.  Each item has
``diff_id``, ``record_id``, ``jurisdiction_id``, ``change_type``, ``title``,
``url`` and ``matched_topics`` (sorted); items are sorted by
``(jurisdiction_id, record_id, diff_id)``.  Inputs are never mutated and the
wall clock is never read.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

__all__ = ["CHANGE_TYPES", "CHANNELS", "route_digests"]

CHANGE_TYPES = frozenset({"added", "amended", "removed"})
CHANNELS = frozenset({"email", "rss"})


def route_digests(
    diffs: Iterable[Mapping[str, Any]],
    subscribers: Iterable[Mapping[str, Any]],
    *,
    digest_date: date | str,
    already_sent: Iterable[tuple[str, str]] = (),
) -> list[dict[str, Any]]:
    """Build the per-subscriber digests for ``digest_date``.

    Raises :class:`ValueError` for an invalid ``digest_date``, a diff without
    an id or with an unknown ``change_type``, a duplicate subscriber id, or a
    malformed subscriber.
    """
    day = _parse_date(digest_date)
    if day is None:
        raise ValueError("digest_date must be a date or ISO-8601 date string")
    sent = {(str(subscriber_id), str(diff_id)) for subscriber_id, diff_id in already_sent}

    candidates = [
        _normalize_diff(record)
        for record in _dedupe_diffs(diffs)
        if record.get("verified") is True and _parse_date(record.get("published_on")) == day
    ]

    digests: list[dict[str, Any]] = []
    seen_subscribers: set[str] = set()
    for raw in subscribers:
        sub = _normalize_subscriber(raw)
        if sub["id"] in seen_subscribers:
            raise ValueError(f"duplicate subscriber_id: {sub['id']!r}")
        seen_subscribers.add(sub["id"])
        if not sub["active"]:
            continue

        items = []
        for diff in candidates:
            if (sub["id"], diff["diff_id"]) in sent:
                continue
            matched = _match(diff, sub)
            if matched is not None:
                item = {key: value for key, value in diff.items() if key != "topics"}
                items.append({**item, "matched_topics": matched})
        if not items:
            continue
        items.sort(key=lambda item: (item["jurisdiction_id"], item["record_id"], item["diff_id"]))
        digests.append(
            {
                "digest_id": _digest_id(sub["id"], day, [item["diff_id"] for item in items]),
                "subscriber_id": sub["id"],
                "channel": sub["channel"],
                "digest_date": day.isoformat(),
                "items": items,
            }
        )

    return sorted(digests, key=lambda digest: digest["subscriber_id"])


def _match(diff: Mapping[str, Any], sub: Mapping[str, Any]) -> list[str] | None:
    """Return the matched topics, or ``None`` when the diff is noise for ``sub``."""
    if diff["jurisdiction_id"] not in sub["jurisdictions"]:
        return None
    topics = diff["topics"]
    if topics & sub["muted"]:
        return None
    if not sub["topics"]:
        return sorted(topics)
    matched = sorted(topics & sub["topics"])
    return matched or None


def _normalize_diff(record: Mapping[str, Any]) -> dict[str, Any]:
    change_type = str(record.get("change_type") or "").strip().lower()
    if change_type not in CHANGE_TYPES:
        raise ValueError(f"unknown change_type for diff {record['diff_id']!r}: {change_type!r}")
    return {
        "diff_id": str(record["diff_id"]),
        "record_id": str(record.get("record_id") or ""),
        "jurisdiction_id": str(record.get("jurisdiction_id") or ""),
        "change_type": change_type,
        "title": str(record.get("title") or ""),
        "url": str(record.get("url") or ""),
        "topics": _topic_set(record.get("topics")),
    }


def _normalize_subscriber(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("subscriber must be a mapping")
    sub_id = raw.get("subscriber_id")
    if sub_id is None or str(sub_id) == "":
        raise ValueError("subscriber requires a subscriber_id")
    channel = str(raw.get("channel") or "").strip().lower()
    if channel not in CHANNELS:
        raise ValueError(f"subscriber {sub_id!r} has unknown channel {channel!r}")
    jurisdictions = {item.strip() for item in _string_list(raw.get("jurisdiction_ids")) if item.strip()}
    if not jurisdictions:
        raise ValueError(f"subscriber {sub_id!r} requires at least one jurisdiction_id")
    active = raw.get("active", True)
    if not isinstance(active, bool):
        raise ValueError(f"subscriber {sub_id!r} active flag must be a boolean")
    return {
        "id": str(sub_id),
        "channel": channel,
        "jurisdictions": jurisdictions,
        "topics": _topic_set(raw.get("topics")),
        "muted": _topic_set(raw.get("muted_topics")),
        "active": active,
    }


def _dedupe_diffs(records: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Collapse diffs sharing a ``diff_id`` to the canonically smallest one."""
    chosen: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            raise ValueError("diff must be a mapping with diff_id")
        diff_id = record.get("diff_id")
        if diff_id is None or str(diff_id) == "":
            raise ValueError("diff requires diff_id")
        canonical = json.dumps(record, sort_keys=True, default=str)
        key = str(diff_id)
        if key not in chosen or canonical < chosen[key][0]:
            chosen[key] = (canonical, record)
    return [chosen[key][1] for key in sorted(chosen)]


def _topic_set(value: Any) -> set[str]:
    topics = (" ".join(topic.lower().split()) for topic in _string_list(value))
    return {topic for topic in topics if topic}


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def _digest_id(subscriber_id: str, day: date, diff_ids: list[str]) -> str:
    payload = json.dumps([subscriber_id, day.isoformat(), diff_ids], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None
