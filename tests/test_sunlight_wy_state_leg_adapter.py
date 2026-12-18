import copy
import json

import pytest

from subnet_contracts.sunlight.wy_state_leg_adapter import (
    diff_wy_bills,
    normalize_wy_bill,
)

BILL_ID = "WY-2025-HB0001"
BILL_URL = "https://wyoleg.gov/Legislation/2025/HB0001"
FISCAL_NOTE_URL = BILL_URL + "/FiscalNote"


def _reverse_order(value):
    if isinstance(value, dict):
        return {key: _reverse_order(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [_reverse_order(item) for item in value]
    return value


def test_flat_payload_produces_exact_canonical_record():
    raw = {
        "bill_number": "HB0001",
        "session": 2025,
        "title": "  An Act   relating to education. ",
        "summary": " Updates   education funding. ",
        "status": " Introduced ",
        "updated_at": "2025-01-02T03:04:05Z",
    }

    assert normalize_wy_bill(raw) == {
        "record_type": "state_legislation",
        "jurisdiction_id": "wy",
        "jurisdiction_kind": "legislature",
        "state": "WY",
        "session": "2025",
        "bill_id": BILL_ID,
        "bill_number": "HB0001",
        "chamber": "house",
        "classification": "bill",
        "title": "An Act relating to education.",
        "summary": "Updates education funding.",
        "status": "Introduced",
        "official_url": BILL_URL,
        "interim_committee": None,
        "fiscal_note": None,
        "methodology_version": "sunlight.wy-state-legislation.v1",
    }


def test_nested_payload_with_committee_and_fiscal_note():
    raw = {
        "bill": {
            "bill_number": "HB 1",
            "session": "2025 General Session",
            "title": "Nested title",
            "status": {"description": "In committee"},
        },
        "interim_committee": {"committee_id": "h01", "name": "House Judiciary"},
        "fiscal_note": {
            "summary": "No impact",
            "fiscal_impact": 0,
            "date": "2025-02-01",
        },
    }

    record = normalize_wy_bill(raw)

    assert record["bill_id"] == BILL_ID
    assert record["session"] == "2025"
    assert record["status"] == "In committee"
    assert record["interim_committee"] == {
        "committee_id": "H01",
        "name": "House Judiciary",
        "session": "2025",
        "official_url": "https://wyoleg.gov/Committees/Interim/2025/H01",
    }
    assert record["fiscal_note"] == {
        "official_url": FISCAL_NOTE_URL,
        "summary": "No impact",
        "fiscal_impact": 0,
        "date": "2025-02-01",
    }


def test_optional_committee_and_fiscal_note_arguments():
    base = {"bill_number": "HB1", "session": 2025}

    positional = normalize_wy_bill(
        base,
        {"committee_id": "H01", "name": "House Judiciary"},
        {"summary": "Positional note"},
    )
    assert positional["interim_committee"] == {
        "committee_id": "H01",
        "name": "House Judiciary",
        "session": "2025",
        "official_url": "https://wyoleg.gov/Committees/Interim/2025/H01",
    }
    assert positional["fiscal_note"] == {
        "official_url": FISCAL_NOTE_URL,
        "summary": "Positional note",
        "fiscal_impact": None,
        "date": None,
    }

    keyword = normalize_wy_bill(
        base,
        interim_committee={"committee_id": "S01"},
        fiscal_note={"summary": "Keyword note"},
    )
    assert keyword["interim_committee"]["committee_id"] == "S01"
    assert keyword["fiscal_note"]["summary"] == "Keyword note"

    overridden = normalize_wy_bill(
        base,
        {"committee_id": "H01"},
        committee={"committee_id": "H02"},
    )
    assert overridden["interim_committee"]["committee_id"] == "H02"


@pytest.mark.parametrize(
    "identifier, expected_number, expected_chamber, expected_classification",
    [
        ("HB0001", "HB0001", "house", "bill"),
        ("hb 1", "HB0001", "house", "bill"),
        ("H.B. 0001", "HB0001", "house", "bill"),
        ("House Bill 1", "HB0001", "house", "bill"),
        ("HouseBill1", "HB0001", "house", "bill"),
        ("HB-1", "HB0001", "house", "bill"),
        ("SF 12", "SF0012", "senate", "bill"),
        ("Senate File 12", "SF0012", "senate", "bill"),
        ("S.F. 12", "SF0012", "senate", "bill"),
        ("SB 12", "SF0012", "senate", "bill"),
        ("HJ 7", "HJ0007", "house", "joint_resolution"),
        ("HJR 7", "HJ0007", "house", "joint_resolution"),
        ("SJ 7", "SJ0007", "senate", "joint_resolution"),
        ("HR 7", "HR0007", "house", "resolution"),
        ("SR 7", "SR0007", "senate", "resolution"),
        ("HCR 7", "HCR0007", "house", "concurrent_resolution"),
        ("SCR 7", "SCR0007", "senate", "concurrent_resolution"),
        (
            "House Concurrent Resolution 8",
            "HCR0008",
            "house",
            "concurrent_resolution",
        ),
        (
            "Senate Joint Resolution 9",
            "SJ0009",
            "senate",
            "joint_resolution",
        ),
        ("HB 12A", "HB0012A", "house", "bill"),
        ("SF0012B", "SF0012B", "senate", "bill"),
    ],
)
def test_bill_number_variants(
    identifier, expected_number, expected_chamber, expected_classification
):
    record = normalize_wy_bill({"bill_number": identifier, "session": 2025})

    assert record["bill_number"] == expected_number
    assert record["chamber"] == expected_chamber
    assert record["classification"] == expected_classification


@pytest.mark.parametrize(
    "value, chamber, expected_number, expected_chamber",
    [
        ("1", "house", "HB0001", "house"),
        ("12", "senate", "SF0012", "senate"),
        ("12A", "House", "HB0012A", "house"),
        (7, "Senate", "SF0007", "senate"),
    ],
)
def test_bare_bill_number_with_chamber_hint(
    value, chamber, expected_number, expected_chamber
):
    record = normalize_wy_bill(
        {"number": value, "chamber": chamber, "session": 2025}
    )

    assert record["bill_number"] == expected_number
    assert record["chamber"] == expected_chamber


@pytest.mark.parametrize("session", [2025, "2025", "2025 General Session"])
def test_session_variants(session):
    record = normalize_wy_bill({"bill_number": "HB1", "session": session})

    assert record["session"] == "2025"
    assert record["bill_id"] == BILL_ID


@pytest.mark.parametrize(
    "url",
    [
        "http://www.wyoleg.gov/Legislation/2025/HB0001/?x=1",
        "https://wyoleg.gov/Legislation/2025/HB0001?foo=bar",
        "https://wyoleg.gov/Legislation/2025/HB0001/",
        "https://wyoleg.gov//Legislation///2025/HB0001",
        "wyoleg.gov/Legislation/2025/HB0001",
        "//wyoleg.gov/Legislation/2025/HB0001",
        "/Legislation/2025/HB0001",
    ],
)
def test_official_url_is_canonicalized(url):
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025, "official_url": url}
    )

    assert record["official_url"] == BILL_URL


