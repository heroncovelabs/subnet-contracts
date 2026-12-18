"""Deterministic public-hearing transcript index (Sunlight).

:func:`index_transcript_segments` turns timestamped transcript segments from a
public hearing into an index keyed by agenda item number and by keyword.
:func:`search_transcript` queries that index and returns citations carrying a
deterministic jump-link (``<source_url>#t=<seconds>``) to the exact moment in
the published recording.

A segment is a mapping with these fields::

    {
        "start": 754 | "00:12:34" | "12:34",   # required
        "end": 790 | "00:13:10" | None,        # optional, >= start
        "agenda_item": "7.1" | 7 | None,       # optional
        "text": "Public comment on item 7.1",  # required
    }

Only these fields are read.  Speaker labels and any other fields are ignored,
so personal names supplied alongside a segment never reach the index, and no
commentary or interpretation is added.  Fractional seconds are truncated to
whole seconds.

Segments are ordered by start time, then by input position, and receive
sequential identifiers ``seg-0001``, ``seg-0002`` and so on.  Only the Python
standard library is used, and output is JSON-compatible.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["index_transcript_segments", "search_transcript"]

_TOKEN = re.compile(r"[a-z0-9]+")
_SPACE = re.compile(r"\s+")
_CLOCK = re.compile(r"^(?:(\d+):)?([0-5]?\d):([0-5]\d)(?:\.\d+)?$")
_AGENDA_PREFIX = re.compile(r"^(?:agenda\s+)?(?:item\b\s*)?(?:no\.\s*)?#?\s*", re.I)
_NATURAL_PART = re.compile(r"(\d+)")

MIN_KEYWORD_LENGTH = 3
_STOPWORDS = frozenset(
    {
        "and", "are", "but", "for", "from", "had", "has", "have", "her",
        "his", "its", "not", "our", "that", "the", "their", "them", "then",
        "there", "these", "they", "this", "those", "was", "were", "what",
        "when", "which", "who", "will", "with", "you", "your",
    }
)


def _seconds(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{field} must be seconds or an HH:MM:SS string")
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{field} must be a non-negative finite number")
        return int(value)
    if isinstance(value, str):
        match = _CLOCK.match(value.strip())
        if match is None:
            raise ValueError(f"{field} is not a valid HH:MM:SS timestamp: {value!r}")
        hours, minutes, seconds = match.groups()
        return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
    raise TypeError(f"{field} must be seconds or an HH:MM:SS string")


def _clock(seconds: int) -> str:
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _agenda_item(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer")
    text = _AGENDA_PREFIX.sub("", str(value).strip()).rstrip(".").strip()
    return text or None


def _natural_key(value: str) -> tuple[tuple[int, int | str], ...]:
    parts = _NATURAL_PART.split(value.lower())
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part) for part in parts if part
    )


def _keywords(text: str) -> list[str]:
    return [
        token
        for token in _TOKEN.findall(text.lower().replace("'", ""))
        if len(token) >= MIN_KEYWORD_LENGTH and token not in _STOPWORDS
    ]


def _link(source_url: str | None, seconds: int) -> str:
    return f"{source_url or ''}#t={seconds}"


def index_transcript_segments(
    segments: Iterable[Mapping[str, Any]], *, source_url: str | None = None
) -> dict[str, Any]:
    """Index timestamped hearing transcript segments.

    Returns a mapping with:

    * ``segments`` -- normalized segments ordered by start time, each with
      ``segment_id``, ``start_seconds``, ``end_seconds``, ``timestamp``,
      ``agenda_item``, ``text`` and ``link``;
    * ``by_agenda_item`` -- agenda item number to segment ids, items in
      natural order (``2`` before ``10``, ``7.1`` before ``7.2``);
    * ``by_keyword`` -- keyword to segment ids, keywords sorted.

    Raises :class:`TypeError` or :class:`ValueError` on malformed input.
    """
    if isinstance(segments, (str, bytes, Mapping)):
        raise TypeError("segments must be an iterable of mappings")
    if source_url is not None:
        if not isinstance(source_url, str):
            raise TypeError("source_url must be a string")
        source_url = source_url.strip() or None

    staged = []
    for position, raw in enumerate(segments):
        label = f"segments[{position}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label} must be a mapping")
        if raw.get("start") is None:
            raise ValueError(f"{label}.start is required")
        start = _seconds(raw["start"], f"{label}.start")
        end = None
        if raw.get("end") is not None:
            end = _seconds(raw["end"], f"{label}.end")
            if end < start:
                raise ValueError(f"{label}.end must not precede start")
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{label}.text must be a non-empty string")
        staged.append(
            (
                start,
                position,
                end,
                _agenda_item(raw.get("agenda_item"), f"{label}.agenda_item"),
                _SPACE.sub(" ", text).strip(),
            )
        )
    staged.sort(key=lambda entry: (entry[0], entry[1]))

    normalized: list[dict[str, Any]] = []
    by_agenda_item: dict[str, list[str]] = {}
    by_keyword: dict[str, list[str]] = {}
    for number, (start, _position, end, agenda_item, text) in enumerate(staged, 1):
        segment_id = f"seg-{number:04d}"
        normalized.append(
            {
                "segment_id": segment_id,
                "start_seconds": start,
                "end_seconds": end,
                "timestamp": _clock(start),
                "agenda_item": agenda_item,
                "text": text,
                "link": _link(source_url, start),
            }
        )
        if agenda_item is not None:
            by_agenda_item.setdefault(agenda_item, []).append(segment_id)
        for keyword in dict.fromkeys(_keywords(text)):
            by_keyword.setdefault(keyword, []).append(segment_id)

    return {
        "source_url": source_url,
        "segments": normalized,
        "by_agenda_item": {
            item: by_agenda_item[item]
            for item in sorted(by_agenda_item, key=_natural_key)
        },
        "by_keyword": {keyword: by_keyword[keyword] for keyword in sorted(by_keyword)},
    }


def search_transcript(
    index: Mapping[str, Any],
    *,
    agenda_item: str | int | None = None,
    keyword: str | None = None,
) -> list[dict[str, Any]]:
    """Return citations for segments matching an agenda item and/or keyword.

    ``index`` is the result of :func:`index_transcript_segments`.  A
    multi-word ``keyword`` matches segments containing every indexed word.
    When both filters are given a segment must satisfy both.  Citations are
    ordered by start time and carry ``segment_id``, ``agenda_item``,
    ``timestamp``, ``start_seconds``, ``link`` and ``text``.
    """
    if not isinstance(index, Mapping) or not isinstance(index.get("segments"), list):
        raise TypeError("index must be the result of index_transcript_segments")
    if agenda_item is None and keyword is None:
        raise ValueError("agenda_item or keyword is required")

    candidates: set[str] | None = None
    if agenda_item is not None:
        item = _agenda_item(agenda_item, "agenda_item")
        candidates = set(index["by_agenda_item"].get(item, ()))
    if keyword is not None:
        if not isinstance(keyword, str):
            raise TypeError("keyword must be a string")
        words = _keywords(keyword)
        if not words:
            return []
        for word in words:
            matches = set(index["by_keyword"].get(word, ()))
            candidates = matches if candidates is None else candidates & matches

    return [
        {
            "segment_id": segment["segment_id"],
            "agenda_item": segment["agenda_item"],
            "timestamp": segment["timestamp"],
            "start_seconds": segment["start_seconds"],
            "link": segment["link"],
            "text": segment["text"],
        }
        for segment in index["segments"]
        if segment["segment_id"] in candidates
    ]
