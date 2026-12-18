import json
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.foil_clock import (
    compute_records_deadline,
    evaluate_records_timeliness,
)


def _due(result, milestone=None):
    deadlines = result["deadlines"]
    if milestone is None:
        return deadlines[-1]["due_on"]
    return next(item["due_on"] for item in deadlines if item["milestone"] == milestone)


def test_ny_foil_five_business_days_skips_christmas():
    result = compute_records_deadline("NY_FOIL", "2026-12-18")
    assert result == {
        "jurisdiction": "NY_FOIL",
        "law": "New York Freedom of Information Law",
        "citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "received_on": "2026-12-18",
        "has_statutory_deadline": True,
        "standard": None,
        "deadlines": [
            {"milestone": "respond_or_acknowledge", "days": 5, "day_type": "business", "due_on": "2026-12-28"},
        ],
        "holidays_skipped": [{"date": "2026-12-25", "name": "Christmas Day"}],
    }
    json.dumps(result)


def test_ny_foil_skips_general_election_day():
    result = compute_records_deadline("NY_FOIL", "2026-10-29")
    assert _due(result) == "2026-11-06"
    assert result["holidays_skipped"] == [{"date": "2026-11-03", "name": "General Election Day"}]


def test_ny_foil_skips_lincolns_birthday():
    # 2027-02-12 is a Friday; 2027-02-15 is Washington's Birthday.
    result = compute_records_deadline("NY_FOIL", "2027-02-10")
    assert _due(result) == "2027-02-19"
    assert [h["name"] for h in result["holidays_skipped"]] == ["Lincoln's Birthday", "Washington's Birthday"]


def test_ny_sunday_holiday_observed_monday_but_saturday_not_moved():
    # 2027-12-25 is a Saturday: not shifted to Friday on the state calendar.
    assert _due(compute_records_deadline("NY_FOIL", "2027-12-23")) == "2027-12-30"
    # 2022-12-25 and 2023-01-01 are Sundays: observed Mondays 2022-12-26 and 2023-01-02.
    result = compute_records_deadline("NY_FOIL", "2022-12-23")
    assert _due(result) == "2023-01-03"
    assert [h["date"] for h in result["holidays_skipped"]] == ["2022-12-26", "2023-01-02"]


def test_sc_foia_ten_business_days_skips_thanksgiving_and_day_after():
    result = compute_records_deadline("SC_FOIA", "2026-11-20")
    assert _due(result) == "2026-12-08"
    assert [h["name"] for h in result["holidays_skipped"]] == ["Thanksgiving Day", "Day after Thanksgiving"]


def test_sc_foia_aged_records_twenty_business_days():
    result = compute_records_deadline("SC_FOIA", "2026-11-20", records_older_than_24_months=True)
    assert result["deadlines"] == [
        {"milestone": "determination", "days": 20, "day_type": "business", "due_on": "2026-12-22"},
    ]


def test_sc_foia_christmas_eve_through_day_after_christmas():
    # 2026-12-24 (Thu), 12-25 (Fri) and 12-26 (Sat) are all state holidays.
    result = compute_records_deadline("SC_FOIA", "2026-12-21")
    assert _due(result) == "2027-01-07"
    assert [h["date"] for h in result["holidays_skipped"]] == ["2026-12-24", "2026-12-25", "2027-01-01"]


def test_fl_sunshine_has_no_fixed_deadline():
    result = compute_records_deadline("FL_SUNSHINE", date(2026, 12, 18))
    assert result["has_statutory_deadline"] is False
    assert result["deadlines"] == []
    assert result["holidays_skipped"] == []
    assert "no fixed statutory period" in result["standard"]


def test_wy_pra_acknowledge_and_respond_milestones():
    result = compute_records_deadline("WY_PRA", "2026-12-18")
    assert result["deadlines"] == [
        {"milestone": "acknowledge", "days": 7, "day_type": "business", "due_on": "2026-12-30"},
        {"milestone": "respond", "days": 30, "day_type": "calendar", "due_on": "2027-01-19"},
    ]
    assert [h["date"] for h in result["holidays_skipped"]] == ["2026-12-25", "2027-01-01", "2027-01-18"]


def test_wy_pra_calendar_days_land_on_business_day_unchanged():
    result = compute_records_deadline("WY_PRA", "2026-06-01")
    assert _due(result, "acknowledge") == "2026-06-10"
    assert _due(result, "respond") == "2026-07-01"
    assert result["holidays_skipped"] == []


