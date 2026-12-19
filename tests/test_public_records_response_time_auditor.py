from datetime import date

import pytest

from subnet_contracts.sunlight.public_records_response_time_auditor import (
    STATUS_LATE,
    STATUS_MET,
    STATUS_OPEN,
    STATUS_OVERDUE,
    STATUSES,
    RecordsRequest,
    audit_records_response_times,
    render_summary,
)


def _by_id(audit):
    return {result["request_id"]: result for result in audit["results"]}


def test_met_request_at_exact_due_date():
    request = RecordsRequest("R-1", "2026-03-02", "2026-03-12", "2026-03-12")
    audit = audit_records_response_times([request], limit_days=10)
    entry = audit["results"][0]
    assert entry == {
        "request_id": "R-1",
        "received_iso": "2026-03-02",
        "due_iso": "2026-03-12",
        "statutory_due_iso": "2026-03-12",
        "fulfilled_iso": "2026-03-12",
        "elapsed_days": 10,
        "days_past_due": 0,
        "within_statutory_limit": True,
        "late_fulfilled": False,
        "overdue": False,
        "status": STATUS_MET,
    }
    assert audit["as_of_iso"] is None
    assert audit["limit_days"] == 10
    assert audit["total"] == 1
    assert audit["counts"] == {"met": 1, "late": 0, "open": 0, "overdue": 0}
    assert audit["within_limit_count"] == 1
    assert audit["within_limit_rate"] == 1.0
    assert audit["days_since_receipt"] == [10]
    assert audit["overdue_count"] == 0
    assert audit["overdue_request_ids"] == []
    assert audit["late_fulfilled_count"] == 0
    assert audit["late_fulfilled_request_ids"] == []
    assert audit["flagged_request_ids"] == []


def test_fulfilled_before_due_date_is_met_with_short_elapsed():
    request = RecordsRequest("R-2", "2026-03-02", "2026-03-12", "2026-03-04")
    audit = audit_records_response_times([request], limit_days=10)
    entry = audit["results"][0]
    assert entry["status"] == STATUS_MET
    assert entry["elapsed_days"] == 2
    assert entry["days_past_due"] == 0
    assert entry["within_statutory_limit"] is True


def test_fulfilled_one_day_after_due_is_late():
    request = RecordsRequest("R-3", "2026-03-02", "2026-03-12", "2026-03-13")
    audit = audit_records_response_times([request], limit_days=10)
    entry = audit["results"][0]
    assert entry["status"] == STATUS_LATE
    assert entry["days_past_due"] == 1
    assert entry["elapsed_days"] == 11
    assert entry["within_statutory_limit"] is True
    assert entry["late_fulfilled"] is True
    assert entry["overdue"] is False
    assert audit["counts"] == {"met": 0, "late": 1, "open": 0, "overdue": 0}
    assert audit["late_fulfilled_count"] == 1
    assert audit["late_fulfilled_request_ids"] == ["R-3"]
    assert audit["overdue_request_ids"] == []
    assert audit["flagged_request_ids"] == ["R-3"]


def test_late_fulfilled_request_is_judged_against_its_recorded_due_date():
    # Due date was extended beyond the default limit; fulfillment after the
    # extended due date is still late, while the recorded due date stays the
    # reference.
    request = RecordsRequest("R-4", "2026-03-02", "2026-03-25", "2026-03-26")
    audit = audit_records_response_times([request], limit_days=10)
    entry = audit["results"][0]
    assert entry["statutory_due_iso"] == "2026-03-12"
    assert entry["within_statutory_limit"] is False
    assert entry["status"] == STATUS_LATE
    assert entry["days_past_due"] == 1
    assert entry["elapsed_days"] == 24


def test_pending_request_without_as_of_is_open():
    request = RecordsRequest("R-5", "2026-03-02", "2026-03-12")
    audit = audit_records_response_times([request], limit_days=10)
    entry = audit["results"][0]
    assert entry["status"] == STATUS_OPEN
    assert entry["fulfilled_iso"] is None
    assert entry["elapsed_days"] is None
    assert entry["days_past_due"] == 0
    assert entry["late_fulfilled"] is False
    assert entry["overdue"] is False
    assert audit["days_since_receipt"] == [None]
    assert audit["overdue_request_ids"] == []
    assert audit["flagged_request_ids"] == []


