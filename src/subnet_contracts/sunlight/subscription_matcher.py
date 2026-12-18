"""Deterministic matching of civic alerts against user alert subscriptions.

The public entry point is :func:`match_subscriptions`.  It matches verified
civic diff events and RuleClock deadlines (public record changes and their
comment/filing deadlines) against alert subscriptions and returns the alerts
to deliver now and the alerts deferred by quiet hours.  Only record metadata
is inspected; no person is scored or named.

Inputs
------
``events`` is an iterable of mappings with ``event_id``, ``jurisdiction_id``,
``tier``, optional ``title``, ``summary`` and ``topics``, and ``verified``.
Only entries whose ``verified`` value is exactly ``True`` are matched.

``deadlines`` is an iterable of mappings with ``deadline_id``,
``jurisdiction_id``, ``tier``, ``due_at`` (ISO-8601 string or datetime),
and optional ``title``, ``summary`` and ``topics``.  A deadline matches only
when ``now_utc <= due_at <= now_utc + deadline_window_hours``; deadlines with
an unparseable ``due_at`` are ignored.

``subscriptions`` is an iterable of mappings with ``subscription_id`` and
optional filters:

* ``jurisdiction_ids``: allowed jurisdictions (empty or missing = any);
* ``tiers``: allowed tiers, compared case-insensitively (empty = any);
* ``keywords``: topic keywords or phrases matched case-insensitively on whole
  words against ``title``, ``summary`` and ``topics`` (empty = any; at least
  one keyword must match otherwise);
* ``deadline_window_hours``: non-negative number, default ``72``;
* ``quiet_hours``: ``{"start_hour": int, "end_hour": int}`` in UTC.  The
  window is ``[start_hour, end_hour)`` and may wrap past midnight; equal hours
  disable it.

Deduplication and deferral
--------------------------
Records repeating the same id are collapsed to one, chosen by canonical JSON
ordering so the result never depends on input order; repeated subscription
ids are rejected.  Each alert is identified by a ``dedup_key`` (SHA-256 of
``subscription_id``, kind and source id), so one subscription receives at most
one alert per source record.

When ``now_utc`` falls inside a subscription's quiet hours, alerts are
deferred to the end of the quiet window, except deadline alerts falling due
before that time, which are delivered immediately.

Output
------
``{"deliver": [...], "deferred": [...]}``; each alert has ``dedup_key``,
``subscription_id``, ``kind`` (``"event"`` or ``"deadline"``), ``source_id``,
``jurisdiction_id``, ``tier``, ``matched_keywords`` (sorted) and
``deliver_at`` (ISO-8601 UTC).  Both lists are sorted by
``(subscription_id, kind, source_id)``.  Inputs are never mutated and the wall
clock is never read.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

__all__ = ["match_subscriptions"]

DEFAULT_DEADLINE_WINDOW_HOURS = 72
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def match_subscriptions(
    events: Iterable[Mapping[str, Any]],
    deadlines: Iterable[Mapping[str, Any]],
    subscriptions: Iterable[Mapping[str, Any]],
    *,
    now_utc: datetime | str,
) -> dict[str, list[dict[str, Any]]]:
    """Match civic events and deadlines against subscriptions.

    Raises :class:`ValueError` for an invalid ``now_utc``, a record without an
    id, a duplicate subscription id, or a malformed subscription filter.
    """
    now = _parse_time(now_utc)
    if now is None:
        raise ValueError("now_utc must be a datetime or ISO-8601 string")

    candidates = [
        ("event", record)
        for record in _dedupe(events, "event_id")
        if record.get("verified") is True
    ]
    for record in _dedupe(deadlines, "deadline_id"):
        due = _parse_time(record.get("due_at"))
        if due is not None and due >= now:
            candidates.append(("deadline", record))

    deliver: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    seen_subscriptions: set[str] = set()
    for raw in subscriptions:
        sub = _normalize_subscription(raw)
        if sub["id"] in seen_subscriptions:
            raise ValueError(f"duplicate subscription_id: {sub['id']!r}")
        seen_subscriptions.add(sub["id"])
        quiet_end = _quiet_end(now, sub["quiet_hours"])

        for kind, record in candidates:
            matched = _match(kind, record, sub, now)
            if matched is None:
                continue
            deliver_at = now
            if quiet_end is not None:
                due = _parse_time(record.get("due_at")) if kind == "deadline" else None
                if due is None or due >= quiet_end:
                    deliver_at = quiet_end
            source_id = str(record[f"{kind}_id"])
            alert = {
                "dedup_key": _dedup_key(sub["id"], kind, source_id),
                "subscription_id": sub["id"],
                "kind": kind,
                "source_id": source_id,
                "jurisdiction_id": str(record.get("jurisdiction_id")),
                "tier": _tier(record),
                "matched_keywords": matched,
                "deliver_at": deliver_at.isoformat().replace("+00:00", "Z"),
            }
            (deliver if deliver_at == now else deferred).append(alert)

    return {"deliver": sorted(deliver, key=_alert_order), "deferred": sorted(deferred, key=_alert_order)}


def _alert_order(alert: Mapping[str, Any]) -> tuple[str, str, str]:
    return (alert["subscription_id"], alert["kind"], alert["source_id"])


def _match(
    kind: str, record: Mapping[str, Any], sub: dict[str, Any], now: datetime
) -> list[str] | None:
    """Return matched keywords, or ``None`` when the record does not match."""
    if sub["jurisdictions"] and str(record.get("jurisdiction_id")) not in sub["jurisdictions"]:
        return None
    if sub["tiers"] and _tier(record) not in sub["tiers"]:
        return None
    if kind == "deadline":
        due = _parse_time(record.get("due_at"))
        if due is None or due - now > timedelta(hours=sub["window_hours"]):
            return None
    if not sub["keywords"]:
        return []
    text = f" {_record_text(record)} "
    matched = sorted(keyword for keyword in sub["keywords"] if f" {keyword} " in text)
    return matched or None


def _normalize_subscription(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("subscription must be a mapping")
    sub_id = raw.get("subscription_id")
    if sub_id is None or str(sub_id) == "":
        raise ValueError("subscription requires a subscription_id")

    window = raw.get("deadline_window_hours", DEFAULT_DEADLINE_WINDOW_HOURS)
    if isinstance(window, bool) or not isinstance(window, (int, float)) or not window >= 0:
        raise ValueError("deadline_window_hours must be a non-negative number")

    keywords = set()
    for keyword in _string_list(raw.get("keywords")):
        tokens = " ".join(_TOKEN_RE.findall(keyword.lower()))
        if tokens:
            keywords.add(tokens)

    return {
        "id": str(sub_id),
        "jurisdictions": set(_string_list(raw.get("jurisdiction_ids"))),
        "tiers": {tier.strip().lower() for tier in _string_list(raw.get("tiers"))},
        "keywords": keywords,
        "window_hours": window,
        "quiet_hours": _quiet_hours(raw.get("quiet_hours")),
    }


def _quiet_hours(value: Any) -> tuple[int, int] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("quiet_hours must be a mapping")
    hours = []
    for field in ("start_hour", "end_hour"):
        hour = value.get(field)
        if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23:
            raise ValueError(f"quiet_hours.{field} must be an integer in 0..23")
        hours.append(hour)
    start, end = hours
    return None if start == end else (start, end)


def _quiet_end(now: datetime, quiet: tuple[int, int] | None) -> datetime | None:
    """Return when the quiet window containing ``now`` ends, or ``None``."""
    if quiet is None:
        return None
    start, end = quiet
    hour = now.hour
    inside = start <= hour < end if start < end else hour >= start or hour < end
    if not inside:
        return None
    end_time = now.replace(hour=end, minute=0, second=0, microsecond=0)
    if end_time <= now:
        end_time += timedelta(days=1)
    return end_time


def _dedupe(records: Iterable[Mapping[str, Any]], id_field: str) -> list[Mapping[str, Any]]:
    """Collapse records sharing an id to the canonically smallest record."""
    chosen: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            raise ValueError(f"record must be a mapping with {id_field}")
        record_id = record.get(id_field)
        if record_id is None or str(record_id) == "":
            raise ValueError(f"record requires {id_field}")
        canonical = json.dumps(record, sort_keys=True, default=str)
        key = str(record_id)
        if key not in chosen or canonical < chosen[key][0]:
            chosen[key] = (canonical, record)
    return [chosen[key][1] for key in sorted(chosen)]


def _record_text(record: Mapping[str, Any]) -> str:
    parts = [str(record.get("title") or ""), str(record.get("summary") or "")]
    parts.extend(_string_list(record.get("topics")))
    # Separate fields with "|" so a phrase never matches across two fields.
    return " | ".join(" ".join(_TOKEN_RE.findall(part.lower())) for part in parts)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def _tier(record: Mapping[str, Any]) -> str:
    return str(record.get("tier") or "").strip().lower()


def _dedup_key(subscription_id: str, kind: str, source_id: str) -> str:
    payload = json.dumps([subscription_id, kind, source_id], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
