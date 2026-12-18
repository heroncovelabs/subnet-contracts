import dataclasses
import json
from datetime import date

import pytest

from subnet_contracts.sunlight.tuxedo_adapter import (
    DOCUMENT_TYPES,
    METHODOLOGY_VERSION,
    TOWN_OF_TUXEDO,
    VILLAGE_OF_TUXEDO_PARK,
    TuxedoBody,
    classify_tuxedo_body,
    normalize_tuxedo_packets,
)

VILLAGE_BASE = "https://village.example.gov/boards/planning/"
TOWN_BASE = "https://town.example.gov/documents/"


def _village_index():
    return {
        "jurisdiction": "Village of Tuxedo Park",
        "body": "Planning Board",
        "base_url": VILLAGE_BASE,
        "documents": [
            "2026-03-10%20Planning%20Board%20Agenda.pdf",
            {"href": "minutes/PB_Minutes_03-10-2026.pdf", "text": "Minutes"},
            {"url": "https://village.example.gov/files/packet.pdf",
             "title": "Agenda Packet - April 14, 2026"},
        ],
    }


def _town_meetings():
    return {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "meetings": [
            {
                "date": "02/09/2026",
                "agenda_url": TOWN_BASE + "agenda.pdf",
                "minutes_url": TOWN_BASE + "minutes.pdf",
                "packet_url": TOWN_BASE + "packet.pdf",
            }
        ],
    }


# --- classify_tuxedo_body -------------------------------------------------


@pytest.mark.parametrize(
    "label, jurisdiction, expected",
    [
        ("Board of Trustees", None, TuxedoBody(VILLAGE_OF_TUXEDO_PARK, "board_of_trustees")),
        ("Town Board", None, TuxedoBody(TOWN_OF_TUXEDO, "town_board")),
        ("Village of Tuxedo Park Planning Board", None,
         TuxedoBody(VILLAGE_OF_TUXEDO_PARK, "planning_board")),
        ("Town of Tuxedo Planning Board", None, TuxedoBody(TOWN_OF_TUXEDO, "planning_board")),
        ("ZBA", "Town of Tuxedo", TuxedoBody(TOWN_OF_TUXEDO, "zoning_board_of_appeals")),
        ("Zoning Board of Appeals", "Village of Tuxedo Park",
         TuxedoBody(VILLAGE_OF_TUXEDO_PARK, "zoning_board_of_appeals")),
        ("Board of Architectural Review", "Tuxedo Park",
         TuxedoBody(VILLAGE_OF_TUXEDO_PARK, "board_of_architectural_review")),
        ("Conservation Board", "Town of Tuxedo", TuxedoBody(TOWN_OF_TUXEDO, "conservation_board")),
        ("  PLANNING\tboard ", "town of tuxedo", TuxedoBody(TOWN_OF_TUXEDO, "planning_board")),
    ],
)
def test_classify_known_bodies(label, jurisdiction, expected):
    assert classify_tuxedo_body(label, jurisdiction) == expected


def test_classify_explicit_jurisdiction_wins_over_label():
    result = classify_tuxedo_body("Village Planning Board", "Town of Tuxedo")
    assert result == TuxedoBody(TOWN_OF_TUXEDO, "planning_board")


def test_classify_unknown_and_malformed_labels():
    assert classify_tuxedo_body("Planning Board") == TuxedoBody(None, "planning_board")
    assert classify_tuxedo_body("Special Committee", "Town of Tuxedo") == TuxedoBody(
        TOWN_OF_TUXEDO, "other"
    )
    assert classify_tuxedo_body(None) == TuxedoBody(None, "other")
    assert classify_tuxedo_body(42, ["Village"]) == TuxedoBody(None, "other")


# --- normalize_tuxedo_packets: normal cases -------------------------------


def test_pdf_link_index_resolves_relative_links_and_dates():
    snapshot = normalize_tuxedo_packets([_village_index()])
    assert snapshot.methodology_version == METHODOLOGY_VERSION
    assert snapshot.skipped == {}
    summary = [(r.document_type, r.meeting_date, r.url) for r in snapshot.records]
    assert summary == [
        ("agenda", "2026-03-10",
         "https://village.example.gov/boards/planning/2026-03-10%20Planning%20Board%20Agenda.pdf"),
        ("minutes", "2026-03-10",
         "https://village.example.gov/boards/planning/minutes/PB_Minutes_03-10-2026.pdf"),
        ("board_packet", "2026-04-14", "https://village.example.gov/files/packet.pdf"),
    ]
    for record in snapshot.records:
        assert record.jurisdiction == VILLAGE_OF_TUXEDO_PARK
        assert record.body == "planning_board"
        assert record.media_type == "application/pdf"
        assert record.record_id.startswith("tuxedo-")


