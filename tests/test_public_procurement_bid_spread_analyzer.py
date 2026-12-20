from dataclasses import FrozenInstanceError
from decimal import Decimal
from fractions import Fraction

import pytest

from subnet_contracts.sunlight.public_procurement_bid_spread_analyzer import (
    BidSpreadAnalysis,
    analyzeProcurementBidSpread,
)


def test_moderate_spread_statistics_without_flags():
    result = analyzeProcurementBidSpread([100, 120, 140, 160], None)

    assert isinstance(result, BidSpreadAnalysis)
    assert result.bid_count == 4
    assert result.low_bid == 100.0
    assert result.high_bid == 160.0
    assert result.mean == pytest.approx(130.0)
    assert result.median == pytest.approx(130.0)
    assert result.spread == pytest.approx(60.0)
    assert result.std_dev == pytest.approx(22.360679775)
    assert result.coefficient_of_variation == pytest.approx(22.360679775 / 130)
    assert result.range_pct_of_low == pytest.approx(60.0)
    assert result.is_narrow is False
    assert result.is_wide is False
    assert result.flags == ()


def test_unsorted_input_gives_same_result_as_sorted():
    assert analyzeProcurementBidSpread([160, 100, 140, 120], None) == analyzeProcurementBidSpread(
        [100, 120, 140, 160], None
    )


def test_narrow_spread_is_flagged():
    result = analyzeProcurementBidSpread([1_000_000, 1_001_000, 1_002_000], None)

    assert result.coefficient_of_variation < 0.02
    assert result.is_narrow is True
    assert result.is_wide is False
    assert result.flags == ("narrow_spread",)


def test_identical_bids_are_narrow():
    result = analyzeProcurementBidSpread([500, 500, 500], None)

    assert result.std_dev == 0.0
    assert result.spread == 0.0
    assert result.coefficient_of_variation == 0.0
    assert result.flags == ("narrow_spread",)


def test_wide_spread_is_flagged():
    result = analyzeProcurementBidSpread([100, 110, 900], None)

    assert result.coefficient_of_variation > 0.5
    assert result.is_wide is True
    assert result.is_narrow is False
    assert result.flags == ("wide_spread",)


def test_custom_thresholds_change_classification():
    bids = [100, 120, 140, 160]

    narrow = analyzeProcurementBidSpread(bids, {"narrow_cv": 0.2})
    wide = analyzeProcurementBidSpread(bids, {"wide_cv": 0.1})

    assert narrow.flags == ("narrow_spread",)
    assert wide.flags == ("wide_spread",)


def test_thresholds_are_strict_comparisons():
    bids = [90, 110]  # pstdev 10, mean 100 -> cv 0.1

    result = analyzeProcurementBidSpread(bids, {"narrow_cv": 0.1, "wide_cv": 0.1})

    assert result.coefficient_of_variation == pytest.approx(0.1)
    assert result.flags == ()


def test_mapping_bids_and_mixed_numeric_types():
    bids = [{"bidder": "Acme", "amount": 100}, Decimal("200"), Fraction(300), 400.0]

    result = analyzeProcurementBidSpread(bids, None)

    assert result.bid_count == 4
    assert result.low_bid == 100.0
    assert result.high_bid == 400.0
    assert result.median == pytest.approx(250.0)


def test_accepts_generator_of_bids():
    result = analyzeProcurementBidSpread((amount for amount in [10, 20, 30]), None)

    assert result.bid_count == 3
    assert result.mean == pytest.approx(20.0)


def test_empty_bids():
    result = analyzeProcurementBidSpread([], None)

    assert result.bid_count == 0
    assert result.low_bid is None
    assert result.mean is None
    assert result.coefficient_of_variation is None
    assert result.flags == ("insufficient_bids",)


def test_single_bid_is_insufficient_and_not_narrow():
    result = analyzeProcurementBidSpread([250_000], None)

    assert result.bid_count == 1
    assert result.spread == 0.0
    assert result.std_dev == 0.0
    assert result.is_narrow is False
    assert result.flags == ("insufficient_bids",)


def test_min_bids_threshold_suppresses_spread_flags():
    result = analyzeProcurementBidSpread([500, 500, 500], {"min_bids": 4})

    assert result.is_narrow is False
    assert result.flags == ("insufficient_bids",)


def test_min_bids_never_below_two():
    result = analyzeProcurementBidSpread([500], {"min_bids": 0})

    assert result.flags == ("insufficient_bids",)


def test_all_zero_bids_have_undefined_ratios():
    result = analyzeProcurementBidSpread([0, 0], None)

    assert result.mean == 0.0
    assert result.coefficient_of_variation is None
    assert result.range_pct_of_low is None
    assert result.flags == ()


def test_zero_low_bid_has_undefined_range_pct():
    result = analyzeProcurementBidSpread([0, 100], None)

    assert result.range_pct_of_low is None
    assert result.coefficient_of_variation == pytest.approx(1.0)
    assert result.flags == ("wide_spread",)


def test_result_is_frozen():
    result = analyzeProcurementBidSpread([1, 2], None)

    with pytest.raises(FrozenInstanceError):
        result.bid_count = 5


@pytest.mark.parametrize("bids", ["100,200", b"100", {"amount": 1}, 42, None])
def test_rejects_non_iterable_bids(bids):
    with pytest.raises(TypeError):
        analyzeProcurementBidSpread(bids, None)


@pytest.mark.parametrize("bid", [True, "100", None, object()])
def test_rejects_non_numeric_bid(bid):
    with pytest.raises(TypeError):
        analyzeProcurementBidSpread([100, bid], None)


@pytest.mark.parametrize("bid", [-1, float("nan"), float("inf")])
def test_rejects_negative_or_non_finite_bid(bid):
    with pytest.raises(ValueError):
        analyzeProcurementBidSpread([100, bid], None)


def test_rejects_mapping_without_amount():
    with pytest.raises(ValueError, match="amount"):
        analyzeProcurementBidSpread([{"bidder": "Acme"}], None)


def test_rejects_unknown_threshold_key():
    with pytest.raises(ValueError, match="unknown"):
        analyzeProcurementBidSpread([1, 2], {"narrow": 0.1})


def test_rejects_inverted_thresholds():
    with pytest.raises(ValueError):
        analyzeProcurementBidSpread([1, 2], {"narrow_cv": 0.6, "wide_cv": 0.4})


@pytest.mark.parametrize(
    "thresholds, error",
    [
        ([("narrow_cv", 0.1)], TypeError),
        ({"narrow_cv": -0.1}, ValueError),
        ({"wide_cv": "0.5"}, TypeError),
        ({"min_bids": 2.5}, TypeError),
        ({"min_bids": True}, TypeError),
    ],
)
def test_rejects_invalid_thresholds(thresholds, error):
    with pytest.raises(error):
        analyzeProcurementBidSpread([1, 2], thresholds)


def test_does_not_mutate_inputs():
    bids = [{"amount": 300}, {"amount": 100}]
    thresholds = {"narrow_cv": 0.01}

    analyzeProcurementBidSpread(bids, thresholds)

    assert bids == [{"amount": 300}, {"amount": 100}]
    assert thresholds == {"narrow_cv": 0.01}
