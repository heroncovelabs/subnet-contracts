"""Deterministic diffs of permit docket snapshots and their stage transitions.

The public entry point is :func:`diff_permit_dockets`.  It compares two
snapshots of municipal, environmental or coastal permit dockets and reports
how each docket moved through the review lifecycle::

    applied -> review -> public_hearing -> decided

Only public-record facts are kept: docket identifier, jurisdiction, permit
category, stage, the official docket URL and the applied/decided dates.  Any
other input fields (applicant, owner, agent or reviewer names, free-text
remarks) are dropped, and no commentary is produced.

Input records
-------------
Each record is a mapping with ``docket_id``, ``jurisdiction``, ``category``
(one of :data:`CATEGORIES`), ``status``, ``docket_url`` (an absolute
``http``/``https`` URL), ``applied_date`` and an optional ``decided_date``.
Statuses are matched case-insensitively against common docket wording (for
example ``"Under Review"`` or ``"Hearing Scheduled"``) and mapped onto
:data:`STAGES`.  Dates accept ISO strings, ISO datetimes and
:class:`datetime.date` values.

Elapsed review days
-------------------
For decided dockets with a ``decided_date`` this is ``decided_date -
applied_date``; for open dockets it is ``as_of - applied_date``.  A decided
docket without a ``decided_date`` reports ``None`` rather than a guess.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

__all__ = ["CATEGORIES", "STAGES", "diff_permit_dockets"]

STAGES = ("applied", "review", "public_hearing", "decided")
CATEGORIES = ("municipal", "environmental", "coastal")

_STAGE_INDEX = {stage: index for index, stage in enumerate(STAGES)}

_STATUS_ALIASES = (
    ("decided", ("decided", "approved", "denied", "granted", "issued", "withdrawn")),
    ("public_hearing", ("public hearing", "hearing")),
    ("review", ("review", "pending", "comment period", "incomplete")),
    ("applied", ("applied", "application", "filed", "submitted", "received")),
)

_SPACE = re.compile(r"\s+")


def _text(record: Mapping[str, Any], field: str, *, required: bool = True) -> str | None:
    value = record.get(field)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a date or ISO string, got {type(value).__name__}")
    text = value.strip()
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        raise ValueError(f"{field} is not a recognized date: {value!r}") from None


def _stage(status: str) -> str:
    lowered = status.lower().replace("_", " ").replace("-", " ")
    for stage, needles in _STATUS_ALIASES:
        if any(needle in lowered for needle in needles):
            return stage
    raise ValueError(f"unrecognized permit status: {status!r}")


def _url(record: Mapping[str, Any]) -> str:
    url = _text(record, "docket_url")
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(f"docket_url must be an absolute http(s) URL: {url!r}")
    return url


def _normalize(record: Mapping[str, Any], as_of: date) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        raise TypeError(f"record must be a mapping, got {type(record).__name__}")
    category = _text(record, "category").lower()
    if category not in CATEGORIES:
        raise ValueError(f"category must be one of {CATEGORIES}, got {category!r}")
    stage = _stage(_text(record, "status"))
    applied = _date(record.get("applied_date"), "applied_date")
    if applied > as_of:
        raise ValueError(f"applied_date {applied.isoformat()} is after as_of {as_of.isoformat()}")
    decided = record.get("decided_date")
    decided = None if decided is None else _date(decided, "decided_date")
    if decided is not None and decided < applied:
        raise ValueError("decided_date is before applied_date")

    if stage != "decided":
        elapsed: int | None = (as_of - applied).days
    elif decided is not None:
        elapsed = (decided - applied).days
    else:
        elapsed = None
    return {
        "docket_id": _text(record, "docket_id").upper(),
        "jurisdiction": _text(record, "jurisdiction").lower(),
        "category": category,
        "stage": stage,
        "docket_url": _url(record),
        "applied_date": applied.isoformat(),
        "decided_date": decided.isoformat() if decided else None,
        "elapsed_review_days": elapsed,
    }


def _index(docket: Iterable[Mapping[str, Any]], label: str, as_of: date) -> dict[tuple[str, str], dict[str, Any]]:
    if isinstance(docket, (str, bytes, Mapping)):
        raise TypeError(f"{label} docket must be an iterable of records")
    entries: dict[tuple[str, str], dict[str, Any]] = {}
    for record in docket:
        entry = _normalize(record, as_of)
        key = (entry["jurisdiction"], entry["docket_id"])
        if key in entries:
            raise ValueError(f"{label} docket has duplicate docket {key[1]!r} in {key[0]!r}")
        entries[key] = entry
    return entries


def diff_permit_dockets(
    before: Iterable[Mapping[str, Any]],
    after: Iterable[Mapping[str, Any]],
    *,
    as_of: date | str,
) -> dict[str, Any]:
    """Compare two permit docket snapshots and report stage transitions.

    Dockets are keyed by ``(jurisdiction, docket_id)``.  ``added``,
    ``removed`` and ``transitions`` are sorted by that key.  Each transition
    records the ``from_stage``/``to_stage``, whether it moved ``forward`` or
    ``backward``, any lifecycle stages ``skipped`` on a forward move, and the
    docket's current URL and elapsed review days.
    """
    as_of_date = _date(as_of, "as_of")
    old = _index(before, "before", as_of_date)
    new = _index(after, "after", as_of_date)

    added = [new[key] for key in sorted(new.keys() - old.keys())]
    removed = [old[key] for key in sorted(old.keys() - new.keys())]
    transitions = []
    counts: dict[str, int] = {}
    for key in sorted(old.keys() & new.keys()):
        from_stage, to_stage = old[key]["stage"], new[key]["stage"]
        if from_stage == to_stage:
            continue
        start, end = _STAGE_INDEX[from_stage], _STAGE_INDEX[to_stage]
        transitions.append(
            {
                "docket_id": key[1],
                "jurisdiction": key[0],
                "category": new[key]["category"],
                "from_stage": from_stage,
                "to_stage": to_stage,
                "direction": "forward" if end > start else "backward",
                "skipped": list(STAGES[start + 1 : end]),
                "docket_url": new[key]["docket_url"],
                "elapsed_review_days": new[key]["elapsed_review_days"],
            }
        )
        label = f"{from_stage}->{to_stage}"
        counts[label] = counts.get(label, 0) + 1

    open_days = [entry["elapsed_review_days"] for entry in new.values() if entry["stage"] != "decided"]
    return {
        "as_of": as_of_date.isoformat(),
        "added": added,
        "removed": removed,
        "transitions": transitions,
        "summary": {
            "before_total": len(old),
            "after_total": len(new),
            "added": len(added),
            "removed": len(removed),
            "transitioned": len(transitions),
            "unchanged": len(old.keys() & new.keys()) - len(transitions),
            "backward": sum(1 for item in transitions if item["direction"] == "backward"),
            "status_transitions": dict(sorted(counts.items())),
            "stage_counts": {stage: sum(1 for entry in new.values() if entry["stage"] == stage) for stage in STAGES},
            "max_open_review_days": max(open_days) if open_days else None,
        },
    }
