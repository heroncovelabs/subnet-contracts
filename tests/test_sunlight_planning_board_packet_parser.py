from datetime import date

import pytest

from subnet_contracts.sunlight.planning_board_packet_parser import (
    PacketItem,
    parse_planning_packet_text,
)

SOURCE = "https://town.example/pb/2027-03-04/packet.txt"

PACKET = """TOWN OF RIVERTON PLANNING BOARD
Meeting of Thursday, March 4, 2027 at 7:00 PM

1. Smith Minor Subdivision
   Application No. pb-2027-003
   SBL: 45.18-2-33
   Applicant: Smith Family Trust
   SEQR: Type II action
   Public Hearing: March 4, 2027
   Attachments: https://town.example/docs/smith-plat.pdf, narrative.pdf

2. Riverside Commons Site Plan PB-2027-007
   Applicant: Riverside Commons LLC
   Applicant Type: Commercial
   Located at Section 12 Block 3 Lot 4.1 on Route 9.
   SEQRA Classification: Unlisted
   Public hearing scheduled for 3/18/2027.

Item 3: Fire Station Expansion
   Applicant: Town of Riverton
   Parcel 101.5-1-12 (no SBL printed on the application).
   Lead agency review of a Type I action. A public hearing will be held.

4. Approval of minutes
"""


@pytest.fixture
def items():
    return parse_planning_packet_text(PACKET, source_url=SOURCE)


def test_splits_numbered_and_labeled_items(items):
    assert [(item.item_number, item.title) for item in items] == [
        ("1", "Smith Minor Subdivision"),
        ("2", "Riverside Commons Site Plan PB-2027-007"),
        ("3", "Fire Station Expansion"),
        ("4", "Approval of minutes"),
    ]
    assert all(isinstance(item, PacketItem) and item.source_url == SOURCE for item in items)


def test_labeled_item_is_tagged_official(items):
    item = items[0]
    assert item.case_number == "PB-2027-003"
    assert item.sbl == "45.18-2-33"
    assert item.applicant == "Smith Family Trust"
    assert item.applicant_type == "trust"
    assert item.seqr_classification == "type_ii"
    assert item.hearing_date == date(2027, 3, 4)
    assert item.confidence == {
        "case_number": "official_id",
        "sbl": "official_id",
        "applicant_type": "inferred_match",
        "seqr_classification": "official_id",
        "hearing_date": "official_id",
    }


def test_attachment_links_resolve_relative_names(items):
    assert items[0].document_links == (
        "https://town.example/docs/smith-plat.pdf",
        "https://town.example/pb/2027-03-04/narrative.pdf",
    )
    assert items[1].document_links == ()


def test_mixed_official_and_inferred_fields(items):
    item = items[1]
    assert item.case_number == "PB-2027-007"
    assert item.sbl == "12-3-4.1"
    assert item.applicant_type == "business"
    assert item.seqr_classification == "unlisted"
    assert item.hearing_date == date(2027, 3, 18)
    assert item.confidence == {
        "applicant_type": "official_id",
        "case_number": "inferred_match",
        "sbl": "official_id",
        "seqr_classification": "official_id",
        "hearing_date": "official_id",
    }


def test_unlabeled_values_are_inferred(items):
    item = items[2]
    assert item.item_number == "3"
    assert item.case_number is None
    assert item.sbl == "101.5-1-12"
    assert item.applicant_type == "municipal"
    assert item.seqr_classification == "type_i"
    assert item.hearing_date == date(2027, 3, 4)
    assert item.confidence == {
        "applicant_type": "inferred_match",
        "sbl": "inferred_match",
        "seqr_classification": "inferred_match",
        "hearing_date": "inferred_match",
    }


def test_item_without_details_has_empty_fields(items):
    item = items[3]
    assert item.case_number is item.sbl is item.applicant is item.applicant_type is None
    assert item.seqr_classification is item.hearing_date is None
    assert item.document_links == ()
    assert item.confidence == {}


def test_to_dict_is_json_friendly(items):
    data = items[0].to_dict()
    assert data["hearing_date"] == "2027-03-04"
    assert data["document_links"] == list(items[0].document_links)
    assert data["confidence"] == items[0].confidence
    assert items[3].to_dict()["hearing_date"] is None


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Case #ZBA-26-14", "ZBA-26-14"),
        ("File No.: 2027-12", "2027-12"),
        ("PB # 27.004", "27.004"),
        ("Project Number SP-9", "SP-9"),
    ],
)
def test_case_number_labels(line, expected):
    (item,) = parse_planning_packet_text(f"1. Item\n{line}\n", source_url=SOURCE)
    assert item.case_number == expected
    assert item.confidence["case_number"] == "official_id"


