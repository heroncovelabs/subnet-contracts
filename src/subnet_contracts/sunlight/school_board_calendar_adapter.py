"""Normalize school-district Board of Education schedules into calendar events.

Raw events are JSON objects describing one scheduled meeting::

    {
        "district": "Springfield Public Schools",
        "meeting_type": "Budget Workshop",
        "title": "FY2027 Budget Workshop",
        "date": "2026-03-10",
        "start_time": "6:30 PM",
        "location": "District Office, Room 101",
        "status": "scheduled",
        "livestream_url": "https://www.youtube.com/@springfieldboe/live",
        "boarddocs_url": "https://go.boarddocs.com/il/sps/Board.nsf/Public"
    }

Supported meeting types are regular meetings, special meetings, budget
workshops and executive sessions; common spellings are accepted. Executive
sessions are flagged with ``closed_session=True``. Livestream URLs must use
http or https; BoardDocs links must be https URLs on a ``boarddocs.com`` host.

Only the documented fields are copied and text is whitespace-normalized but
otherwise left verbatim, so commentary, summaries or other free-form fields
never reach the normalized output. Event IDs are derived from the district,
meeting type, date and start time, so re-fetching the same schedule yields the
same IDs. Events are returned in chronological order.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

__all__ = ["SchoolBoardMeeting", "normalize_school_board_events"]

_MEETING_TYPES = {
    "regular": "regular_meeting",
    "regular_meeting": "regular_meeting",
    "regular_board_meeting": "regular_meeting",
    "special": "special_meeting",
    "special_meeting": "special_meeting",
    "special_board_meeting": "special_meeting",
    "budget_workshop": "budget_workshop",
    "budget_work_session": "budget_workshop",
    "budget": "budget_workshop",
    "executive_session": "executive_session",
    "executive": "executive_session",
    "closed_session": "executive_session",
}
_STATUSES = {
    "scheduled": "scheduled",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "postponed": "postponed",
}
_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y")
_TIME_FORMATS = ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class SchoolBoardMeeting:
    event_id: str
    district: str
    meeting_type: str
    title: str
    start_date: str
    start_time: str
    location: str
    status: str
    closed_session: bool
    livestream_url: str
    boarddocs_url: str


def _clean(value: Any, label: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    text = _SPACE.sub(" ", value).strip()
    if required and not text:
        raise ValueError(f"{label}: must be a non-empty string")
    return text


def _lookup(value: Any, label: str, table: Mapping[str, str], default: str) -> str:
    text = _clean(value, label)
    if not text:
        return default
    key = re.sub(r"[^a-z]+", "_", text.lower()).strip("_")
    if key not in table:
        raise ValueError(f"{label}: unsupported value {text!r}")
    return table[key]


def _parse(value: Any, label: str, formats: tuple[str, ...], *, required: bool) -> datetime | None:
    text = _clean(value, label, required=required).upper()
    if not text:
        return None
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"{label}: unrecognized value {text!r}")


def _url(value: Any, label: str, *, boarddocs: bool = False) -> str:
    text = _clean(value, label)
    if not text:
        return ""
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if boarddocs:
        if parts.scheme != "https" or not (host == "boarddocs.com" or host.endswith(".boarddocs.com")):
            raise ValueError(f"{label}: must be an https URL on boarddocs.com")
    elif parts.scheme not in ("http", "https") or not host:
        raise ValueError(f"{label}: must be an absolute http(s) URL")
    return text


def _event_id(district: str, meeting_type: str, start_date: str, start_time: str) -> str:
    material = json.dumps(
        [district.lower(), meeting_type, start_date, start_time],
        separators=(",", ":"), ensure_ascii=True,
    )
    return "sbm:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _normalize_one(raw: Any, label: str) -> SchoolBoardMeeting:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label}: must be an object")
    district = _clean(raw.get("district"), f"{label}.district", required=True)
    meeting_type = _lookup(raw.get("meeting_type"), f"{label}.meeting_type", _MEETING_TYPES, "")
    if not meeting_type:
        raise ValueError(f"{label}.meeting_type: must be a non-empty string")
    start_date = _parse(raw.get("date"), f"{label}.date", _DATE_FORMATS, required=True)
    start_time = _parse(raw.get("start_time"), f"{label}.start_time", _TIME_FORMATS, required=False)
    date_text = start_date.date().isoformat()
    time_text = start_time.strftime("%H:%M") if start_time else ""
    return SchoolBoardMeeting(
        event_id=_event_id(district, meeting_type, date_text, time_text),
        district=district,
        meeting_type=meeting_type,
        title=_clean(raw.get("title"), f"{label}.title", required=True),
        start_date=date_text,
        start_time=time_text,
        location=_clean(raw.get("location"), f"{label}.location"),
        status=_lookup(raw.get("status"), f"{label}.status", _STATUSES, "scheduled"),
        closed_session=meeting_type == "executive_session",
        livestream_url=_url(raw.get("livestream_url"), f"{label}.livestream_url"),
        boarddocs_url=_url(raw.get("boarddocs_url"), f"{label}.boarddocs_url", boarddocs=True),
    )


def normalize_school_board_events(raw_events: Iterable[Mapping[str, Any]]) -> list[SchoolBoardMeeting]:
    """Return canonical meetings for raw Board of Education schedule entries.

    Raises ``ValueError`` for malformed entries, unsupported meeting types or
    statuses, unparseable dates or times, invalid URLs and duplicate events.
    """
    if isinstance(raw_events, (str, bytes, Mapping)) or not isinstance(raw_events, Iterable):
        raise ValueError("raw_events: must be a list of objects")
    meetings: list[SchoolBoardMeeting] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_events):
        meeting = _normalize_one(raw, f"raw_events[{index}]")
        if meeting.event_id in seen:
            raise ValueError(f"raw_events[{index}]: duplicate event {meeting.event_id}")
        seen.add(meeting.event_id)
        meetings.append(meeting)
    meetings.sort(key=lambda m: (m.start_date, m.start_time, m.event_id))
    return meetings
