"""Public comment deadline alerts for rules and hearings.

Each tracked item is a mapping with:

- ``kind``: ``"rule"`` (a rulemaking comment period) or ``"hearing"``
  (a public hearing whose written-comment deadline is tracked);
- ``id`` and ``title``: non-empty strings;
- ``deadline``: the comment deadline as an ISO 8601 timestamp with a UTC
  offset (or a timezone-aware ``datetime``);
- ``comment_url``: the official HTTPS page where comments are submitted.

Alerts fire when the time remaining before a deadline crosses one of the
7-day, 3-day or 24-hour windows. With a ``previous_check_utc`` only windows
crossed since that check alert, so repeated runs do not re-announce the same
window; without it every open item already inside a window alerts once. The
clock is always an argument, so results are deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

__all__ = ["ALERT_WINDOWS", "compute_deadline_alerts"]

SECONDS_PER_DAY = 86_400

# Widest first; an item's alert names the narrowest window it has crossed.
ALERT_WINDOWS: tuple[tuple[str, int], ...] = (
    ("7d", 7 * SECONDS_PER_DAY),
    ("3d", 3 * SECONDS_PER_DAY),
    ("24h", SECONDS_PER_DAY),
)

_KINDS = frozenset({"rule", "hearing"})


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _https_url(value: Any, label: str) -> str:
    url = _text(value, label)
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        raise ValueError(f"{label}: must be an https:// URL")
    return url


def _parse_instant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = _text(value, label)
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_instant(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _normalize(item: Any) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise ValueError("item: must be an object")
    kind = _text(item.get("kind"), "kind").lower()
    if kind not in _KINDS:
        raise ValueError(f"kind: must be 'rule' or 'hearing', got {item.get('kind')!r}")
    return {
        "kind": kind,
        "id": _text(item.get("id"), "id"),
        "title": _text(item.get("title"), "title"),
        "deadline": _parse_instant(item.get("deadline"), "deadline"),
        "comment_url": _https_url(item.get("comment_url"), "comment_url"),
    }


def _windows_within(seconds_remaining: int) -> list[str]:
    return [name for name, limit in ALERT_WINDOWS if seconds_remaining <= limit]


def compute_deadline_alerts(
    items: Iterable[Mapping[str, Any]],
    now_utc: datetime | str,
    *,
    previous_check_utc: datetime | str | None = None,
) -> dict[str, Any]:
    """Return alerts for open items whose deadline crossed an alert window.

    An item with ``seconds_remaining`` ``r`` at ``now_utc`` is inside a window
    of ``limit`` seconds when ``0 <= r <= limit``. It crossed that window since
    ``previous_check_utc`` when it was outside it at the previous check. Each
    alert lists every window crossed (widest first) and names the narrowest
    as ``window``; ``days_remaining`` and ``hours_remaining`` are the whole
    days and leftover whole hours of ``seconds_remaining``. Alerts are sorted
    soonest first, then by kind and id. Identical repeated items collapse to
    one; repeated ids with conflicting content raise ``ValueError``.
    """
    if isinstance(items, (str, bytes, Mapping)):
        raise ValueError("items: must be an iterable of item objects")
    now = _parse_instant(now_utc, "now_utc")
    previous = None
    if previous_check_utc is not None:
        previous = _parse_instant(previous_check_utc, "previous_check_utc")
        if previous > now:
            raise ValueError("previous_check_utc: must not be after now_utc")

    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for item in items:
        normalized = _normalize(item)
        key = (normalized["kind"], normalized["id"])
        if key in unique and unique[key] != normalized:
            raise ValueError(f"conflicting items for {key[0]}:{key[1]}")
        unique[key] = normalized

    excluded = {"closed": 0, "outside_windows": 0, "already_alerted": 0}
    alerts = []
    for normalized in unique.values():
        deadline = normalized.pop("deadline")
        remaining = int((deadline - now).total_seconds())
        if remaining < 0:
            excluded["closed"] += 1
            continue
        crossed = _windows_within(remaining)
        if previous is not None:
            earlier = set(_windows_within(int((deadline - previous).total_seconds())))
            crossed = [name for name in crossed if name not in earlier]
        if not crossed:
            reason = "already_alerted" if _windows_within(remaining) else "outside_windows"
            excluded[reason] += 1
            continue
        days, leftover = divmod(remaining, SECONDS_PER_DAY)
        normalized.update(
            {
                "deadline_utc": _format_instant(deadline),
                "window": crossed[-1],
                "crossed_windows": crossed,
                "seconds_remaining": remaining,
                "days_remaining": days,
                "hours_remaining": leftover // 3_600,
            }
        )
        alerts.append(normalized)
    alerts.sort(key=lambda a: (a["seconds_remaining"], a["kind"], a["id"]))

    by_window = {name: 0 for name, _ in ALERT_WINDOWS}
    for alert in alerts:
        by_window[alert["window"]] += 1
    return {
        "now_utc": _format_instant(now),
        "previous_check_utc": None if previous is None else _format_instant(previous),
        "alert_count": len(alerts),
        "by_window": by_window,
        "excluded": excluded,
        "alerts": alerts,
    }
