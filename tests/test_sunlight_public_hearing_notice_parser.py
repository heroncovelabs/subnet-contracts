"""Deterministic tests for the municipal public hearing notice parser."""

import dataclasses
import json
from datetime import date, time

import pytest

import subnet_contracts.sunlight.public_hearing_notice_parser as parser_module
from subnet_contracts.sunlight.public_hearing_notice_parser import (
    Contact,
    HearingNotice,
    parse_public_hearing_notice,
)

PROSE_NOTICE = """NOTICE OF PUBLIC HEARING
The Zoning Board of Appeals will hold a public hearing on Tuesday,
January 12, 2027 at 7:00 p.m. in the Council Chambers, 100 Main Street.
Matter: Application 2027-014 for a variance at 12 Oak Ave.
Contact: Jane Doe, Clerk, (555) 123-4567, clerk@springfield.gov
Written comments must be received no later than 5:00 p.m. on
January 8, 2027.
"""

LABELED_NOTICE = """City of Springfield
Zoning Board of Appeals
Hearing Date: March 4, 2027
Time: 6:30 PM
Location: Town Hall, 10 Elm Rd.
Matters:
1. Variance application ZBA-2027-014
2. Site plan review
Contact: Planning Department, planning@springfield.gov
Comment Deadline: 3/1/2027
"""


# --- public surface ---------------------------------------------------------


def test_public_api_exports():
    assert parser_module.__all__ == [
        "Contact",
        "HearingNotice",
        "parse_public_hearing_notice",
    ]


def test_hearing_notice_is_a_frozen_dataclass_with_defaults():
    notice = HearingNotice()
    assert dataclasses.is_dataclass(notice)
    assert notice.hearing_body is None
    assert notice.hearing_date is None
    assert notice.hearing_time is None
    assert notice.location is None
    assert notice.matter_items == ()
    assert notice.contact is None
    assert notice.written_comment_deadline is None
    assert notice.written_comment_deadline_time is None
    assert notice.unparsed_lines == ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        notice.hearing_body = "City Council"


def test_contact_defaults_are_empty():
    contact = Contact()
    assert (contact.name, contact.phone, contact.email, contact.url) == (None, None, None, None)
    assert contact.to_dict() == {"name": None, "phone": None, "email": None, "url": None}


# --- happy paths ------------------------------------------------------------


def test_prose_notice_extracts_every_field():
    notice = parse_public_hearing_notice(PROSE_NOTICE)
    assert notice.hearing_body == "Zoning Board of Appeals"
    assert notice.hearing_date == date(2027, 1, 12)
    assert notice.hearing_time == time(19, 0)
    assert notice.location == "Council Chambers, 100 Main Street"
    assert notice.matter_items == ("Application 2027-014 for a variance at 12 Oak Ave",)
    assert notice.contact == Contact(
        name="Jane Doe",
        phone="(555) 123-4567",
        email="clerk@springfield.gov",
        url=None,
    )
    assert notice.written_comment_deadline == date(2027, 1, 8)
    assert notice.written_comment_deadline_time == time(17, 0)
    assert notice.unparsed_lines == ()


def test_labeled_notice_uses_labels_and_heading_list():
    notice = parse_public_hearing_notice(LABELED_NOTICE)
    assert notice.hearing_body == "Zoning Board of Appeals"
    assert notice.hearing_date == date(2027, 3, 4)
    assert notice.hearing_time == time(18, 30)
    assert notice.location == "Town Hall, 10 Elm Rd"
    assert notice.matter_items == ("Variance application ZBA-2027-014", "Site plan review")
    assert notice.contact == Contact(
        name="Planning Department",
        phone=None,
        email="planning@springfield.gov",
        url=None,
    )
    assert notice.written_comment_deadline == date(2027, 3, 1)
    assert notice.written_comment_deadline_time is None
    assert notice.unparsed_lines == ("City of Springfield",)


def test_notice_without_any_fields_is_entirely_unparsed():
    notice = parse_public_hearing_notice("All interested persons may appear.\nDetails to follow.")
    assert notice.hearing_body is None
    assert notice.hearing_date is None
    assert notice.hearing_time is None
    assert notice.location is None
    assert notice.matter_items == ()
    assert notice.contact is None
    assert notice.written_comment_deadline is None
    assert notice.unparsed_lines == (
        "All interested persons may appear.",
        "Details to follow.",
    )


