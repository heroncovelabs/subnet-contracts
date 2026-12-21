"""Client disposition window countdown for open accepted Graded deliveries.

Once a Graded delivery is accepted, the client has a fixed disposition
window (``window_s`` seconds, one day by default) to act on it before the
delivery auto-closes.  :func:`build_countdown` takes a snapshot of
deliveries plus a caller-supplied ``now`` (Unix seconds) and returns the
deliveries still awaiting disposition, ordered so the ones nearest their
auto-close deadline come first.  :func:`render_countdown_markdown` turns
that result into a short markdown notice.

Rules
-----
* Only deliveries whose status is ``"accepted"`` are tracked; ``"disposed"``
  and ``"closed"`` deliveries are skipped.
* ``deadline = accepted_at + window_s`` and
  ``remaining_s = max(0, deadline - now)``.
* Urgency is ``"overdue"`` when ``now >= deadline``, ``"critical"`` when
  ``remaining_s <= critical_s``, ``"warning"`` when
  ``remaining_s <= warning_s``, and ``"ok"`` otherwise.
* Entries are sorted by ``(deadline, delivery_id)``, which is ascending
  remaining time with a stable tie-break.

The wall clock is never read and inputs are never mutated, so equal inputs
always give equal outputs.  Invalid input raises :class:`TypeError` for the
wrong type and :class:`ValueError` for a bad value.  Only the standard
library is used.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

__all__ = [
    "DEFAULT_WINDOW_S",
    "REPO_KINDS",
    "STATUSES",
    "CountdownEntry",
    "DeliveryRecord",
    "build_countdown",
    "render_countdown_markdown",
]

DEFAULT_WINDOW_S = 86400
REPO_KINDS = ("public repo", "private repo")
STATUSES = ("accepted", "disposed", "closed")
SIGNATURE = "The Ormas team"


def _require_int(value: object, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < minimum:
        raise ValueError(f"{field}: must be >= {minimum}")
    return value


@dataclass(frozen=True)
class DeliveryRecord:
    """A Graded delivery as seen by the countdown tracker."""

    delivery_id: str
    repo_kind: str
    status: str
    accepted_at: int

    def __post_init__(self) -> None:
        if not isinstance(self.delivery_id, str):
            raise TypeError("delivery_id: must be a string")
        if not self.delivery_id.strip():
            raise ValueError("delivery_id: must not be empty")
        if self.repo_kind not in REPO_KINDS:
            raise ValueError(f"repo_kind: must be one of {REPO_KINDS}")
        if self.status not in STATUSES:
            raise ValueError(f"status: must be one of {STATUSES}")
        _require_int(self.accepted_at, "accepted_at")


@dataclass(frozen=True)
class CountdownEntry:
    """Countdown state of one open accepted delivery."""

    delivery_id: str
    repo_kind: str
    accepted_at: int
    deadline: int
    remaining_s: int
    urgency: str


def _urgency(remaining_s: int, critical_s: int, warning_s: int) -> str:
    if remaining_s == 0:
        return "overdue"
    if remaining_s <= critical_s:
        return "critical"
    if remaining_s <= warning_s:
        return "warning"
    return "ok"


def build_countdown(
    deliveries: Iterable[DeliveryRecord],
    now: int,
    *,
    window_s: int = DEFAULT_WINDOW_S,
    critical_s: int = 3600,
    warning_s: int = 6 * 3600,
) -> tuple[CountdownEntry, ...]:
    """Return open accepted deliveries ordered by nearest auto-close deadline.

    Raises :class:`ValueError` for duplicate delivery ids, an acceptance
    time later than ``now``, a zero ``window_s``, or ``critical_s`` greater
    than ``warning_s``.
    """

    now = _require_int(now, "now")
    window_s = _require_int(window_s, "window_s", minimum=1)
    critical_s = _require_int(critical_s, "critical_s")
    warning_s = _require_int(warning_s, "warning_s")
    if critical_s > warning_s:
        raise ValueError("critical_s: must be <= warning_s")

    seen: set[str] = set()
    entries: list[CountdownEntry] = []
    for record in deliveries:
        if not isinstance(record, DeliveryRecord):
            raise TypeError("deliveries: items must be DeliveryRecord")
        if record.delivery_id in seen:
            raise ValueError(f"deliveries: duplicate id {record.delivery_id!r}")
        seen.add(record.delivery_id)
        if record.accepted_at > now:
            raise ValueError(
                f"accepted_at: {record.delivery_id!r} is later than now"
            )
        if record.status != "accepted":
            continue
        deadline = record.accepted_at + window_s
        remaining_s = max(0, deadline - now)
        entries.append(
            CountdownEntry(
                delivery_id=record.delivery_id,
                repo_kind=record.repo_kind,
                accepted_at=record.accepted_at,
                deadline=deadline,
                remaining_s=remaining_s,
                urgency=_urgency(remaining_s, critical_s, warning_s),
            )
        )

    entries.sort(key=lambda entry: (entry.deadline, entry.delivery_id))
    return tuple(entries)


def _format_duration(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:d}h {minutes:02d}m {secs:02d}s"


def render_countdown_markdown(entries: Iterable[CountdownEntry]) -> str:
    """Render countdown entries as a markdown notice for the client."""

    rows = list(entries)
    lines = ["# Graded disposition window countdown", ""]
    if not rows:
        lines.append("No accepted deliveries are awaiting disposition.")
    else:
        lines.append("| Delivery | Repo | Remaining | Urgency |")
        lines.append("| --- | --- | --- | --- |")
        for entry in rows:
            if not isinstance(entry, CountdownEntry):
                raise TypeError("entries: items must be CountdownEntry")
            lines.append(
                f"| {entry.delivery_id} | {entry.repo_kind} | "
                f"{_format_duration(entry.remaining_s)} | {entry.urgency} |"
            )
    lines.extend(["", f"-- {SIGNATURE}", ""])
    return "\n".join(lines)
