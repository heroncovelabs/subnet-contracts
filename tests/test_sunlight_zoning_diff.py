"""Deterministic tests for Sunlight zoning docket normalization and diffs.

Fixtures describe public zoning case records only; no personal names are kept.
"""
import copy
import json
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.zoning_diff import (
    CASE_FIELDS,
    diff_zoning_dockets,
    normalize_zoning_case,
)


def _case(case_id, **fields):
    record = {
        "case_number": case_id,
        "municipality": "Town of Bluffton",
        "application_type": "Development Plan",
        "status": "Under Review",
    }
    record.update(fields)
    return record


def test_normalize_full_record_uses_canonical_fields():
    record = {
        "case_number": "  zba-2026-004 ",
        "municipality": "East Hampton, NY",
        "application_type": "Area Variance",
        "case_status": "Approved with Conditions",
        "sctm": "300-123-4-5",
        "site_address": "10  Main   Street",
        "district": "b",
        "application_date": "01/15/2026",
        "public_hearing_date": "2026-02-20T19:00:00Z",
        "decision_date": date(2026, 3, 5),
        "conditions": [" Screening required ", "Lot coverage limited", "Screening required"],
        "url": "https://records.example.gov/zba/2026-004",
    }
    assert normalize_zoning_case(record) == {
        "case_id": "ZBA-2026-004",
        "jurisdiction": "east-hampton-ny",
        "case_type": "variance",
        "status": "approved_with_conditions",
        "parcel_id": "300-123-4-5",
        "address": "10 Main Street",
        "zoning_district": "B",
        "filed_date": "2026-01-15",
        "hearing_date": "2026-02-20",
        "decision_date": "2026-03-05",
        "conditions": ["Lot coverage limited", "Screening required"],
        "source_url": "https://records.example.gov/zba/2026-004",
    }


def test_normalize_minimal_record_fills_defaults():
    case = normalize_zoning_case({"id": 17})
    assert tuple(case) == CASE_FIELDS
    assert case["case_id"] == "17"
    assert case["conditions"] == []
    assert all(case[field] is None for field in CASE_FIELDS if field not in ("case_id", "conditions"))


def test_normalize_drops_personal_name_fields():
    case = normalize_zoning_case(
        {
            "case_id": "SP-1",
            "applicant": "Example Applicant",
            "owner_name": "Example Owner",
            "agent": "Example Agent",
        }
    )
    serialized = json.dumps(case)
    assert "Example" not in serialized
    assert set(case) == set(CASE_FIELDS)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Tuxedo", "tuxedo-ny"),
        ("Town of Tuxedo", "tuxedo-ny"),
        ("Town of East Hampton", "east-hampton-ny"),
        ("Bluffton, SC", "bluffton-sc"),
        ("Town of Jackson, WY", "jackson-wy"),
        ("Jackson/Teton", "jackson-wy"),
        ("Springfield", "springfield"),
    ],
)
def test_jurisdiction_aliases(raw, expected):
    assert normalize_zoning_case({"case_id": "1", "jurisdiction": raw})["jurisdiction"] == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Use Variance", "variance"),
        ("ZBA appeal", "variance"),
        ("Site Plan Review", "site_plan"),
        ("Development Permit", "site_plan"),
        ("Special Use Permit", "special_permit"),
        ("special-exception", "special_permit"),
        ("Conditional Use", "special_permit"),
        ("Subdivision Sketch", "subdivision_sketch"),
    ],
)
def test_case_type_classification(raw, expected):
    assert normalize_zoning_case({"case_id": "1", "type": raw})["case_type"] == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Granted", "approved"),
        ("Conditionally Approved", "approved_with_conditions"),
        ("Disapproved", "denied"),
        ("Withdrawn by applicant", "withdrawn"),
        ("Hearing adjourned", "tabled"),
        ("Public hearing scheduled", "hearing_scheduled"),
        ("Pending", "under_review"),
        ("Application received", "filed"),
        ("On Hold", "on_hold"),
    ],
)
def test_status_classification(raw, expected):
    assert normalize_zoning_case({"case_id": "1", "status": raw})["status"] == expected


def test_date_forms():
    case = normalize_zoning_case(
        {
            "case_id": "1",
            "filed_date": datetime(2026, 4, 1, 9, 30),
            "hearing_date": "4/9/2026",
            "decision_date": "2026-05-01",
        }
    )
    assert (case["filed_date"], case["hearing_date"], case["decision_date"]) == (
        "2026-04-01",
        "2026-04-09",
        "2026-05-01",
    )


@pytest.mark.parametrize("bad", ["13/45/2026", "next week", "2026-02-30"])
def test_invalid_dates_rejected(bad):
    with pytest.raises(ValueError):
        normalize_zoning_case({"case_id": "1", "hearing_date": bad})


def test_blank_aliases_fall_through_to_next_alias():
    case = normalize_zoning_case({"case_id": "  ", "docket_number": "v-9", "status": "", "decision": "Denied"})
    assert case["case_id"] == "V-9"
    assert case["status"] == "denied"


def test_single_string_condition():
    assert normalize_zoning_case({"case_id": "1", "conditions": "Hours limited"})["conditions"] == ["Hours limited"]


