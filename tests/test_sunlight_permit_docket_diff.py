"""Deterministic tests for Sunlight permit docket stage diffs.

Fixtures describe public permit docket records only; no personal names are kept.
"""
import copy
import json
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.permit_docket_diff import CATEGORIES, STAGES, diff_permit_dockets

AS_OF = date(2026, 6, 30)


def _docket(docket_id, status, **fields):
    record = {
        "docket_id": docket_id,
        "jurisdiction": "bluffton-sc",
        "category": "municipal",
        "status": status,
        "docket_url": f"https://www.townofbluffton.sc.gov/permits/{docket_id}",
        "applied_date": "2026-06-01",
    }
    record.update(fields)
    return record


def test_exports_lifecycle_constants():
    assert STAGES == ("applied", "review", "public_hearing", "decided")
    assert CATEGORIES == ("municipal", "environmental", "coastal")


def test_forward_transitions_follow_lifecycle():
    before = [
        _docket("P-1", "Applied"),
        _docket("P-2", "Under Review", category="environmental"),
        _docket("P-3", "Hearing Scheduled", category="coastal"),
    ]
    after = [
        _docket("P-1", "Under Review"),
        _docket("P-2", "Public Hearing", category="environmental"),
        _docket("P-3", "Approved", category="coastal", decided_date="2026-06-21"),
    ]
    result = diff_permit_dockets(before, after, as_of=AS_OF)

    assert [(t["docket_id"], t["from_stage"], t["to_stage"]) for t in result["transitions"]] == [
        ("P-1", "applied", "review"),
        ("P-2", "review", "public_hearing"),
        ("P-3", "public_hearing", "decided"),
    ]
    assert all(t["direction"] == "forward" and t["skipped"] == [] for t in result["transitions"])
    assert [t["elapsed_review_days"] for t in result["transitions"]] == [29, 29, 20]
    assert result["transitions"][2]["docket_url"] == "https://www.townofbluffton.sc.gov/permits/P-3"
    assert result["summary"]["status_transitions"] == {
        "applied->review": 1,
        "public_hearing->decided": 1,
        "review->public_hearing": 1,
    }
    assert result["summary"]["stage_counts"] == {"applied": 0, "review": 1, "public_hearing": 1, "decided": 1}
    assert result["summary"]["max_open_review_days"] == 29
    assert result["as_of"] == "2026-06-30"


def test_skipped_and_backward_transitions():
    before = [_docket("A", "submitted"), _docket("B", "public_hearing")]
    after = [_docket("A", "Permit Issued", decided_date="2026-06-11"), _docket("B", "Pending Review")]
    result = diff_permit_dockets(before, after, as_of=AS_OF)

    first, second = result["transitions"]
    assert first["direction"] == "forward"
    assert first["skipped"] == ["review", "public_hearing"]
    assert first["elapsed_review_days"] == 10
    assert second["direction"] == "backward"
    assert second["skipped"] == []
    assert result["summary"]["backward"] == 1


def test_added_removed_and_unchanged():
    before = [_docket("KEEP", "review"), _docket("GONE", "applied")]
    after = [_docket("KEEP", "review"), _docket("NEW", "applied", applied_date="2026-06-30")]
    result = diff_permit_dockets(before, after, as_of=AS_OF)

    assert [entry["docket_id"] for entry in result["added"]] == ["NEW"]
    assert result["added"][0]["elapsed_review_days"] == 0
    assert [entry["docket_id"] for entry in result["removed"]] == ["GONE"]
    assert result["transitions"] == []
    summary = result["summary"]
    assert (summary["before_total"], summary["after_total"]) == (2, 2)
    assert (summary["added"], summary["removed"], summary["transitioned"], summary["unchanged"]) == (1, 1, 0, 1)


def test_empty_dockets():
    result = diff_permit_dockets([], [], as_of="2026-06-30")
    assert result["added"] == result["removed"] == result["transitions"] == []
    assert result["summary"]["max_open_review_days"] is None
    assert result["summary"]["stage_counts"] == {stage: 0 for stage in STAGES}


