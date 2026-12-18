"""Deterministic tests for body-level quorum and cancellation measurement."""

import copy

import pytest

from subnet_contracts.sunlight.quorum_attendance import summarize_quorum_records


def held(body="Planning Board", seats=7, present=5, **extra):
    return {"body": body, "status": "held", "seats": seats, "members_present": present, **extra}


def cancelled(body="Planning Board", **extra):
    return {"body": body, "status": "cancelled", **extra}


# --- per-meeting classification -------------------------------------------


def test_held_meeting_with_quorum():
    summary = summarize_quorum_records([held(meeting_id="m-1")])
    assert summary["results"] == [
        {
            "meeting_id": "m-1",
            "body": "Planning Board",
            "status": "held",
            "seats": 7,
            "members_present": 5,
            "quorum_required": 4,
            "quorum_met": True,
        }
    ]


@pytest.mark.parametrize(
    ("seats", "present", "required", "met"),
    [(7, 4, 4, True), (7, 3, 4, False), (6, 4, 4, True), (6, 3, 4, False), (1, 1, 1, True), (5, 0, 3, False)],
)
def test_default_quorum_is_simple_majority(seats, present, required, met):
    result = summarize_quorum_records([held(seats=seats, present=present)])["results"][0]
    assert result["quorum_required"] == required
    assert result["quorum_met"] is met


def test_explicit_quorum_requirement_overrides_majority():
    results = summarize_quorum_records(
        [held(seats=9, present=5, quorum_required=6), held(seats=9, present=6, quorum_required=6)]
    )["results"]
    assert [result["quorum_met"] for result in results] == [False, True]


def test_explicit_none_quorum_uses_default():
    result = summarize_quorum_records([held(seats=5, present=3, quorum_required=None)])["results"][0]
    assert result["quorum_required"] == 3


def test_cancelled_meeting_is_not_classified():
    result = summarize_quorum_records([cancelled(meeting_id="m-2", seats=5)])["results"][0]
    assert result == {
        "meeting_id": "m-2",
        "body": "Planning Board",
        "status": "cancelled",
        "seats": None,
        "members_present": None,
        "quorum_required": None,
        "quorum_met": None,
    }


def test_body_name_is_stripped():
    result = summarize_quorum_records([held(body="  Town Council ")])["results"][0]
    assert result["body"] == "Town Council"


# --- aggregation -----------------------------------------------------------


def test_overall_and_per_body_counts():
    records = [
        held("Town Council", seats=5, present=5),
        held("Town Council", seats=5, present=2),
        cancelled("Town Council"),
        held("Board of Zoning Appeals", seats=5, present=3),
        cancelled("Board of Zoning Appeals"),
        cancelled("Board of Zoning Appeals"),
    ]
    summary = summarize_quorum_records(records)

    assert {key: summary[key] for key in summary if key not in ("bodies", "results")} == {
        "total": 6,
        "held": 3,
        "cancelled": 3,
        "quorum_met": 2,
        "quorum_not_met": 1,
        "quorum_rate": 0.666667,
        "cancellation_rate": 0.5,
        "seat_attendance_rate": 0.666667,
    }
    assert list(summary["bodies"]) == ["Board of Zoning Appeals", "Town Council"]
    assert summary["bodies"]["Town Council"] == {
        "total": 3,
        "held": 2,
        "cancelled": 1,
        "quorum_met": 1,
        "quorum_not_met": 1,
        "quorum_rate": 0.5,
        "cancellation_rate": 0.333333,
        "seat_attendance_rate": 0.7,
    }
    assert summary["bodies"]["Board of Zoning Appeals"] == {
        "total": 3,
        "held": 1,
        "cancelled": 2,
        "quorum_met": 1,
        "quorum_not_met": 0,
        "quorum_rate": 1.0,
        "cancellation_rate": 0.666667,
        "seat_attendance_rate": 0.6,
    }


def test_results_keep_input_order():
    records = [held(meeting_id="b"), cancelled(meeting_id="a"), held(meeting_id="c")]
    summary = summarize_quorum_records(records)
    assert [result["meeting_id"] for result in summary["results"]] == ["b", "a", "c"]


def test_empty_records():
    assert summarize_quorum_records([]) == {
        "total": 0,
        "held": 0,
        "cancelled": 0,
        "quorum_met": 0,
        "quorum_not_met": 0,
        "quorum_rate": None,
        "cancellation_rate": None,
        "seat_attendance_rate": None,
        "bodies": {},
        "results": [],
    }


def test_all_cancelled_has_no_quorum_rate():
    summary = summarize_quorum_records([cancelled(), cancelled()])
    assert summary["cancellation_rate"] == 1.0
    assert summary["quorum_rate"] is None
    assert summary["seat_attendance_rate"] is None


def test_accepts_generator_and_does_not_mutate_input():
    records = [held(), cancelled()]
    snapshot = copy.deepcopy(records)
    summary = summarize_quorum_records(record for record in records)
    assert summary["total"] == 2
    assert records == snapshot


def test_deterministic_output():
    records = [held("B"), cancelled("A"), held("A", present=1)]
    assert summarize_quorum_records(records) == summarize_quorum_records(copy.deepcopy(records))


def test_output_holds_only_counts_and_body_names():
    summary = summarize_quorum_records([held(meeting_id="m-1")])
    assert set(summary["results"][0]) == {
        "meeting_id",
        "body",
        "status",
        "seats",
        "members_present",
        "quorum_required",
        "quorum_met",
    }


# --- validation ------------------------------------------------------------


@pytest.mark.parametrize("records", [{"body": "x"}, "records", b"records"])
def test_rejects_non_iterable_of_mappings(records):
    with pytest.raises(TypeError):
        summarize_quorum_records(records)


def test_rejects_non_mapping_record():
    with pytest.raises(TypeError, match="record 0 must be a mapping"):
        summarize_quorum_records([["held"]])


@pytest.mark.parametrize("missing", ["body", "status"])
def test_rejects_missing_required_key(missing):
    record = held()
    del record[missing]
    with pytest.raises(ValueError, match=missing):
        summarize_quorum_records([record])


@pytest.mark.parametrize("missing", ["seats", "members_present"])
def test_held_meeting_requires_head_counts(missing):
    record = held()
    del record[missing]
    with pytest.raises(ValueError, match=missing):
        summarize_quorum_records([record])


@pytest.mark.parametrize("body", ["", "   ", None, 3])
def test_rejects_invalid_body(body):
    with pytest.raises(ValueError, match="body"):
        summarize_quorum_records([held(body=body)])


@pytest.mark.parametrize("status", ["postponed", "HELD", None])
def test_rejects_unknown_status(status):
    with pytest.raises(ValueError, match="status"):
        summarize_quorum_records([{"body": "Board", "status": status}])


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"seats": 0}, ValueError),
        ({"seats": -3}, ValueError),
        ({"seats": 5.0}, TypeError),
        ({"seats": True}, TypeError),
        ({"present": -1}, ValueError),
        ({"present": 8}, ValueError),
        ({"present": "5"}, TypeError),
        ({"quorum_required": 0}, ValueError),
        ({"quorum_required": 8}, ValueError),
        ({"quorum_required": 4.5}, TypeError),
    ],
)
def test_rejects_invalid_head_counts(overrides, error):
    with pytest.raises(error):
        summarize_quorum_records([held(**overrides)])


def test_error_reports_record_index():
    with pytest.raises(ValueError, match="record 1"):
        summarize_quorum_records([held(), held(present=99)])