def test_pending_request_on_due_date_is_not_overdue():
    request = RecordsRequest("R-6", "2026-03-02", "2026-03-12")
    audit = audit_records_response_times([request], limit_days=10, as_of_iso="2026-03-12")
    entry = audit["results"][0]
    assert entry["status"] == STATUS_OPEN
    assert entry["days_past_due"] == 0
    assert entry["elapsed_days"] == 10
    assert audit["overdue_count"] == 0


def test_pending_request_after_due_date_is_overdue():
    request = RecordsRequest("R-7", "2026-03-02", "2026-03-12")
    audit = audit_records_response_times([request], limit_days=10, as_of_iso="2026-03-15")
    entry = audit["results"][0]
    assert entry["status"] == STATUS_OVERDUE
    assert entry["days_past_due"] == 3
    assert entry["elapsed_days"] == 13
    assert entry["overdue"] is True
    assert entry["late_fulfilled"] is False
    assert entry["fulfilled_iso"] is None
    assert audit["as_of_iso"] == "2026-03-15"
    assert audit["overdue_count"] == 1
    assert audit["overdue_request_ids"] == ["R-7"]
    assert audit["late_fulfilled_request_ids"] == []
    assert audit["flagged_request_ids"] == ["R-7"]


def test_overdue_is_judged_against_recorded_due_date_not_limit():
    request = RecordsRequest("R-8", "2026-03-02", "2026-03-30")
    audit = audit_records_response_times([request], limit_days=10, as_of_iso="2026-03-20")
    entry = audit["results"][0]
    assert entry["within_statutory_limit"] is False
    assert entry["status"] == STATUS_OPEN
    assert entry["days_past_due"] == 0
    audit_on_due = audit_records_response_times([request], limit_days=10, as_of_iso="2026-03-30")
    assert audit_on_due["results"][0]["status"] == STATUS_OPEN
    audit_over = audit_records_response_times([request], limit_days=10, as_of_iso="2026-03-31")
    assert audit_over["results"][0]["status"] == STATUS_OVERDUE
    assert audit_over["results"][0]["days_past_due"] == 1


def test_mixed_batch_counts_and_order_preserved():
    requests = [
        RecordsRequest("M-1", "2026-03-02", "2026-03-12", "2026-03-05"),
        RecordsRequest("M-2", "2026-03-02", "2026-03-12", "2026-03-20"),
        RecordsRequest("M-3", "2026-03-02", "2026-03-12"),
        RecordsRequest("M-4", "2026-03-02", "2026-03-10"),
        RecordsRequest("M-5", "2026-03-02", "2026-03-12", "2026-03-11"),
    ]
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-15")
    assert [result["request_id"] for result in audit["results"]] == [
        "M-1",
        "M-2",
        "M-3",
        "M-4",
        "M-5",
    ]
    assert audit["counts"] == {"met": 2, "late": 1, "open": 0, "overdue": 2}
    assert audit["total"] == 5
    assert audit["within_limit_count"] == 5
    assert audit["within_limit_rate"] == 1.0
    assert audit["days_since_receipt"] == [3, 18, 13, 13, 9]
    assert audit["late_fulfilled_request_ids"] == ["M-2"]
    assert audit["overdue_request_ids"] == ["M-3", "M-4"]
    assert audit["flagged_request_ids"] == ["M-2", "M-3", "M-4"]
    order = [result["request_id"] for result in audit["results"]]
    assert sorted(audit["flagged_request_ids"], key=order.index) == ["M-2", "M-3", "M-4"]
    by_id = _by_id(audit)
    assert by_id["M-4"]["status"] == STATUS_OVERDUE
    assert by_id["M-4"]["days_past_due"] == 5
    assert by_id["M-3"]["status"] == STATUS_OVERDUE
    assert by_id["M-3"]["days_past_due"] == 3
    assert by_id["M-2"]["status"] == STATUS_LATE
    assert by_id["M-2"]["days_past_due"] == 8
    assert by_id["M-1"]["status"] == STATUS_MET
    assert by_id["M-5"]["status"] == STATUS_MET


