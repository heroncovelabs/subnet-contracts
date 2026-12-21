"""Concise plain-text and HTML alerts for material civic changes.

Each change is a mapping with a ``kind`` and the fields that kind needs:

- ``"agenda_posted"``: ``meeting_at`` (when the meeting is held);
- ``"hearing_rescheduled"``: ``previous_at`` and ``new_at``, which must differ;
- ``"comment_deadline"``: ``deadline`` (when written comments close);
- ``"vote_recorded"``: ``result`` plus non-negative integer ``yes`` and
  ``no`` counts, an optional ``abstain`` count and an optional ``voted_at``
  (defaults to ``now_utc``).

Every change also needs non-empty ``id``, ``body`` (the deciding body, e.g.
``"City Council"``) and ``title`` strings, and a ``source_url``: the official
``https://`` page the alert cites. The link is reproduced exactly as given so
readers land on the precise source document. Timestamps are ISO 8601 strings
with a UTC offset (or timezone-aware ``datetime`` objects) and are rendered
in UTC. The clock is always an argument, so output is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from html import escape
from typing import Any

__all__ = [
    "ALERT_KINDS",
    "DEFAULT_DEADLINE_WINDOW_S",
    "build_material_change_alerts",
    "render_alert",
]

SECONDS_PER_DAY = 86_400
DEFAULT_DEADLINE_WINDOW_S = 7 * SECONDS_PER_DAY

# Kind -> alert headline; ordering here is also the tie-break sort order.
ALERT_KINDS: dict[str, str] = {
    "agenda_posted": "New agenda posted",
    "hearing_rescheduled": "Hearing rescheduled",
    "comment_deadline": "Comment deadline approaching",
    "vote_recorded": "Vote recorded",
}
_KIND_ORDER = {kind: index for index, kind in enumerate(ALERT_KINDS)}


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _https_url(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    url = value.strip()
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        raise ValueError(f"{label}: must be an https:// URL")
    if any(ch.isspace() for ch in url):
        raise ValueError(f"{label}: must not contain whitespace")
    return url


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: must be a non-negative integer")
    return value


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
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _format_remaining(seconds: int) -> str:
    days, leftover = divmod(seconds, SECONDS_PER_DAY)
    hours = leftover // 3_600
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {(leftover % 3_600) // 60}m"


def _details(change: Mapping[str, Any], kind: str, now: datetime) -> tuple[datetime, list[str]]:
    """Return the instant the alert sorts by and its detail lines."""
    if kind == "agenda_posted":
        meeting = _parse_instant(change.get("meeting_at"), "meeting_at")
        return meeting, [f"Meeting: {_format_instant(meeting)}"]
    if kind == "hearing_rescheduled":
        previous = _parse_instant(change.get("previous_at"), "previous_at")
        new = _parse_instant(change.get("new_at"), "new_at")
        if previous == new:
            raise ValueError("new_at: must differ from previous_at")
        return new, [f"Was: {_format_instant(previous)}", f"Now: {_format_instant(new)}"]
    if kind == "comment_deadline":
        deadline = _parse_instant(change.get("deadline"), "deadline")
        remaining = int((deadline - now).total_seconds())
        if remaining < 0:
            raise ValueError("deadline: comment period has already closed")
        return deadline, [
            f"Comments close: {_format_instant(deadline)}",
            f"Time remaining: {_format_remaining(remaining)}",
        ]
    result = _text(change.get("result"), "result")
    tally = f"{_count(change.get('yes'), 'yes')}-{_count(change.get('no'), 'no')}"
    if change.get("abstain") is not None:
        tally += f"-{_count(change.get('abstain'), 'abstain')}"
    voted = _parse_instant(change.get("voted_at"), "voted_at") if "voted_at" in change else now
    return voted, [f"Result: {result} ({tally})"]


def render_alert(change: Mapping[str, Any], now_utc: datetime | str) -> dict[str, Any]:
    """Render one change as ``subject``, ``text`` and ``html`` alert bodies.

    Raises ``ValueError`` for unknown kinds, missing or malformed fields, a
    reschedule to the same time, or a comment deadline already past.
    """
    if not isinstance(change, Mapping):
        raise ValueError("change: must be an object")
    now = _parse_instant(now_utc, "now_utc")
    kind = _text(change.get("kind"), "kind").lower()
    if kind not in ALERT_KINDS:
        raise ValueError(f"kind: must be one of {sorted(ALERT_KINDS)}, got {change.get('kind')!r}")
    change_id = _text(change.get("id"), "id")
    body = _text(change.get("body"), "body")
    title = _text(change.get("title"), "title")
    source_url = _https_url(change.get("source_url"), "source_url")
    when, lines = _details(change, kind, now)

    subject = f"{ALERT_KINDS[kind]}: {body} — {title}"
    text = "\n".join([subject, *lines, f"Source: {source_url}"]) + "\n"
    items = "".join(f"<li>{escape(line)}</li>" for line in lines)
    html = (
        f'<div class="material-change-alert" data-kind="{kind}">'
        f"<h3>{escape(ALERT_KINDS[kind])}: {escape(body)} &mdash; {escape(title)}</h3>"
        f"<ul>{items}</ul>"
        f'<p>Source: <a href="{escape(source_url, quote=True)}">{escape(source_url)}</a></p>'
        "</div>"
    )
    return {
        "kind": kind,
        "id": change_id,
        "when_utc": when.isoformat().replace("+00:00", "Z"),
        "source_url": source_url,
        "subject": subject,
        "text": text,
        "html": html,
    }


def build_material_change_alerts(
    changes: Iterable[Mapping[str, Any]],
    now_utc: datetime | str,
    *,
    deadline_window_s: int = DEFAULT_DEADLINE_WINDOW_S,
) -> list[dict[str, Any]]:
    """Return rendered alerts for every material change, soonest first.

    Comment deadlines alert only while open and within ``deadline_window_s``
    seconds of ``now_utc``; others are skipped. Alerts sort by ``when_utc``,
    then kind, then id. Identical repeated changes collapse to one; repeated
    ``(kind, id)`` pairs with conflicting content raise ``ValueError``.
    """
    if isinstance(changes, (str, bytes, Mapping)):
        raise ValueError("changes: must be an iterable of change objects")
    if isinstance(deadline_window_s, bool) or not isinstance(deadline_window_s, int) or deadline_window_s < 0:
        raise ValueError("deadline_window_s: must be a non-negative integer")
    now = _parse_instant(now_utc, "now_utc")

    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for change in changes:
        if not isinstance(change, Mapping):
            raise ValueError("change: must be an object")
        if _text(change.get("kind"), "kind").lower() == "comment_deadline":
            deadline = _parse_instant(change.get("deadline"), "deadline")
            remaining = (deadline - now).total_seconds()
            if remaining < 0 or remaining > deadline_window_s:
                continue
        alert = render_alert(change, now)
        key = (alert["kind"], alert["id"])
        if key in unique and unique[key] != alert:
            raise ValueError(f"conflicting changes for {key[0]}:{key[1]}")
        unique[key] = alert
    return sorted(unique.values(), key=lambda a: (a["when_utc"], _KIND_ORDER[a["kind"]], a["id"]))
