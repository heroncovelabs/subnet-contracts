"""Deterministic tests for the grant compliance milestone tracker."""

import copy
from dataclasses import FrozenInstanceError, fields
from datetime import date, datetime, timedelta

import pytest

from subnet_contracts.sunlight.grant_compliance_milestone_tracker import (
    MILESTONE_STATUSES,
    STATUS_LATE,
    STATUS_MISSING,
    STATUS_ON_TIME,
    MilestoneStatus,
    trackGrantComplianceMilestones,
)

AS_OF = "2026-06-30"


def _milestone(milestone_id, due_date, **extra):
    record = {
        "milestone_id": milestone_id,
        "grant_id": "G-2026-001",
        "name": f"Milestone {milestone_id}",
        "due_date": due_date,
    }
    record.update(extra)
    return record


SAMPLE = [
    # completed a month before the evaluation date -> on time
    _milestone("M-01", "2026-03-31", completed_date="2026-03-15", evidence="report-2026-q1"),
    # completed after the due date even though before as_of -> late
    _milestone("M-02", "2026-05-01", completed_date="2026-05-10", evidence="audit-signed"),
    # due date in the future and open -> missing (not yet due)
    _milestone("M-03", "2026-09-30"),
    # due date before as_of and open -> late
    _milestone("M-04", "2026-04-01", grant_id="G-2026-002"),
]


# --- happy paths ------------------------------------------------------------


def test_sample_classifies_every_status():
    result = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    assert result["as_of"] == "2026-06-30"
    assert result["milestone_count"] == 4
    assert result["status_counts"] == {STATUS_ON_TIME: 1, STATUS_LATE: 2, STATUS_MISSING: 1}
    assert result["completed_count"] == 2
    assert result["missing_evidence_count"] == 0
    assert result["overdue_count"] == 2
    statuses = {item["milestone_id"]: item["status"] for item in result["milestones"]}
    assert statuses == {
        "M-01": STATUS_ON_TIME,
        "M-02": STATUS_LATE,
        "M-03": STATUS_MISSING,
        "M-04": STATUS_LATE,
    }


def test_status_constants_and_order_are_stable():
    assert MILESTONE_STATUSES == ("on_time", "late", "missing")
    assert (STATUS_ON_TIME, STATUS_LATE, STATUS_MISSING) == MILESTONE_STATUSES


def test_on_time_record_shape():
    result = trackGrantComplianceMilestones(
        [_milestone("M-01", "2026-03-31", completed_date="2026-03-15", evidence="report")],
        as_of=AS_OF,
    )
    assert result["milestones"] == [
        {
            "milestone_id": "M-01",
            "grant_id": "G-2026-001",
            "name": "Milestone M-01",
            "due_date": "2026-03-31",
            "completed": True,
            "completed_date": "2026-03-15",
            "evidence": True,
            "days_late": 0,
            "status": "on_time",
            "overdue": False,
            "message": "milestone 'M-01' completed 2026-03-15 on or before due date 2026-03-31",
        }
    ]


def test_late_completed_record_shape():
    result = trackGrantComplianceMilestones(
        [_milestone("M-02", "2026-05-01", completed_date="2026-05-11", evidence="audit")],
        as_of=AS_OF,
    )
    record = result["milestones"][0]
    assert record["status"] == STATUS_LATE
    assert record["completed"] is True
    assert record["days_late"] == 10
    assert record["overdue"] is True
    assert "2026-05-11" in record["message"] and "2026-05-01" in record["message"]


def test_open_records_shape_for_missing_and_late():
    result = trackGrantComplianceMilestones(
        [
            _milestone("FUTURE", "2026-07-01"),
            _milestone("PAST", "2026-06-29"),
        ],
        as_of=AS_OF,
    )
    # Sorted by due date: the past-due open milestone comes first.
    past, future = result["milestones"]
    assert future["status"] == STATUS_MISSING
    assert future["completed"] is False
    assert future["completed_date"] is None
    assert future["days_late"] == 0
    assert future["overdue"] is False
    assert past["status"] == STATUS_LATE
    assert past["completed"] is False
    assert past["completed_date"] is None
    assert past["days_late"] == 1
    assert past["overdue"] is True


