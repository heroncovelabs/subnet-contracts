from datetime import date, datetime, time, timedelta, timezone

import pytest

from subnet_contracts.sunlight.hearing_notice_parser import parse_hearing_notice

PROSE_NOTICE = """NOTICE OF PUBLIC HEARING
The Zoning Board of Appeals will hold a public hearing on Tuesday,
January 12, 2027 at 7:00 p.m. in the Council Chambers, 100 Main St. Springfield.
Case No. ZBA-2026-014, Parcel ID 12-34-56 and 12-34-57.

Written comments must be received no later than 5:00 p.m. on
January 8, 2027.
"""

LABELED_NOTICE = """Published: February 1, 2027
Hearing Date: 2027-03-04
Time: 6:30 PM
Location: Town Hall, 10 Elm Rd.
Docket #2027-07
Comment Deadline: 3/1/2027
"""


def test_prose_notice_extracts_all_fields():
    result = parse_hearing_notice(PROSE_NOTICE)
    assert result["hearing"] == {"date": date(2027, 1, 12), "time": time(19, 0)}
    assert result["comment_deadline"] == {"date": date(2027, 1, 8), "time": time(17, 0)}
    assert result["location"] == "Council Chambers, 100 Main St. Springfield"
    assert result["parcel_ids"] == ["12-34-56", "12-34-57"]
    assert result["docket_ids"] == ["ZBA-2026-014"]


def test_prose_notice_builds_calendar_events():
    hearing, deadline = parse_hearing_notice(PROSE_NOTICE)["events"]
    assert hearing == {
        "kind": "hearing",
        "summary": "Public hearing (ZBA-2026-014)",
        "start": datetime(2027, 1, 12, 19, 0),
        "end": datetime(2027, 1, 12, 20, 0),
        "all_day": False,
        "location": "Council Chambers, 100 Main St. Springfield",
        "parcel_ids": ["12-34-56", "12-34-57"],
        "docket_ids": ["ZBA-2026-014"],
    }
    assert deadline["kind"] == "comment_deadline"
    assert deadline["summary"] == "Public comment deadline (ZBA-2026-014)"
    assert deadline["start"] == deadline["end"] == datetime(2027, 1, 8, 17, 0)
    assert deadline["all_day"] is False
    assert deadline["location"] is None


def test_labeled_notice_uses_labels_and_skips_publication_date():
    result = parse_hearing_notice(LABELED_NOTICE)
    assert result["hearing"] == {"date": date(2027, 3, 4), "time": time(18, 30)}
    assert result["location"] == "Town Hall, 10 Elm Rd"
    assert result["docket_ids"] == ["2027-07"]
    assert result["comment_deadline"] == {"date": date(2027, 3, 1), "time": None}


def test_deadline_without_time_is_all_day_event():
    deadline = parse_hearing_notice(LABELED_NOTICE)["events"][1]
    assert deadline["all_day"] is True
    assert deadline["start"] == date(2027, 3, 1)
    assert deadline["end"] == date(2027, 3, 2)


def test_hearing_without_time_is_all_day_event():
    result = parse_hearing_notice("A public hearing will be held on March 9, 2027 at Town Hall.")
    assert result["hearing"] == {"date": date(2027, 3, 9), "time": None}
    (event,) = result["events"]
    assert event["all_day"] is True
    assert (event["start"], event["end"]) == (date(2027, 3, 9), date(2027, 3, 10))
    assert event["location"] == "Town Hall"
    assert event["summary"] == "Public hearing"


def test_location_skips_time_after_at():
    result = parse_hearing_notice(
        "The Planning Board will meet at 7 PM on Feb. 3rd, 2027 at 100 Main Street "
        "to consider APN 123-456-789."
    )
    assert result["location"] == "100 Main Street"
    assert result["hearing"] == {"date": date(2027, 2, 3), "time": time(19, 0)}
    assert result["parcel_ids"] == ["123-456-789"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Public hearing on January 5, 2027.", date(2027, 1, 5)),
        ("Public hearing on Jan. 5th 2027.", date(2027, 1, 5)),
        ("Public hearing on Wednesday, Sept 15, 2027.", date(2027, 9, 15)),
        ("Public hearing on 12/1/2027.", date(2027, 12, 1)),
        ("Public hearing on 2027-06-30.", date(2027, 6, 30)),
        ("PUBLIC HEARING ON MAY 4, 2027.", date(2027, 5, 4)),
    ],
)
def test_date_formats(text, expected):
    assert parse_hearing_notice(text)["hearing"]["date"] == expected


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("7:00 p.m.", time(19, 0)),
        ("7 PM", time(19, 0)),
        ("9:15am", time(9, 15)),
        ("12 p.m.", time(12, 0)),
        ("12:30 a.m.", time(0, 30)),
        ("19:45", time(19, 45)),
        ("noon", time(12, 0)),
        ("midnight", time(0, 0)),
    ],
)
def test_time_formats(phrase, expected):
    result = parse_hearing_notice(f"The hearing is on June 1, 2027 at {phrase} in City Hall.")
    assert result["hearing"]["time"] == expected


def test_invalid_hour_and_date_are_ignored():
    result = parse_hearing_notice(
        "The hearing is on February 30, 2027 or March 2, 2027 at 13 p.m."
    )
    assert result["hearing"] == {"date": date(2027, 3, 2), "time": None}