def test_source_url_key_is_used_for_official_url():
    record = normalize_wy_bill(
        {
            "bill_number": "HB1",
            "session": 2025,
            "source_url": "http://www.wyoleg.gov/Legislation/2025/HB0001/?q=1",
        }
    )

    assert record["official_url"] == BILL_URL


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/Legislation/2025/HB0001",
        "https://wyoleg.gov.evil.example/Legislation/2025/HB0001",
        "https://wyoleg.gov@evil.example/Legislation/2025/HB0001",
        "ftp://wyoleg.gov/Legislation/2025/HB0001",
    ],
)
def test_non_official_urls_never_become_official_url(url):
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025, "official_url": url}
    )

    assert record["official_url"] == BILL_URL
    assert url not in json.dumps(record)


def test_committee_from_mapping():
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        interim_committee={
            "committee_id": " h01 ",
            "name": " House   Judiciary ",
            "session": "2024",
            "official_url": (
                "http://www.wyoleg.gov/Committees/Interim/2024/H01/?q=1"
            ),
        },
    )

    assert record["interim_committee"] == {
        "committee_id": "H01",
        "name": "House Judiciary",
        "session": "2024",
        "official_url": "https://wyoleg.gov/Committees/Interim/2024/H01",
    }


def test_committee_from_string_name():
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        interim_committee="House Judiciary",
    )

    assert record["interim_committee"] == {
        "committee_id": None,
        "name": "House Judiciary",
        "session": "2025",
        "official_url": None,
    }