def test_dated_board_packets_expand_meeting_links():
    snapshot = normalize_tuxedo_packets([_town_meetings()])
    assert [(r.document_type, r.meeting_date) for r in snapshot.records] == [
        ("agenda", "2026-02-09"),
        ("minutes", "2026-02-09"),
        ("board_packet", "2026-02-09"),
    ]
    assert {r.body for r in snapshot.records} == {"town_board"}
    assert {r.jurisdiction for r in snapshot.records} == {TOWN_OF_TUXEDO}


def test_records_sorted_across_jurisdictions_with_undated_last():
    undated = {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "documents": [TOWN_BASE + "Fee%20Schedule.pdf"],
    }
    snapshot = normalize_tuxedo_packets([undated, _village_index(), _town_meetings()])
    keys = [(r.jurisdiction, r.meeting_date) for r in snapshot.records]
    assert keys == [
        (TOWN_OF_TUXEDO, "2026-02-09"),
        (TOWN_OF_TUXEDO, "2026-02-09"),
        (TOWN_OF_TUXEDO, "2026-02-09"),
        (TOWN_OF_TUXEDO, None),
        (VILLAGE_OF_TUXEDO_PARK, "2026-03-10"),
        (VILLAGE_OF_TUXEDO_PARK, "2026-03-10"),
        (VILLAGE_OF_TUXEDO_PARK, "2026-04-14"),
    ]
    assert snapshot.dated_count == 6
    assert snapshot.records[3].document_type == "other"


def test_single_mapping_payload_is_accepted():
    assert normalize_tuxedo_packets(_town_meetings()) == normalize_tuxedo_packets(
        [_town_meetings()]
    )


def test_output_is_deterministic_regardless_of_input_order():
    forward = normalize_tuxedo_packets([_village_index(), _town_meetings()])
    backward = normalize_tuxedo_packets([_town_meetings(), _village_index()])
    assert forward == backward
    assert json.dumps(forward.to_dict(), sort_keys=True) == json.dumps(
        backward.to_dict(), sort_keys=True
    )


def test_record_id_is_stable_and_unique():
    first = normalize_tuxedo_packets([_village_index()])
    second = normalize_tuxedo_packets([_village_index()])
    ids = [r.record_id for r in first.records]
    assert ids == [r.record_id for r in second.records]
    assert len(set(ids)) == len(ids)
    assert all(len(i) == len("tuxedo-") + 16 for i in ids)


def test_to_dict_summary_counts():
    data = normalize_tuxedo_packets([_village_index(), _town_meetings()]).to_dict()
    assert data["record_count"] == 6
    assert data["dated_count"] == 6
    assert data["counts_by_document_type"] == {
        "agenda": 2, "minutes": 2, "board_packet": 2,
        "resolution": 0, "notice": 0, "other": 0,
    }
    assert list(data["counts_by_document_type"]) == list(DOCUMENT_TYPES)
    assert data["skipped"] == {}
    assert set(data["records"][0]) == {
        "record_id", "jurisdiction", "body", "document_type",
        "meeting_date", "url", "media_type",
    }