def test_flagged_ids_late_first_then_overdue_in_input_order():
    requests = [
        RecordsRequest("A", "2026-03-02", "2026-03-12"),  # overdue
        RecordsRequest("B", "2026-03-02", "2026-03-12", "2026-03-13"),  # late
        RecordsRequest("C", "2026-03-02", "2026-03-12"),  # overdue
        RecordsRequest("D", "2026-03-02", "2026-03-12", "2026-03-20"),  # late
    ]
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-15")
    assert audit["late_fulfilled_request_ids"] == ["B", "D"]
    assert audit["overdue_request_ids"] == ["A", "C"]
    assert audit["flagged_request_ids"] == ["B", "D", "A", "C"]


def test_zero_limit_means_same_day_fulfillment_is_met_only():
    met = RecordsRequest("Z-1", "2026-03-02", "2026-03-02", "2026-03-02")
    late = RecordsRequest("Z-2", "2026-03-02", "2026-03-02", "2026-03-03")
    audit = audit_records_response_times([met, late], limit_days=0)
    by_id = _by_id(audit)
    assert by_id["Z-1"]["status"] == STATUS_MET
    assert by_id["Z-1"]["elapsed_days"] == 0
    assert by_id["Z-2"]["status"] == STATUS_LATE
    assert by_id["Z-2"]["days_past_due"] == 1
    assert by_id["Z-2"]["within_statutory_limit"] is True


def test_empty_request_list():
    audit = audit_records_response_times([], limit_days=5, as_of_iso="2026-03-02")
    assert audit["total"] == 0
    assert audit["results"] == []
    assert audit["counts"] == {"met": 0, "late": 0, "open": 0, "overdue": 0}
    assert audit["within_limit_count"] == 0
    assert audit["within_limit_rate"] is None
    assert audit["days_since_receipt"] == []
    assert audit["overdue_count"] == 0
    assert audit["late_fulfilled_count"] == 0
    assert audit["flagged_request_ids"] == []
    assert audit["as_of_iso"] == "2026-03-02"
    assert audit["summary"].splitlines() == [
        "Public records response time audit",
        "Statutory limit: 5 days",
        "Requests reviewed: 0",
        "Met: 0",
        "Late: 0",
        "Open: 0",
        "Overdue: 0",
        "Within statutory limit: 0",
        "Overdue: 0",
        "Late-fulfilled: 0",
        "Within-limit rate: n/a",
        "Flagged requests: none",
    ]


def test_requests_may_be_mappings_and_dates():
    requests = [
        {
            "request_id": "D-1",
            "received_iso": date(2026, 3, 2),
            "due_iso": "2026-03-12",
            "fulfilled_iso": date(2026, 3, 10),
        },
        {"request_id": "D-2", "received_iso": " 2026-03-02 ", "due_iso": " 2026-03-12 "},
    ]
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso=date(2026, 3, 12))
    assert audit["as_of_iso"] == "2026-03-12"
    by_id = _by_id(audit)
    assert by_id["D-1"]["status"] == STATUS_MET
    assert by_id["D-1"]["received_iso"] == "2026-03-02"
    assert by_id["D-1"]["fulfilled_iso"] == "2026-03-10"
    assert by_id["D-2"]["status"] == STATUS_OPEN
    assert by_id["D-2"]["fulfilled_iso"] is None


def test_records_request_defaults_fulfilled_to_none():
    request = RecordsRequest("R-9", "2026-03-02", "2026-03-12")
    assert request.fulfilled_iso is None


def test_statuses_constant_lists_every_status():
    assert STATUSES == ("met", "late", "open", "overdue")


def test_summary_matches_deterministic_lines():
    requests = [
        RecordsRequest("S-1", "2026-03-02", "2026-03-12", "2026-03-10"),
        RecordsRequest("S-2", "2026-03-02", "2026-03-12", "2026-03-20"),
        RecordsRequest("S-3", "2026-03-02", "2026-03-12"),
    ]
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-15")
    expected = "\n".join(
        [
            "Public records response time audit",
            "Statutory limit: 10 days",
            "Requests reviewed: 3",
            "Met: 1",
            "Late: 1",
            "Open: 0",
            "Overdue: 1",
            "Within statutory limit: 3",
            "Overdue: 1",
            "Late-fulfilled: 1",
            "Within-limit rate: 100.0%",
            "Flagged requests:",
            "- S-2: late-fulfilled on 2026-03-20 (due 2026-03-12, 8 day(s) past due)",
            "- S-3: overdue as of 2026-03-15 (due 2026-03-12, 3 day(s) past due)",
        ]
    )
    assert audit["summary"] == expected
    assert render_summary(audit) == expected