def test_empty_text_yields_empty_notice():
    assert parse_public_hearing_notice("") == HearingNotice()
    assert parse_public_hearing_notice("   \n\n  \t ") == HearingNotice()


def test_title_only_notice_has_body_and_no_lines_left():
    notice = parse_public_hearing_notice("NOTICE OF PUBLIC HEARING")
    assert notice.hearing_body is None
    assert notice.unparsed_lines == ()


# --- hearing body -----------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("CITY COUNCIL - NOTICE OF PUBLIC HEARING", "CITY COUNCIL"),
        ("NOTICE OF PUBLIC HEARING - ZONING BOARD OF APPEALS", "ZONING BOARD OF APPEALS"),
        ("Town of Brookfield Planning Board — Public Hearing", "Town of Brookfield Planning Board"),
        ("Hearing Body: Conservation Commission", "Conservation Commission"),
        ("Body: Board of Selectmen", "Board of Selectmen"),
    ],
)
def test_hearing_body_from_title_or_label_line(line, expected):
    assert parse_public_hearing_notice(line).hearing_body == expected


def test_hearing_body_from_prose_sentence():
    notice = parse_public_hearing_notice(
        "The Planning Board will conduct a public hearing on May 3, 2027 at 7 PM."
    )
    assert notice.hearing_body == "Planning Board"


def test_hearing_body_from_prose_sentence_in_all_caps():
    notice = parse_public_hearing_notice(
        "THE PLANNING BOARD WILL HOLD A PUBLIC HEARING ON MAY 4, 2027 AT 7 PM."
    )
    assert notice.hearing_body == "PLANNING BOARD"
    assert notice.hearing_date == date(2027, 5, 4)


def test_hearing_body_on_its_own_line_below_the_notice_title():
    notice = parse_public_hearing_notice(
        "NOTICE OF PUBLIC HEARING\nZoning Board of Appeals\nMarch 4, 2027 at 7:00 PM"
    )
    assert notice.hearing_body == "Zoning Board of Appeals"
    assert notice.hearing_date == date(2027, 3, 4)


def test_hearing_body_on_its_own_line_in_all_caps():
    notice = parse_public_hearing_notice(
        "NOTICE OF PUBLIC HEARING\nCITY OF SPRINGFIELD PLANNING BOARD\n"
        "Hearing Date: Tuesday, March 4, 2027"
    )
    assert notice.hearing_body == "CITY OF SPRINGFIELD PLANNING BOARD"
    assert notice.hearing_date == date(2027, 3, 4)


def test_repeated_body_line_is_not_left_unparsed():
    notice = parse_public_hearing_notice(
        "PUBLIC HEARING\n"
        "Zoning Board of Appeals\n"
        "The Zoning Board of Appeals will hold a public hearing on April 5, 2027 at 6:30 p.m."
    )
    assert notice.hearing_body == "Zoning Board of Appeals"
    assert notice.unparsed_lines == ()


def test_hearing_body_strips_leading_the():
    assert parse_public_hearing_notice("Body: The City Council").hearing_body == "City Council"


def test_prose_with_ordinary_meeting_verb_does_not_invent_a_body():
    notice = parse_public_hearing_notice("Public hearing on May 3, 2027 at 7 PM.")
    assert notice.hearing_body is None


# --- hearing date and time --------------------------------------------------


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
    assert parse_public_hearing_notice(text).hearing_date == expected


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
    notice = parse_public_hearing_notice(
        f"The hearing is on June 1, 2027 at {phrase} in City Hall."
    )
    assert notice.hearing_time == expected


def test_impossible_dates_and_hours_are_ignored():
    notice = parse_public_hearing_notice(
        "The hearing is on February 30, 2027 or March 2, 2027 at 13 p.m."
    )
    assert notice.hearing_date == date(2027, 3, 2)
    assert notice.hearing_time is None


def test_only_impossible_date_yields_no_date():
    notice = parse_public_hearing_notice("The hearing is on February 30, 2027.")
    assert notice.hearing_date is None
    assert notice.unparsed_lines == ("The hearing is on February 30, 2027.",)


def test_leap_days_are_validated_by_calendar():
    # 2027 is not a leap year; 2028 is.
    assert parse_public_hearing_notice("Hearing on 2027-02-29.").hearing_date is None
    assert parse_public_hearing_notice("Hearing on 2028-02-29.").hearing_date == date(2028, 2, 29)
    assert parse_public_hearing_notice("Hearing on 13/40/2027.").hearing_date is None