def test_milestone_due_today_is_not_late():
    record = trackGrantComplianceMilestones(
        [_milestone("DUE", "2026-06-30")], as_of=AS_OF
    )["milestones"][0]
    assert record["status"] == STATUS_MISSING
    assert record["days_late"] == 0
    assert record["overdue"] is False


def test_milestone_due_yesterday_is_late():
    record = trackGrantComplianceMilestones(
        [_milestone("DUE", "2026-06-29")], as_of=AS_OF
    )["milestones"][0]
    assert record["status"] == STATUS_LATE
    assert record["days_late"] == 1
    assert record["overdue"] is True


def test_empty_input():
    result = trackGrantComplianceMilestones([], as_of=date(2026, 1, 1))
    assert result == {
        "as_of": "2026-01-01",
        "milestone_count": 0,
        "status_counts": {STATUS_ON_TIME: 0, STATUS_LATE: 0, STATUS_MISSING: 0},
        "by_grant": {},
        "completed_count": 0,
        "missing_evidence_count": 0,
        "overdue_count": 0,
        "milestones": [],
    }


def test_accepts_generator_and_as_of_date_object():
    result = trackGrantComplianceMilestones((m for m in SAMPLE), as_of=date(2026, 6, 30))
    assert result["milestone_count"] == 4
    assert result["as_of"] == "2026-06-30"


# --- completion boundary ----------------------------------------------------


def test_completed_on_due_date_is_on_time():
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-15", completed_date="2026-05-15", evidence="e")],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["status"] == STATUS_ON_TIME
    assert record["days_late"] == 0
    assert record["overdue"] is False


def test_completed_one_day_after_due_date_is_late():
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-15", completed_date="2026-05-16", evidence="e")],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["status"] == STATUS_LATE
    assert record["days_late"] == 1
    assert record["overdue"] is True


def test_completed_milestone_status_ignores_as_of():
    milestone = _milestone("M", "2026-05-15", completed_date="2026-05-20", evidence="e")
    before = trackGrantComplianceMilestones([milestone], as_of="2026-01-01")["milestones"][0]
    after = trackGrantComplianceMilestones([milestone], as_of="2027-01-01")["milestones"][0]
    assert before == after
    assert before["status"] == STATUS_LATE


def test_completion_date_after_as_of_is_still_measured_against_due_date():
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-15", completed_date="2026-08-01", evidence="e")],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["status"] == STATUS_LATE
    assert record["days_late"] == (date(2026, 8, 1) - date(2026, 5, 15)).days


def test_completion_dates_accept_date_objects():
    record = trackGrantComplianceMilestones(
        [
            _milestone(
                "M",
                date(2026, 5, 15),
                completed_date=date(2026, 5, 10),
                evidence="e",
            )
        ],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["due_date"] == "2026-05-15"
    assert record["completed_date"] == "2026-05-10"
    assert record["status"] == STATUS_ON_TIME


def test_leap_day_due_date_is_supported():
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2028-02-29", completed_date="2028-03-01", evidence="e")],
        as_of="2028-03-01",
    )["milestones"][0]
    assert record["status"] == STATUS_LATE
    assert record["days_late"] == 1


def test_multi_year_gap_counts_days():
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2024-02-28", completed_date="2025-03-01", evidence="e")],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["days_late"] == (date(2025, 3, 1) - date(2024, 2, 28)).days


# --- completion evidence ----------------------------------------------------


def test_completed_date_without_evidence_is_not_completed():
    result = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01")],
        as_of=AS_OF,
    )
    record = result["milestones"][0]
    assert record["completed"] is False
    assert record["completed_date"] is None
    assert record["evidence"] is False
    assert record["status"] == STATUS_LATE
    assert result["completed_count"] == 0
    assert result["missing_evidence_count"] == 1


