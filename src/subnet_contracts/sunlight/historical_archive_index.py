"""Deterministic historical matters archive index (Sunlight).

:func:`build_archive_index` turns open and closed legislative matters from one
or more jurisdictions into a searchable archive index.
:func:`search_archive` queries that index by jurisdiction, status, inclusive
date range and keyword.

A matter is a mapping with these fields::

    {
        "matter_id": "2024-017",                # required
        "jurisdiction": "Tuxedo, NY",           # required
        "title": "Stormwater drainage easement", # required
        "status": "open" | "passed" | "tabled" | "withdrawn" | "closed",
        "date": "2024-03-10" | datetime.date,   # required, ISO calendar date
        "summary": "Optional longer text",      # optional
    }

Only these fields are read; any other field is ignored.  Jurisdictions match
case-insensitively and statuses are normalized to lower case.  Matters are
ordered by date, then jurisdiction, then matter id.  Only the Python standard
library is used, and output is JSON-compatible.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["STATUSES", "build_archive_index", "search_archive"]

STATUSES = ("open", "passed", "tabled", "withdrawn", "closed")

_TOKEN = re.compile(r"[a-z0-9]+")
_SPACE = re.compile(r"\s+")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _date(value: Any, field: str) -> dt.date:
    if isinstance(value, dt.datetime):
        raise TypeError(f"{field} must be a date, not a datetime")
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{field} must be a date or YYYY-MM-DD string")


def _status(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    status = value.strip().lower()
    if status not in STATUSES:
        raise ValueError(f"{field} must be one of {', '.join(STATUSES)}: {value!r}")
    return status


def _keywords(text: str) -> list[str]:
    return _TOKEN.findall(text.lower().replace("'", ""))


def build_archive_index(matters: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Index historical matters for searching.

    Returns a mapping with:

    * ``matters`` -- normalized matters ordered by date, jurisdiction and
      matter id, each with ``matter_id``, ``jurisdiction``, ``title``,
      ``status``, ``date`` (ISO string) and ``summary``;
    * ``by_jurisdiction`` -- case-folded jurisdiction to positions in
      ``matters``, jurisdictions sorted;
    * ``by_status`` -- every status in :data:`STATUSES` to positions;
    * ``by_keyword`` -- keyword from title and summary to positions,
      keywords sorted.

    Raises :class:`TypeError` or :class:`ValueError` on malformed input or
    when a matter id repeats within a jurisdiction.
    """
    if isinstance(matters, (str, bytes, Mapping)):
        raise TypeError("matters must be an iterable of mappings")

    staged = []
    seen: set[tuple[str, str]] = set()
    for position, raw in enumerate(matters):
        label = f"matters[{position}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label} must be a mapping")
        matter_id = _text(raw.get("matter_id"), f"{label}.matter_id")
        jurisdiction = _text(raw.get("jurisdiction"), f"{label}.jurisdiction")
        key = (jurisdiction.casefold(), matter_id)
        if key in seen:
            raise ValueError(
                f"{label}.matter_id {matter_id!r} repeats in jurisdiction {jurisdiction!r}"
            )
        seen.add(key)
        summary = raw.get("summary")
        if summary is not None:
            if not isinstance(summary, str):
                raise TypeError(f"{label}.summary must be a string")
            summary = _SPACE.sub(" ", summary).strip() or None
        staged.append(
            {
                "matter_id": matter_id,
                "jurisdiction": jurisdiction,
                "title": _text(raw.get("title"), f"{label}.title"),
                "status": _status(raw.get("status"), f"{label}.status"),
                "date": _date(raw.get("date"), f"{label}.date").isoformat(),
                "summary": summary,
            }
        )
    staged.sort(
        key=lambda m: (m["date"], m["jurisdiction"].casefold(), m["matter_id"])
    )

    by_jurisdiction: dict[str, list[int]] = {}
    by_status: dict[str, list[int]] = {status: [] for status in STATUSES}
    by_keyword: dict[str, list[int]] = {}
    for position, matter in enumerate(staged):
        by_jurisdiction.setdefault(matter["jurisdiction"].casefold(), []).append(position)
        by_status[matter["status"]].append(position)
        text = f"{matter['title']} {matter['summary'] or ''}"
        for keyword in dict.fromkeys(_keywords(text)):
            by_keyword.setdefault(keyword, []).append(position)

    return {
        "matters": staged,
        "by_jurisdiction": {name: by_jurisdiction[name] for name in sorted(by_jurisdiction)},
        "by_status": by_status,
        "by_keyword": {keyword: by_keyword[keyword] for keyword in sorted(by_keyword)},
    }


def search_archive(
    index: Mapping[str, Any],
    *,
    jurisdiction: str | None = None,
    status: str | Iterable[str] | None = None,
    start: str | dt.date | None = None,
    end: str | dt.date | None = None,
    keyword: str | None = None,
) -> list[dict[str, Any]]:
    """Return matters satisfying every given filter, in archive order.

    ``index`` is the result of :func:`build_archive_index`.  ``status`` may be
    one status or a collection of statuses (any of which matches).  ``start``
    and ``end`` bound the matter date inclusively.  A multi-word ``keyword``
    matches matters whose title or summary contains every word.  With no
    filters every matter is returned.  Returned matters are copies.
    """
    if not isinstance(index, Mapping) or not isinstance(index.get("matters"), list):
        raise TypeError("index must be the result of build_archive_index")
    low = None if start is None else _date(start, "start").isoformat()
    high = None if end is None else _date(end, "end").isoformat()
    if low is not None and high is not None and low > high:
        raise ValueError("start must not be after end")

    candidates = set(range(len(index["matters"])))
    if jurisdiction is not None:
        name = _text(jurisdiction, "jurisdiction").casefold()
        candidates &= set(index["by_jurisdiction"].get(name, ()))
    if status is not None:
        statuses = [status] if isinstance(status, str) else list(status)
        if not statuses:
            raise ValueError("status must name at least one status")
        matches: set[int] = set()
        for value in statuses:
            matches.update(index["by_status"][_status(value, "status")])
        candidates &= matches
    if keyword is not None:
        if not isinstance(keyword, str):
            raise TypeError("keyword must be a string")
        words = _keywords(keyword)
        if not words:
            return []
        for word in words:
            candidates &= set(index["by_keyword"].get(word, ()))

    return [
        dict(matter)
        for position, matter in enumerate(index["matters"])
        if position in candidates
        and (low is None or matter["date"] >= low)
        and (high is None or matter["date"] <= high)
    ]
