import pytest

from subnet_contracts.sunlight.foia_record_request_tracker import (
    PublicRecordRequest,
    evaluate_foia_deadlines,
)

# 2026-03-02 is a Monday.


def _clocks(result, index=0):
    return {clock["clock"]: clock for clock in result["requests"][index]["clocks"]}


def test_federal_foia_twenty_business_days_open():
    request = PublicRecordRequest("F-1", "FEDERAL_FOIA", "2026-03-02")
    result = evaluate_foia_deadlines([request], today_iso="2026-03-10")
    entry = result["requests"][0]
    assert entry["regime"] == "FEDERAL_FOIA"
    assert entry["citation"] == "5 U.S.C. s. 552(a)(6)(A)(i)"
    assert entry["overdue"] is False
    assert entry["clocks"] == [
        {
            "clock": "determination",
            "business_days": 20,
            "starts_from": "2026-03-02",
            "due_iso": "2026-03-30",
            "responded_iso": None,
            "status": "open",
            "business_days_past_due": 0,
        }
    ]
    assert result["today_iso"] == "2026-03-10"
    assert result["overdue_count"] == 0
    assert result["overdue_by_clock"] == {"acknowledgment": 0, "determination": 0}


def test_ny_foil_acknowledgment_and_determination_from_due_date():
    request = PublicRecordRequest("NY-1", "NY_FOIL", "2026-03-02")
    clocks = _clocks(evaluate_foia_deadlines([request], today_iso="2026-03-03"))
    assert clocks["acknowledgment"]["due_iso"] == "2026-03-09"
    assert clocks["acknowledgment"]["business_days"] == 5
    assert clocks["determination"]["starts_from"] == "2026-03-09"
    assert clocks["determination"]["due_iso"] == "2026-04-06"
    assert {c["status"] for c in clocks.values()} == {"open"}


def test_ny_foil_determination_runs_from_recorded_acknowledgment():
    request = PublicRecordRequest("NY-2", "NY_FOIL", "2026-03-02", acknowledged_iso="2026-03-04")
    clocks = _clocks(evaluate_foia_deadlines([request], today_iso="2026-03-20"))
    assert clocks["acknowledgment"]["status"] == "met"
    assert clocks["acknowledgment"]["responded_iso"] == "2026-03-04"
    assert clocks["determination"]["starts_from"] == "2026-03-04"
    assert clocks["determination"]["due_iso"] == "2026-04-01"


def test_due_date_itself_is_not_overdue():
    request = PublicRecordRequest("F-2", "FEDERAL_FOIA", "2026-03-02")
    result = evaluate_foia_deadlines([request], today_iso="2026-03-30")
    assert _clocks(result)["determination"]["status"] == "open"
    assert result["overdue_count"] == 0


def test_overdue_counts_business_days_past_due():
    request = PublicRecordRequest("F-3", "FEDERAL_FOIA", "2026-03-02")
    result = evaluate_foia_deadlines([request], today_iso="2026-04-02")
    clock = _clocks(result)["determination"]
    assert clock["status"] == "overdue"
    assert clock["business_days_past_due"] == 3
    assert result["requests"][0]["overdue"] is True
    assert result["overdue_count"] == 1
    assert result["overdue_by_clock"] == {"acknowledgment": 0, "determination": 1}


def test_weekend_after_due_date_adds_no_business_days_past_due():
    request = PublicRecordRequest("NY-3", "NY_FOIL", "2026-03-02")
    # Acknowledgment due Monday 2026-03-09; Tuesday 03-10 through Friday 03-13 count.
    clock = _clocks(evaluate_foia_deadlines([request], today_iso="2026-03-15"))["acknowledgment"]
    assert clock["status"] == "overdue"
    assert clock["business_days_past_due"] == 4


def test_late_and_met_responses():
    late = PublicRecordRequest("F-4", "FEDERAL_FOIA", "2026-03-02", determined_iso="2026-04-01")
    met = PublicRecordRequest("F-5", "FEDERAL_FOIA", "2026-03-02", determined_iso="2026-03-30")
    result = evaluate_foia_deadlines([late, met], today_iso="2026-04-10")
    late_clock = _clocks(result, 0)["determination"]
    assert late_clock["status"] == "late"
    assert late_clock["business_days_past_due"] == 2
    assert _clocks(result, 1)["determination"]["status"] == "met"
    assert result["overdue_count"] == 0


def test_receipt_on_weekend_counts_from_next_business_day():
    request = PublicRecordRequest("NY-4", "NY_FOIL", "2026-03-07")
    clocks = _clocks(evaluate_foia_deadlines([request], today_iso="2026-03-07"))
    assert clocks["acknowledgment"]["due_iso"] == "2026-03-13"


