"""Tests for the bid-tabulation outlier detector."""

from __future__ import annotations

import copy
import dataclasses
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.bid_tabulation_outlier_detector import (
    BidOutlierFinding,
    detectBidTabulationOutliers,
)


def _bids(*amounts):
    return [{"bidder": f"Bidder {index}", "amount": amount} for index, amount in enumerate(amounts)]


def test_flags_high_outlier_by_both_rules():
    findings = detectBidTabulationOutliers(_bids(100, 110, 120, 130, 400), None)

    assert findings == (
        BidOutlierFinding(
            bid_index=4,
            bid_id=None,
            bidder="Bidder 4",
            amount="400.00",
            median="120.00",
            deviation="280.00",
            deviation_pct="233.33",
            mad="10.00",
            direction="high",
            reasons=("deviation_pct", "mad"),
        ),
    )


def test_flags_low_outlier():
    (finding,) = detectBidTabulationOutliers(_bids(10, 100, 105, 110, 95), {})

    assert finding.bid_index == 0
    assert finding.direction == "low"
    assert finding.deviation == "-90.00"
    assert finding.deviation_pct == "-90.00"
    assert finding.mad == "5.00"
    assert finding.reasons == ("deviation_pct", "mad")


def test_mad_rule_alone_flags_tight_cluster_outlier():
    findings = detectBidTabulationOutliers(_bids(100, 101, 102, 103, 120), None)

    assert [(f.bid_index, f.reasons) for f in findings] == [(4, ("mad",))]
    assert findings[0].median == "102.00"
    assert findings[0].mad == "1.00"


def test_deviation_rule_alone_when_mad_is_zero():
    findings = detectBidTabulationOutliers(_bids(100, 100, 100, 100, 200), None)

    assert [(f.bid_index, f.reasons) for f in findings] == [(4, ("deviation_pct",))]
    assert findings[0].mad == "0.00"
    assert findings[0].deviation_pct == "100.00"


def test_even_count_uses_mean_of_middle_bids_and_input_order():
    findings = detectBidTabulationOutliers(_bids(1000, 100, 300, 200), None)

    # median = (200 + 300) / 2 = 250; MAD = median(50, 50, 150, 750) = 100
    assert [(f.bid_index, f.reasons) for f in findings] == [
        (0, ("deviation_pct", "mad")),
        (1, ("deviation_pct",)),
    ]
    assert {f.median for f in findings} == {"250.00"}
    assert {f.mad for f in findings} == {"100.00"}


def test_threshold_boundary_is_strict():
    bids = _bids(100, 100, 150)

    assert detectBidTabulationOutliers(bids, {"max_deviation_pct": 50, "mad_multiplier": None}) == ()
    flagged = detectBidTabulationOutliers(bids, {"max_deviation_pct": "49.99", "mad_multiplier": None})
    assert [f.bid_index for f in flagged] == [2]


def test_mad_boundary_is_strict():
    # median 102, MAD 1: the 105 bid sits exactly 3 MADs away.
    bids = _bids(100, 101, 102, 103, 105)
    no_pct = {"max_deviation_pct": None}

    assert detectBidTabulationOutliers(bids, {**no_pct, "mad_multiplier": 3}) == ()
    flagged = detectBidTabulationOutliers(bids, {**no_pct, "mad_multiplier": "2.5"})
    assert [(f.bid_index, f.reasons) for f in flagged] == [(4, ("mad",))]


def test_both_rules_disabled_returns_nothing():
    thresholds = {"max_deviation_pct": None, "mad_multiplier": None}

    assert detectBidTabulationOutliers(_bids(1, 100, 100, 100, 10_000), thresholds) == ()


def test_no_outliers_in_tight_tabulation():
    assert detectBidTabulationOutliers(_bids(100, 102, 104, 106, 108), None) == ()


def test_empty_and_below_min_bids_return_nothing():
    assert detectBidTabulationOutliers([], None) == ()
    assert detectBidTabulationOutliers(_bids(100, 1000), None) == ()
    flagged = detectBidTabulationOutliers(_bids(100, 100, 1000), {"min_bids": 3})
    assert [f.bid_index for f in flagged] == [2]
    assert detectBidTabulationOutliers(_bids(100, 100, 1000), {"min_bids": 4}) == ()