def test_committee_from_url_only_extracts_committee_id():
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        interim_committee="https://wyoleg.gov/Committees/Interim/2025/S01/",
    )

    assert record["interim_committee"] == {
        "committee_id": "S01",
        "name": None,
        "session": "2025",
        "official_url": "https://wyoleg.gov/Committees/Interim/2025/S01",
    }


@pytest.mark.parametrize("wrapper", ["committee", "interim_committee"])
def test_committee_from_nested_mapping(wrapper):
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        interim_committee={
            wrapper: {"committee_id": "s02", "name": "Senate Appropriations"}
        },
    )

    assert record["interim_committee"] == {
        "committee_id": "S02",
        "name": "Senate Appropriations",
        "session": "2025",
        "official_url": "https://wyoleg.gov/Committees/Interim/2025/S02",
    }


def test_fiscal_note_from_mapping():
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        fiscal_note={
            "summary": "  No   fiscal impact ",
            "fiscal_impact": 1234.5,
            "date": "2025-02-01",
            "official_url": (
                "http://www.wyoleg.gov/Legislation/2025/HB0001/FiscalNote/?x=1"
            ),
        },
    )

    assert record["fiscal_note"] == {
        "official_url": FISCAL_NOTE_URL,
        "summary": "No fiscal impact",
        "fiscal_impact": 1234.5,
        "date": "2025-02-01",
    }


def test_fiscal_note_from_string_url():
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        fiscal_note="https://wyoleg.gov/Legislation/2025/HB0001/FiscalNote",
    )

    assert record["fiscal_note"] == {
        "official_url": FISCAL_NOTE_URL,
        "summary": None,
        "fiscal_impact": None,
        "date": None,
    }


def test_fiscal_note_from_list_uses_first_available_entry():
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        fiscal_note=[None, {"summary": "First note"}, {"summary": "Second note"}],
    )

    assert record["fiscal_note"]["summary"] == "First note"


def test_fiscal_note_from_top_level_url_and_impact_keys():
    from_url = normalize_wy_bill(
        {
            "bill_number": "HB1",
            "session": 2025,
            "fiscal_note_url": "http://www.wyoleg.gov/custom/note/?q=1",
        }
    )
    assert from_url["fiscal_note"] == {
        "official_url": "https://wyoleg.gov/custom/note",
        "summary": None,
        "fiscal_impact": None,
        "date": None,
    }

    from_impact = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025, "fiscal_impact": 250000}
    )
    assert from_impact["fiscal_note"] == {
        "official_url": FISCAL_NOTE_URL,
        "summary": None,
        "fiscal_impact": 250000,
        "date": None,
    }