def test_snapshot_records_are_frozen():
    record = normalize_tuxedo_packets([_town_meetings()]).records[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.url = "https://elsewhere.example.gov/"


# --- dates ----------------------------------------------------------------


@pytest.mark.parametrize(
    "entry, expected",
    [
        ({"url": TOWN_BASE + "a.pdf", "date": "2026-01-05"}, "2026-01-05"),
        ({"url": TOWN_BASE + "a.pdf", "meeting_date": "1/5/2026"}, "2026-01-05"),
        ({"url": TOWN_BASE + "a.pdf", "date": date(2026, 1, 5)}, "2026-01-05"),
        ({"url": TOWN_BASE + "a.pdf", "title": "Meeting of January 5th, 2026"}, "2026-01-05"),
        ({"url": TOWN_BASE + "a.pdf", "title": "Sept. 8 2025 Agenda"}, "2025-09-08"),
        ({"url": TOWN_BASE + "Agenda_1-5-26.pdf"}, "2026-01-05"),
        ({"url": TOWN_BASE + "Agenda_20260105.pdf"}, "2026-01-05"),
        ({"url": TOWN_BASE + "Minutes_Dec_1_2025.pdf"}, "2025-12-01"),
        ({"url": TOWN_BASE + "a.pdf", "date": "2026-02-30", "title": "March 2, 2026"},
         "2026-03-02"),
        ({"url": TOWN_BASE + "Local%20Law%2012.pdf"}, None),
        ({"url": TOWN_BASE + "a.pdf", "date": 20260105}, None),
    ],
)
def test_meeting_date_sources(entry, expected):
    payload = {"jurisdiction": "Town of Tuxedo", "body": "Town Board", "documents": [entry]}
    (record,) = normalize_tuxedo_packets([payload]).records
    assert record.meeting_date == expected


def test_explicit_date_takes_precedence_over_title_and_file_name():
    payload = {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "documents": [{
            "url": TOWN_BASE + "Agenda_2025-11-03.pdf",
            "title": "Agenda October 6, 2025",
            "date": "2025-12-01",
        }],
    }
    (record,) = normalize_tuxedo_packets([payload]).records
    assert record.meeting_date == "2025-12-01"


# --- document types and media types ---------------------------------------


@pytest.mark.parametrize(
    "entry, expected",
    [
        ({"url": TOWN_BASE + "x.pdf", "type": "Minutes"}, "minutes"),
        ({"url": TOWN_BASE + "x.pdf", "type": "board packet"}, "board_packet"),
        ({"url": TOWN_BASE + "x.pdf", "title": "Resolution 2026-14"}, "resolution"),
        ({"url": TOWN_BASE + "x.pdf", "title": "Notice of Public Hearing"}, "notice"),
        ({"url": TOWN_BASE + "Public_Hearing_Notice.pdf"}, "notice"),
        ({"url": TOWN_BASE + "Agenda%20Packet.pdf"}, "board_packet"),
        ({"url": TOWN_BASE + "Draft_Minutes.pdf"}, "minutes"),
        ({"url": TOWN_BASE + "budget.pdf"}, "other"),
    ],
)
def test_document_type_classification(entry, expected):
    payload = {"jurisdiction": "Town of Tuxedo", "body": "Town Board", "documents": [entry]}
    (record,) = normalize_tuxedo_packets([payload]).records
    assert record.document_type == expected


@pytest.mark.parametrize(
    "path, expected",
    [
        ("a.PDF", "application/pdf"),
        ("a.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("agenda.html", "text/html"),
        ("download?id=17", None),
    ],
)
def test_media_type_from_extension(path, expected):
    payload = {"jurisdiction": "Town of Tuxedo", "body": "Town Board", "documents": [TOWN_BASE + path]}
    (record,) = normalize_tuxedo_packets([payload]).records
    assert record.media_type == expected


# --- edge cases -----------------------------------------------------------


def test_urls_are_canonicalized_and_duplicates_counted():
    payload = {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "documents": [
            "HTTPS://Town.Example.GOV/documents/agenda.pdf#page=2",
            "https://town.example.gov/documents/agenda.pdf",
        ],
    }
    snapshot = normalize_tuxedo_packets([payload])
    assert [r.url for r in snapshot.records] == ["https://town.example.gov/documents/agenda.pdf"]
    assert snapshot.skipped == {"duplicate_url": 1}


def test_unusable_entries_are_counted_not_raised():
    payloads = [
        "not a payload",
        None,
        {
            "jurisdiction": "Town of Tuxedo",
            "body": "Town Board",
            "documents": [
                "mailto:clerk@example.gov",
                "javascript:void(0)",
                "",
                {"title": "Agenda"},
                123,
                None,
                "relative/agenda.pdf",
            ],
            "meetings": ["2026-01-01", {"date": "2026-01-05", "agenda_url": None}],
        },
        {"body": "Planning Board", "documents": [TOWN_BASE + "agenda.pdf"]},
    ]
    snapshot = normalize_tuxedo_packets(payloads)
    assert snapshot.records == ()
    assert snapshot.skipped == {
        "malformed_payload": 2,
        "malformed_entry": 3,
        "invalid_url": 6,
        "unknown_jurisdiction": 1,
    }


def test_empty_inputs_produce_empty_snapshot():
    assert normalize_tuxedo_packets([]).records == ()
    snapshot = normalize_tuxedo_packets([{"jurisdiction": "Town of Tuxedo", "documents": "x"}])
    assert snapshot.records == ()
    assert snapshot.skipped == {}
    assert snapshot.to_dict()["counts_by_document_type"] == {name: 0 for name in DOCUMENT_TYPES}


def test_entry_body_overrides_payload_body():
    payload = {
        "jurisdiction": "Village of Tuxedo Park",
        "body": "Board of Trustees",
        "documents": [
            {"url": VILLAGE_BASE + "bar.pdf", "body": "Board of Architectural Review"},
            {"url": VILLAGE_BASE + "trustees.pdf"},
        ],
    }
    bodies = {r.url.rsplit("/", 1)[-1]: r.body for r in normalize_tuxedo_packets([payload]).records}
    assert bodies == {"bar.pdf": "board_of_architectural_review",
                      "trustees.pdf": "board_of_trustees"}


def test_free_text_and_personal_fields_never_reach_output():
    payload = {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "documents": [{
            "url": TOWN_BASE + "minutes.pdf",
            "title": "Minutes recorded by Clerk Placeholder Person",
            "author": "Placeholder Person",
            "attendees": ["Placeholder Person", "Another Placeholder"],
            "commentary": "partisan remark",
        }],
    }
    serialized = json.dumps(normalize_tuxedo_packets([payload]).to_dict())
    for forbidden in ("Placeholder", "Person", "Clerk", "partisan", "attendees", "author"):
        assert forbidden not in serialized