def test_nearest_time_is_used_for_each_date():
    result = parse_hearing_notice(
        "The hearing opens at 6:00 PM on April 1, 2027 and continues at 10:00 AM on April 2, 2027."
    )
    assert result["hearing"] == {"date": date(2027, 4, 1), "time": time(18, 0)}


def test_hearing_cue_preferred_over_earlier_date():
    result = parse_hearing_notice(
        "Posted December 1, 2026. The public hearing will be held on December 15, 2026 at 6 PM."
    )
    assert result["hearing"]["date"] == date(2026, 12, 15)


def test_comment_sentence_without_deadline_cue_is_not_a_deadline():
    result = parse_hearing_notice("Comments will be heard at the public hearing on May 3, 2027 at 7 PM.")
    assert result["comment_deadline"] is None
    assert result["hearing"] == {"date": date(2027, 5, 3), "time": time(19, 0)}


def test_deadline_cues():
    for cue in ("until", "on or before", "by", "no later than"):
        text = f"Written comments will be accepted {cue} October 2, 2027."
        assert parse_hearing_notice(text)["comment_deadline"]["date"] == date(2027, 10, 2), cue


def test_labeled_time_is_used_when_sentence_has_none():
    result = parse_hearing_notice("When: August 3, 2027\nTime: noon\nWhere: Library Annex")
    assert result["hearing"] == {"date": date(2027, 8, 3), "time": time(12, 0)}
    assert result["location"] == "Library Annex"


def test_hard_wrapped_prose_is_joined():
    result = parse_hearing_notice(
        "A hearing will be held on\nNovember 4,\n2027 at\n7:30 p.m. in\nRoom 204."
    )
    assert result["hearing"] == {"date": date(2027, 11, 4), "time": time(19, 30)}
    assert result["location"] == "Room 204"


@pytest.mark.parametrize(
    ("text", "parcels"),
    [
        ("Parcel 12-34-56.", ["12-34-56"]),
        ("Parcels 1.2-3, 1.2-4, and 1.2-5 are affected.", ["1.2-3", "1.2-4", "1.2-5"]),
        ("Tax Map Parcel No. 45.-1-12 & 45.-1-13", ["45.-1-12", "45.-1-13"]),
        ("Tax Map 12/7", ["12/7"]),
        ("APN: 123-456-789", ["123-456-789"]),
        ("PIN #r123abc", ["R123ABC"]),
        ("SBL 100.00-1-2 and parcel 100.00-1-2", ["100.00-1-2"]),
        ("The parcel and the lot are vacant.", []),
    ],
)
def test_parcel_ids(text, parcels):
    assert parse_hearing_notice(text)["parcel_ids"] == parcels


@pytest.mark.parametrize(
    ("text", "dockets"),
    [
        ("Docket 2027-15", ["2027-15"]),
        ("Docket No. PZ-27-003", ["PZ-27-003"]),
        ("Case Number SUP-2027-1 and Application # 88", ["SUP-2027-1", "88"]),
        ("Petition Nos. P-1, P-2", ["P-1", "P-2"]),
        ("Permit ID: BP27/0042", ["BP27/0042"]),
        ("Please file 2 copies of the application 30 days ahead.", []),
    ],
)
def test_docket_ids(text, dockets):
    assert parse_hearing_notice(text)["docket_ids"] == dockets


def test_duration_and_timezone_apply_to_timed_events():
    tz = timezone(timedelta(hours=-5))
    hearing, deadline = parse_hearing_notice(
        PROSE_NOTICE, duration=timedelta(minutes=90), tz=tz
    )["events"]
    assert hearing["start"] == datetime(2027, 1, 12, 19, 0, tzinfo=tz)
    assert hearing["end"] == datetime(2027, 1, 12, 20, 30, tzinfo=tz)
    assert deadline["start"].tzinfo is tz


def test_notice_without_dates_has_no_events():
    result = parse_hearing_notice("Notice of public hearing.\nDetails to follow.")
    assert result == {
        "hearing": None,
        "comment_deadline": None,
        "location": None,
        "parcel_ids": [],
        "docket_ids": [],
        "events": [],
    }


def test_empty_text():
    assert parse_hearing_notice("")["events"] == []


def test_parsing_is_deterministic():
    assert parse_hearing_notice(PROSE_NOTICE) == parse_hearing_notice(PROSE_NOTICE)


def test_event_id_lists_are_independent_copies():
    result = parse_hearing_notice(PROSE_NOTICE)
    result["events"][0]["parcel_ids"].append("X-1")
    assert result["parcel_ids"] == ["12-34-56", "12-34-57"]
    assert result["events"][1]["parcel_ids"] == ["12-34-56", "12-34-57"]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"text": b"notice"}, TypeError),
        ({"text": None}, TypeError),
        ({"text": "x", "duration": 60}, TypeError),
        ({"text": "x", "duration": timedelta(0)}, ValueError),
        ({"text": "x", "duration": timedelta(minutes=-5)}, ValueError),
        ({"text": "x", "tz": "UTC"}, TypeError),
    ],
)
def test_invalid_arguments(kwargs, error):
    text = kwargs.pop("text")
    with pytest.raises(error):
        parse_hearing_notice(text, **kwargs)