def test_evidence_alone_does_not_complete_a_milestone():
    result = trackGrantComplianceMilestones(
        [_milestone("M", "2026-09-01", evidence="uploaded-but-not-signed")],
        as_of=AS_OF,
    )
    record = result["milestones"][0]
    assert record["evidence"] is True
    assert record["completed"] is False
    assert record["status"] == STATUS_MISSING
    assert result["completed_count"] == 0
    assert result["missing_evidence_count"] == 0


def test_blank_evidence_is_not_evidence():
    result = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01", evidence="   ")],
        as_of=AS_OF,
    )
    record = result["milestones"][0]
    assert record["evidence"] is False
    assert record["completed"] is False
    assert record["status"] == STATUS_LATE
    assert result["missing_evidence_count"] == 1


def test_none_evidence_is_not_evidence():
    result = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01", evidence=None)],
        as_of=AS_OF,
    )
    assert result["milestones"][0]["evidence"] is False
    assert result["missing_evidence_count"] == 1


@pytest.mark.parametrize(
    "evidence",
    [
        "report.pdf",
        {"evidence_id": "EV-1"},
        {"evidence_uri": "https://example.org/report"},
        {"uri": "s3://bucket/report"},
        {"id": "EV-7", "text": "signed"},
        ["EV-1", "EV-2"],
        ("EV-1",),
        {"EV-1", "EV-2"},
        [None, "EV-1"],
        [{"evidence_id": "EV-1"}],
    ],
)
def test_evidence_forms_complete_the_milestone(evidence):
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01", evidence=evidence)],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["evidence"] is True
    assert record["completed"] is True
    assert record["status"] == STATUS_ON_TIME


@pytest.mark.parametrize(
    "evidence",
    [
        "",
        "   ",
        {},
        {"evidence_id": "  "},
        {"uri": 7},
        {"id": 7},
        [],
        ["", "   "],
        {},
    ],
)
def test_evidence_containers_without_text_are_not_evidence(evidence):
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01", evidence=evidence)],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["evidence"] is False
    assert record["completed"] is False
    assert record["status"] == STATUS_LATE


def test_evidence_id_and_uri_keys_are_accepted():
    result = trackGrantComplianceMilestones(
        [
            _milestone("A", "2026-05-01", completed_date="2026-04-01", evidence_id="EV-1"),
            _milestone("B", "2026-05-01", completed_date="2026-04-01", evidence_uri="s3://doc"),
            _milestone("C", "2026-05-01", completed_date="2026-04-01", evidence_id="  ", evidence_uri="s3://doc2"),
        ],
        as_of=AS_OF,
    )
    assert [item["evidence"] for item in result["milestones"]] == [True, True, True]
    assert result["completed_count"] == 3


@pytest.mark.parametrize("evidence", [42, 1.5, True, [42], [7]])
def test_unsupported_evidence_type_is_rejected(evidence):
    with pytest.raises(TypeError, match="evidence"):
        trackGrantComplianceMilestones(
            [_milestone("M", "2026-05-01", evidence=evidence)], as_of=AS_OF
        )


@pytest.mark.parametrize("evidence", [["EV-1", 7], [{"evidence_id": "EV-1"}, 7]])
def test_evidence_lists_use_the_first_valid_item(evidence):
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01", evidence=evidence)],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["evidence"] is True
    assert record["completed"] is True


@pytest.mark.parametrize("evidence", [{"id": 7}, {"text": 7}, {"evidence_id": None}, {"unrelated": "x"}])
def test_non_string_items_inside_evidence_mappings_count_as_no_evidence(evidence):
    record = trackGrantComplianceMilestones(
        [_milestone("M", "2026-05-01", completed_date="2026-04-01", evidence=evidence)],
        as_of=AS_OF,
    )["milestones"][0]
    assert record["evidence"] is False
    assert record["completed"] is False