def test_nearest_time_is_used_for_each_date():
    notice = parse_public_hearing_notice(
        "The hearing opens at 6:00 PM on April 1, 2027 and continues at 10:00 AM on April 2, 2027."
    )
    assert notice.hearing_date == date(2027, 4, 1)
    assert notice.hearing_time == time(18, 0)


def test_hearing_cue_is_preferred_over_an_earlier_publication_date():
    notice = parse_public_hearing_notice(
        "Posted December 1, 2026.\nThe public hearing will be held on December 15, 2026 at 6 PM."
    )
    assert notice.hearing_date == date(2026, 12, 15)
    assert notice.hearing_time == time(18, 0)
    assert notice.unparsed_lines == ("Posted December 1, 2026.",)


def test_labeled_date_wins_over_prose_date():
    notice = parse_public_hearing_notice(
        "Hearing Date: 2027-03-04\nWritten comments must be received by March 1, 2027."
    )
    assert notice.hearing_date == date(2027, 3, 4)
    assert notice.written_comment_deadline == date(2027, 3, 1)


def test_labeled_time_is_used_when_the_sentence_carries_none():
    notice = parse_public_hearing_notice("When: August 3, 2027\nTime: noon\nWhere: Library Annex")
    assert notice.hearing_date == date(2027, 8, 3)
    assert notice.hearing_time == time(12, 0)
    assert notice.location == "Library Annex"


def test_time_label_alone_does_not_invent_a_date():
    notice = parse_public_hearing_notice("Time: 6:00 PM\nLocation: Town Hall")
    assert notice.hearing_date is None
    assert notice.hearing_time == time(18, 0)


def test_bare_date_header_line_is_used():
    notice = parse_public_hearing_notice(
        "NOTICE OF PUBLIC HEARING\nTuesday, January 12, 2027 at 7:00 p.m.\nCouncil Chambers"
    )
    assert notice.hearing_date == date(2027, 1, 12)
    assert notice.hearing_time == time(19, 0)


def test_hard_wrapped_prose_is_joined():
    notice = parse_public_hearing_notice(
        "A hearing will be held on\nNovember 4,\n2027 at\n7:30 p.m. in\nRoom 204."
    )
    assert notice.hearing_date == date(2027, 11, 4)
    assert notice.hearing_time == time(19, 30)
    assert notice.location == "Room 204"
    assert notice.unparsed_lines == ()


# --- location ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Location: Town Hall, 10 Elm Rd.", "Town Hall, 10 Elm Rd"),
        ("Place: Council Chambers", "Council Chambers"),
        ("Where: Library Annex", "Library Annex"),
        ("Venue: Room 204", "Room 204"),
        ("Address: 100 Main Street", "100 Main Street"),
    ],
)
def test_location_labels(line, expected):
    assert parse_public_hearing_notice(line).location == expected


def test_location_from_prose_skips_a_time_after_at():
    notice = parse_public_hearing_notice(
        "The Planning Board will meet at 7 PM on Feb. 3rd, 2027 at 100 Main Street "
        "to consider APN 123-456-789."
    )
    assert notice.location == "100 Main Street"
    assert notice.hearing_date == date(2027, 2, 3)
    assert notice.hearing_time == time(19, 0)


def test_location_from_place_phrase_in_hearing_sentence():
    notice = parse_public_hearing_notice(
        "Hearing on Tuesday, January 12, 2027 at 7:00 p.m. in the Council Chambers, "
        "100 Main St. & Oak Ave."
    )
    assert notice.location == "Council Chambers, 100 Main St. & Oak Ave"


def test_location_header_line_after_a_date_line():
    notice = parse_public_hearing_notice(
        "PUBLIC HEARING\nMarch 4, 2027, 7:00 PM\n100 Main Street, Springfield"
    )
    assert notice.hearing_date == date(2027, 3, 4)
    assert notice.hearing_time == time(19, 0)
    assert notice.location == "100 Main Street, Springfield"


def test_location_not_guessed_from_an_unrelated_sentence():
    notice = parse_public_hearing_notice(
        "Public hearing on March 3, 2027 at 6 PM.\nSome more text here about Room 204 usage."
    )
    assert notice.location is None
    assert notice.unparsed_lines == ("Some more text here about Room 204 usage.",)


# --- matter items -----------------------------------------------------------