def test_federal_foia_twenty_working_days_over_year_end():
    result = compute_records_deadline("FEDERAL_FOIA", "2026-12-18")
    assert _due(result) == "2027-01-20"
    assert [h["name"] for h in result["holidays_skipped"]] == [
        "Christmas Day",
        "New Year's Day",
        "Martin Luther King Jr. Day",
    ]


def test_federal_foia_unusual_circumstances_adds_ten_working_days():
    result = compute_records_deadline("FEDERAL_FOIA", "2026-12-18", unusual_circumstances=True)
    assert result["deadlines"][0]["days"] == 30
    assert _due(result) == "2027-02-03"


def test_federal_saturday_holiday_observed_previous_year():
    # 2022-01-01 is a Saturday, observed Friday 2021-12-31.
    result = compute_records_deadline("FEDERAL_FOIA", "2021-12-27")
    assert result["holidays_skipped"][0] == {"date": "2021-12-31", "name": "New Year's Day"}
    assert _due(result) == "2022-01-26"


def test_federal_juneteenth_only_from_2021():
    before = compute_records_deadline("FEDERAL_FOIA", "2020-06-15")
    after = compute_records_deadline("FEDERAL_FOIA", "2023-06-15")
    assert "Juneteenth National Independence Day" not in [h["name"] for h in before["holidays_skipped"]]
    assert {"date": "2023-06-19", "name": "Juneteenth National Independence Day"} in after["holidays_skipped"]


def test_receipt_on_weekend_counts_from_next_business_day():
    # Saturday receipt: Monday 2026-12-07 is business day one.
    assert _due(compute_records_deadline("NY_FOIL", "2026-12-05")) == "2026-12-11"


def test_extra_holidays_extend_deadline():
    base = compute_records_deadline("NY_FOIL", "2026-12-01")
    closed = compute_records_deadline("NY_FOIL", "2026-12-01", extra_holidays=["2026-12-03"])
    assert _due(base) == "2026-12-08"
    assert _due(closed) == "2026-12-09"
    assert closed["holidays_skipped"] == [{"date": "2026-12-03", "name": "Additional closure"}]


def test_jurisdiction_code_is_case_insensitive():
    assert compute_records_deadline(" ny_foil ", "2026-12-18") == compute_records_deadline("NY_FOIL", "2026-12-18")


def test_results_are_deterministic():
    first = compute_records_deadline("WY_PRA", "2027-03-01", extra_holidays=["2027-03-02", date(2027, 3, 3)])
    second = compute_records_deadline("WY_PRA", "2027-03-01", extra_holidays=[date(2027, 3, 3), "2027-03-02"])
    assert first == second


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"jurisdiction": "TX_PIA", "received_on": "2026-12-18"}, "unknown jurisdiction"),
        ({"jurisdiction": None, "received_on": "2026-12-18"}, "unknown jurisdiction"),
        ({"jurisdiction": "NY_FOIL", "received_on": "12/18/2026"}, "received_on"),
        ({"jurisdiction": "NY_FOIL", "received_on": datetime(2026, 12, 18, 9)}, "not a datetime"),
        ({"jurisdiction": "NY_FOIL", "received_on": 20261218}, "received_on"),
        (
            {"jurisdiction": "NY_FOIL", "received_on": "2026-12-18", "records_older_than_24_months": True},
            "only to SC_FOIA",
        ),
        (
            {"jurisdiction": "SC_FOIA", "received_on": "2026-12-18", "unusual_circumstances": True},
            "only to FEDERAL_FOIA",
        ),
        ({"jurisdiction": "NY_FOIL", "received_on": "2026-12-18", "extra_holidays": "2026-12-21"}, "iterable"),
        ({"jurisdiction": "NY_FOIL", "received_on": "2026-12-18", "extra_holidays": ["soon"]}, "extra_holidays"),
    ],
)
def test_compute_rejects_invalid_input(kwargs, message):
    with pytest.raises(ValueError, match=message):
        compute_records_deadline(**kwargs)


def test_evaluate_timely_on_due_date():
    result = evaluate_records_timeliness("NY_FOIL", "2026-12-18", responded_on="2026-12-28")
    assert result == {
        "jurisdiction": "NY_FOIL",
        "citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "received_on": "2026-12-18",
        "responded_on": "2026-12-28",
        "as_of": None,
        "milestone": "respond_or_acknowledge",
        "due_on": "2026-12-28",
        "status": "timely",
        "elapsed_calendar_days": 10,
        "days_past_due": 0,
    }


