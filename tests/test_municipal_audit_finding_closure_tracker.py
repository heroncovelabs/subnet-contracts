"""Deterministic tests for the municipal audit finding closure tracker."""

import copy
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.municipal_audit_finding_closure_tracker import (
    AGING_BUCKETS,
    AuditFindingStatus,
    trackMunicipalAuditFindingClosure,
)

AS_OF = "2026-06-30"


def _finding(finding_id, status, opened_date, closed_date=None, **extra):
    record = {"finding_id": finding_id, "status": status, "opened_date": opened_date}
    if closed_date is not None:
        record["closed_date"] = closed_date
    record.update(extra)
    return record


SAMPLE = [
    _finding("F-1", "closed", "2026-01-10", "2026-02-09", department="Finance"),
    _finding("F-2", "open", "2026-06-20", department="Finance"),
    _finding("F-3", "in_progress", "2026-03-01", department="Public Works"),
    _finding("F-4", "closed", "2026-04-01", "2026-04-11", department="Public Works"),
    _finding("F-5", "open", "2026-05-01"),
    _finding("F-6", "in_progress", "2026-04-15", department="Finance"),
]


# --- status enum ------------------------------------------------------------


def test_status_enum_values():
    assert [status.value for status in AuditFindingStatus] == ["open", "in_progress", "closed"]
    assert AuditFindingStatus.CLOSED == "closed"


def test_aging_bucket_labels():
    assert AGING_BUCKETS == ("0-30", "31-60", "61-90", "91+")


# --- happy path -------------------------------------------------------------


def test_summary_totals():
    result = trackMunicipalAuditFindingClosure(SAMPLE, AS_OF)
    assert result["as_of"] == AS_OF
    assert result["finding_count"] == 6
    assert result["status_counts"] == {"open": 2, "in_progress": 2, "closed": 2}
    assert result["closure_rate"] == pytest.approx(0.3333)
    assert result["average_days_to_close"] == 20.0
    assert result["oldest_unresolved_days"] == 121


def test_aging_buckets_cover_unresolved_only():
    result = trackMunicipalAuditFindingClosure(SAMPLE, AS_OF)
    # F-2: 10 days, F-5: 60 days, F-6: 76 days, F-3: 121 days.
    assert result["aging_buckets"] == {"0-30": 1, "31-60": 1, "61-90": 1, "91+": 1}
    assert list(result["aging_buckets"]) == list(AGING_BUCKETS)


def test_by_department_sorted_with_rates():
    result = trackMunicipalAuditFindingClosure(SAMPLE, AS_OF)
    assert list(result["by_department"]) == ["Finance", "Public Works", "unassigned"]
    assert result["by_department"]["Finance"] == {
        "finding_count": 3,
        "status_counts": {"open": 1, "in_progress": 1, "closed": 1},
        "closure_rate": 0.3333,
    }
    assert result["by_department"]["Public Works"]["closure_rate"] == 0.5
    assert result["by_department"]["unassigned"]["closure_rate"] == 0.0


def test_rows_sorted_and_normalized():
    result = trackMunicipalAuditFindingClosure(SAMPLE, AS_OF)
    assert [row["finding_id"] for row in result["findings"]] == ["F-1", "F-6", "F-2", "F-3", "F-4", "F-5"]
    closed = result["findings"][0]
    assert closed == {
        "finding_id": "F-1",
        "department": "Finance",
        "status": "closed",
        "opened_date": "2026-01-10",
        "closed_date": "2026-02-09",
        "age_days": 30,
        "days_to_close": 30,
        "aging_bucket": None,
    }
    open_row = result["findings"][2]
    assert open_row["closed_date"] is None
    assert open_row["days_to_close"] is None
    assert open_row["age_days"] == 10
    assert open_row["aging_bucket"] == "0-30"


def test_deterministic_and_order_independent():
    first = trackMunicipalAuditFindingClosure(SAMPLE, AS_OF)
    second = trackMunicipalAuditFindingClosure(list(reversed(SAMPLE)), date(2026, 6, 30))
    assert first == second


def test_input_not_mutated():
    records = copy.deepcopy(SAMPLE)
    trackMunicipalAuditFindingClosure(records, AS_OF)
    assert records == SAMPLE


def test_accepts_generator_enum_and_date_objects():
    records = (
        {
            "finding_id": "G-1",
            "status": AuditFindingStatus.CLOSED,
            "opened_date": date(2026, 6, 1),
            "closed_date": date(2026, 6, 4),
        }
        for _ in range(1)
    )
    result = trackMunicipalAuditFindingClosure(records, date(2026, 6, 30))
    assert result["closure_rate"] == 1.0
    assert result["average_days_to_close"] == 3.0
    assert result["oldest_unresolved_days"] is None


@pytest.mark.parametrize("raw", ["IN-PROGRESS", "in progress", " In_Progress "])
def test_status_string_variants(raw):
    result = trackMunicipalAuditFindingClosure([_finding("F-1", raw, "2026-06-01")], AS_OF)
    assert result["findings"][0]["status"] == "in_progress"


def test_text_fields_whitespace_collapsed():
    result = trackMunicipalAuditFindingClosure(
        [_finding("  F-1 ", "open", "2026-06-01", department="  Parks   and Rec ")], AS_OF
    )
    row = result["findings"][0]
    assert row["finding_id"] == "F-1"
    assert row["department"] == "Parks and Rec"


