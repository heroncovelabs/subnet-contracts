"""Deterministic tests for the Sunlight plain-text minutes record extractor."""
import json

import pytest

from subnet_contracts.sunlight.minutes_record_extractor import extract_minutes_records

MINUTES = """\
TOWN COUNCIL REGULAR MEETING MINUTES
March 10, 2026

1. Call to order at 7:00 p.m.
2. Motion No. 2026-14 to approve the consent agenda.
   Roll call: Ayes: 5, Nays: 2, Abstain: 1, Absent: 0
3. Resolution R-2026-001 authorizing the paving contract.
   Ayes 6; Noes none
4. Ordinance #2026-07 amending Chapter 12.
   Vote: 4-3
5. There being no further business, the meeting adjourned on March 10, 2026 at 9:14 p.m.
"""


def test_extracts_all_record_types_from_sample_minutes():
    assert extract_minutes_records(MINUTES) == {
        "motions": [
            {"kind": "motion", "id": "2026-14", "line": 5},
            {"kind": "resolution", "id": "R-2026-001", "line": 7},
            {"kind": "ordinance", "id": "2026-07", "line": 9},
        ],
        "roll_calls": [
            {
                "line": 6,
                "motion_id": "2026-14",
                "counts": {"yes": 5, "no": 2, "abstain": 1, "absent": 0},
            },
            {"line": 8, "motion_id": "R-2026-001", "counts": {"yes": 6, "no": 0}},
            {"line": 10, "motion_id": "2026-07", "counts": {"yes": 4, "no": 3}},
        ],
        "adjournments": [{"line": 11, "date": "2026-03-10"}],
    }


def test_output_is_deterministic_and_json_compatible():
    first = extract_minutes_records(MINUTES)
    second = extract_minutes_records(MINUTES)
    assert first == second
    assert json.loads(json.dumps(first)) == first


def test_empty_text_yields_empty_records():
    assert extract_minutes_records("") == {
        "motions": [],
        "roll_calls": [],
        "adjournments": [],
    }


@pytest.mark.parametrize("value", [None, 42, b"Motion 1", ["Motion 1"]])
def test_rejects_non_string_input(value):
    with pytest.raises(TypeError):
        extract_minutes_records(value)


@pytest.mark.parametrize(
    ("line", "kind", "identifier"),
    [
        ("Motion 12 was seconded.", "motion", "12"),
        ("MOTION NO. 2026-3.", "motion", "2026-3"),
        ("motion number M-44 failed", "motion", "M-44"),
        ("Resolution No. 26/118, as presented", "resolution", "26/118"),
        ("Ordinance 2026.4 on first reading", "ordinance", "2026.4"),
    ],
)
def test_motion_identifier_formats(line, kind, identifier):
    assert extract_minutes_records(line)["motions"] == [
        {"kind": kind, "id": identifier, "line": 1}
    ]


def test_prose_motions_without_identifier_are_ignored():
    text = "Motion to approve the minutes.\nA resolution honoring volunteers was read."
    assert extract_minutes_records(text)["motions"] == []


def test_repeated_motion_identifiers_keep_first_line():
    text = "Motion 7 introduced.\nDiscussion of Motion 7.\nResolution 7 noted."
    assert extract_minutes_records(text)["motions"] == [
        {"kind": "motion", "id": "7", "line": 1},
        {"kind": "resolution", "id": "7", "line": 3},
    ]


@pytest.mark.parametrize(
    ("line", "counts"),
    [
        ("Ayes: 7", {"yes": 7}),
        ("Yeas = 3, Nays = 1", {"yes": 3, "no": 1}),
        ("YES: 4 NO: 0 RECUSED: 1", {"yes": 4, "no": 0, "recused": 1}),
        ("Aye 2, Nay 2, Abstentions 1, Excused 2", {"yes": 2, "no": 2, "abstain": 1, "excused": 2}),
        ("Nays: none; Ayes: 5", {"yes": 5, "no": 0}),
        ("Roll call vote: 6-1", {"yes": 6, "no": 1}),
        ("Vote on Motion 14: 5–2", {"yes": 5, "no": 2}),
    ],
)
def test_roll_call_formats(line, counts):
    assert extract_minutes_records(line)["roll_calls"][0]["counts"] == counts


def test_roll_call_without_motion_has_no_motion_id():
    assert extract_minutes_records("Ayes: 3, Nays: 0")["roll_calls"] == [
        {"line": 1, "motion_id": None, "counts": {"yes": 3, "no": 0}}
    ]


def test_motion_and_tally_on_same_line_are_linked():
    text = "Motion 2026-9: Ayes 4, Nays 1"
    assert extract_minutes_records(text)["roll_calls"] == [
        {"line": 1, "motion_id": "2026-9", "counts": {"yes": 4, "no": 1}}
    ]


def test_duplicate_label_on_line_keeps_first_count():
    assert extract_minutes_records("Ayes: 5, Nays: 1, Ayes: 9")["roll_calls"][0][
        "counts"
    ] == {"yes": 5, "no": 1}


@pytest.mark.parametrize(
    "line",
    [
        "There was no objection.",
        "No 3 items were discussed.",
        "Absent: 2",
        "Vote scheduled for 2026-04-14.",
        "Roll call vote on 3/10/2026 postponed.",
        "Members voted to approve.",
    ],
)
def test_lines_without_a_recorded_tally_are_ignored(line):
    assert extract_minutes_records(line)["roll_calls"] == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Meeting adjourned 2026-03-10 at 9:00 p.m.", "2026-03-10"),
        ("Adjourned: 3/9/2026", "2026-03-09"),
        ("ADJOURNMENT - Sept. 2nd, 2026", "2026-09-02"),
        ("The council adjourned on 14 February 2026.", "2026-02-14"),
        ("Adjourned the 1st of May, 2026.", "2026-05-01"),
    ],
)
def test_adjournment_date_formats(line, expected):
    assert extract_minutes_records(line)["adjournments"] == [
        {"line": 1, "date": expected}
    ]


def test_adjournment_without_date_on_line_is_not_inferred():
    text = "Minutes of March 10, 2026\nThe meeting adjourned at 9:14 p.m."
    assert extract_minutes_records(text)["adjournments"] == []


def test_dates_without_adjournment_are_ignored():
    assert extract_minutes_records("Approved on 2026-03-10.")["adjournments"] == []


def test_invalid_calendar_date_is_skipped_for_next_valid_one():
    text = "Adjourned 2/30/2026, corrected to 3/2/2026"
    assert extract_minutes_records(text)["adjournments"] == [
        {"line": 1, "date": "2026-03-02"}
    ]


def test_invalid_only_adjournment_date_is_ignored():
    assert extract_minutes_records("Adjourned 2026-13-01")["adjournments"] == []


def test_crlf_line_endings_report_same_line_numbers():
    unix = "Motion 1\nAyes: 2\nAdjourned 2026-01-05"
    assert extract_minutes_records(unix.replace("\n", "\r\n")) == extract_minutes_records(unix)