@pytest.mark.parametrize(
    "record, error",
    [
        ({}, ValueError),
        ({"case_id": "   "}, ValueError),
        ({"case_id": True}, TypeError),
        ({"case_id": "1", "address": ["a"]}, TypeError),
        ({"case_id": "1", "filed_date": 20260101}, TypeError),
        ({"case_id": "1", "conditions": {"a": 1}}, TypeError),
        (["case_id", "1"], TypeError),
    ],
)
def test_normalize_rejects_invalid_records(record, error):
    with pytest.raises(error):
        normalize_zoning_case(record)


def test_normalize_does_not_mutate_input():
    record = _case("DP-1", conditions=["b", "a"])
    snapshot = copy.deepcopy(record)
    normalize_zoning_case(record)
    assert record == snapshot


def test_diff_empty_and_identical_dockets():
    empty = diff_zoning_dockets([], [])
    assert empty["added"] == empty["removed"] == empty["changed"] == []
    assert empty["summary"]["unchanged"] == 0

    docket = [_case("DP-1"), _case("DP-2")]
    result = diff_zoning_dockets(docket, copy.deepcopy(docket))
    assert result["changed"] == []
    assert result["summary"] == {
        "before_total": 2,
        "after_total": 2,
        "added": 0,
        "removed": 0,
        "changed": 0,
        "unchanged": 2,
        "status_transitions": {},
    }


def test_diff_reports_added_removed_and_changed_cases():
    before = [
        _case("DP-1"),
        _case("DP-2", hearing_date="2026-03-01"),
        _case("DP-3", status="Filed"),
    ]
    after = [
        _case("DP-4"),
        _case("dp-3", status="Approved"),
        _case("DP-2", hearing_date="03/15/2026", conditions=["Buffer required"]),
    ]
    result = diff_zoning_dockets(before, after)

    assert [case["case_id"] for case in result["added"]] == ["DP-4"]
    assert [case["case_id"] for case in result["removed"]] == ["DP-1"]
    assert result["changed"] == [
        {
            "case_id": "DP-2",
            "jurisdiction": "bluffton-sc",
            "changes": {
                "hearing_date": {"before": "2026-03-01", "after": "2026-03-15"},
                "conditions": {"before": [], "after": ["Buffer required"]},
            },
        },
        {
            "case_id": "DP-3",
            "jurisdiction": "bluffton-sc",
            "changes": {"status": {"before": "filed", "after": "approved"}},
        },
    ]
    assert result["summary"]["status_transitions"] == {"filed->approved": 1}
    assert result["summary"]["unchanged"] == 0


def test_diff_ignores_formatting_only_differences():
    before = [_case("DP-1", address="1 Bluffton  Pkwy", conditions=["b", "a"])]
    after = [_case(" dp-1 ", address="1 Bluffton Pkwy", conditions=["a", "b", "a"])]
    assert diff_zoning_dockets(before, after)["summary"]["changed"] == 0


def test_diff_keys_cases_by_jurisdiction():
    before = [{"case_id": "2026-01", "jurisdiction": "Tuxedo", "type": "Site Plan"}]
    after = [
        {"case_id": "2026-01", "jurisdiction": "Tuxedo", "type": "Site Plan"},
        {"case_id": "2026-01", "jurisdiction": "Jackson", "type": "Variance"},
    ]
    result = diff_zoning_dockets(before, after)
    assert [(c["jurisdiction"], c["case_id"]) for c in result["added"]] == [("jackson-wy", "2026-01")]
    assert result["removed"] == []


def test_diff_counts_multiple_status_transitions_sorted():
    before = [_case("A", status="Filed"), _case("B", status="Filed"), _case("C", status="Pending")]
    after = [_case("A", status="Denied"), _case("B", status="Denied"), _case("C", status="Granted")]
    transitions = diff_zoning_dockets(before, after)["summary"]["status_transitions"]
    assert list(transitions.items()) == [("filed->denied", 2), ("under_review->approved", 1)]


def test_diff_is_deterministic_and_order_independent():
    before = [_case("DP-%d" % n, status="Filed") for n in range(5)]
    after = [_case("DP-%d" % n, status="Approved") for n in range(2, 7)]
    first = diff_zoning_dockets(before, after)
    second = diff_zoning_dockets(list(reversed(before)), list(reversed(after)))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert [case["case_id"] for case in first["removed"]] == ["DP-0", "DP-1"]
    assert [case["case_id"] for case in first["added"]] == ["DP-5", "DP-6"]


def test_diff_accepts_generators():
    result = diff_zoning_dockets((r for r in [_case("A")]), (r for r in [_case("A")]))
    assert result["summary"]["unchanged"] == 1


def test_diff_rejects_duplicate_cases():
    with pytest.raises(ValueError, match="duplicate"):
        diff_zoning_dockets([_case("A"), _case("a")], [])


@pytest.mark.parametrize("docket", ["A", {"case_id": "A"}, b"A"])
def test_diff_rejects_non_list_dockets(docket):
    with pytest.raises(TypeError):
        diff_zoning_dockets(docket, [])