# --- ordering and grouping --------------------------------------------------


def test_milestones_are_sorted_by_grant_due_date_then_id():
    records = [
        _milestone("Z-2", "2026-01-01", grant_id="G-B"),
        _milestone("A-1", "2026-02-01", grant_id="G-B"),
        _milestone("M-1", "2026-01-01", grant_id="G-A"),
        _milestone("M-2", "2026-01-01", grant_id="G-A"),
        _milestone("X-1", "2025-12-01", grant_id="G-A"),
    ]
    result = trackGrantComplianceMilestones(records, as_of=AS_OF)
    assert [(item["grant_id"], item["due_date"], item["milestone_id"]) for item in result["milestones"]] == [
        ("G-A", "2025-12-01", "X-1"),
        ("G-A", "2026-01-01", "M-1"),
        ("G-A", "2026-01-01", "M-2"),
        ("G-B", "2026-01-01", "Z-2"),
        ("G-B", "2026-02-01", "A-1"),
    ]


def test_by_grant_groups_counts_in_sorted_grant_order():
    result = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    assert list(result["by_grant"]) == ["G-2026-001", "G-2026-002"]
    assert result["by_grant"]["G-2026-001"] == {"on_time": 1, "late": 1, "missing": 1}
    assert result["by_grant"]["G-2026-002"] == {"on_time": 0, "late": 1, "missing": 0}


def test_missing_grant_id_defaults_to_unassigned_bucket():
    result = trackGrantComplianceMilestones(
        [{"milestone_id": "M", "name": "Ungrouped", "due_date": "2026-09-01"}],
        as_of=AS_OF,
    )
    assert result["milestones"][0]["grant_id"] == "unassigned"
    assert result["by_grant"] == {"unassigned": {"on_time": 0, "late": 0, "missing": 1}}


def test_grant_ids_are_case_sensitive_buckets():
    records = [
        _milestone("A", "2026-09-01", grant_id="grant-1"),
        _milestone("B", "2026-09-01", grant_id="Grant-1"),
    ]
    result = trackGrantComplianceMilestones(records, as_of=AS_OF)
    assert list(result["by_grant"]) == ["Grant-1", "grant-1"]


def test_result_is_independent_of_input_order_and_repeatable():
    first = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    second = trackGrantComplianceMilestones(list(reversed(SAMPLE)), as_of=AS_OF)
    third = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    assert first == second == third


def test_input_is_not_mutated():
    original = copy.deepcopy(SAMPLE)
    trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    assert SAMPLE == original


def test_input_mapping_is_copied_not_aliased():
    record = _milestone("M", "2026-09-01")
    result = trackGrantComplianceMilestones([record], as_of=AS_OF)
    record["due_date"] = "2020-01-01"
    assert result["milestones"][0]["due_date"] == "2026-09-01"


def test_extra_keys_are_ignored():
    record = _milestone("M", "2026-09-01", note="extra field", owner=7)
    result = trackGrantComplianceMilestones([record], as_of=AS_OF)
    assert result["milestones"][0]["status"] == STATUS_MISSING
    assert "note" not in result["milestones"][0]


def test_returned_dicts_are_fresh_objects():
    first = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    first["status_counts"]["on_time"] = 99
    first["by_grant"]["G-2026-001"]["late"] = 99
    first["milestones"][0]["status"] = "tampered"
    second = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    assert second["status_counts"]["on_time"] == 1
    assert second["by_grant"]["G-2026-001"]["late"] == 1
    assert second["milestones"][0]["status"] == STATUS_ON_TIME


def test_text_fields_are_whitespace_collapsed():
    record = _milestone("  M-01 ", "2026-03-31", name="  Quarterly   report \n ", grant_id="  G-1 ")
    result = trackGrantComplianceMilestones([record], as_of=AS_OF)
    item = result["milestones"][0]
    assert item["milestone_id"] == "M-01"
    assert item["name"] == "Quarterly report"
    assert item["grant_id"] == "G-1"
    assert list(result["by_grant"]) == ["G-1"]


