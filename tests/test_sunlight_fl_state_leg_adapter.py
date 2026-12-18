"""Deterministic tests for the Florida Legislature state-legislation adapter."""
import copy
import json

import pytest

from subnet_contracts.sunlight.fl_state_leg_adapter import (
    COMMITTEE_STATUSES,
    diff_fl_bills,
    normalize_fl_bill,
)


def payload(**overrides):
    data = {
        "session": "2024",
        "bill_number": "CS/CS/HB 0007",
        "title": "  Public   Records Exemptions  ",
        "committee_references": [
            {"committee": "Judiciary Committee", "chamber": "House", "sequence": 2, "status": "Fav/CS"},
            {"committee": "Government Operations Subcommittee", "chamber": "H", "sequence": 1,
             "status": "favorable"},
            {"committee": "Rules", "chamber": "Senate", "sequence": 3},
        ],
        "floor_calendar": [
            {"date": "03/01/2024", "chamber": "Senate", "calendar": "Special Order Calendar"},
            {"date": "2024-02-14", "chamber": "House", "calendar": "Second Reading Calendar"},
        ],
    }
    data.update(overrides)
    return data


def test_normalizes_bill_payload():
    record = normalize_fl_bill(payload())
    assert record["bill_id"] == "us-fl:2024:HB7"
    assert record["jurisdiction"] == "us-fl"
    assert record["session"] == "2024"
    assert record["chamber"] == "house"
    assert record["bill_type"] == "HB"
    assert record["bill_number"] == 7
    assert record["committee_substitute_count"] == 2
    assert record["display_number"] == "HB 7"
    assert record["title"] == "Public Records Exemptions"
    assert record["official_url"] == "https://www.flsenate.gov/Session/Bill/2024/7"


def test_committee_references_sorted_and_statuses_normalized():
    references = normalize_fl_bill(payload())["committee_references"]
    assert [r["sequence"] for r in references] == [1, 2, 3]
    assert [r["status"] for r in references] == ["favorable", "favorable_with_cs", "referred"]
    assert [r["chamber"] for r in references] == ["house", "house", "senate"]
    assert all(r["status"] in COMMITTEE_STATUSES for r in references)


def test_floor_calendar_sorted_with_iso_dates():
    calendar = normalize_fl_bill(payload())["floor_calendar"]
    assert calendar == [
        {"date": "2024-02-14", "chamber": "house", "calendar": "Second Reading Calendar"},
        {"date": "2024-03-01", "chamber": "senate", "calendar": "Special Order Calendar"},
    ]


def test_metrics_measure_public_actions():
    assert normalize_fl_bill(payload())["metrics"] == {
        "committee_reference_count": 3,
        "committee_references_acted_on": 2,
        "favorable_report_count": 2,
        "floor_calendar_count": 2,
        "first_floor_date": "2024-02-14",
        "last_floor_date": "2024-03-01",
    }


def test_minimal_payload_has_empty_collections():
    record = normalize_fl_bill({"session": "2023c", "bill_number": "sjr 2", "title": "Ballot Measure"})
    assert record["bill_id"] == "us-fl:2023C:SJR2"
    assert record["chamber"] == "senate"
    assert record["committee_substitute_count"] == 0
    assert record["official_url"] == "https://www.flsenate.gov/Session/Bill/2023C/2"
    assert record["committee_references"] == []
    assert record["floor_calendar"] == []
    assert record["metrics"]["first_floor_date"] is None
    assert record["metrics"]["last_floor_date"] is None


def test_bill_id_stable_across_substitutes_and_formatting():
    ids = {
        normalize_fl_bill(payload(bill_number=number))["bill_id"]
        for number in ("HB 7", "hb7", "CS/HB 0007", "CS/CS/HB   7")
    }
    assert ids == {"us-fl:2024:HB7"}


def test_separate_payloads_filter_other_bills_and_override_embedded():
    committee_listing = [
        {"bill_number": "HB 7", "committee": "Appropriations Committee", "chamber": "House",
         "status": "unfav"},
        {"bill_number": "SB 7", "committee": "Rules", "chamber": "Senate"},
    ]
    calendar_listing = [
        {"bill_number": "CS/HB 7", "date": "2024-03-05", "chamber": "House", "calendar": "Third Reading"},
        {"bill_number": "HB 9", "date": "2024-03-05", "chamber": "House", "calendar": "Third Reading"},
    ]
    record = normalize_fl_bill(
        payload(), committee_references=committee_listing, floor_calendar=calendar_listing
    )
    assert record["committee_references"] == [
        {"sequence": 1, "committee": "Appropriations Committee", "chamber": "house", "status": "unfavorable"}
    ]
    assert record["floor_calendar"] == [
        {"date": "2024-03-05", "chamber": "house", "calendar": "Third Reading"}
    ]


def test_duplicate_calendar_entries_collapse():
    entry = {"date": "2024-02-14", "chamber": "House", "calendar": "Special Order"}
    record = normalize_fl_bill(payload(floor_calendar=[entry, dict(entry, date="02/14/2024")]))
    assert record["metrics"]["floor_calendar_count"] == 1