def test_matter_items_from_label_separated_by_semicolons():
    notice = parse_public_hearing_notice("Matter: Ordinance 2027-01; Ordinance 2027-02")
    assert notice.matter_items == ("Ordinance 2027-01", "Ordinance 2027-02")


def test_matter_items_from_heading_and_bullets():
    notice = parse_public_hearing_notice(
        "Matters:\n1. Ordinance 2027-01\n2. Ordinance 2027-02\n3) Site plan review"
    )
    assert notice.matter_items == ("Ordinance 2027-01", "Ordinance 2027-02", "Site plan review")


def test_dash_and_bullet_markers_are_accepted():
    notice = parse_public_hearing_notice("- First matter\n* Second matter\n• Third matter")
    assert notice.matter_items == ("First matter", "Second matter", "Third matter")


def test_duplicate_matter_items_are_removed_in_order():
    notice = parse_public_hearing_notice(
        "Matter: A-1\nMatter: B-2\nMatter: A-1",
    )
    assert notice.matter_items == ("A-1", "B-2")


def test_matter_item_from_prose_after_to_consider():
    notice = parse_public_hearing_notice(
        "The Planning Board will hold a public hearing regarding an application by "
        "Acme LLC for a special use permit."
    )
    assert notice.matter_items == ("an application by Acme LLC for a special use permit",)


def test_matters_label_with_empty_value_is_not_an_item():
    notice = parse_public_hearing_notice("Matters:\nLocation: Town Hall")
    assert notice.matter_items == ()
    assert notice.location == "Town Hall"


def test_parenthesized_and_lettered_bullets_are_accepted():
    notice = parse_public_hearing_notice("(1) First matter\n(2) Second matter")
    assert notice.matter_items == ("First matter", "Second matter")
    notice = parse_public_hearing_notice("a) First matter\nb) Second matter")
    assert notice.matter_items == ("First matter", "Second matter")


def test_agenda_heading_opens_a_list():
    notice = parse_public_hearing_notice("Agenda:\n- Item one\n- Item two")
    assert notice.matter_items == ("Item one", "Item two")
    assert notice.unparsed_lines == ()


# --- contact ----------------------------------------------------------------


def test_contact_label_with_name_phone_and_email():
    notice = parse_public_hearing_notice(
        "Contact: Jane Doe, Clerk, (555) 123-4567, clerk@springfield.gov"
    )
    assert notice.contact == Contact(
        name="Jane Doe",
        phone="(555) 123-4567",
        email="clerk@springfield.gov",
        url=None,
    )


def test_contact_office_with_only_an_email():
    notice = parse_public_hearing_notice("Contact: Planning Department, planning@springfield.gov")
    assert notice.contact == Contact(
        name="Planning Department", phone=None, email="planning@springfield.gov", url=None
    )


def test_contact_from_prose_sentence():
    notice = parse_public_hearing_notice(
        "For more information, please contact Jane Doe at (555) 123-4567."
    )
    assert notice.contact == Contact(
        name="Jane Doe", phone="(555) 123-4567", email=None, url=None
    )


def test_contact_from_questions_sentence():
    notice = parse_public_hearing_notice(
        "Questions may be directed to the Town Clerk at 555-555-0100."
    )
    assert notice.contact == Contact(
        name="Town Clerk", phone="(555) 555-0100", email=None, url=None
    )


def test_contact_with_url():
    notice = parse_public_hearing_notice("Contact: https://springfield.gov/hearings")
    assert notice.contact == Contact(
        name=None, phone=None, email=None, url="https://springfield.gov/hearings"
    )


def test_phone_only_contact_has_no_name():
    notice = parse_public_hearing_notice("Contact: (555) 123-4567")
    assert notice.contact == Contact(name=None, phone="(555) 123-4567", email=None, url=None)


def test_contact_information_label_variant():
    notice = parse_public_hearing_notice(
        "Contact Information: Town Clerk, clerk@town.gov"
    )
    assert notice.contact.name == "Town Clerk"
    assert notice.contact.email == "clerk@town.gov"


# --- written comment deadline -----------------------------------------------


@pytest.mark.parametrize(
    ("cue", "day"),
    [
        ("until", date(2027, 10, 2)),
        ("on or before", date(2027, 10, 2)),
        ("by", date(2027, 10, 2)),
        ("no later than", date(2027, 10, 2)),
        ("prior to", date(2027, 10, 2)),
    ],
)
def test_deadline_cues(cue, day):
    notice = parse_public_hearing_notice(
        f"Written comments will be accepted {cue} October 2, 2027."
    )
    assert notice.written_comment_deadline == day