# --- MilestoneStatus dataclass ----------------------------------------------


def test_milestone_status_exports_expected_fields():
    assert [field.name for field in fields(MilestoneStatus)] == [
        "milestone_id",
        "grant_id",
        "name",
        "due_date",
        "status",
        "completed",
        "completed_date",
        "evidence",
        "days_late",
        "overdue",
        "message",
    ]


def test_milestone_status_to_dict_roundtrips_result_record():
    result = trackGrantComplianceMilestones(SAMPLE, as_of=AS_OF)
    record = result["milestones"][0]
    status = MilestoneStatus(
        milestone_id=record["milestone_id"],
        grant_id=record["grant_id"],
        name=record["name"],
        due_date=date.fromisoformat(record["due_date"]),
        status=record["status"],
        completed=record["completed"],
        completed_date=None if record["completed_date"] is None else date.fromisoformat(record["completed_date"]),
        evidence=record["evidence"],
        days_late=record["days_late"],
        overdue=record["overdue"],
        message=record["message"],
    )
    assert status.to_dict() == record


def test_milestone_status_defaults_and_str():
    status = MilestoneStatus(
        milestone_id="M-1",
        grant_id="G-1",
        name="Report",
        due_date=date(2026, 5, 1),
        status=STATUS_ON_TIME,
        completed=True,
    )
    assert status.completed_date is None
    assert status.evidence is False
    assert status.days_late == 0
    assert status.overdue is False
    assert status.message == ""
    assert str(status) == "on_time: "


def test_milestone_status_is_frozen():
    status = MilestoneStatus(
        milestone_id="M-1",
        grant_id="G-1",
        name="Report",
        due_date=date(2026, 5, 1),
        status=STATUS_MISSING,
        completed=False,
    )
    with pytest.raises(FrozenInstanceError):
        status.status = STATUS_LATE


def test_milestone_status_equality_and_hashing():
    first = MilestoneStatus("M", "G", "n", date(2026, 1, 1), STATUS_MISSING, False)
    second = MilestoneStatus("M", "G", "n", date(2026, 1, 1), STATUS_MISSING, False)
    assert first == second
    assert hash(first) == hash(second)
    assert len({first, second}) == 1


def test_to_dict_formats_none_completed_date():
    status = MilestoneStatus("M", "G", "n", date(2026, 1, 1), STATUS_MISSING, False)
    payload = status.to_dict()
    assert payload["completed_date"] is None
    assert payload["due_date"] == "2026-01-01"


# --- summary arithmetic -----------------------------------------------------


def test_summary_counts_add_up_for_large_mixed_batch():
    records = []
    for index in range(30):
        due = date(2026, 1, 1) + timedelta(days=index * 10)
        record = _milestone(f"M-{index:03d}", due, grant_id=f"G-{index % 3}")
        if index % 3 == 0:
            record["completed_date"] = due - timedelta(days=2)
            record["evidence"] = "e"
        elif index % 3 == 1:
            record["completed_date"] = due + timedelta(days=3)
            record["evidence"] = "e"
        records.append(record)

    result = trackGrantComplianceMilestones(records, as_of="2026-06-15")
    counts = result["status_counts"]
    assert sum(counts.values()) == result["milestone_count"] == 30
    assert sum(sum(bucket.values()) for bucket in result["by_grant"].values()) == 30
    for status in MILESTONE_STATUSES:
        assert sum(bucket[status] for bucket in result["by_grant"].values()) == counts[status]
    assert result["completed_count"] == sum(1 for item in result["milestones"] if item["completed"])
    assert result["overdue_count"] == sum(1 for item in result["milestones"] if item["overdue"])
    assert result["overdue_count"] == counts[STATUS_LATE]