def test_non_official_fiscal_note_url_falls_back_to_derived_url():
    record = normalize_wy_bill(
        {
            "bill_number": "HB1",
            "session": 2025,
            "fiscal_note_url": "https://example.com/note",
        }
    )

    assert record["fiscal_note"]["official_url"] == FISCAL_NOTE_URL
    assert "example.com" not in json.dumps(record)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_non_finite_top_level_fiscal_impact_yields_no_fiscal_note(value):
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025, "fiscal_impact": value}
    )

    assert record["fiscal_note"] is None


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_non_finite_fiscal_impact_inside_note_is_none(value):
    record = normalize_wy_bill(
        {"bill_number": "HB1", "session": 2025},
        fiscal_note={"summary": "Indeterminate", "fiscal_impact": value},
    )

    assert record["fiscal_note"]["fiscal_impact"] is None
    assert record["fiscal_note"]["summary"] == "Indeterminate"


def test_personal_party_and_commentary_fields_are_excluded():
    raw = {
        "bill_number": "HB0001",
        "session": 2025,
        "title": "An Act relating to public records",
        "summary": "Objective summary",
        "status": "Introduced",
        "sponsors": [
            {
                "name": "Sponsor One",
                "party": "R",
                "email": "sponsor.one@example.org",
            }
        ],
        "legislators": [{"name": "Legislator Two", "party": "R"}],
        "members": [{"name": "Member Three", "party": "R"}],
        "party": "R",
        "contact": {"phone": "555-0100", "email": "contact@example.org"},
        "prepared_by": "Preparer Four",
        "phone": "555-0100",
        "email": "contact@example.org",
        "notes": "Internal notes",
        "commentary": "POLITICAL_COMMENTARY_MARKER",
    }

    record = normalize_wy_bill(raw)
    serialized = json.dumps(record)

    for key in (
        "sponsors",
        "legislators",
        "members",
        "party",
        "contact",
        "prepared_by",
        "phone",
        "email",
        "notes",
        "commentary",
    ):
        assert key not in record
        assert key not in serialized
    for value in (
        "Sponsor One",
        "Legislator Two",
        "Member Three",
        "Preparer Four",
        "555-0100",
        "contact@example.org",
        "sponsor.one@example.org",
        "Internal notes",
        "POLITICAL_COMMENTARY_MARKER",
    ):
        assert value not in serialized
    assert '"R"' not in serialized

    lowered = serialized.lower()
    for term in ("repub" "lican", "demo" "crat", "biparti" "san", "parti" "san"):
        assert term not in lowered


def test_normalize_is_idempotent_and_json_round_trips():
    raw = {
        "bill": {
            "bill_number": "H.B. 0001",
            "session": "2025 General Session",
            "title": "  Stable   Title ",
            "summary": "Objective summary",
            "status": [{"description": "Introduced"}, {"description": "Signed"}],
        },
        "interim_committee": {"committee_id": "h01", "name": "House Judiciary"},
        "fiscal_note": {
            "summary": "No impact",
            "fiscal_impact": 0,
            "date": "2025-02-01",
        },
    }

    record = normalize_wy_bill(raw)

    assert record["status"] == "Signed"
    assert normalize_wy_bill(record) == record
    assert json.loads(json.dumps(record)) == record
    assert normalize_wy_bill(json.loads(json.dumps(record))) == record


def test_mapping_key_order_does_not_matter():
    raw = {
        "bill_number": "HB 1",
        "session": "2025 General Session",
        "title": "Title",
        "summary": "Summary",
        "status": "Introduced",
        "interim_committee": {"committee_id": "h01", "name": "House Judiciary"},
        "fiscal_note": {"summary": "No impact", "fiscal_impact": 10},
    }

    assert normalize_wy_bill(_reverse_order(raw)) == normalize_wy_bill(raw)


def test_inputs_are_not_mutated():
    raw = {
        "bill": {
            "bill_number": "HB1",
            "session": 2025,
            "title": "Title",
            "status": [{"description": "Introduced"}],
        },
        "interim_committee": {"committee_id": "H01", "name": "House Judiciary"},
        "fiscal_note": {"summary": "No impact", "fiscal_impact": 10},
    }
    saved = copy.deepcopy(raw)

    normalize_wy_bill(raw)

    assert raw == saved