def test_deadline_takes_the_nearest_time():
    notice = parse_public_hearing_notice(
        "Written comments must be received no later than 5:00 p.m. on January 8, 2027."
    )
    assert notice.written_comment_deadline == date(2027, 1, 8)
    assert notice.written_comment_deadline_time == time(17, 0)


def test_comment_sentence_without_a_deadline_cue_is_not_a_deadline():
    notice = parse_public_hearing_notice(
        "Comments will be heard at the public hearing on May 3, 2027 at 7 PM."
    )
    assert notice.written_comment_deadline is None
    assert notice.hearing_date == date(2027, 5, 3)
    assert notice.hearing_time == time(19, 0)


def test_comment_deadline_label_is_used_directly():
    notice = parse_public_hearing_notice("Comment Deadline: 3/1/2027")
    assert notice.written_comment_deadline == date(2027, 3, 1)
    assert notice.unparsed_lines == ()


def test_comment_deadline_label_with_time():
    notice = parse_public_hearing_notice("Written Comment Deadline: 4:30 PM on March 1, 2027")
    assert notice.written_comment_deadline == date(2027, 3, 1)
    assert notice.written_comment_deadline_time == time(16, 30)


# --- HTML entity normalization ----------------------------------------------


def test_html_entities_are_unescaped_before_parsing():
    notice = parse_public_hearing_notice(
        "NOTICE OF PUBLIC HEARING &mdash; ZONING BOARD OF APPEALS\n"
        "Hearing on Tuesday, January 12, 2027 at 7:00 p.m.&#160;in the Council Chambers, "
        "100 Main St. &amp; Oak Ave.\n"
        "Written comments by January 8, 2027."
    )
    assert notice.hearing_body == "ZONING BOARD OF APPEALS"
    assert notice.hearing_date == date(2027, 1, 12)
    assert notice.hearing_time == time(19, 0)
    assert notice.location == "Council Chambers, 100 Main St. & Oak Ave"
    assert notice.written_comment_deadline == date(2027, 1, 8)


def test_numeric_character_references_are_unescaped():
    notice = parse_public_hearing_notice(
        "Location: Town&#160;Hall, 10&#8217; Elm &#38; Oak St."
    )
    # The trailing sentence period is not part of the location.
    assert notice.location == "Town Hall, 10’ Elm & Oak St"


def test_entity_normalized_text_matches_plain_text_notice():
    text = "NOTICE OF PUBLIC HEARING\nLocation: Town Hall &amp; Annex\nHearing Date: March 4, 2027"
    plain = text.replace("&amp;", "&")
    assert parse_public_hearing_notice(text) == parse_public_hearing_notice(plain)


# --- unparsed lines ---------------------------------------------------------


def test_unparsed_lines_keep_original_order_and_collapse_whitespace():
    notice = parse_public_hearing_notice(
        "First   extra    line.\nHearing Date: March 4, 2027\nSecond \t extra line."
    )
    assert notice.hearing_date == date(2027, 3, 4)
    assert notice.unparsed_lines == ("First extra line.", "Second extra line.")


def test_blank_lines_are_not_reported_as_unparsed():
    notice = parse_public_hearing_notice("\n\nLocation: Town Hall\n\n\nExtra note.\n\n")
    assert notice.location == "Town Hall"
    assert notice.unparsed_lines == ("Extra note.",)


def test_recognized_lines_are_not_repeated_in_unparsed_lines():
    notice = parse_public_hearing_notice(LABELED_NOTICE)
    for line in notice.unparsed_lines:
        assert "Hearing Date" not in line
        assert "Time:" not in line
        assert "Location" not in line
        assert "Variance" not in line


def test_unparsed_lines_is_a_tuple_of_strings():
    notice = parse_public_hearing_notice("Unrelated notice text.")
    assert isinstance(notice.unparsed_lines, tuple)
    assert all(isinstance(line, str) for line in notice.unparsed_lines)


# --- input normalization and determinism -----------------------------------


def test_crlf_and_cr_line_endings_parse_identically():
    unix = PROSE_NOTICE
    windows = unix.replace("\n", "\r\n")
    classic = unix.replace("\n", "\r")
    expected = parse_public_hearing_notice(unix)
    assert parse_public_hearing_notice(windows) == expected
    assert parse_public_hearing_notice(classic) == expected