def test_missing_evidence_count_only_counts_dated_completions():
    records = [
        _milestone("A", "2026-05-01", completed_date="2026-04-01"),  # dated, no evidence
        _milestone("B", "2026-05-01", completed_date="2026-04-01", evidence="e"),  # dated, evidence
        _milestone("C", "2026-05-01"),  # no completion date
        _milestone("D", "2026-05-01", evidence="e"),  # evidence but no completion date
    ]
    result = trackGrantComplianceMilestones(records, as_of=AS_OF)
    assert result["missing_evidence_count"] == 1
    assert result["completed_count"] == 1


def test_overdue_count_includes_past_due_open_and_completed_late_only():
    records = [
        _milestone("ON_TIME", "2026-05-01", completed_date="2026-04-01", evidence="e"),
        _milestone("LATE_COMPLETED", "2026-05-01", completed_date="2026-06-01", evidence="e"),
        _milestone("LATE_OPEN", "2026-06-29"),
        _milestone("OPEN_DUE_TODAY", "2026-06-30"),
        _milestone("OPEN_FUTURE", "2026-07-01"),
    ]
    result = trackGrantComplianceMilestones(records, as_of=AS_OF)
    assert result["overdue_count"] == 2
    flags = {item["milestone_id"]: item["overdue"] for item in result["milestones"]}
    assert flags == {
        "ON_TIME": False,
        "LATE_COMPLETED": True,
        "LATE_OPEN": True,
        "OPEN_DUE_TODAY": False,
        "OPEN_FUTURE": False,
    }


def test_as_of_in_far_future_makes_open_milestones_late():
    records = [_milestone("M", "2026-01-01")]
    early = trackGrantComplianceMilestones(records, as_of="2025-12-31")["milestones"][0]
    later = trackGrantComplianceMilestones(records, as_of="2026-01-02")["milestones"][0]
    assert early["status"] == STATUS_MISSING
    assert later["status"] == STATUS_LATE
    assert later["days_late"] == 1


def test_same_milestone_is_evaluated_independently_per_call():
    record = _milestone("M", "2026-06-01")
    first = trackGrantComplianceMilestones([record], as_of="2026-05-01")
    second = trackGrantComplianceMilestones([record], as_of="2026-06-01")
    third = trackGrantComplianceMilestones([record], as_of="2026-06-02")
    assert [r["status_counts"][STATUS_MISSING] for r in (first, second, third)] == [1, 1, 0]
    assert [r["status_counts"][STATUS_LATE] for r in (first, second, third)] == [0, 0, 1]


# --- input validation -------------------------------------------------------


@pytest.mark.parametrize("records", [{}, "records", b"records", None, 7])
def test_milestones_must_be_an_iterable_of_mappings(records):
    with pytest.raises(TypeError, match="milestones"):
        trackGrantComplianceMilestones(records, as_of=AS_OF)


def test_record_must_be_a_mapping():
    with pytest.raises(TypeError, match=r"milestones\[0\] must be a mapping"):
        trackGrantComplianceMilestones([("M-1", "2026-01-01")], as_of=AS_OF)


def test_record_index_is_reported_for_later_bad_record():
    with pytest.raises(TypeError, match=r"milestones\[1\] must be a mapping"):
        trackGrantComplianceMilestones([_milestone("M-1", "2026-01-01"), "bad"], as_of=AS_OF)


@pytest.mark.parametrize("key", ["milestone_id", "name", "due_date"])
def test_missing_required_field(key):
    record = _milestone("M-1", "2026-01-01")
    del record[key]
    with pytest.raises(ValueError, match=key):
        trackGrantComplianceMilestones([record], as_of=AS_OF)


@pytest.mark.parametrize("value", ["", "   ", None, 4])
def test_milestone_id_must_be_non_empty_text(value):
    with pytest.raises((TypeError, ValueError), match="milestone_id"):
        trackGrantComplianceMilestones([_milestone(value, "2026-01-01")], as_of=AS_OF)


