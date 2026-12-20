"""Tests for the fiscal-year-end spike detector."""

from __future__ import annotations

import copy
import dataclasses
from datetime import date, datetime
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.fiscal_year_end_spike_detector import (
    FiscalYearSpikeRecord,
    detectFiscalYearEndSpikes,
)

# Federal fiscal year 2024 runs October 2023 through September 2024.
_FY2024_BASELINE_MONTHS = [(2023, 10), (2023, 11), (2023, 12)] + [(2024, month) for month in range(1, 9)]


def _baseline(amount=100, agency="DOT", months=_FY2024_BASELINE_MONTHS):
    return [
        {"award_id": f"{agency}-{year}-{month:02d}", "agency": agency, "date": f"{year}-{month:02d}-15", "amount": amount}
        for year, month in months
    ]


def test_flags_september_spike_with_default_federal_fiscal_year():
    awards = _baseline() + [
        {"award_id": "DOT-SEP-A", "agency": "DOT", "date": "2024-09-28", "amount": 300},
        {"award_id": "DOT-SEP-B", "agency": "DOT", "date": "2024-09-30", "amount": 200},
    ]

    assert detectFiscalYearEndSpikes(awards, None) == (
        FiscalYearSpikeRecord(
            fiscal_year=2024,
            agency="DOT",
            window_start="2024-09-01",
            window_end="2024-09-30",
            window_total="500.00",
            window_monthly_average="500.00",
            baseline_total="1100.00",
            baseline_monthly_average="100.00",
            ratio="5.00",
            window_award_count=2,
            window_award_ids=("DOT-SEP-A", "DOT-SEP-B"),
        ),
    )


def test_steady_spending_is_not_flagged():
    awards = _baseline() + [{"agency": "DOT", "date": "2024-09-10", "amount": 100}]

    assert detectFiscalYearEndSpikes(awards) == ()


def test_threshold_is_inclusive_and_exact():
    at_threshold = _baseline() + [{"agency": "DOT", "date": "2024-09-10", "amount": 200}]
    just_below = _baseline() + [{"agency": "DOT", "date": "2024-09-10", "amount": "199.99"}]

    (record,) = detectFiscalYearEndSpikes(at_threshold)
    assert record.ratio == "2.00"
    assert detectFiscalYearEndSpikes(just_below) == ()


def test_custom_ratio_threshold():
    awards = _baseline() + [{"agency": "DOT", "date": "2024-09-10", "amount": 150}]

    assert detectFiscalYearEndSpikes(awards) == ()
    (record,) = detectFiscalYearEndSpikes(awards, {"ratio_threshold": "1.5"})
    assert record.ratio == "1.50"


def test_months_without_awards_count_as_zero_in_baseline():
    # Only 5 of the 11 baseline months have awards: 500 / 11 per month.
    awards = _baseline(months=_FY2024_BASELINE_MONTHS[:5]) + [
        {"agency": "DOT", "date": "2024-09-01", "amount": 100}
    ]

    (record,) = detectFiscalYearEndSpikes(awards)
    assert record.baseline_total == "500.00"
    assert record.baseline_monthly_average == "45.45"
    assert record.ratio == "2.20"


def test_multi_month_end_window():
    awards = _baseline() + [
        {"agency": "DOT", "date": "2024-08-20", "amount": 500},
        {"agency": "DOT", "date": "2024-09-20", "amount": 500},
    ]

    (record,) = detectFiscalYearEndSpikes(awards, {"end_window_months": 2})
    assert record.window_start == "2024-08-01"
    assert record.window_end == "2024-09-30"
    # August's baseline award moves into the window: 600 + 500 over 2 months
    # against 1000 over 10 months.
    assert record.window_total == "1100.00"
    assert record.window_monthly_average == "550.00"
    assert record.baseline_total == "1000.00"
    assert record.baseline_monthly_average == "100.00"
    assert record.ratio == "5.50"
    assert record.window_award_count == 3


