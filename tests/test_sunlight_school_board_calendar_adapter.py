import dataclasses
import re

import pytest

from subnet_contracts.sunlight.school_board_calendar_adapter import (
    SchoolBoardMeeting,
    normalize_school_board_events,
)

BOARDDOCS = "https://go.boarddocs.com/il/sps/Board.nsf/Public"
LIVESTREAM = "https://www.youtube.com/@springfieldboe/live"


def event(**overrides):
    raw = {
        "district": "Springfield  Public Schools ",
        "meeting_type": "Regular Meeting",
        "title": " Regular Board   Meeting ",
        "date": "2026-03-10",
        "start_time": "7:00 PM",
        "location": "District Office, Room 101",
        "livestream_url": LIVESTREAM,
        "boarddocs_url": BOARDDOCS,
    }
    raw.update(overrides)
    return raw


def test_regular_meeting_is_normalized():
    (meeting,) = normalize_school_board_events([event()])
    assert isinstance(meeting, SchoolBoardMeeting)
    assert meeting.district == "Springfield Public Schools"
    assert meeting.meeting_type == "regular_meeting"
    assert meeting.title == "Regular Board Meeting"
    assert meeting.start_date == "2026-03-10"
    assert meeting.start_time == "19:00"
    assert meeting.location == "District Office, Room 101"
    assert meeting.status == "scheduled"
    assert meeting.closed_session is False
    assert meeting.livestream_url == LIVESTREAM
    assert meeting.boarddocs_url == BOARDDOCS
    assert re.fullmatch(r"sbm:[0-9a-f]{16}", meeting.event_id)
    with pytest.raises(dataclasses.FrozenInstanceError):
        meeting.title = "changed"


def test_budget_workshop_and_executive_session():
    workshop, session = normalize_school_board_events([
        event(meeting_type="Budget Workshop", title="FY2027 Budget Workshop", start_time="18:30"),
        event(meeting_type="Executive Session", title="Executive Session Notice",
              date="03/11/2026", start_time="6 pm", livestream_url=None),
    ])
    assert workshop.meeting_type == "budget_workshop"
    assert workshop.closed_session is False
    assert workshop.start_time == "18:30"
    assert session.meeting_type == "executive_session"
    assert session.closed_session is True
    assert session.start_date == "2026-03-11"
    assert session.start_time == "18:00"
    assert session.livestream_url == ""


@pytest.mark.parametrize("raw_type, expected", [
    ("regular", "regular_meeting"),
    ("REGULAR BOARD MEETING", "regular_meeting"),
    ("Special Meeting", "special_meeting"),
    ("budget work-session", "budget_workshop"),
    ("Closed Session", "executive_session"),
    ("executive", "executive_session"),
])
def test_meeting_type_aliases(raw_type, expected):
    (meeting,) = normalize_school_board_events([event(meeting_type=raw_type)])
    assert meeting.meeting_type == expected


@pytest.mark.parametrize("raw_time, expected", [
    ("19:00", "19:00"),
    ("7:00 pm", "19:00"),
    ("7:00PM", "19:00"),
    ("12 AM", "00:00"),
    ("9am", "09:00"),
    (None, ""),
    ("  ", ""),
])
def test_start_time_formats(raw_time, expected):
    (meeting,) = normalize_school_board_events([event(start_time=raw_time)])
    assert meeting.start_time == expected


@pytest.mark.parametrize("raw_status, expected", [
    (None, "scheduled"),
    ("Scheduled", "scheduled"),
    ("Canceled", "cancelled"),
    ("CANCELLED", "cancelled"),
    ("postponed", "postponed"),
])
def test_status_values(raw_status, expected):
    (meeting,) = normalize_school_board_events([event(status=raw_status)])
    assert meeting.status == expected


def test_optional_fields_default_to_empty():
    (meeting,) = normalize_school_board_events([
        event(location=None, livestream_url="", boarddocs_url=None),
    ])
    assert meeting.location == ""
    assert meeting.livestream_url == ""
    assert meeting.boarddocs_url == ""


def test_extra_fields_are_not_copied_and_text_is_verbatim():
    (meeting,) = normalize_school_board_events([
        event(title="Hearing on School CLOSURES", summary="A controversial vote!",
              commentary="Residents are outraged"),
    ])
    assert meeting.title == "Hearing on School CLOSURES"
    values = dataclasses.asdict(meeting).values()
    assert not any(isinstance(v, str) and ("controversial" in v or "outraged" in v) for v in values)


def test_events_are_sorted_chronologically():
    meetings = normalize_school_board_events([
        event(date="2026-04-01", start_time="7 PM"),
        event(date="2026-03-10", start_time="7 PM"),
        event(date="2026-03-10", start_time="5:30 PM", meeting_type="Executive Session"),
    ])
    assert [(m.start_date, m.start_time) for m in meetings] == [
        ("2026-03-10", "17:30"),
        ("2026-03-10", "19:00"),
        ("2026-04-01", "19:00"),
    ]


def test_event_ids_are_stable_and_distinct():
    first = normalize_school_board_events([event()])[0].event_id
    again = normalize_school_board_events([
        event(title="Renamed", district="springfield public schools", start_time="19:00"),
    ])[0].event_id
    other = normalize_school_board_events([event(date="2026-03-11")])[0].event_id
    assert first == again
    assert first != other


def test_accepts_any_iterable_and_empty_input():
    assert normalize_school_board_events([]) == []
    assert len(normalize_school_board_events(e for e in [event()])) == 1


def test_duplicate_events_are_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        normalize_school_board_events([event(), event(title="Same slot")])


@pytest.mark.parametrize("raw_events", ["not a list", b"bytes", {"district": "x"}, None, 42])
def test_rejects_non_list_input(raw_events):
    with pytest.raises(ValueError, match="raw_events"):
        normalize_school_board_events(raw_events)


@pytest.mark.parametrize("overrides, match", [
    ({"district": "  "}, r"raw_events\[0\]\.district"),
    ({"district": 5}, r"district: must be a string"),
    ({"title": None}, r"\.title"),
    ({"meeting_type": None}, r"\.meeting_type"),
    ({"meeting_type": "pep rally"}, r"meeting_type: unsupported"),
    ({"status": "maybe"}, r"status: unsupported"),
    ({"date": None}, r"\.date"),
    ({"date": "March 10"}, r"date: unrecognized"),
    ({"date": "2026-02-30"}, r"date: unrecognized"),
    ({"start_time": "25:00"}, r"start_time: unrecognized"),
    ({"livestream_url": "ftp://example.org/live"}, r"livestream_url"),
    ({"livestream_url": "/live"}, r"livestream_url"),
    ({"boarddocs_url": "http://go.boarddocs.com/il/sps"}, r"boarddocs_url"),
    ({"boarddocs_url": "https://boarddocs.com.example.net/x"}, r"boarddocs_url"),
    ({"boarddocs_url": "https://example.org/boarddocs"}, r"boarddocs_url"),
])
def test_invalid_fields_are_rejected(overrides, match):
    with pytest.raises(ValueError, match=match):
        normalize_school_board_events([event(**overrides)])


def test_non_object_entry_is_rejected_with_index():
    with pytest.raises(ValueError, match=r"raw_events\[1\]: must be an object"):
        normalize_school_board_events([event(), "oops"])
