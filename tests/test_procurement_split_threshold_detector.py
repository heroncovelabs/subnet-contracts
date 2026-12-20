"""Deterministic tests for procurement split-purchase threshold detection."""

from __future__ import annotations

import copy
from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.procurement_split_threshold_detector import (
    DEFAULT_OPTIONS,
    SplitPurchaseFlag,
    detectProcurementSplitThresholds,
)


def award(**overrides) -> dict:
    data = {
        "agency": "Public Works",
        "vendor": "Acme Paving",
        "amount": "6000",
        "award_date": "2026-03-01",
    }
    data.update(overrides)
    return data


# --- happy paths ------------------------------------------------------------


def test_empty_input_returns_empty_tuple():
    assert detectProcurementSplitThresholds([], None) == ()
    assert detectProcurementSplitThresholds(iter([]), {}) == ()


def test_two_close_awards_above_threshold_are_flagged():
    awards = [
        award(award_id="PO-1", amount="6000", award_date="2026-03-01"),
        award(award_id="PO-2", amount="$5,500.50", award_date="2026-03-10"),
    ]
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert flag == SplitPurchaseFlag(
        agency="Public Works",
        vendor="Acme Paving",
        award_indices=(0, 1),
        award_ids=("PO-1", "PO-2"),
        first_date="2026-03-01",
        last_date="2026-03-10",
        span_days=9,
        award_count=2,
        total_amount="11500.50",
        threshold="10000.00",
        excess_amount="1500.50",
    )
    assert flag.to_dict()["award_indices"] == [0, 1]
    assert flag.to_dict()["award_ids"] == ["PO-1", "PO-2"]


def test_total_equal_to_threshold_is_not_flagged():
    awards = [award(amount="5000"), award(amount="5000", award_date="2026-03-02")]
    assert detectProcurementSplitThresholds(awards, None) == ()
    awards[1]["amount"] = "5000.01"
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert flag.excess_amount == "0.01"


def test_awards_outside_window_are_not_grouped():
    awards = [
        award(amount="6000", award_date="2026-03-01"),
        award(amount="6000", award_date="2026-04-01"),
    ]
    assert detectProcurementSplitThresholds(awards, None) == ()
    (flag,) = detectProcurementSplitThresholds(awards, {"window_days": 31})
    assert flag.span_days == 31


def test_window_boundary_is_inclusive():
    awards = [
        award(amount="6000", award_date="2026-03-01"),
        award(amount="6000", award_date="2026-03-08"),
    ]
    assert len(detectProcurementSplitThresholds(awards, {"window_days": 7})) == 1
    assert detectProcurementSplitThresholds(awards, {"window_days": 6}) == ()


def test_zero_window_groups_same_day_awards_only():
    awards = [
        award(amount="6000", award_date="2026-03-01"),
        award(amount="6000", award_date="2026-03-01"),
        award(amount="6000", award_date="2026-03-02"),
    ]
    (flag,) = detectProcurementSplitThresholds(awards, {"window_days": 0})
    assert flag.award_indices == (0, 1)


def test_chain_extends_through_consecutive_close_awards():
    awards = [
        award(amount="3000", award_date="2026-01-01"),
        award(amount="3000", award_date="2026-01-25"),
        award(amount="3000", award_date="2026-02-20"),
        award(amount="3000", award_date="2026-03-15"),
    ]
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert flag.award_count == 4
    assert flag.span_days == (date(2026, 3, 15) - date(2026, 1, 1)).days
    assert flag.total_amount == "12000.00"


def test_gap_splits_group_into_separate_chains():
    awards = [
        award(amount="6000", award_date="2026-01-01"),
        award(amount="6000", award_date="2026-01-05"),
        award(amount="6000", award_date="2026-06-01"),
        award(amount="6000", award_date="2026-06-03"),
    ]
    flags = detectProcurementSplitThresholds(awards, None)
    assert [flag.award_indices for flag in flags] == [(0, 1), (2, 3)]


def test_awards_above_threshold_are_excluded_from_splits():
    awards = [
        award(amount="25000", award_date="2026-03-01"),
        award(amount="4000", award_date="2026-03-02"),
        award(amount="4000", award_date="2026-03-03"),
    ]
    assert detectProcurementSplitThresholds(awards, None) == ()
    awards.append(award(amount="10000", award_date="2026-03-04"))
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert flag.award_indices == (1, 2, 3)


def test_min_awards_option():
    awards = [
        award(amount="6000", award_date="2026-03-01"),
        award(amount="6000", award_date="2026-03-02"),
    ]
    assert detectProcurementSplitThresholds(awards, {"min_awards": 3}) == ()
    awards.append(award(amount="1", award_date="2026-03-03"))
    (flag,) = detectProcurementSplitThresholds(awards, {"min_awards": 3})
    assert flag.award_count == 3


def test_custom_threshold():
    awards = [award(amount=2000), award(amount=Decimal("1500.255"))]
    (flag,) = detectProcurementSplitThresholds(awards, {"threshold": "$3,000"})
    assert flag.threshold == "3000.00"
    assert flag.total_amount == "3500.26"
    assert flag.excess_amount == "500.26"


