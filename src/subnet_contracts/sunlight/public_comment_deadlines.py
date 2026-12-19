"""Open public-comment windows across hearings, rulemaking and the Federal Register.

Each :class:`CommentWindow` describes one comment period from one of three
sources:

- ``"municipal_hearing"``: written comments for a city or county hearing;
- ``"state_rulemaking"``: a state agency's proposed-rule comment period;
- ``"federal_register"``: a Federal Register notice open for comment.

:func:`evaluate_comment_deadlines` measures every window against an injected
UTC clock (``now_iso``), so results are deterministic. A window is
``"closed"`` once its deadline has passed (or is exactly now), ``"urgent"``
when it closes in under 72 hours, and ``"open"`` otherwise. Every evaluated
entry carries the official HTTPS submission URL so readers can act on it.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "SOURCES",
    "URGENT_THRESHOLD_SECONDS",
    "CommentWindow",
    "evaluate_comment_deadlines",
    "sort_urgent_deadlines",
]

SOURCES = frozenset({"municipal_hearing", "state_rulemaking", "federal_register"})

SECONDS_PER_HOUR = 3_600
SECONDS_PER_DAY = 86_400
URGENT_THRESHOLD_SECONDS = 72 * SECONDS_PER_HOUR


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _parse_utc(value: Any, label: str) -> datetime:
    text = _text(value, label)
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class CommentWindow:
    """One public-comment period and where to submit comments.

    ``closes_at`` is an ISO 8601 timestamp with a UTC offset; it is
    normalized to UTC (``...Z``). ``submission_url`` must be HTTPS.
    """

    window_id: str
    source: str
    title: str
    jurisdiction: str
    closes_at: str
    submission_url: str

    def __post_init__(self) -> None:
        source = _text(self.source, "source").lower()
        if source not in SOURCES:
            raise ValueError(f"source: must be one of {sorted(SOURCES)}, got {self.source!r}")
        url = _text(self.submission_url, "submission_url")
        if not url.lower().startswith("https://") or len(url) <= len("https://"):
            raise ValueError("submission_url: must be an https:// URL")
        object.__setattr__(self, "window_id", _text(self.window_id, "window_id"))
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "title", _text(self.title, "title"))
        object.__setattr__(self, "jurisdiction", _text(self.jurisdiction, "jurisdiction"))
        closes = _parse_utc(self.closes_at, "closes_at")
        object.__setattr__(self, "closes_at", _format_utc(closes))
        object.__setattr__(self, "submission_url", url)

    @property
    def closes_at_utc(self) -> datetime:
        return _parse_utc(self.closes_at, "closes_at")


def _status(seconds_remaining: int) -> str:
    if seconds_remaining <= 0:
        return "closed"
    if seconds_remaining < URGENT_THRESHOLD_SECONDS:
        return "urgent"
    return "open"


def evaluate_comment_deadlines(
    windows: Iterable[CommentWindow], *, now_iso: str
) -> list[dict[str, Any]]:
    """Return one evaluated entry per window, in input order.

    ``seconds_remaining`` is the exact whole-second gap to the deadline
    (negative once closed). ``days_remaining`` and ``hours_remaining`` split a
    positive gap into whole days and leftover whole hours, and
    ``total_hours_remaining`` is the gap in whole hours; all three are ``0``
    for closed windows. Duplicate ``(source, window_id)`` pairs raise
    ``ValueError``.
    """
    if isinstance(windows, (str, bytes, Mapping)):
        raise ValueError("windows: must be an iterable of CommentWindow")
    now = _parse_utc(now_iso, "now_iso")

    seen: set[tuple[str, str]] = set()
    evaluated = []
    for window in windows:
        if not isinstance(window, CommentWindow):
            raise ValueError("windows: every item must be a CommentWindow")
        key = (window.source, window.window_id)
        if key in seen:
            raise ValueError(f"duplicate window {window.source}:{window.window_id}")
        seen.add(key)

        remaining = int((window.closes_at_utc - now).total_seconds())
        open_seconds = max(remaining, 0)
        days, leftover = divmod(open_seconds, SECONDS_PER_DAY)
        evaluated.append(
            {
                "window_id": window.window_id,
                "source": window.source,
                "title": window.title,
                "jurisdiction": window.jurisdiction,
                "closes_at": window.closes_at,
                "submission_url": window.submission_url,
                "status": _status(remaining),
                "seconds_remaining": remaining,
                "days_remaining": days,
                "hours_remaining": leftover // SECONDS_PER_HOUR,
                "total_hours_remaining": open_seconds // SECONDS_PER_HOUR,
            }
        )
    return evaluated


def sort_urgent_deadlines(evaluated: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return only the urgent entries, soonest deadline first.

    Ties break by source then ``window_id`` so the order is stable across runs.
    """
    urgent = [dict(entry) for entry in evaluated if entry.get("status") == "urgent"]
    return sorted(
        urgent,
        key=lambda entry: (entry["seconds_remaining"], entry["source"], entry["window_id"]),
    )
