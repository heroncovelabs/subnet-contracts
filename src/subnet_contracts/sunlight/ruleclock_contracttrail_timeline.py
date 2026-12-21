"""Adapt RuleClock dockets and ContractTrail awards to the shared Sunlight schema.

Inputs are the canonical records produced by
:func:`subnet_contracts.sunlight.federal_ruleclock.normalize_federal_rule`
(federal proposed rules) and
:func:`subnet_contracts.sunlight.usaspending_fetcher.normalize_award`
(USAspending awards).  They are adapted into three shared record shapes:

* **calendar entries** -- one dated entry per milestone: ``rule_published``
  and ``comment_deadline`` for rules, ``award_start`` and ``award_end`` for
  awards.  Each entry carries ``entry_id``, ``matter_id``,
  ``jurisdiction_id``, ``tier``, ``kind``, ``date``, ``due_at`` (UTC instant
  for comment deadlines, otherwise ``None``), ``title`` and ``topics``, so
  comment deadlines can be fed to the subscription matcher as deadlines.
* **matter dossiers** -- one per rule document or award, with its identity,
  agencies, places, topics, program-specific ``facts`` and the ids of its
  calendar entries.
* **follow subscriptions** -- a subscription following one matter, shaped
  for :func:`subnet_contracts.sunlight.subscription_matcher.match_subscriptions`
  and keyed on the matter's docket ids or award id.

A comment deadline's calendar ``date`` is the US Eastern date of its UTC
instant, so a Federal Register close at 11:59:59 PM Eastern stays on the
published close date.  Output never depends on input order, the wall clock is
never read, and inputs are never mutated.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any

__all__ = [
    "RULECLOCK_JURISDICTION_ID",
    "CONTRACTTRAIL_JURISDICTION_ID",
    "build_follow_subscription",
    "build_sunlight_timeline",
    "award_to_matter",
    "rule_to_matter",
]

RULECLOCK_JURISDICTION_ID = "fed-ruleclock"
CONTRACTTRAIL_JURISDICTION_ID = "fed-contracttrail"
TIER = "federal"
DEFAULT_DEADLINE_WINDOW_HOURS = 72

_RULE_URLS = {
    "federal_register": "https://www.federalregister.gov/d/{}",
    "regulations_gov": "https://www.regulations.gov/document/{}",
}


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _text_list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list of strings")
    return sorted({_text(item, f"{label}[{index}]") for index, item in enumerate(value)})


def _optional_date(value: Any, label: str) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(_text(value, label)).isoformat()
    except ValueError:
        raise ValueError(f"{label}: must be a YYYY-MM-DD date") from None


def _parse_instant(value: Any, label: str) -> datetime:
    text = _text(value, label)
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7, weeks=n - 1)


def _eastern_date(instant: datetime) -> date:
    """Return the US Eastern calendar date of a UTC instant (post-2007 rules)."""
    year = instant.year
    dst_start = datetime.combine(_nth_sunday(year, 3, 2), datetime.min.time(), timezone.utc)
    dst_end = datetime.combine(_nth_sunday(year, 11, 1), datetime.min.time(), timezone.utc)
    # DST starts at 2:00 AM EST (07:00 UTC) and ends at 2:00 AM EDT (06:00 UTC).
    in_dst = dst_start + timedelta(hours=7) <= instant < dst_end + timedelta(hours=6)
    return (instant - timedelta(hours=4 if in_dst else 5)).date()


def _entry(
    matter: Mapping[str, Any], kind: str, day: str, due_at: str | None = None
) -> dict[str, Any]:
    return {
        "entry_id": f"{matter['matter_id']}:{kind}",
        "matter_id": matter["matter_id"],
        "jurisdiction_id": matter["jurisdiction_id"],
        "tier": TIER,
        "kind": kind,
        "date": day,
        "due_at": due_at,
        "title": matter["title"],
        "topics": list(matter["topics"]),
    }


def _rule_matter(rule: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(rule, Mapping):
        raise ValueError("rule: must be an object")
    source = rule.get("source")
    if source not in _RULE_URLS:
        raise ValueError(f"rule.source: must be one of {sorted(_RULE_URLS)}")
    document_id = _text(rule.get("document_id"), "rule.document_id")
    docket_ids = _text_list(rule.get("docket_ids"), "rule.docket_ids")
    published = _optional_date(rule.get("publication_date"), "rule.publication_date")
    close = rule.get("comment_close_utc")
    close_instant = None if close is None else _parse_instant(close, "rule.comment_close_utc")
    matter = {
        "matter_id": f"ruleclock:{source}:{document_id}",
        "program": "ruleclock",
        "jurisdiction_id": RULECLOCK_JURISDICTION_ID,
        "tier": TIER,
        "title": _text(rule.get("title"), "rule.title"),
        "source_url": _RULE_URLS[source].format(document_id),
        "agencies": _text_list(rule.get("agencies"), "rule.agencies"),
        "places": _text_list(rule.get("pilot_tags"), "rule.pilot_tags"),
        "topics": docket_ids or [document_id],
        "facts": {
            "source": source,
            "document_id": document_id,
            "document_type": _optional_text(rule.get("document_type"), "rule.document_type"),
            "docket_ids": docket_ids,
            "publication_date": published,
            "comment_close_utc": None
            if close_instant is None
            else close_instant.isoformat().replace("+00:00", "Z"),
        },
    }
    entries = []
    if published is not None:
        entries.append(_entry(matter, "rule_published", published))
    if close_instant is not None:
        entries.append(
            _entry(
                matter,
                "comment_deadline",
                _eastern_date(close_instant).isoformat(),
                matter["facts"]["comment_close_utc"],
            )
        )
    matter["calendar_entry_ids"] = [entry["entry_id"] for entry in entries]
    return matter, entries


def _award_matter(award: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(award, Mapping):
        raise ValueError("award: must be an object")
    award_id = _text(award.get("award_id"), "award.award_id")
    internal_id = _text(award.get("internal_id"), "award.internal_id")
    start = _optional_date(award.get("start_date"), "award.start_date")
    end = _optional_date(award.get("end_date"), "award.end_date")
    if start is not None and end is not None and end < start:
        raise ValueError("award.end_date: must not precede start_date")
    description = _optional_text(award.get("description"), "award.description")
    agencies = [
        _optional_text(award.get(key), f"award.{key}")
        for key in ("awarding_agency", "awarding_sub_agency")
    ]
    county_id = _optional_text(award.get("county_id"), "award.county_id")
    state = _optional_text(award.get("state"), "award.state")
    matter = {
        "matter_id": f"contracttrail:{internal_id}",
        "program": "contracttrail",
        "jurisdiction_id": CONTRACTTRAIL_JURISDICTION_ID,
        "tier": TIER,
        "title": description or f"Federal award {award_id}",
        "source_url": f"https://www.usaspending.gov/award/{internal_id}",
        "agencies": sorted({agency for agency in agencies if agency is not None}),
        "places": sorted(
            ([f"state:{state}"] if state else []) + ([f"county:{county_id}"] if county_id else [])
        ),
        "topics": [award_id],
        "facts": {
            "award_id": award_id,
            "internal_id": internal_id,
            "recipient": _optional_text(award.get("recipient"), "award.recipient"),
            "amount": _optional_text(award.get("amount"), "award.amount"),
            "start_date": start,
            "end_date": end,
        },
    }
    entries = []
    if start is not None:
        entries.append(_entry(matter, "award_start", start))
    if end is not None:
        entries.append(_entry(matter, "award_end", end))
    matter["calendar_entry_ids"] = [entry["entry_id"] for entry in entries]
    return matter, entries


def rule_to_matter(rule: Mapping[str, Any]) -> dict[str, Any]:
    """Return the matter dossier for one normalised RuleClock rule."""
    return _rule_matter(rule)[0]


def award_to_matter(award: Mapping[str, Any]) -> dict[str, Any]:
    """Return the matter dossier for one normalised ContractTrail award."""
    return _award_matter(award)[0]


def _calendar_order(entry: Mapping[str, Any]) -> tuple:
    return (entry["date"], entry["due_at"] or "", entry["entry_id"])


def build_sunlight_timeline(
    rules: Iterable[Mapping[str, Any]] = (),
    awards: Iterable[Mapping[str, Any]] = (),
) -> dict[str, list[dict[str, Any]]]:
    """Adapt rules and awards into ``{"calendar": [...], "matters": [...]}``.

    Calendar entries are sorted by date, deadline instant and entry id;
    matters are sorted by matter id.  A matter id seen twice (the same rule
    document or award supplied again) raises :class:`ValueError`.
    """
    adapted = [_rule_matter(rule) for rule in rules] + [_award_matter(award) for award in awards]
    matters: dict[str, dict[str, Any]] = {}
    calendar: list[dict[str, Any]] = []
    for matter, entries in adapted:
        if matter["matter_id"] in matters:
            raise ValueError(f"duplicate matter: {matter['matter_id']}")
        matters[matter["matter_id"]] = matter
        calendar.extend(entries)
    return {
        "calendar": sorted(calendar, key=_calendar_order),
        "matters": [matters[matter_id] for matter_id in sorted(matters)],
    }


def build_follow_subscription(
    matter: Mapping[str, Any],
    subscription_id: str,
    *,
    deadline_window_hours: int | float = DEFAULT_DEADLINE_WINDOW_HOURS,
) -> dict[str, Any]:
    """Return a subscription following ``matter`` for the subscription matcher.

    The subscription is limited to the matter's jurisdiction and tier and
    keyed on its topics (docket ids, or the document id when a rule has no
    docket; the award id for awards).
    """
    if not isinstance(matter, Mapping):
        raise ValueError("matter: must be an object")
    if (
        isinstance(deadline_window_hours, bool)
        or not isinstance(deadline_window_hours, (int, float))
        or not deadline_window_hours >= 0
    ):
        raise ValueError("deadline_window_hours: must be a non-negative number")
    topics = _text_list(matter.get("topics"), "matter.topics")
    if not topics:
        raise ValueError("matter.topics: must not be empty")
    return {
        "subscription_id": _text(subscription_id, "subscription_id"),
        "matter_id": _text(matter.get("matter_id"), "matter.matter_id"),
        "jurisdiction_ids": [_text(matter.get("jurisdiction_id"), "matter.jurisdiction_id")],
        "tiers": [_text(matter.get("tier"), "matter.tier")],
        "keywords": topics,
        "deadline_window_hours": deadline_window_hours,
    }