def test_official_url_accepted_from_official_host():
    url = "https://www.myfloridahouse.gov/Sections/Bills/billsdetail.aspx?BillId=1"
    assert normalize_fl_bill(payload(url=url))["official_url"] == url


@pytest.mark.parametrize("url", [
    "http://www.flsenate.gov/Session/Bill/2024/7",
    "https://flsenate.gov.example.com/Session/Bill/2024/7",
    "https://example.com/Session/Bill/2024/7",
])
def test_unofficial_url_rejected(url):
    with pytest.raises(ValueError, match="url"):
        normalize_fl_bill(payload(url=url))


def test_person_fields_are_not_copied():
    record = normalize_fl_bill(payload(sponsor="Rep. Example", introducers=["Sen. Example"]))
    text = json.dumps(record)
    assert "Example" not in text
    assert "sponsor" not in record and "introducers" not in record


def test_output_is_deterministic_and_input_untouched():
    data = payload()
    original = copy.deepcopy(data)
    first = normalize_fl_bill(data)
    reordered = payload(
        committee_references=list(reversed(data["committee_references"])),
        floor_calendar=list(reversed(data["floor_calendar"])),
    )
    assert json.dumps(first, sort_keys=True) == json.dumps(normalize_fl_bill(reordered), sort_keys=True)
    assert data == original


@pytest.mark.parametrize("overrides, message", [
    ({"session": "24"}, "session"),
    ({"session": None}, "session"),
    ({"bill_number": "XB 7"}, "bill_number"),
    ({"bill_number": "HB 0"}, "bill_number"),
    ({"title": "   "}, "title"),
    ({"committee_references": "Rules"}, "committee_references"),
    ({"committee_references": [{"committee": "Rules", "chamber": "Joint"}]}, "chamber"),
    ({"committee_references": [{"committee": "Rules", "chamber": "S", "status": "passed"}]}, "status"),
    ({"committee_references": [{"committee": "Rules", "chamber": "S", "sequence": 0}]}, "sequence"),
    ({"committee_references": [{"committee": "Rules", "chamber": "S", "sequence": True}]}, "sequence"),
    ({"committee_references": [
        {"committee": "Rules", "chamber": "S", "sequence": 1},
        {"committee": "Finance", "chamber": "S", "sequence": 1},
    ]}, "duplicate"),
    ({"committee_references": [{"chamber": "S"}]}, "committee"),
    ({"floor_calendar": [{"date": "2024-02-30", "chamber": "H", "calendar": "Special Order"}]}, "date"),
    ({"floor_calendar": [{"date": "Feb 14", "chamber": "H", "calendar": "Special Order"}]}, "date"),
    ({"floor_calendar": [{"date": "2024-02-14", "chamber": "H"}]}, "calendar"),
    ({"floor_calendar": ["2024-02-14"]}, "object"),
])
def test_invalid_payloads_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_fl_bill(payload(**overrides))


def test_non_mapping_payload_rejected():
    with pytest.raises(TypeError):
        normalize_fl_bill(["HB 7"])


def test_diff_reports_added_removed_and_changed():
    base = normalize_fl_bill(payload())
    other = normalize_fl_bill(payload(bill_number="SB 2", title="Agency Reporting"))
    gone = normalize_fl_bill(payload(bill_number="HM 3", title="Memorial"))
    updated = normalize_fl_bill(payload(title="Public Records Exemptions; Revised"))
    diff = diff_fl_bills([gone, base], [updated, other])
    assert diff["added"] == ["us-fl:2024:SB2"]
    assert diff["removed"] == ["us-fl:2024:HM3"]
    assert diff["unchanged_count"] == 0
    assert diff["changed"] == [{
        "bill_id": "us-fl:2024:HB7",
        "changes": [{
            "field": "title",
            "before": "Public Records Exemptions",
            "after": "Public Records Exemptions; Revised",
        }],
    }]


def test_diff_tracks_committee_and_calendar_changes():
    before = normalize_fl_bill(payload(floor_calendar=[]))
    after = normalize_fl_bill(payload())
    diff = diff_fl_bills([before], [after])
    fields = [change["field"] for change in diff["changed"][0]["changes"]]
    assert fields == ["floor_calendar", "metrics"]


def test_diff_identical_collections_is_empty():
    record = normalize_fl_bill(payload())
    assert diff_fl_bills([record], [copy.deepcopy(record)]) == {
        "added": [], "removed": [], "changed": [], "unchanged_count": 1,
    }
    assert diff_fl_bills([], []) == {"added": [], "removed": [], "changed": [], "unchanged_count": 0}


def test_diff_rejects_invalid_collections():
    record = normalize_fl_bill(payload())
    with pytest.raises(ValueError, match="duplicate"):
        diff_fl_bills([record, record], [])
    with pytest.raises(ValueError, match="after"):
        diff_fl_bills([], [{"title": "no id"}])
    with pytest.raises(TypeError):
        diff_fl_bills(record, [])