# --- edge cases -------------------------------------------------------------


def test_empty_input():
    result = trackMunicipalAuditFindingClosure([], AS_OF)
    assert result["finding_count"] == 0
    assert result["status_counts"] == {"open": 0, "in_progress": 0, "closed": 0}
    assert result["closure_rate"] is None
    assert result["average_days_to_close"] is None
    assert result["oldest_unresolved_days"] is None
    assert result["aging_buckets"] == {"0-30": 0, "31-60": 0, "61-90": 0, "91+": 0}
    assert result["by_department"] == {}
    assert result["findings"] == []


@pytest.mark.parametrize(
    ("opened", "bucket"),
    [
        ("2026-06-30", "0-30"),
        ("2026-05-31", "0-30"),
        ("2026-05-30", "31-60"),
        ("2026-05-01", "31-60"),
        ("2026-04-30", "61-90"),
        ("2026-04-01", "61-90"),
        ("2026-03-31", "91+"),
    ],
)
def test_aging_bucket_boundaries(opened, bucket):
    result = trackMunicipalAuditFindingClosure([_finding("F-1", "open", opened)], AS_OF)
    assert result["findings"][0]["aging_bucket"] == bucket


def test_closed_same_day_and_on_as_of():
    result = trackMunicipalAuditFindingClosure(
        [_finding("F-1", "closed", AS_OF, AS_OF)], AS_OF
    )
    assert result["findings"][0]["days_to_close"] == 0
    assert result["average_days_to_close"] == 0.0


def test_average_days_to_close_rounded():
    records = [
        _finding("F-1", "closed", "2026-06-01", "2026-06-02"),
        _finding("F-2", "closed", "2026-06-01", "2026-06-02"),
        _finding("F-3", "closed", "2026-06-01", "2026-06-03"),
    ]
    result = trackMunicipalAuditFindingClosure(records, AS_OF)
    assert result["average_days_to_close"] == 1.33


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("findings", [{"finding_id": "F-1"}, "findings", b"x", 42, None])
def test_rejects_non_iterable_container(findings):
    with pytest.raises(TypeError):
        trackMunicipalAuditFindingClosure(findings, AS_OF)


def test_rejects_non_mapping_record():
    with pytest.raises(TypeError, match=r"findings\[0\]"):
        trackMunicipalAuditFindingClosure(["F-1"], AS_OF)


@pytest.mark.parametrize("missing", ["finding_id", "status", "opened_date"])
def test_rejects_missing_required_field(missing):
    record = _finding("F-1", "open", "2026-06-01")
    del record[missing]
    with pytest.raises(ValueError, match=missing):
        trackMunicipalAuditFindingClosure([record], AS_OF)


def test_rejects_closed_without_closed_date():
    with pytest.raises(ValueError, match="closed_date"):
        trackMunicipalAuditFindingClosure([_finding("F-1", "closed", "2026-06-01")], AS_OF)


def test_rejects_closed_date_on_unresolved_finding():
    with pytest.raises(ValueError, match="only allowed for a closed finding"):
        trackMunicipalAuditFindingClosure(
            [_finding("F-1", "in_progress", "2026-06-01", "2026-06-05")], AS_OF
        )


def test_rejects_closed_before_opened():
    with pytest.raises(ValueError, match="earlier than opened_date"):
        trackMunicipalAuditFindingClosure(
            [_finding("F-1", "closed", "2026-06-10", "2026-06-05")], AS_OF
        )


def test_rejects_dates_after_as_of():
    with pytest.raises(ValueError, match="opened_date is later than asOf"):
        trackMunicipalAuditFindingClosure([_finding("F-1", "open", "2026-07-01")], AS_OF)
    with pytest.raises(ValueError, match="closed_date is later than asOf"):
        trackMunicipalAuditFindingClosure(
            [_finding("F-1", "closed", "2026-06-01", "2026-07-01")], AS_OF
        )


def test_rejects_duplicate_finding_id():
    records = [_finding("F-1", "open", "2026-06-01"), _finding(" F-1", "closed", "2026-06-01", "2026-06-02")]
    with pytest.raises(ValueError, match="duplicate finding_id"):
        trackMunicipalAuditFindingClosure(records, AS_OF)


def test_rejects_unknown_status():
    with pytest.raises(ValueError, match="known audit finding status"):
        trackMunicipalAuditFindingClosure([_finding("F-1", "resolved", "2026-06-01")], AS_OF)
    with pytest.raises(TypeError):
        trackMunicipalAuditFindingClosure([_finding("F-1", 1, "2026-06-01")], AS_OF)


@pytest.mark.parametrize("as_of", ["2026-13-01", "", "June 30"])
def test_rejects_invalid_as_of_string(as_of):
    with pytest.raises(ValueError):
        trackMunicipalAuditFindingClosure([], as_of)


@pytest.mark.parametrize("as_of", [datetime(2026, 6, 30), 20260630, None])
def test_rejects_invalid_as_of_type(as_of):
    with pytest.raises(TypeError):
        trackMunicipalAuditFindingClosure([], as_of)


def test_rejects_blank_or_non_string_text():
    with pytest.raises(ValueError, match="finding_id"):
        trackMunicipalAuditFindingClosure([_finding("   ", "open", "2026-06-01")], AS_OF)
    with pytest.raises(TypeError, match="department"):
        trackMunicipalAuditFindingClosure([_finding("F-1", "open", "2026-06-01", department=7)], AS_OF)