def test_keys_normalize_case_and_whitespace():
    before = [_docket(" p-9 ", "applied", jurisdiction="Bluffton-SC")]
    after = [_docket("P-9", "review", jurisdiction="bluffton-sc")]
    result = diff_permit_dockets(before, after, as_of=AS_OF)
    assert result["summary"]["transitioned"] == 1
    assert result["transitions"][0]["docket_id"] == "P-9"


def test_same_docket_id_in_different_jurisdictions_is_distinct():
    before = [_docket("D-1", "applied", jurisdiction="tuxedo-ny")]
    after = [_docket("D-1", "applied", jurisdiction="jackson-wy")]
    result = diff_permit_dockets(before, after, as_of=AS_OF)
    assert result["summary"]["added"] == 1
    assert result["summary"]["removed"] == 1


def test_output_keeps_only_public_record_fields():
    record = _docket("C-1", "applied", applicant="Example Holder", owner_name="Example Owner", remarks="note")
    entry = diff_permit_dockets([], [record], as_of=AS_OF)["added"][0]
    assert set(entry) == {
        "docket_id",
        "jurisdiction",
        "category",
        "stage",
        "docket_url",
        "applied_date",
        "decided_date",
        "elapsed_review_days",
    }
    assert "Example" not in json.dumps(entry)


def test_decided_without_date_reports_no_elapsed_days():
    entry = diff_permit_dockets([], [_docket("X", "Denied")], as_of=AS_OF)["added"][0]
    assert entry["stage"] == "decided"
    assert entry["elapsed_review_days"] is None


def test_accepts_date_and_datetime_values():
    record = _docket("T", "decided", applied_date=date(2026, 1, 1), decided_date=datetime(2026, 1, 31, 17, 0))
    entry = diff_permit_dockets([], [record], as_of="2026-06-30T12:00:00Z")["added"][0]
    assert entry["applied_date"] == "2026-01-01"
    assert entry["decided_date"] == "2026-01-31"
    assert entry["elapsed_review_days"] == 30


def test_inputs_are_not_mutated_and_output_is_deterministic():
    before = [_docket("B", "applied"), _docket("A", "review")]
    after = [_docket("A", "public hearing"), _docket("B", "review")]
    snapshot = copy.deepcopy((before, after))
    first = diff_permit_dockets(before, after, as_of=AS_OF)
    second = diff_permit_dockets(list(reversed(before)), list(reversed(after)), as_of=AS_OF)
    assert (before, after) == snapshot
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"status": "on hold"}, "unrecognized permit status"),
        ({"category": "federal"}, "category must be one of"),
        ({"docket_url": "ftp://example.gov/permits/1"}, "absolute http"),
        ({"docket_url": "/permits/1"}, "absolute http"),
        ({"docket_url": ""}, "docket_url must be a non-empty string"),
        ({"docket_id": None}, "docket_id must be a non-empty string"),
        ({"applied_date": "06/01/2026"}, "not a recognized date"),
        ({"applied_date": "2026-07-01"}, "after as_of"),
        ({"decided_date": "2026-05-01", "status": "approved"}, "before applied_date"),
    ],
)
def test_invalid_records_are_rejected(fields, message):
    record = _docket("E", "applied")
    record.update(fields)
    with pytest.raises(ValueError, match=message):
        diff_permit_dockets([], [record], as_of=AS_OF)


def test_duplicate_dockets_are_rejected():
    with pytest.raises(ValueError, match="duplicate docket"):
        diff_permit_dockets([_docket("D", "applied"), _docket("d", "review")], [], as_of=AS_OF)


def test_type_errors():
    with pytest.raises(TypeError, match="iterable of records"):
        diff_permit_dockets({"docket_id": "X"}, [], as_of=AS_OF)
    with pytest.raises(TypeError, match="must be a mapping"):
        diff_permit_dockets([["not", "a", "mapping"]], [], as_of=AS_OF)
    with pytest.raises(TypeError, match="as_of must be a date"):
        diff_permit_dockets([], [], as_of=20260630)