def test_configured_holidays_are_skipped():
    request = PublicRecordRequest("NY-5", "NY_FOIL", "2026-03-02")
    result = evaluate_foia_deadlines(
        [request], today_iso="2026-03-02", holidays=["2026-03-04", "2026-03-07"]
    )
    # The Wednesday holiday shifts the deadline; the Saturday one changes nothing.
    assert _clocks(result)["acknowledgment"]["due_iso"] == "2026-03-10"


def test_holidays_across_year_end():
    request = PublicRecordRequest("F-6", "FEDERAL_FOIA", "2026-12-24")
    result = evaluate_foia_deadlines(
        [request], today_iso="2026-12-24", holidays=("2026-12-25", "2027-01-01")
    )
    assert _clocks(result)["determination"]["due_iso"] == "2027-01-25"


def test_holiday_on_overdue_day_is_not_counted_past_due():
    request = PublicRecordRequest("F-7", "FEDERAL_FOIA", "2026-03-02")
    result = evaluate_foia_deadlines([request], today_iso="2026-04-02", holidays=["2026-04-01"])
    assert _clocks(result)["determination"]["due_iso"] == "2026-03-30"
    assert _clocks(result)["determination"]["business_days_past_due"] == 2


def test_overdue_count_is_per_request_and_by_clock():
    both = PublicRecordRequest("NY-6", "NY_FOIL", "2026-01-05")
    ack_only = PublicRecordRequest("NY-7", "NY_FOIL", "2026-04-01")
    done = PublicRecordRequest(
        "F-8", "FEDERAL_FOIA", "2026-01-05", determined_iso="2026-01-20"
    )
    result = evaluate_foia_deadlines([both, ack_only, done], today_iso="2026-04-15")
    assert [r["request_id"] for r in result["requests"]] == ["NY-6", "NY-7", "F-8"]
    assert result["overdue_count"] == 2
    assert result["overdue_by_clock"] == {"acknowledgment": 2, "determination": 1}


def test_regime_is_case_insensitive():
    request = PublicRecordRequest("NY-8", " ny_foil ", "2026-03-02")
    result = evaluate_foia_deadlines([request], today_iso="2026-03-02")
    assert result["requests"][0]["regime"] == "NY_FOIL"


def test_empty_batch():
    result = evaluate_foia_deadlines([], today_iso="2026-03-02")
    assert result == {
        "today_iso": "2026-03-02",
        "requests": [],
        "overdue_count": 0,
        "overdue_by_clock": {"acknowledgment": 0, "determination": 0},
    }


def test_result_is_deterministic():
    requests = [
        PublicRecordRequest("NY-9", "NY_FOIL", "2026-02-02"),
        PublicRecordRequest("F-9", "FEDERAL_FOIA", "2026-02-02"),
    ]
    first = evaluate_foia_deadlines(requests, today_iso="2026-03-31", holidays=["2026-02-16"])
    second = evaluate_foia_deadlines(requests, today_iso="2026-03-31", holidays=["2026-02-16"])
    assert first == second


@pytest.mark.parametrize(
    "request_, today, holidays, message",
    [
        (PublicRecordRequest("X", "CA_CPRA", "2026-03-02"), "2026-03-02", None, "unknown regime"),
        (PublicRecordRequest("X", "NY_FOIL", "03/02/2026"), "2026-03-02", None, "received_iso"),
        (PublicRecordRequest("X", "NY_FOIL", "2026-03-05"), "2026-03-02", None, "after today_iso"),
        (
            PublicRecordRequest("X", "NY_FOIL", "2026-03-05", acknowledged_iso="2026-03-04"),
            "2026-03-10",
            None,
            "acknowledged_iso must fall between",
        ),
        (
            PublicRecordRequest("X", "FEDERAL_FOIA", "2026-03-02", determined_iso="2026-03-12"),
            "2026-03-10",
            None,
            "determined_iso must fall between",
        ),
        (PublicRecordRequest("X", "NY_FOIL", "2026-03-02"), "2026-13-01", None, "today_iso"),
        (PublicRecordRequest("X", "NY_FOIL", "2026-03-02"), "2026-03-02", ["bad"], "holidays"),
        (PublicRecordRequest("X", "NY_FOIL", "2026-03-02"), "2026-03-02", "2026-03-03", "holidays"),
    ],
)
def test_invalid_input_raises(request_, today, holidays, message):
    with pytest.raises(ValueError, match=message):
        evaluate_foia_deadlines([request_], today_iso=today, holidays=holidays)


def test_duplicate_request_id_raises():
    request = PublicRecordRequest("DUP", "NY_FOIL", "2026-03-02")
    with pytest.raises(ValueError, match="duplicate request_id"):
        evaluate_foia_deadlines([request, request], today_iso="2026-03-02")


def test_non_request_item_raises():
    with pytest.raises(ValueError, match="PublicRecordRequest"):
        evaluate_foia_deadlines([{"request_id": "X"}], today_iso="2026-03-02")