def test_summary_without_flagged_requests_and_fractional_rate():
    requests = [
        RecordsRequest("S-4", "2026-03-02", "2026-03-12", "2026-03-05"),
        RecordsRequest("S-5", "2026-03-02", "2026-03-12", "2026-03-06"),
        RecordsRequest("S-6", "2026-03-02", "2026-03-12"),
    ]
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-11")
    assert audit["within_limit_rate"] == 1.0
    assert audit["summary"].splitlines()[-2:] == [
        "Within-limit rate: 100.0%",
        "Flagged requests: none",
    ]

    # Three of ten recorded due dates fall within the ten-day statutory limit.
    requests = []
    for index in range(3):
        requests.append(
            RecordsRequest(f"F-{index}", "2026-03-02", "2026-03-12", "2026-03-12")
        )
    for index in range(3, 10):
        requests.append(RecordsRequest(f"F-{index}", "2026-03-02", "2026-03-20"))
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-11")
    assert audit["within_limit_count"] == 3
    assert audit["within_limit_rate"] == 0.3
    assert "Within-limit rate: 30.0%" in audit["summary"].splitlines()
    assert audit["summary"].endswith("Flagged requests: none")


def test_render_summary_reflects_counts():
    requests = [
        RecordsRequest("S-10", "2026-03-02", "2026-03-12", "2026-03-10"),
        RecordsRequest("S-11", "2026-03-02", "2026-03-12", "2026-03-20"),
    ]
    audit = audit_records_response_times(requests, limit_days=10)
    lines = render_summary(audit).splitlines()
    assert "Statutory limit: 10 days" in lines
    assert "Requests reviewed: 2" in lines
    assert "Met: 1" in lines
    assert "Late: 1" in lines
    assert "Open: 0" in lines
    assert "Overdue: 0" in lines
    assert "Late-fulfilled: 1" in lines
    assert lines.count("Overdue: 0") == 2
    assert audit["summary"] == render_summary(audit)


def test_leap_day_and_year_boundary_elapsed_days():
    leap = RecordsRequest("Y-1", "2024-02-27", "2024-03-05", "2024-03-02")
    audit = audit_records_response_times([leap], limit_days=7)
    entry = audit["results"][0]
    assert entry["statutory_due_iso"] == "2024-03-05"
    assert entry["elapsed_days"] == 4
    assert entry["status"] == STATUS_MET

    year_end = RecordsRequest("Y-2", "2026-12-28", "2027-01-04", "2027-01-05")
    audit = audit_records_response_times([year_end], limit_days=7)
    entry = audit["results"][0]
    assert entry["statutory_due_iso"] == "2027-01-04"
    assert entry["elapsed_days"] == 8
    assert entry["days_past_due"] == 1
    assert entry["status"] == STATUS_LATE

    year_boundary_due = RecordsRequest("Y-3", "2026-12-25", "2027-01-01")
    audit = audit_records_response_times(
        [year_boundary_due], limit_days=7, as_of_iso="2027-01-02"
    )
    entry = audit["results"][0]
    assert entry["statutory_due_iso"] == "2027-01-01"
    assert entry["status"] == STATUS_OVERDUE
    assert entry["elapsed_days"] == 8
    assert entry["days_past_due"] == 1
    assert entry["within_statutory_limit"] is True


def test_summary_with_as_of_names_pending_overdue():
    requests = [
        RecordsRequest("N-1", "2026-03-02", "2026-03-12"),
        RecordsRequest("N-2", "2026-03-02", "2026-03-12"),
    ]
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-20")
    assert audit["overdue_request_ids"] == ["N-1", "N-2"]
    assert audit["summary"].splitlines()[-2:] == [
        "- N-1: overdue as of 2026-03-20 (due 2026-03-12, 8 day(s) past due)",
        "- N-2: overdue as of 2026-03-20 (due 2026-03-12, 8 day(s) past due)",
    ]


def test_day_before_receipt_due_is_rejected():
    request = RecordsRequest("E-1", "2026-03-02", "2026-03-01")
    with pytest.raises(ValueError):
        audit_records_response_times([request], limit_days=10)