def test_grouping_is_per_agency_and_vendor_ignoring_case_and_spacing():
    awards = [
        award(agency="Public  Works", vendor="ACME Paving", amount="6000"),
        award(agency="public works", vendor="acme  paving", amount="6000"),
        award(agency="Parks", vendor="Acme Paving", amount="6000"),
        award(vendor="Other Co", amount="6000"),
    ]
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert (flag.agency, flag.vendor) == ("Public Works", "ACME Paving")
    assert flag.award_indices == (0, 1)


def test_unordered_input_is_sorted_chronologically():
    awards = [
        award(award_id="B", amount="6000", award_date="2026-03-05"),
        award(award_id="A", amount="6000", award_date=date(2026, 3, 1)),
    ]
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert flag.award_indices == (1, 0)
    assert flag.award_ids == ("A", "B")
    assert flag.first_date == "2026-03-01"


def test_results_ordered_by_first_date_then_agency_then_vendor():
    awards = [
        award(agency="Zoning", amount="6000", award_date="2026-02-01"),
        award(agency="Zoning", amount="6000", award_date="2026-02-02"),
        award(agency="Parks", vendor="Beta", amount="6000", award_date="2026-02-01"),
        award(agency="Parks", vendor="Beta", amount="6000", award_date="2026-02-02"),
        award(agency="parks", vendor="alpha", amount="6000", award_date="2026-02-01"),
        award(agency="parks", vendor="alpha", amount="6000", award_date="2026-02-02"),
        award(agency="Zoning", amount="6000", award_date="2025-12-01"),
        award(agency="Zoning", amount="6000", award_date="2025-12-02"),
    ]
    flags = detectProcurementSplitThresholds(awards, None)
    assert [(flag.first_date, flag.agency, flag.vendor) for flag in flags] == [
        ("2025-12-01", "Zoning", "Acme Paving"),
        ("2026-02-01", "parks", "alpha"),
        ("2026-02-01", "Parks", "Beta"),
        ("2026-02-01", "Zoning", "Acme Paving"),
    ]


# --- edge cases -------------------------------------------------------------


def test_undated_awards_are_ignored():
    awards = [award(amount="6000"), award(amount="6000", award_date=None), award(award_date=" ")]
    assert detectProcurementSplitThresholds(awards, None) == ()


def test_missing_award_ids_are_reported_as_none():
    awards = [award(), award(award_id="  "), award(award_id=7)]
    (flag,) = detectProcurementSplitThresholds(awards, None)
    assert flag.award_ids == (None, None, "7")


def test_input_is_not_mutated_and_result_is_deterministic():
    awards = [award(amount="6000"), award(amount="6000", award_date="2026-03-02")]
    options = {"threshold": "10000"}
    snapshot = copy.deepcopy((awards, options))
    first = detectProcurementSplitThresholds(awards, options)
    second = detectProcurementSplitThresholds(list(reversed(awards)), options)
    assert (awards, options) == snapshot
    assert first == detectProcurementSplitThresholds(awards, options)
    assert [flag.total_amount for flag in second] == [flag.total_amount for flag in first]


def test_default_options_are_read_only():
    assert dict(DEFAULT_OPTIONS) == {"threshold": Decimal("10000"), "window_days": 30, "min_awards": 2}
    with pytest.raises(TypeError):
        DEFAULT_OPTIONS["threshold"] = 1  # type: ignore[index]


@pytest.mark.parametrize("awards", [None, "abc", {"agency": "x"}, 5])
def test_rejects_non_iterable_awards(awards):
    with pytest.raises(TypeError):
        detectProcurementSplitThresholds(awards, None)


@pytest.mark.parametrize(
    "bad, error",
    [
        ({"agency": None}, TypeError),
        ({"agency": "   "}, ValueError),
        ({"vendor": 3}, TypeError),
        ({"amount": None}, ValueError),
        ({"amount": 1.5}, TypeError),
        ({"amount": True}, TypeError),
        ({"amount": "abc"}, ValueError),
        ({"amount": "NaN"}, ValueError),
        ({"amount": "-1"}, ValueError),
        ({"award_date": "2026-13-01"}, ValueError),
        ({"award_date": datetime(2026, 3, 1)}, TypeError),
        ({"award_date": 20260301}, TypeError),
        ({"award_id": 1.0}, TypeError),
    ],
)
def test_rejects_invalid_award_fields(bad, error):
    with pytest.raises(error):
        detectProcurementSplitThresholds([award(**bad)], None)


def test_rejects_non_mapping_award_and_duplicate_ids():
    with pytest.raises(TypeError):
        detectProcurementSplitThresholds([award(), ["not", "a", "mapping"]], None)
    with pytest.raises(ValueError, match="duplicate award_id"):
        detectProcurementSplitThresholds([award(award_id="X"), award(award_id=" X ")], None)


@pytest.mark.parametrize(
    "options, error",
    [
        ([("threshold", 1)], TypeError),
        ({"unknown": 1}, ValueError),
        ({"threshold": 0}, ValueError),
        ({"threshold": "-5"}, ValueError),
        ({"threshold": 1.5}, TypeError),
        ({"window_days": -1}, ValueError),
        ({"window_days": "7"}, TypeError),
        ({"min_awards": 1}, ValueError),
        ({"min_awards": True}, TypeError),
    ],
)
def test_rejects_invalid_options(options, error):
    with pytest.raises(error):
        detectProcurementSplitThresholds([award()], options)