def test_evaluate_late_by_one_day():
    result = evaluate_records_timeliness("NY_FOIL", "2026-12-18", responded_on="2026-12-29")
    assert result["status"] == "late"
    assert result["days_past_due"] == 1


def test_evaluate_same_day_response_is_timely():
    result = evaluate_records_timeliness("FEDERAL_FOIA", "2026-12-18", responded_on="2026-12-18")
    assert result["status"] == "timely"
    assert result["elapsed_calendar_days"] == 0


def test_evaluate_pending_and_overdue():
    pending = evaluate_records_timeliness("FEDERAL_FOIA", "2026-12-18", as_of="2027-01-20")
    overdue = evaluate_records_timeliness("FEDERAL_FOIA", "2026-12-18", as_of="2027-01-25")
    assert (pending["status"], pending["days_past_due"], pending["as_of"]) == ("pending", 0, "2027-01-20")
    assert (overdue["status"], overdue["days_past_due"]) == ("overdue", 5)
    assert overdue["responded_on"] is None


def test_evaluate_responded_on_takes_precedence_over_as_of():
    result = evaluate_records_timeliness(
        "FEDERAL_FOIA", "2026-12-18", responded_on="2027-01-05", as_of="2027-03-01"
    )
    assert result["status"] == "timely"
    assert result["as_of"] is None


def test_evaluate_wy_milestones():
    default = evaluate_records_timeliness("WY_PRA", "2026-12-18", responded_on="2027-01-04")
    acknowledge = evaluate_records_timeliness(
        "WY_PRA", "2026-12-18", responded_on="2027-01-04", milestone="acknowledge"
    )
    assert (default["milestone"], default["status"]) == ("respond", "timely")
    assert (acknowledge["milestone"], acknowledge["status"], acknowledge["days_past_due"]) == (
        "acknowledge",
        "late",
        5,
    )


def test_evaluate_sc_aged_records_and_federal_unusual_circumstances():
    sc = evaluate_records_timeliness(
        "SC_FOIA", "2026-11-20", responded_on="2026-12-15", records_older_than_24_months=True
    )
    foia = evaluate_records_timeliness(
        "FEDERAL_FOIA", "2026-12-18", responded_on="2027-02-01", unusual_circumstances=True
    )
    assert (sc["due_on"], sc["status"]) == ("2026-12-22", "timely")
    assert (foia["due_on"], foia["status"]) == ("2027-02-03", "timely")


def test_evaluate_extra_holidays():
    result = evaluate_records_timeliness(
        "NY_FOIL", "2026-12-01", responded_on="2026-12-09", extra_holidays=["2026-12-03"]
    )
    assert result["status"] == "timely"


def test_evaluate_florida_reports_elapsed_days_without_status_judgement():
    result = evaluate_records_timeliness("FL_SUNSHINE", "2026-12-01", responded_on="2026-12-31")
    assert result["status"] == "no_statutory_deadline"
    assert result["milestone"] is None
    assert result["due_on"] is None
    assert result["elapsed_calendar_days"] == 30
    assert result["days_past_due"] == 0


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"jurisdiction": "NY_FOIL", "received_on": "2026-12-18"}, "as_of: required"),
        (
            {"jurisdiction": "NY_FOIL", "received_on": "2026-12-18", "responded_on": "2026-12-17"},
            "responded_on: must not be before",
        ),
        (
            {"jurisdiction": "NY_FOIL", "received_on": "2026-12-18", "as_of": "2026-12-01"},
            "as_of: must not be before",
        ),
        (
            {"jurisdiction": "WY_PRA", "received_on": "2026-12-18", "as_of": "2027-01-01", "milestone": "produce"},
            "not one of",
        ),
        (
            {"jurisdiction": "FL_SUNSHINE", "received_on": "2026-12-18", "as_of": "2027-01-01", "milestone": "respond"},
            "no statutory milestones",
        ),
        ({"jurisdiction": "NY_FOIL", "received_on": "2026-12-18", "responded_on": "tomorrow"}, "responded_on"),
    ],
)
def test_evaluate_rejects_invalid_input(kwargs, message):
    with pytest.raises(ValueError, match=message):
        evaluate_records_timeliness(**kwargs)