@pytest.mark.parametrize("payload", [None, [], "HB1", 42, True])
def test_non_mapping_payload_raises_type_error(payload):
    with pytest.raises(TypeError):
        normalize_wy_bill(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"session": 2025},
        {"bill_number": "HB1"},
        {"bill_number": None, "session": 2025},
        {"bill_number": "HB1", "session": None},
    ],
)
def test_missing_bill_number_or_session_raises_value_error(payload):
    with pytest.raises(ValueError):
        normalize_wy_bill(payload)


@pytest.mark.parametrize(
    "identifier",
    ["XB 1", "AB12", "House Bill", "HB", "12 34"],
)
def test_bad_bill_prefixes_raise_value_error(identifier):
    with pytest.raises(ValueError):
        normalize_wy_bill({"bill_number": identifier, "session": 2025})


@pytest.mark.parametrize(
    "session",
    ["", "spring", "20x5", "20255", 1800, 2100, True, 20.5],
)
def test_bad_sessions_raise_value_error(session):
    with pytest.raises(ValueError):
        normalize_wy_bill({"bill_number": "HB1", "session": session})


def test_bare_number_without_chamber_raises_value_error():
    with pytest.raises(ValueError):
        normalize_wy_bill({"bill_number": "12", "session": 2025})


def test_diff_identical_payloads_has_no_changes():
    raw = {
        "bill_number": "HB0001",
        "session": 2025,
        "title": "Title",
        "status": "Introduced",
    }

    result = diff_wy_bills(raw, raw)

    assert result["changes"] == []
    assert result["before"] == result["after"]
    assert result["incomplete_fetch"] is False


def test_diff_reports_exact_semantic_changes():
    before = {
        "bill_number": "HB0001",
        "session": 2025,
        "title": "Old title",
        "status": "Introduced",
        "interim_committee": {"committee_id": "H01", "name": "House Judiciary"},
        "fiscal_note": {"summary": "Old note", "fiscal_impact": 100},
    }
    after = {
        "bill_number": "H.B. 1",
        "session": "2025 General Session",
        "title": "New title",
        "status": "Enrolled",
        "interim_committee": {"committee_id": "H02", "name": "House Education"},
        "fiscal_note": {"summary": "New note", "fiscal_impact": 200},
    }

    result = diff_wy_bills(before, after)
    before_record = normalize_wy_bill(before)
    after_record = normalize_wy_bill(after)

    assert [
        (change["kind"], change["record_id"], change["field"],
         change["before"], change["after"])
        for change in result["changes"]
    ] == [
        (
            "modified",
            BILL_ID,
            "fiscal_note",
            before_record["fiscal_note"],
            after_record["fiscal_note"],
        ),
        (
            "modified",
            BILL_ID,
            "interim_committee",
            before_record["interim_committee"],
            after_record["interim_committee"],
        ),
        ("modified", BILL_ID, "status", "Introduced", "Enrolled"),
        ("modified", BILL_ID, "title", "Old title", "New title"),
    ]
    assert all(
        change["record_id"] == BILL_ID for change in result["changes"]
    )


def test_diff_metadata_provenance_and_timestamps():
    before = {
        "bill_number": "HB0001",
        "session": 2025,
        "official_url": "http://www.wyoleg.gov/Legislation/2025/HB0001/?x=1",
        "updated_at": "2025-01-02T03:04:05Z",
    }
    after = {
        "bill_number": "HB1",
        "session": "2025",
        "title": "New title",
        "official_url": "https://example.com/not-official",
        "updated_at": "2025-02-03T04:05:06+00:00",
    }

    result = diff_wy_bills(before, after)

    assert result["before"]["source_url"] == BILL_URL
    assert result["after"]["source_url"] == BILL_URL
    assert result["before"]["record_id"] == BILL_ID
    assert result["after"]["record_id"] == BILL_ID
    assert result["before"]["retrieved_at"] == "2025-01-02T03:04:05Z"
    assert result["after"]["retrieved_at"] == "2025-02-03T04:05:06Z"
    for metadata in (result["before"], result["after"]):
        digest = metadata["body_sha256"]
        assert len(digest) == 64
        assert all(character in "0123456789abcdef" for character in digest)
    assert result["before"]["body_sha256"] != result["after"]["body_sha256"]
    for change in result["changes"]:
        assert change["source_url"] == BILL_URL
        assert change["observed_at"] == "2025-02-03T04:05:06Z"


