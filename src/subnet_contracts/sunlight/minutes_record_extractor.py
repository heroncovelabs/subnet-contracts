"""Deterministic record extraction from plain-text municipal meeting minutes.

:func:`extract_minutes_records` scans minutes line by line and returns only
what is literally written: motion/resolution/ordinance identifiers, roll-call
vote counts, and adjournment dates.  Nothing is inferred: outcomes are not
computed from tallies, names are never read, and a date is reported only when
it appears on the same line as the adjournment.

The result is JSON-compatible::

    {
        "motions": [{"kind": "motion", "id": "2026-14", "line": 3}, ...],
        "roll_calls": [
            {"line": 5, "motion_id": "2026-14", "counts": {"yes": 5, "no": 2}},
            ...
        ],
        "adjournments": [{"line": 9, "date": "2026-03-10"}, ...],
    }

Line numbers are 1-based.  ``motion_id`` is the identifier of the most recent
motion record on or before the roll-call line (``None`` if there is none).
Only the Python standard library is used.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

__all__ = ["extract_minutes_records"]

_MOTION_ID = re.compile(
    r"\b(?P<kind>motion|resolution|ordinance)\s+"
    r"(?:(?:no\.?|number|#)\s*)?"
    r"(?P<id>[a-z]*-?\d[\w./-]*)",
    re.IGNORECASE,
)

# "yes" and "no" are common English words, so they only count as tally labels
# when followed by an explicit ":" or "=" separator.
_TALLY_PAIR = re.compile(
    r"\b(?:(?P<word>ayes?|yeas?|nays?|noes|abstain(?:ed|ing|s)?|abstentions?"
    r"|absent|recused|excused)\s*[:=]?"
    r"|(?P<short>yes|no)\s*[:=])"
    r"\s*(?P<count>\d+|none)\b",
    re.IGNORECASE,
)
_SHORT_TALLY = re.compile(
    r"\b(?:vote|roll[\s-]*call)\b.*?"
    r"(?<![\w/.-])(?P<yes>\d{1,3})\s*[-–]\s*(?P<no>\d{1,3})\b(?![-–/]\d)",
    re.IGNORECASE,
)
_LABELS = {
    "aye": "yes",
    "ayes": "yes",
    "yea": "yes",
    "yeas": "yes",
    "yes": "yes",
    "nay": "no",
    "nays": "no",
    "noes": "no",
    "no": "no",
    "absent": "absent",
    "recused": "recused",
    "excused": "excused",
}
_COUNT_ORDER = ("yes", "no", "abstain", "absent", "recused", "excused")

_ADJOURN = re.compile(r"\badjourn", re.IGNORECASE)
_MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH_NAME = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = re.compile(
    r"\b(?:"
    r"(?P<iso_y>\d{4})-(?P<iso_m>\d{1,2})-(?P<iso_d>\d{1,2})"
    r"|(?P<us_m>\d{1,2})/(?P<us_d>\d{1,2})/(?P<us_y>\d{4})"
    rf"|(?P<md_m>{_MONTH_NAME})\.?\s+(?P<md_d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<md_y>\d{{4}})"
    rf"|(?P<dm_d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<dm_m>{_MONTH_NAME})\.?,?\s+(?P<dm_y>\d{{4}})"
    r")\b",
    re.IGNORECASE,
)


def _label(raw: str) -> str:
    lowered = raw.lower()
    if lowered.startswith("abst"):
        return "abstain"
    return _LABELS[lowered]


def _tally(line: str) -> dict[str, int] | None:
    counts: dict[str, int] = {}
    for match in _TALLY_PAIR.finditer(line):
        label = _label(match.group("word") or match.group("short"))
        count = match.group("count").lower()
        # The first count for a label on a line is the record; repeats are ignored.
        counts.setdefault(label, 0 if count == "none" else int(count))
    if "yes" in counts or "no" in counts:
        return {label: counts[label] for label in _COUNT_ORDER if label in counts}
    short = _SHORT_TALLY.search(line)
    if short is not None:
        return {"yes": int(short.group("yes")), "no": int(short.group("no"))}
    return None


def _date(match: re.Match[str]) -> date | None:
    if match.group("iso_y"):
        parts = (match.group("iso_y"), match.group("iso_m"), match.group("iso_d"))
    elif match.group("us_y"):
        parts = (match.group("us_y"), match.group("us_m"), match.group("us_d"))
    elif match.group("md_y"):
        month = _MONTHS[match.group("md_m").lower()]
        parts = (match.group("md_y"), month, match.group("md_d"))
    else:
        month = _MONTHS[match.group("dm_m").lower()]
        parts = (match.group("dm_y"), month, match.group("dm_d"))
    try:
        return date(*(int(part) for part in parts))
    except ValueError:
        return None


def _adjournment_date(line: str) -> str | None:
    for match in _DATE.finditer(line):
        parsed = _date(match)
        if parsed is not None:
            return parsed.isoformat()
    return None


def extract_minutes_records(text: str) -> dict[str, list[dict[str, Any]]]:
    """Extract motion IDs, roll-call tallies and adjournment dates from ``text``.

    Motion identifiers are deduplicated by ``(kind, id)`` and keep the line of
    their first occurrence.  Roll calls and adjournments are reported once per
    line on which they appear.  Raises :class:`TypeError` if ``text`` is not a
    string.
    """
    if not isinstance(text, str):
        raise TypeError("text: must be a str")

    motions: list[dict[str, Any]] = []
    roll_calls: list[dict[str, Any]] = []
    adjournments: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    current_motion: str | None = None

    for number, line in enumerate(text.splitlines(), start=1):
        for match in _MOTION_ID.finditer(line):
            kind = match.group("kind").lower()
            identifier = match.group("id").rstrip(".-/")
            current_motion = identifier
            if (kind, identifier) not in seen:
                seen.add((kind, identifier))
                motions.append({"kind": kind, "id": identifier, "line": number})

        counts = _tally(line)
        if counts is not None:
            roll_calls.append(
                {"line": number, "motion_id": current_motion, "counts": counts}
            )

        if _ADJOURN.search(line):
            adjourned_on = _adjournment_date(line)
            if adjourned_on is not None:
                adjournments.append({"line": number, "date": adjourned_on})

    return {"motions": motions, "roll_calls": roll_calls, "adjournments": adjournments}
