"""Bounded TTL deduplication store for webhook event IDs.

Gateway webhooks are delivered at least once: a delivery that times out or
receives a non-2xx response is retried with the same event ID. Clients feed
every incoming event ID through :meth:`WebhookEventDedupCache.record` and only
process the event when it returns ``True``, turning at-least-once delivery
into exactly-once processing within the retention window.

Each recorded ID is remembered for ``ttl_s`` seconds from its first delivery;
duplicates do not extend that window. The store holds at most ``max_entries``
IDs: expired IDs are purged first and, if the store is still full, the oldest
ID is evicted. Time is always passed in explicitly as integer seconds and must
never move backwards, which keeps the store deterministic and testable.
Programming errors (wrong argument types, empty IDs, non-positive limits,
time going backwards) raise ``TypeError`` or ``ValueError``.
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Any

__all__ = ["MAX_EVENT_ID_LENGTH", "WebhookEventDedupCache"]

MAX_EVENT_ID_LENGTH = 256


def _require_int(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _require_event_id(event_id: Any) -> str:
    if not isinstance(event_id, str):
        raise TypeError("event_id must be a str")
    if not event_id.strip():
        raise ValueError("event_id must not be empty")
    if len(event_id) > MAX_EVENT_ID_LENGTH:
        raise ValueError(f"event_id must be at most {MAX_EVENT_ID_LENGTH} characters")
    return event_id


class WebhookEventDedupCache:
    """Remember recently seen webhook event IDs for a bounded time and size."""

    def __init__(self, *, ttl_s: int, max_entries: int) -> None:
        self._ttl_s = _require_int("ttl_s", ttl_s, minimum=1)
        self._max_entries = _require_int("max_entries", max_entries, minimum=1)
        # event_id -> expiry second. With a fixed TTL and non-decreasing time,
        # insertion order is also expiry order, so the oldest entry is first.
        self._expiry: OrderedDict[str, int] = OrderedDict()
        self._now_s: int | None = None

    @property
    def ttl_s(self) -> int:
        return self._ttl_s

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def __len__(self) -> int:
        return len(self._expiry)

    def _advance(self, now_s: Any) -> int:
        now_s = _require_int("now_s", now_s, minimum=0)
        if self._now_s is not None and now_s < self._now_s:
            raise ValueError(f"now_s must not move backwards (last seen {self._now_s})")
        self._now_s = now_s
        return now_s

    def _purge(self, now_s: int) -> int:
        purged = 0
        while self._expiry:
            event_id, expires_at = next(iter(self._expiry.items()))
            if expires_at > now_s:
                break
            del self._expiry[event_id]
            purged += 1
        return purged

    def purge_expired(self, *, now_s: int) -> int:
        """Drop every ID whose retention window has ended; return how many."""
        return self._purge(self._advance(now_s))

    def seen(self, event_id: str, *, now_s: int) -> bool:
        """Return whether ``event_id`` is currently remembered, without recording it."""
        event_id = _require_event_id(event_id)
        self._purge(self._advance(now_s))
        return event_id in self._expiry

    def record(self, event_id: str, *, now_s: int) -> bool:
        """Record a delivery of ``event_id``.

        Returns ``True`` the first time an ID is seen within its retention
        window (the caller should process the event) and ``False`` for a
        duplicate delivery (the caller should acknowledge and skip it).
        """
        event_id = _require_event_id(event_id)
        now_s = self._advance(now_s)
        self._purge(now_s)
        if event_id in self._expiry:
            return False
        if len(self._expiry) >= self._max_entries:
            self._expiry.popitem(last=False)
        self._expiry[event_id] = now_s + self._ttl_s
        return True

    def release(self, event_id: str) -> bool:
        """Forget ``event_id`` so a retried delivery is processed again.

        Call this when processing a recorded event failed. Returns whether the
        ID was present.
        """
        event_id = _require_event_id(event_id)
        return self._expiry.pop(event_id, None) is not None