def test_bare_case_number_with_hash_is_normalized():
    (item,) = parse_planning_packet_text("1. Lot line change SUB#2027-11\n", source_url=SOURCE)
    assert item.case_number == "SUB-2027-11"
    assert item.confidence["case_number"] == "inferred_match"


@pytest.mark.parametrize(
    "line",
    ["Tax Map No. 12.-3-45", "S-B-L: 12.-3-45", "S.B.L. #12.-3-45", "Section-Block-Lot 12.-3-45"],
)
def test_sbl_labels(line):
    (item,) = parse_planning_packet_text(f"1. Item\n{line}\n", source_url=SOURCE)
    assert item.sbl == "12.-3-45"
    assert item.confidence["sbl"] == "official_id"


def test_phone_numbers_and_dates_are_not_sbls():
    text = "1. Item\nCall 845-555-1212 before 2027-03-04.\n"
    (item,) = parse_planning_packet_text(text, source_url=SOURCE)
    assert item.sbl is None
    assert "sbl" not in item.confidence


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Jane Q. Public", "individual"),
        ("Acme Holdings, Inc.", "business"),
        ("St. Mark's Church", "nonprofit"),
        ("Village of Elmwood", "municipal"),
        ("Estate of John Doe", "trust"),
    ],
)
def test_applicant_type_inferred_from_name(name, expected):
    (item,) = parse_planning_packet_text(f"1. Item\nOwner/Applicant: {name}\n", source_url=SOURCE)
    assert item.applicant == name.rstrip(".")
    assert item.applicant_type == expected
    assert item.confidence["applicant_type"] == "inferred_match"


def test_unrecognized_applicant_type_label_is_kept_verbatim():
    (item,) = parse_planning_packet_text("1. Item\nApplicant Type: Cooperative\n", source_url=SOURCE)
    assert item.applicant is None
    assert item.applicant_type == "cooperative"
    assert item.confidence == {"applicant_type": "official_id"}


def test_type_label_without_seqr_or_action_is_ignored():
    text = "1. Item\nType II subdivision of a corner lot.\n"
    (item,) = parse_planning_packet_text(text, source_url=SOURCE)
    assert item.seqr_classification is None


def test_hearing_mention_without_meeting_date_stays_empty():
    text = "PLANNING BOARD AGENDA\n1. Item\nPublic hearing to be scheduled.\n"
    (item,) = parse_planning_packet_text(text, source_url=SOURCE)
    assert item.hearing_date is None
    assert "hearing_date" not in item.confidence


def test_impossible_hearing_date_falls_back_to_meeting_date():
    text = "Meeting: April 1, 2027\n1. Item\nPublic Hearing: February 30, 2027\n"
    (item,) = parse_planning_packet_text(text, source_url=SOURCE)
    assert item.hearing_date == date(2027, 4, 1)
    assert item.confidence["hearing_date"] == "inferred_match"


def test_url_trailing_punctuation_and_duplicates():
    text = (
        "1. Item\nSee https://town.example/a.pdf. Also (https://town.example/b.pdf)\n"
        "Again https://town.example/a.pdf; plan sheets/C-1.dwg\n"
    )
    (item,) = parse_planning_packet_text(text, source_url=SOURCE)
    assert item.document_links == (
        "https://town.example/a.pdf",
        "https://town.example/b.pdf",
        "https://town.example/pb/2027-03-04/sheets/C-1.dwg",
    )


def test_packet_without_numbered_items_yields_nothing():
    assert parse_planning_packet_text("", source_url=SOURCE) == []
    assert parse_planning_packet_text("Agenda to follow.\n", source_url=SOURCE) == []


def test_parsing_is_deterministic():
    first = parse_planning_packet_text(PACKET, source_url=SOURCE)
    second = parse_planning_packet_text(PACKET, source_url=SOURCE)
    assert [item.to_dict() for item in first] == [item.to_dict() for item in second]


def test_rejects_invalid_arguments():
    with pytest.raises(TypeError):
        parse_planning_packet_text(b"1. Item", source_url=SOURCE)
    with pytest.raises(ValueError):
        parse_planning_packet_text("1. Item", source_url="  ")
    with pytest.raises(TypeError):
        parse_planning_packet_text("1. Item", SOURCE)