@pytest.mark.parametrize("value", ["", "   ", None, 4])
def test_name_must_be_non_empty_text(value):
    with pytest.raises((TypeError, ValueError), match="name"):
        trackGrantComplianceMilestones([_milestone("M-1", "2026-01-01", name=value)], as_of=AS_OF)


@pytest.mark.parametrize("value", [4, "", "   ", 1.5, []])
def test_grant_id_when_present_must_be_non_empty_text(value):
    with pytest.raises((TypeError, ValueError), match="grant_id"):
        trackGrantComplianceMilestones([_milestone("M-1", "2026-01-01", grant_id=value)], as_of=AS_OF)


def test_grant_id_none_is_treated_as_omitted():
    result = trackGrantComplianceMilestones(
        [_milestone("M-1", "2026-01-01", grant_id=None)], as_of=AS_OF
    )
    assert result["milestones"][0]["grant_id"] == "unassigned"


def test_duplicate_milestone_id_is_rejected():
    records = [_milestone("M-1", "2026-01-01"), _milestone(" M-1 ", "2026-02-01")]
    with pytest.raises(ValueError, match="duplicate milestone_id"):
        trackGrantComplianceMilestones(records, as_of=AS_OF)


def test_duplicate_detection_happens_after_whitespace_collapsing():
    records = [_milestone("M 1", "2026-01-01"), _milestone("M   1", "2026-02-01")]
    with pytest.raises(ValueError, match="duplicate milestone_id"):
        trackGrantComplianceMilestones(records, as_of=AS_OF)


def _with_field(field, value):
    record = _milestone("M", "2026-01-01")
    record[field] = value
    return record


@pytest.mark.parametrize("field", ["due_date", "completed_date"])
@pytest.mark.parametrize("value", ["2026-13-01", "06/30/2026", "not a date", ""])
def test_invalid_date_strings_are_rejected(field, value):
    with pytest.raises(ValueError, match=field):
        trackGrantComplianceMilestones([_with_field(field, value)], as_of=AS_OF)


@pytest.mark.parametrize("field", ["due_date", "completed_date"])
@pytest.mark.parametrize("value", [20260101, [2026, 1, 1], datetime(2026, 1, 1, 12, 0)])
def test_invalid_date_types_are_rejected(field, value):
    with pytest.raises(TypeError, match=field):
        trackGrantComplianceMilestones([_with_field(field, value)], as_of=AS_OF)


def test_missing_due_date_is_required_even_for_completed_milestone():
    record = _milestone("M", "2026-01-01", completed_date="2026-01-01", evidence="e")
    del record["due_date"]
    with pytest.raises(ValueError, match="due_date"):
        trackGrantComplianceMilestones([record], as_of=AS_OF)


def test_as_of_is_required():
    with pytest.raises(TypeError):
        trackGrantComplianceMilestones([])


@pytest.mark.parametrize("value", ["yesterday", "2026-02-30", ""])
def test_as_of_invalid_string_is_rejected(value):
    with pytest.raises(ValueError, match="as_of"):
        trackGrantComplianceMilestones([], as_of=value)


@pytest.mark.parametrize("value", [None, 20260630, datetime(2026, 6, 30, 9, 0)])
def test_as_of_invalid_type_is_rejected(value):
    with pytest.raises(TypeError, match="as_of"):
        trackGrantComplianceMilestones([], as_of=value)


def test_validation_failure_in_later_record_prevents_partial_result():
    records = [
        _milestone("M-1", "2026-03-31", completed_date="2026-03-15", evidence="e"),
        {"milestone_id": "M-2", "name": "Broken"},
    ]
    with pytest.raises(ValueError, match="due_date"):
        trackGrantComplianceMilestones(records, as_of=AS_OF)


def test_validation_happens_before_completion_but_as_of_is_checked_first():
    with pytest.raises(ValueError, match="as_of"):
        trackGrantComplianceMilestones([{"bad": "record"}], as_of="nope")