def test_parsing_is_deterministic():
    first = parse_public_hearing_notice(PROSE_NOTICE)
    second = parse_public_hearing_notice(PROSE_NOTICE)
    assert first == second


def test_to_dict_is_json_compatible_and_complete():
    notice = parse_public_hearing_notice(PROSE_NOTICE)
    payload = notice.to_dict()
    assert json.loads(json.dumps(payload)) == payload
    assert payload == {
        "hearing_body": "Zoning Board of Appeals",
        "hearing_date": "2027-01-12",
        "hearing_time": "19:00",
        "location": "Council Chambers, 100 Main Street",
        "matter_items": ["Application 2027-014 for a variance at 12 Oak Ave"],
        "contact": {
            "name": "Jane Doe",
            "phone": "(555) 123-4567",
            "email": "clerk@springfield.gov",
            "url": None,
        },
        "written_comment_deadline": "2027-01-08",
        "written_comment_deadline_time": "17:00",
        "unparsed_lines": [],
    }


def test_to_dict_of_empty_notice_is_all_none_or_empty_lists():
    payload = HearingNotice().to_dict()
    assert payload == {
        "hearing_body": None,
        "hearing_date": None,
        "hearing_time": None,
        "location": None,
        "matter_items": [],
        "contact": None,
        "written_comment_deadline": None,
        "written_comment_deadline_time": None,
        "unparsed_lines": [],
    }


def test_input_string_is_not_mutated():
    text = PROSE_NOTICE
    snapshot = str(text)
    parse_public_hearing_notice(text)
    assert text == snapshot


def test_to_dict_returns_fresh_lists():
    notice = parse_public_hearing_notice(PROSE_NOTICE)
    payload = notice.to_dict()
    payload["matter_items"].append("Extra")
    payload["unparsed_lines"].append("Extra")
    assert notice.matter_items == ("Application 2027-014 for a variance at 12 Oak Ave",)
    assert notice.unparsed_lines == ()


@pytest.mark.parametrize("value", [None, b"notice", 42, ["line"]])
def test_non_string_input_raises_type_error(value):
    with pytest.raises(TypeError, match="text"):
        parse_public_hearing_notice(value)


# --- combined realistic notices --------------------------------------------


def test_full_notice_with_every_kind_of_line():
    notice = parse_public_hearing_notice(
        "TOWN OF RIVERTON\n"
        "NOTICE OF PUBLIC HEARING\n"
        "The Town of Riverton Planning Board will hold a public hearing on\n"
        "Thursday, February 18, 2027 at 6:30 p.m. in the Town Hall Annex,\n"
        "12 Elm Street, Riverton.\n"
        "The Board will consider the following:\n"
        "1. Special use permit application PB-2027-004 for 44 River Road\n"
        "2. Site plan review for the Mill Street subdivision\n"
        "Written comments may be submitted to the Town Clerk at\n"
        "clerk@riverton.example.gov or (555) 555-0111 no later than\n"
        "4:00 p.m. on February 12, 2027.\n"
        "All interested persons are invited to attend.\n"
    )
    assert notice.hearing_body == "Town of Riverton Planning Board"
    assert notice.hearing_date == date(2027, 2, 18)
    assert notice.hearing_time == time(18, 30)
    assert notice.location == "Town Hall Annex, 12 Elm Street, Riverton"
    assert notice.matter_items == (
        "Special use permit application PB-2027-004 for 44 River Road",
        "Site plan review for the Mill Street subdivision",
    )
    assert notice.contact == Contact(
        name="Town Clerk",
        phone="(555) 555-0111",
        email="clerk@riverton.example.gov",
        url=None,
    )
    assert notice.written_comment_deadline == date(2027, 2, 12)
    assert notice.written_comment_deadline_time == time(16, 0)
    assert notice.unparsed_lines == (
        "TOWN OF RIVERTON",
        "The Board will consider the following:",
        "All interested persons are invited to attend.",
    )


def test_sparse_notice_keeps_unparsed_reminder_text():
    notice = parse_public_hearing_notice(
        "NOTICE OF PUBLIC HEARING\n"
        "Hearing Date: May 4, 2027\n"
        "Location: Council Chambers\n"
        "Reasonable accommodations are available upon request.\n"
    )
    assert notice.hearing_date == date(2027, 5, 4)
    assert notice.location == "Council Chambers"
    assert notice.hearing_body is None
    assert notice.unparsed_lines == ("Reasonable accommodations are available upon request.",)
