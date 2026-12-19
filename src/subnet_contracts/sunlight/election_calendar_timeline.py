"""Factual election calendar timeline with countdowns.

Each milestone is an :class:`ElectionMilestone` naming one statutory date:

- ``kind``: one of :data:`MILESTONE_KINDS` (voter registration deadline,
  absentee/mail ballot request deadline, early voting window, or a primary,
  general or village election day);
- ``jurisdiction``: the electorate the date applies to, e.g. ``"Orange County, NY"``;
- ``date_iso``: the date as ``YYYY-MM-DD`` (the first day for early voting);
- ``source_url``: the official Board of Elections HTTPS page stating the date;
- ``end_date_iso``: the last day of the early voting window; required for
  ``early_voting`` and rejected for every other kind.

The timeline only restates the supplied dates and their distance from the
injected ``today_iso`` reference date; it adds no guidance or commentary, so
the output is deterministic.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit

__all__ = ["MILESTONE_KINDS", "ElectionMilestone", "build_election_timeline"]

# Display labels, in the order milestones of the same date are listed.
MILESTONE_KINDS: dict[str, str] = {
    "voter_registration_deadline": "Voter registration deadline",
    "absentee_ballot_request_deadline": "Absentee/mail ballot request deadline",
    "early_voting": "Early voting",
    "primary_election": "Primary election day",
    "general_election": "General election day",
    "village_election": "Village election day",
}

_KIND_ORDER = {kind: index for index, kind in enumerate(MILESTONE_KINDS)}


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _parse_date(value: Any, label: str) -> date:
    text = _text(value, label)
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD), got {value!r}") from None


def _https_url(value: Any, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError(f"{label}: must be an https:// URL")
    return url


def _countdown(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    if days > 0:
        return f"in {days} days"
    return f"{-days} days ago"


@dataclass(frozen=True)
class ElectionMilestone:
    """One statutory election date with its official source."""

    kind: str
    jurisdiction: str
    date_iso: str
    source_url: str
    end_date_iso: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in MILESTONE_KINDS:
            raise ValueError(f"kind: must be one of {sorted(MILESTONE_KINDS)}, got {self.kind!r}")
        object.__setattr__(self, "jurisdiction", _text(self.jurisdiction, "jurisdiction"))
        start = _parse_date(self.date_iso, "date_iso")
        object.__setattr__(self, "date_iso", start.isoformat())
        object.__setattr__(self, "source_url", _https_url(self.source_url, "source_url"))
        if self.kind == "early_voting":
            if self.end_date_iso is None:
                raise ValueError("end_date_iso: required for early_voting")
            end = _parse_date(self.end_date_iso, "end_date_iso")
            if end < start:
                raise ValueError("end_date_iso: must not be before date_iso")
            object.__setattr__(self, "end_date_iso", end.isoformat())
        elif self.end_date_iso is not None:
            raise ValueError(f"end_date_iso: only allowed for early_voting, not {self.kind}")


def _entry(milestone: ElectionMilestone, today: date) -> dict[str, Any]:
    start = date.fromisoformat(milestone.date_iso)
    end = date.fromisoformat(milestone.end_date_iso or milestone.date_iso)
    days_until = (start - today).days
    days_until_end = (end - today).days
    if days_until_end < 0:
        status = "past"
    elif days_until > 0:
        status = "upcoming"
    elif days_until == days_until_end == 0:
        status = "today"
    else:
        status = "in_progress"

    if milestone.end_date_iso is None:
        countdown = _countdown(days_until)
    elif status == "upcoming":
        countdown = f"starts {_countdown(days_until)}"
    elif status == "past":
        countdown = f"ended {_countdown(days_until_end)}"
    else:
        countdown = f"ends {_countdown(days_until_end)}"

    return {
        "kind": milestone.kind,
        "label": MILESTONE_KINDS[milestone.kind],
        "jurisdiction": milestone.jurisdiction,
        "date": milestone.date_iso,
        "end_date": milestone.end_date_iso,
        "source_url": milestone.source_url,
        "days_until": days_until,
        "days_until_end": days_until_end,
        "status": status,
        "countdown": countdown,
    }


def build_election_timeline(
    milestones: Iterable[ElectionMilestone],
    *,
    today_iso: str,
) -> dict[str, Any]:
    """Return the milestones in date order with countdowns from ``today_iso``.

    ``days_until`` counts calendar days to the milestone's (first) date and
    ``days_until_end`` to its last date; both are negative once passed.
    ``status`` is ``"upcoming"``, ``"today"``, ``"in_progress"`` (inside an
    early voting window) or ``"past"``. Entries sort by date, end date,
    :data:`MILESTONE_KINDS` order, then jurisdiction. Identical repeated
    milestones collapse to one; the same kind, jurisdiction and date with a
    different end date or source raises ``ValueError``. ``next`` is the first
    entry that is not past, or ``None``.
    """
    if isinstance(milestones, (str, bytes)):
        raise ValueError("milestones: must be an iterable of ElectionMilestone")
    today = _parse_date(today_iso, "today_iso")

    unique: dict[tuple[str, str, str], ElectionMilestone] = {}
    for milestone in milestones:
        if not isinstance(milestone, ElectionMilestone):
            raise ValueError("milestones: every item must be an ElectionMilestone")
        key = (milestone.kind, milestone.jurisdiction, milestone.date_iso)
        if key in unique and unique[key] != milestone:
            raise ValueError(f"conflicting milestones for {key[0]} in {key[1]} on {key[2]}")
        unique[key] = milestone

    ordered = sorted(
        unique.values(),
        key=lambda m: (
            m.date_iso,
            m.end_date_iso or m.date_iso,
            _KIND_ORDER[m.kind],
            m.jurisdiction,
        ),
    )
    entries = [_entry(milestone, today) for milestone in ordered]
    return {
        "today": today.isoformat(),
        "milestone_count": len(entries),
        "next": next((entry for entry in entries if entry["status"] != "past"), None),
        "milestones": entries,
    }
