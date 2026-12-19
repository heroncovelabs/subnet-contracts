"""Parse public hearing notices into structured calendar events.

Sunlight on Government module for the plain-text public hearing notices that
planning boards, zoning boards and councils publish.  A notice is reduced to
objective scheduling fields: the hearing date and time, where it is held,
the parcel and docket identifiers it concerns and the deadline for written
public comment.  Only the Python standard library is used and parsing is
fully deterministic (no "today" lookups, no locale dependence).

Recognized input
----------------
Notices may be prose or labeled lines, and prose may be hard-wrapped::

    NOTICE OF PUBLIC HEARING
    The Zoning Board of Appeals will hold a public hearing on Tuesday,
    January 12, 2027 at 7:00 p.m. in the Council Chambers, 100 Main Street.
    Case No. ZBA-2026-014, Parcel ID 12-34-56.
    Written comments must be received no later than 5:00 p.m. on
    January 8, 2027.

* Dates: ``January 12, 2027``, ``Jan. 12th 2027`` (optionally preceded by a
  weekday), ``1/12/2027`` (month first) and ``2027-01-12``.  A year is
  required; impossible dates such as ``February 30, 2027`` are ignored.
* Times: ``7:00 p.m.``, ``7 PM``, ``19:00``, ``noon`` and ``midnight``.
* A date is the comment deadline when its sentence mentions comments together
  with a deadline cue (``no later than``, ``until``, ``by``, ...).  The hearing
  is the first other date whose sentence mentions a hearing or meeting (or a
  ``Date:``/``When:`` label), falling back to the first other date.
* Each date takes the time nearest to it in the same sentence; a hearing
  without one uses a ``Time:`` label line when present.
* Location comes from a ``Location:``/``Place:``/``Where:``/``Venue:`` label
  or from the capitalized place after ``held``/``hold``/``take place``/
  ``convene``/``meet`` ... ``at``/``in`` (skipping times such as ``at 7 PM``).
  ``Label:`` lines are read on their own; other lines are joined into
  paragraphs at blank lines.
* Parcel IDs follow ``Parcel``, ``Tax Map``, ``APN``, ``PIN`` or ``SBL``;
  docket IDs follow ``Docket`` or ``Case``/``File``/``Application``/
  ``Petition``/``Appeal``/``Permit`` with ``No.``, ``Number``, ``ID`` or
  ``#``.  Lists joined by commas, ``and`` or ``&`` are split.  Identifiers
  must contain a digit, are upper-cased and de-duplicated in order.

Output
------
:func:`parse_hearing_notice` returns ``hearing`` and ``comment_deadline``
(each ``{"date": date, "time": time | None}`` or ``None``), ``location``,
``parcel_ids``, ``docket_ids`` and ``events``: calendar events with
``kind`` (``"hearing"`` or ``"comment_deadline"``), ``summary``, ``start``,
``end``, ``all_day``, ``location``, ``parcel_ids`` and ``docket_ids``.  Timed
events use datetimes (aware when ``tz`` is given); a hearing lasts
``duration`` and a deadline is instantaneous.  All-day events use dates with
an exclusive ``end`` on the following day, as in iCalendar.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

__all__ = ["parse_hearing_notice"]

DEFAULT_DURATION = timedelta(hours=1)

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_NAME = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_DATE_RE = re.compile(
    r"(?:\b(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?:"
    rf"\b(?P<month>{_MONTH_NAME})\b\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year>\d{{4}})\b"
    r"|(?<![\w/-])(?P<num_month>\d{1,2})/(?P<num_day>\d{1,2})/(?P<num_year>\d{4})(?![\w/-])"
    r"|(?<![\w/-])(?P<iso_year>\d{4})-(?P<iso_month>\d{2})-(?P<iso_day>\d{2})(?![\w/-])"
    r")",
    re.IGNORECASE,
)
_TIME_RE = re.compile(
    r"(?<![\w:.])(?:"
    r"(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?\s*(?P<meridiem>[ap])\.?\s?m\b\.?"
    r"|(?P<hour24>[01]?\d|2[0-3]):(?P<minute24>[0-5]\d)(?![\d:])"
    r"|\b(?P<named>noon|midnight)\b"
    r")",
    re.IGNORECASE,
)

_LABEL_LINE_RE = re.compile(r"^[A-Za-z][\w .#/&'()-]{0,40}:(?:\s|$)")
_ABBREVIATIONS = ("No", "Nos", "St", "Ave", "Rd", "Blvd", "Dr", "Ste", "Rm", "Mt")
_SENTENCE_BREAK_RE = re.compile(
    "".join(rf"(?<!\b{abbr}\.)" for abbr in _ABBREVIATIONS)
    + r"(?<=[.!?])\s+(?=[A-Z])|;\s*"
)

_COMMENT_RE = re.compile(r"\bcomments?\b", re.IGNORECASE)
_DEADLINE_CUE_RE = re.compile(
    r"\b(?:deadline|no\s+later\s+than|not\s+later\s+than|on\s+or\s+before"
    r"|until|prior\s+to|by|due|close[sd]?|received)\b",
    re.IGNORECASE,
)
_HEARING_CUE_RE = re.compile(
    r"\b(?:hearings?|meetings?|held|convene[sd]?|take\s+place)\b"
    r"|^(?:hearing\s+)?(?:date|when)\b",
    re.IGNORECASE,
)

_LOCATION_LABEL_RE = re.compile(
    r"^(?:hearing\s+|meeting\s+)?(?:location|place|where|venue)\s*:\s*(?P<value>.+)$",
    re.IGNORECASE,
)
_TIME_LABEL_RE = re.compile(r"^(?:hearing\s+|meeting\s+|start\s+)?time\s*:", re.IGNORECASE)
_LOCATION_RE = re.compile(
    r"\b(?i:held|holds?|take\s+place|convene[sd]?|meets?|conducted)\b.*?\b(?i:at|in)\s+(?i:the\s+)?"
    r"(?!(?i:\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\b|\d{1,2}:\d{2}|noon\b|midnight\b))"
    r"(?P<value>[A-Z0-9][^;]*?)"
    r"(?=,?\s+(?i:on|at|beginning|starting|commencing|to\s+consider|for\s+the\s+purpose)\b"
    r"|[.;]?\s*$)"
)

_ID = r"(?=[A-Z0-9./-]*\d)[A-Z0-9](?:[A-Z0-9./-]*[A-Z0-9])?"
_ID_LIST = rf"(?P<ids>{_ID}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*){_ID})*)"
_ID_SPLIT_RE = re.compile(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*", re.IGNORECASE)
_MARKER = r"(?:\s+(?:ids?|nos?|numbers?)\b\.?|\s*#)"
_PARCEL_RE = re.compile(
    r"\b(?:(?:tax\s+map\s+|tax\s+|assessor'?s\s+)?parcels?|tax\s+maps?|apns?|pins?|sbls?)\b"
    rf"{_MARKER}?\s*[:#]?\s*{_ID_LIST}",
    re.IGNORECASE,
)
_DOCKET_RE = re.compile(
    rf"\b(?:dockets?\b{_MARKER}?|(?:case|file|application|petition|appeal|permit)s?\b{_MARKER})"
    rf"\s*[:#]?\s*{_ID_LIST}",
    re.IGNORECASE,
)


def _segments(text: str) -> list[str]:
    """Join hard-wrapped lines; blank lines end a segment, ``Label:`` lines stand alone."""
    segments: list[str] = []
    current: list[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if line and not _LABEL_LINE_RE.match(line):
            current.append(line)
            continue
        if current:
            segments.append(" ".join(current))
        current = []
        if line:
            segments.append(line)
    if current:
        segments.append(" ".join(current))
    return segments


def _sentences(text: str) -> list[str]:
    return [
        sentence
        for segment in _segments(text)
        for sentence in _SENTENCE_BREAK_RE.split(segment)
        if sentence
    ]


def _date(match: re.Match[str]) -> date | None:
    if match.group("month"):
        parts = (match.group("year"), _MONTHS[match.group("month")[:3].lower()], match.group("day"))
    elif match.group("num_month"):
        parts = (match.group("num_year"), match.group("num_month"), match.group("num_day"))
    else:
        parts = (match.group("iso_year"), match.group("iso_month"), match.group("iso_day"))
    try:
        return date(*(int(part) for part in parts))
    except ValueError:
        return None


def _time(match: re.Match[str]) -> time | None:
    named = match.group("named")
    if named:
        return time(12) if named.lower() == "noon" else time(0)
    if match.group("hour24"):
        return time(int(match.group("hour24")), int(match.group("minute24")))
    hour = int(match.group("hour"))
    if not 1 <= hour <= 12:
        return None
    hour %= 12
    if match.group("meridiem").lower() == "p":
        hour += 12
    return time(hour, int(match.group("minute") or 0))


def _nearest_time(sentence: str, start: int, end: int) -> time | None:
    best: tuple[int, time] | None = None
    for match in _TIME_RE.finditer(sentence):
        value = _time(match)
        if value is None:
            continue
        distance = max(match.start() - end, start - match.end(), 0)
        if best is None or distance < best[0]:
            best = (distance, value)
    return None if best is None else best[1]


def _labeled_time(sentences: list[str]) -> time | None:
    for sentence in sentences:
        if _TIME_LABEL_RE.match(sentence):
            for match in _TIME_RE.finditer(sentence):
                value = _time(match)
                if value is not None:
                    return value
    return None


def _schedule(sentences: list[str]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    hearing = fallback = deadline = None
    for sentence in sentences:
        is_deadline = bool(_COMMENT_RE.search(sentence) and _DEADLINE_CUE_RE.search(sentence))
        for match in _DATE_RE.finditer(sentence):
            value = _date(match)
            if value is None:
                continue
            found = {"date": value, "time": _nearest_time(sentence, match.start(), match.end())}
            if is_deadline:
                deadline = deadline or found
            elif _HEARING_CUE_RE.search(sentence):
                hearing = hearing or found
            else:
                fallback = fallback or found
    hearing = hearing or fallback
    if hearing is not None and hearing["time"] is None:
        hearing["time"] = _labeled_time(sentences)
    return hearing, deadline


def _location(sentences: list[str]) -> str | None:
    for sentence in sentences:
        match = _LOCATION_LABEL_RE.match(sentence)
        if match:
            return match.group("value").rstrip(" .;,")
    for sentence in sentences:
        match = _LOCATION_RE.search(sentence)
        if match:
            return match.group("value").rstrip(" .;,")
    return None


def _identifiers(pattern: re.Pattern[str], text: str) -> list[str]:
    found: dict[str, None] = {}
    for match in pattern.finditer(text):
        for identifier in _ID_SPLIT_RE.split(match.group("ids")):
            found.setdefault(identifier.upper(), None)
    return list(found)


def _event(
    kind: str,
    summary: str,
    when: dict[str, Any],
    duration: timedelta,
    tz: tzinfo | None,
    location: str | None,
    parcel_ids: list[str],
    docket_ids: list[str],
) -> dict[str, Any]:
    if when["time"] is None:
        start: date = when["date"]
        end: date = start + timedelta(days=1)
    else:
        start = datetime.combine(when["date"], when["time"], tzinfo=tz)
        end = start + duration
    return {
        "kind": kind,
        "summary": f"{summary} ({', '.join(docket_ids)})" if docket_ids else summary,
        "start": start,
        "end": end,
        "all_day": when["time"] is None,
        "location": location,
        "parcel_ids": list(parcel_ids),
        "docket_ids": list(docket_ids),
    }


def parse_hearing_notice(
    text: str,
    *,
    duration: timedelta = DEFAULT_DURATION,
    tz: tzinfo | None = None,
) -> dict[str, Any]:
    """Extract the hearing schedule, place and identifiers from ``text``.

    ``duration`` is the length given to a timed hearing event and ``tz`` is
    attached to timed events.  Fields that cannot be found are ``None`` (or
    empty lists) and only the events that could be dated are returned.  See
    the module docstring for the recognized formats and the result shape.
    """
    if not isinstance(text, str):
        raise TypeError("text: must be a string")
    if not isinstance(duration, timedelta):
        raise TypeError("duration: must be a timedelta")
    if duration <= timedelta(0):
        raise ValueError("duration: must be positive")
    if tz is not None and not isinstance(tz, tzinfo):
        raise TypeError("tz: must be a tzinfo or None")

    sentences = _sentences(text)
    hearing, deadline = _schedule(sentences)
    location = _location(sentences)
    flat = " ".join(text.split())
    parcel_ids = _identifiers(_PARCEL_RE, flat)
    docket_ids = _identifiers(_DOCKET_RE, flat)

    events = []
    if hearing is not None:
        events.append(_event(
            "hearing", "Public hearing", hearing, duration, tz, location, parcel_ids, docket_ids
        ))
    if deadline is not None:
        events.append(_event(
            "comment_deadline", "Public comment deadline", deadline, timedelta(0), tz, None,
            parcel_ids, docket_ids,
        ))
    return {
        "hearing": hearing,
        "comment_deadline": deadline,
        "location": location,
        "parcel_ids": parcel_ids,
        "docket_ids": docket_ids,
        "events": events,
    }