def test_calendar_fiscal_year():
    months = [(2024, month) for month in range(1, 12)]
    awards = _baseline(months=months) + [{"agency": "DOT", "date": date(2024, 12, 31), "amount": 400}]

    (record,) = detectFiscalYearEndSpikes(awards, {"fiscal_year_start_month": 1})
    assert record.fiscal_year == 2024
    assert (record.window_start, record.window_end) == ("2024-12-01", "2024-12-31")


def test_july_fiscal_year_assigns_dates_across_calendar_years():
    months = [(2023, month) for month in range(7, 13)] + [(2024, month) for month in range(1, 6)]
    awards = _baseline(months=months) + [{"agency": "DOT", "date": "2024-06-30", "amount": 300}]

    (record,) = detectFiscalYearEndSpikes(awards, {"fiscal_year_start_month": 7})
    assert record.fiscal_year == 2024
    assert (record.window_start, record.window_end) == ("2024-06-01", "2024-06-30")
    assert record.baseline_total == "1100.00"


def test_october_award_starts_next_fiscal_year():
    awards = _baseline() + [{"agency": "DOT", "date": "2024-10-01", "amount": 5000}]

    # The October 2024 award belongs to FY2025, which has no baseline.
    assert detectFiscalYearEndSpikes(awards) == ()


def test_groups_by_agency_and_fiscal_year_in_sorted_order():
    fy2025_months = [(2024, 10), (2024, 11), (2024, 12)] + [(2025, month) for month in range(1, 9)]
    awards = (
        _baseline(agency="NASA", months=fy2025_months)
        + [{"agency": "NASA", "date": "2025-09-01", "amount": 900}]
        + _baseline(agency="DOT")
        + [{"agency": "DOT", "date": "2024-09-01", "amount": 900}]
        + _baseline(agency="  ")
        + [{"date": "2024-09-01", "amount": 900}]
        + _baseline(agency="ARMY")
        + [{"agency": "ARMY", "date": "2024-09-01", "amount": 100}]
    )

    records = detectFiscalYearEndSpikes(awards)
    assert [(record.fiscal_year, record.agency) for record in records] == [
        (2024, None),
        (2024, "DOT"),
        (2025, "NASA"),
    ]


def test_min_baseline_months_skips_sparse_groups():
    awards = _baseline(months=_FY2024_BASELINE_MONTHS[:2]) + [
        {"agency": "DOT", "date": "2024-09-01", "amount": 1000}
    ]

    assert detectFiscalYearEndSpikes(awards) == ()
    (record,) = detectFiscalYearEndSpikes(awards, {"min_baseline_months": 2})
    assert record.baseline_total == "200.00"


def test_no_window_or_no_baseline_obligations_are_not_flagged():
    zero_baseline = _baseline(amount=0) + [{"agency": "DOT", "date": "2024-09-01", "amount": 1000}]
    no_window = _baseline()

    assert detectFiscalYearEndSpikes(zero_baseline, {"min_baseline_months": 0}) == ()
    assert detectFiscalYearEndSpikes(no_window) == ()
    assert detectFiscalYearEndSpikes([]) == ()


def test_accepts_amount_and_date_formats():
    awards = _baseline(amount=Decimal("100.00")) + [
        {"agency": "DOT", "date": datetime(2024, 9, 3, 12, 30), "amount": "$1,000.005"},
        {"agency": "DOT", "date": " 2024-09-04 ", "amount": 1},
    ]

    (record,) = detectFiscalYearEndSpikes(awards)
    assert record.window_total == "1001.01"
    assert record.window_award_ids == ()
    assert record.window_award_count == 2


def test_result_is_independent_of_caller_decimal_context():
    awards = _baseline() + [{"agency": "DOT", "date": "2024-09-01", "amount": "123456789012.34"}]

    expected = detectFiscalYearEndSpikes(awards)
    with localcontext() as ctx:
        ctx.prec = 3
        assert detectFiscalYearEndSpikes(awards) == expected