def test_zero_median_flags_nothing():
    assert detectBidTabulationOutliers(_bids(0, 0, 0, 50), None) == ()


def test_non_responsive_bids_are_ignored():
    bids = _bids(100, 110, 120) + [{"bidder": "Late", "amount": 9999, "responsive": False}]

    assert detectBidTabulationOutliers(bids, None) == ()
    assert detectBidTabulationOutliers(bids, {"min_bids": 4}) == ()


def test_string_and_decimal_amounts_and_metadata():
    bids = [
        {"bid_id": "B-1", "bidder": "  Acme   Paving ", "amount": "$1,000.00"},
        {"bid_id": 2, "bidder": "Beta", "amount": Decimal("1010.50")},
        {"bid_id": "B-3", "amount": 1020},
        {"bid_id": "B-4", "bidder": "Delta", "amount": "5,000"},
    ]

    (finding,) = detectBidTabulationOutliers(iter(bids), None)

    assert finding.bid_id == "B-4"
    assert finding.bidder == "Delta"
    assert finding.amount == "5000.00"
    assert finding.median == "1015.25"
    assert finding.to_dict() == {
        "bid_index": 3,
        "bid_id": "B-4",
        "bidder": "Delta",
        "amount": "5000.00",
        "median": "1015.25",
        "deviation": "3984.75",
        "deviation_pct": "392.49",
        "mad": "10.00",
        "direction": "high",
        "reasons": ["deviation_pct", "mad"],
    }


def test_result_is_deterministic_and_independent_of_decimal_context():
    bids = _bids("100.005", "110", "120", "130", "400.335")
    expected = detectBidTabulationOutliers(bids, None)

    with localcontext() as ctx:
        ctx.prec = 3
        assert detectBidTabulationOutliers(bids, None) == expected
    assert detectBidTabulationOutliers(bids, None) == expected
    assert expected[0].amount == "400.34"


def test_inputs_are_not_mutated_and_findings_are_frozen():
    bids = _bids(100, 110, 120, 130, 400)
    thresholds = {"max_deviation_pct": 50, "mad_multiplier": 3, "min_bids": 3}
    bids_before = copy.deepcopy(bids)
    thresholds_before = dict(thresholds)

    (finding,) = detectBidTabulationOutliers(bids, thresholds)

    assert bids == bids_before
    assert thresholds == thresholds_before
    with pytest.raises(dataclasses.FrozenInstanceError):
        finding.amount = "0.00"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("bids", "error"),
    [
        ({"amount": 100}, TypeError),
        ("100", TypeError),
        (None, TypeError),
        ([100], TypeError),
        ([{"bidder": "A"}], ValueError),
        ([{"amount": None}], ValueError),
        ([{"amount": 100.5}], TypeError),
        ([{"amount": True}], TypeError),
        ([{"amount": "abc"}], ValueError),
        ([{"amount": "NaN"}], ValueError),
        ([{"amount": -1}], ValueError),
        ([{"amount": 1, "responsive": "yes"}], TypeError),
        ([{"amount": 1, "bidder": ["A"]}], TypeError),
        ([{"amount": 1, "bid_id": "X"}, {"amount": 2, "bid_id": " X "}], ValueError),
    ],
)
def test_invalid_bids_raise(bids, error):
    with pytest.raises(error):
        detectBidTabulationOutliers(bids, None)


@pytest.mark.parametrize(
    ("thresholds", "error"),
    [
        ([("min_bids", 3)], TypeError),
        ({"unknown": 1}, ValueError),
        ({"max_deviation_pct": -1}, ValueError),
        ({"mad_multiplier": "-0.5"}, ValueError),
        ({"mad_multiplier": 2.5}, TypeError),
        ({"min_bids": 0}, ValueError),
        ({"min_bids": True}, TypeError),
        ({"min_bids": "3"}, TypeError),
    ],
)
def test_invalid_thresholds_raise(thresholds, error):
    with pytest.raises(error):
        detectBidTabulationOutliers(_bids(100, 110, 120), thresholds)