def test_fulfillment_before_receipt_is_rejected():
    request = RecordsRequest("E-2", "2026-03-02", "2026-03-12", "2026-03-01")
    with pytest.raises(ValueError):
        audit_records_response_times([request], limit_days=10)


def test_malformed_dates_are_rejected():
    with pytest.raises(ValueError):
        audit_records_response_times(
            [RecordsRequest("E-3", "2026-3-2", "2026-03-12")], limit_days=10
        )
    with pytest.raises(ValueError):
        audit_records_response_times(
            [RecordsRequest("E-4", "2026-03-02", "2026-02-30")], limit_days=10
        )
    with pytest.raises(ValueError):
        audit_records_response_times(
            [RecordsRequest("E-5", "2026-03-02", "2026-03-12", "not-a-date")], limit_days=10
        )
    with pytest.raises(ValueError):
        audit_records_response_times([], limit_days=10, as_of_iso="2026-13-01")
    with pytest.raises(ValueError):
        audit_records_response_times(
            [{"request_id": "E-6", "received_iso": 20260302, "due_iso": "2026-03-12"}],
            limit_days=10,
        )


def test_blank_request_id_is_rejected():
    for bad_id in ("", "   ", None, 5):
        with pytest.raises(ValueError):
            audit_records_response_times(
                [RecordsRequest(bad_id, "2026-03-02", "2026-03-12")], limit_days=10
            )


def test_duplicate_request_ids_are_rejected():
    requests = [
        RecordsRequest("DUP", "2026-03-02", "2026-03-12"),
        RecordsRequest("DUP", "2026-03-03", "2026-03-13"),
    ]
    with pytest.raises(ValueError):
        audit_records_response_times(requests, limit_days=10)


@pytest.mark.parametrize("bad_limit", [-1, -100])
def test_negative_limit_is_rejected(bad_limit):
    with pytest.raises(ValueError):
        audit_records_response_times([], limit_days=bad_limit)


@pytest.mark.parametrize("bad_limit", [True, False, 10.0, "10", None])
def test_non_integer_limit_is_rejected(bad_limit):
    with pytest.raises(TypeError):
        audit_records_response_times([], limit_days=bad_limit)


def test_requests_must_be_an_iterable_of_requests():
    with pytest.raises(TypeError):
        audit_records_response_times(RecordsRequest("X", "2026-03-02", "2026-03-12"), limit_days=10)
    with pytest.raises(TypeError):
        audit_records_response_times("R-1", limit_days=10)
    with pytest.raises(TypeError):
        audit_records_response_times(
            {"request_id": "X", "received_iso": "2026-03-02", "due_iso": "2026-03-12"},
            limit_days=10,
        )
    with pytest.raises(ValueError):
        audit_records_response_times([{"request_id": "X"}], limit_days=10)
    with pytest.raises(ValueError):
        audit_records_response_times(
            [{"request_id": "X", "received_iso": "2026-03-02"}], limit_days=10
        )
    with pytest.raises(TypeError):
        audit_records_response_times([object()], limit_days=10)


def test_generators_are_accepted():
    requests = (
        RecordsRequest(f"G-{i}", "2026-03-02", "2026-03-12") for i in range(3)
    )
    audit = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-13")
    assert [result["request_id"] for result in audit["results"]] == ["G-0", "G-1", "G-2"]
    assert audit["overdue_request_ids"] == ["G-0", "G-1", "G-2"]
    assert audit["counts"]["overdue"] == 3
    assert audit["overdue_count"] == 3


def test_token_request_id_is_kept_verbatim():
    request = RecordsRequest(" req-001 ", "2026-03-02", "2026-03-12")
    audit = audit_records_response_times([request], limit_days=10)
    assert audit["results"][0]["request_id"] == " req-001 "
    assert audit["results"][0]["status"] == STATUS_OPEN
    assert audit["summary"].endswith("Flagged requests: none")


def test_repeated_calls_are_deterministic():
    requests = [
        RecordsRequest("R-10", "2026-03-02", "2026-03-12", "2026-03-14"),
        RecordsRequest("R-11", "2026-03-02", "2026-03-12"),
    ]
    first = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-15")
    second = audit_records_response_times(requests, limit_days=10, as_of_iso="2026-03-15")
    assert first == second
    assert first["summary"] == second["summary"]