def test_inputs_are_not_mutated_and_records_are_frozen():
    awards = _baseline() + [{"agency": "DOT", "date": "2024-09-01", "amount": 900}]
    options = {"ratio_threshold": "2"}
    snapshot = (copy.deepcopy(awards), dict(options))

    (record,) = detectFiscalYearEndSpikes(awards, options)
    assert (awards, options) == snapshot
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.ratio = "0"  # type: ignore[misc]


def test_to_dict():
    awards = _baseline() + [{"award_id": "X1", "agency": "DOT", "date": "2024-09-01", "amount": 900}]

    (record,) = detectFiscalYearEndSpikes(awards)
    assert record.to_dict() == {
        "fiscal_year": 2024,
        "agency": "DOT",
        "window_start": "2024-09-01",
        "window_end": "2024-09-30",
        "window_total": "900.00",
        "window_monthly_average": "900.00",
        "baseline_total": "1100.00",
        "baseline_monthly_average": "100.00",
        "ratio": "9.00",
        "window_award_count": 1,
        "window_award_ids": ["X1"],
    }


def test_is_deterministic_across_input_order():
    awards = _baseline(agency="DOT") + _baseline(agency="EPA") + [
        {"agency": "EPA", "date": "2024-09-01", "amount": 900},
        {"agency": "DOT", "date": "2024-09-01", "amount": 900},
    ]

    forward = detectFiscalYearEndSpikes(awards)
    backward = detectFiscalYearEndSpikes(list(reversed(awards)))
    assert [record.agency for record in forward] == ["DOT", "EPA"]
    assert [(record.agency, record.ratio) for record in forward] == [
        (record.agency, record.ratio) for record in backward
    ]


@pytest.mark.parametrize(
    ("awards", "error"),
    [
        ({"amount": 1, "date": "2024-01-01"}, TypeError),
        ("not awards", TypeError),
        ([1], TypeError),
        ([{"date": "2024-01-01"}], ValueError),
        ([{"amount": 1}], ValueError),
        ([{"amount": 1.5, "date": "2024-01-01"}], TypeError),
        ([{"amount": True, "date": "2024-01-01"}], TypeError),
        ([{"amount": "abc", "date": "2024-01-01"}], ValueError),
        ([{"amount": "NaN", "date": "2024-01-01"}], ValueError),
        ([{"amount": -1, "date": "2024-01-01"}], ValueError),
        ([{"amount": 1, "date": "2024-13-01"}], ValueError),
        ([{"amount": 1, "date": 20240101}], TypeError),
        ([{"amount": 1, "date": "2024-01-01", "agency": ["DOT"]}], TypeError),
        (
            [
                {"amount": 1, "date": "2024-01-01", "award_id": "A"},
                {"amount": 1, "date": "2024-02-01", "award_id": " A "},
            ],
            ValueError,
        ),
    ],
)
def test_rejects_invalid_awards(awards, error):
    with pytest.raises(error):
        detectFiscalYearEndSpikes(awards)


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ([("ratio_threshold", 2)], TypeError),
        ({"unknown": 1}, ValueError),
        ({"fiscal_year_start_month": 0}, ValueError),
        ({"fiscal_year_start_month": 13}, ValueError),
        ({"fiscal_year_start_month": "10"}, TypeError),
        ({"end_window_months": 0}, ValueError),
        ({"end_window_months": 12}, ValueError),
        ({"end_window_months": True}, TypeError),
        ({"ratio_threshold": 0}, ValueError),
        ({"ratio_threshold": -1}, ValueError),
        ({"ratio_threshold": 2.0}, TypeError),
        ({"min_baseline_months": -1}, ValueError),
        ({"end_window_months": 3, "min_baseline_months": 10}, ValueError),
    ],
)
def test_rejects_invalid_options(options, error):
    with pytest.raises(error):
        detectFiscalYearEndSpikes([], options)