def test_diff_metadata_defaults_retrieved_at_to_epoch():
    result = diff_wy_bills(
        {"bill_number": "HB1", "session": 2025},
        {"bill_number": "HB1", "session": 2025, "title": "Title"},
    )

    assert result["before"]["retrieved_at"] == "1970-01-01T00:00:00Z"
    assert result["after"]["retrieved_at"] == "1970-01-01T00:00:00Z"


def test_diff_is_deterministic_under_mapping_reordering():
    before = {
        "bill_number": "HB0001",
        "session": 2025,
        "title": "Old title",
        "status": "Introduced",
        "interim_committee": {"committee_id": "H01", "name": "House Judiciary"},
        "fiscal_note": {"summary": "Old note", "fiscal_impact": 100},
    }
    after = {
        "bill_number": "H.B. 1",
        "session": "2025 General Session",
        "title": "New title",
        "status": "Enrolled",
        "interim_committee": {"committee_id": "H02", "name": "House Education"},
        "fiscal_note": {"summary": "New note", "fiscal_impact": 200},
    }

    baseline = diff_wy_bills(before, after)

    assert diff_wy_bills(_reverse_order(before), _reverse_order(after)) == baseline
    assert (
        diff_wy_bills(normalize_wy_bill(before), normalize_wy_bill(after))
        == baseline
    )


@pytest.mark.parametrize(
    "before, after",
    [
        (
            {"bill_number": "HB1", "session": 2025},
            {"bill_number": "SF1", "session": 2025},
        ),
        (
            {"bill_number": "HB1", "session": 2025},
            {"bill_number": "HB1", "session": 2024},
        ),
    ],
)
def test_diff_rejects_different_bill_ids(before, after):
    with pytest.raises(ValueError):
        diff_wy_bills(before, after)


def test_diff_incomplete_fetch_matches_diff_snapshots_semantics():
    before = {
        "bill_number": "HB1",
        "session": 2025,
        "title": "Old title",
        "status": "Introduced",
    }
    after = {
        "bill_number": "HB1",
        "session": 2025,
        "status": "Enrolled",
    }

    baseline = diff_wy_bills(before, after)
    incomplete = diff_wy_bills(before, after, incomplete_fetch=True)

    assert baseline["incomplete_fetch"] is False
    assert incomplete["incomplete_fetch"] is True
    assert incomplete["changes"] == baseline["changes"]
    assert [
        (change["field"], change["kind"], change["before"], change["after"])
        for change in incomplete["changes"]
    ] == [
        ("status", "modified", "Introduced", "Enrolled"),
        ("title", "modified", "Old title", None),
    ]
    assert diff_wy_bills(before, before, incomplete_fetch=True)["changes"] == []
    with pytest.raises(TypeError):
        diff_wy_bills(before, after, incomplete_fetch="yes")


def test_diff_does_not_mutate_inputs():
    before = {
        "bill_number": "HB0001",
        "session": 2025,
        "title": "Old title",
        "interim_committee": {"committee_id": "H01", "name": "House Judiciary"},
    }
    after = {
        "bill_number": "HB1",
        "session": 2025,
        "title": "New title",
        "fiscal_note": {"summary": "Note", "fiscal_impact": 5},
    }
    saved = copy.deepcopy((before, after))

    diff_wy_bills(before, after)

    assert (before, after) == saved