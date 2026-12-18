"""Deterministic tests for procurement bid-tabulation analysis."""

import copy
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.bid_tabulation import analyze_bid_tabulation


def _record(**overrides):
    record = {
        "solicitation_id": "ITB-2026-014",
        "jurisdiction": "County Public Works",
        "engineer_estimate": "$1,000,000.00",
        "bids": [
            {"bidder": "Vendor C", "amount": "1,150,000.00"},
            {"bidder": "Vendor A", "amount": "950,000"},
            {"bidder": "Vendor B", "amount": Decimal("1020000.50")},
        ],
    }
    record.update(overrides)
    return record


# --- normal tabulations -------------------------------------------------


def test_full_summary_for_competitive_tabulation():
    result = analyze_bid_tabulation(_record())
    assert {key: value for key, value in result.items() if key != "bids"} == {
        "solicitation_id": "ITB-2026-014",
        "jurisdiction": "County Public Works",
        "engineer_estimate": "1000000.00",
        "bid_count": 3,
        "responsive_bid_count": 3,
        "low_bidder": "Vendor A",
        "low_bid": "950000.00",
        "high_bid": "1150000.00",
        "low_bid_vs_estimate": "-50000.00",
        "low_bid_vs_estimate_pct": "-5.00",
        "bid_spread": "200000.00",
        "bid_spread_pct_of_estimate": "20.00",
        "award_amount": "950000.00",
        "change_order_count": 0,
        "change_order_total": "0.00",
        "change_order_pct_of_award": "0.00",
        "change_order_threshold_pct": "10",
        "amendments": [],
        "flags": [],
    }


def test_bids_sorted_ranked_and_measured_against_estimate():
    bids = analyze_bid_tabulation(_record())["bids"]
    assert bids == [
        {
            "bidder": "Vendor A",
            "amount": "950000.00",
            "responsive": True,
            "rank": 1,
            "variance_vs_estimate": "-50000.00",
            "variance_vs_estimate_pct": "-5.00",
        },
        {
            "bidder": "Vendor B",
            "amount": "1020000.50",
            "responsive": True,
            "rank": 2,
            "variance_vs_estimate": "20000.50",
            "variance_vs_estimate_pct": "2.00",
        },
        {
            "bidder": "Vendor C",
            "amount": "1150000.00",
            "responsive": True,
            "rank": 3,
            "variance_vs_estimate": "150000.00",
            "variance_vs_estimate_pct": "15.00",
        },
    ]


def test_non_responsive_bids_are_unranked_and_excluded_from_spread():
    record = _record(
        bids=[
            {"bidder": "Vendor A", "amount": "900000", "responsive": False},
            {"bidder": "Vendor B", "amount": "980000"},
            {"bidder": "Vendor C", "amount": "1100000"},
        ]
    )
    result = analyze_bid_tabulation(record)
    assert result["bid_count"] == 3
    assert result["responsive_bid_count"] == 2
    assert result["low_bidder"] == "Vendor B"
    assert result["bid_spread"] == "120000.00"
    assert [bid["rank"] for bid in result["bids"]] == [None, 1, 2]


def test_explicit_award_amount_overrides_low_bid():
    result = analyze_bid_tabulation(_record(award_amount="1,020,000.50"))
    assert result["award_amount"] == "1020000.50"
    assert result["low_bid"] == "950000.00"


def test_equal_amounts_break_ties_by_bidder():
    record = _record(
        bids=[
            {"bidder": "Vendor Z", "amount": "500"},
            {"bidder": "Vendor M", "amount": "500"},
        ]
    )
    result = analyze_bid_tabulation(record)
    assert [bid["bidder"] for bid in result["bids"]] == ["Vendor M", "Vendor Z"]
    assert result["bid_spread"] == "0.00"


def test_percentages_round_half_up():
    record = _record(engineer_estimate="3", bids=[{"bidder": "Vendor A", "amount": "4"}])
    result = analyze_bid_tabulation(record)
    assert result["low_bid_vs_estimate_pct"] == "33.33"
    record = _record(engineer_estimate="800", bids=[{"bidder": "Vendor A", "amount": "800.04"}])
    assert analyze_bid_tabulation(record)["low_bid_vs_estimate_pct"] == "0.01"


# --- amendments and flags -----------------------------------------------


def test_change_orders_totalled_and_flagged():
    record = _record(
        amendments=[
            {"amendment_id": "CO-1", "type": "Change Order", "amount": "40,000"},
            {"amendment_id": "CO-2", "type": "change-order", "amount": "(5,000.00)"},
            {"amendment_id": "AM-1", "type": "Time Extension"},
        ]
    )
    result = analyze_bid_tabulation(record)
    assert result["change_order_count"] == 2
    assert result["change_order_total"] == "35000.00"
    assert result["change_order_pct_of_award"] == "3.68"
    assert result["flags"] == ["change_order_amendment"]
    assert result["amendments"] == [
        {"amendment_id": "CO-1", "type": "change_order", "raw_type": "Change Order", "amount": "40000.00"},
        {"amendment_id": "CO-2", "type": "change_order", "raw_type": "change-order", "amount": "-5000.00"},
        {"amendment_id": "AM-1", "type": "other", "raw_type": "Time Extension", "amount": "0.00"},
    ]


def test_change_orders_exceeding_threshold_flagged():
    record = _record(amendments=[{"type": "CO", "amount": "95000.01"}])
    result = analyze_bid_tabulation(record)
    assert result["change_order_pct_of_award"] == "10.00"
    assert "change_orders_exceed_threshold" in result["flags"]


def test_change_orders_exactly_at_threshold_not_flagged():
    record = _record(amendments=[{"type": "CO", "amount": "95000"}])
    result = analyze_bid_tabulation(record)
    assert result["flags"] == ["change_order_amendment"]


def test_custom_threshold():
    record = _record(amendments=[{"type": "CO", "amount": "95000"}])
    result = analyze_bid_tabulation(record, change_order_threshold_pct="5")
    assert result["change_order_threshold_pct"] == "5"
    assert "change_orders_exceed_threshold" in result["flags"]


@pytest.mark.parametrize("label", ["Sole Source", "sole-source", "SINGLE SOURCE", "sole_source_award"])
def test_sole_source_amendment_flagged(label):
    record = _record(amendments=[{"type": label, "amount": "12000"}])
    result = analyze_bid_tabulation(record)
    assert result["amendments"][0]["type"] == "sole_source"
    assert result["flags"] == ["sole_source_amendment"]
    assert result["change_order_count"] == 0


def test_sole_source_procurement_with_single_bid():
    record = _record(
        procurement_method="Sole Source",
        bids=[{"bidder": "Vendor A", "amount": "250000"}],
    )
    result = analyze_bid_tabulation(record)
    assert result["flags"] == ["single_responsive_bid", "sole_source_procurement"]
    assert result["bid_spread"] == "0.00"


def test_no_responsive_bids():
    record = _record(bids=[{"bidder": "Vendor A", "amount": "1", "responsive": False}])
    result = analyze_bid_tabulation(record)
    assert result["flags"] == ["no_responsive_bids"]
    for key in ("low_bidder", "low_bid", "high_bid", "bid_spread", "award_amount", "change_order_pct_of_award"):
        assert result[key] is None


def test_empty_bid_list():
    result = analyze_bid_tabulation(_record(bids=[]))
    assert result["bid_count"] == 0
    assert result["bids"] == []
    assert result["flags"] == ["no_responsive_bids"]


def test_zero_estimate_yields_no_percentages():
    result = analyze_bid_tabulation(_record(engineer_estimate=0))
    assert result["low_bid_vs_estimate"] == "950000.00"
    assert result["low_bid_vs_estimate_pct"] is None
    assert result["bid_spread_pct_of_estimate"] is None


def test_zero_award_does_not_flag_threshold():
    record = _record(award_amount="0", amendments=[{"type": "change order", "amount": "100"}])
    result = analyze_bid_tabulation(record)
    assert result["change_order_pct_of_award"] is None
    assert result["flags"] == ["change_order_amendment"]


# --- determinism ----------------------------------------------------------


def test_input_not_mutated_and_output_deterministic():
    record = _record(amendments=[{"type": "CO", "amount": "1000"}])
    snapshot = copy.deepcopy(record)
    first = analyze_bid_tabulation(record)
    second = analyze_bid_tabulation(record)
    assert record == snapshot
    assert first == second


def test_bid_order_does_not_affect_result():
    record = _record()
    reversed_record = _record(bids=list(reversed(record["bids"])))
    assert analyze_bid_tabulation(record) == analyze_bid_tabulation(reversed_record)


# --- validation -----------------------------------------------------------


def test_rejects_non_mapping_record():
    with pytest.raises(TypeError):
        analyze_bid_tabulation([("solicitation_id", "x")])


@pytest.mark.parametrize("key", ["solicitation_id", "engineer_estimate", "bids"])
def test_rejects_missing_required_key(key):
    record = _record()
    del record[key]
    with pytest.raises(ValueError, match=key):
        analyze_bid_tabulation(record)


@pytest.mark.parametrize("value", [1000.5, True, None, ["1000"]])
def test_rejects_unsupported_amount_types(value):
    with pytest.raises(TypeError):
        analyze_bid_tabulation(_record(engineer_estimate=value))


@pytest.mark.parametrize("value", ["abc", "", "NaN", "Infinity", "-5"])
def test_rejects_invalid_estimate_values(value):
    with pytest.raises(ValueError):
        analyze_bid_tabulation(_record(engineer_estimate=value))


def test_rejects_negative_bid():
    with pytest.raises(ValueError, match="negative"):
        analyze_bid_tabulation(_record(bids=[{"bidder": "Vendor A", "amount": "-1"}]))


def test_rejects_negative_award_and_threshold():
    with pytest.raises(ValueError, match="award_amount"):
        analyze_bid_tabulation(_record(award_amount="-1"))
    with pytest.raises(ValueError, match="threshold"):
        analyze_bid_tabulation(_record(), change_order_threshold_pct=-1)


@pytest.mark.parametrize(
    "bids",
    [
        [{"amount": "1"}],
        [{"bidder": "Vendor A"}],
        [{"bidder": "  ", "amount": "1"}],
    ],
)
def test_rejects_malformed_bids(bids):
    with pytest.raises(ValueError):
        analyze_bid_tabulation(_record(bids=bids))


@pytest.mark.parametrize("bids", [{"bidder": "Vendor A", "amount": "1"}, "bids", [("Vendor A", "1")]])
def test_rejects_non_sequence_or_non_mapping_bids(bids):
    with pytest.raises(TypeError):
        analyze_bid_tabulation(_record(bids=bids))


def test_rejects_non_bool_responsive():
    with pytest.raises(TypeError, match="responsive"):
        analyze_bid_tabulation(_record(bids=[{"bidder": "Vendor A", "amount": "1", "responsive": "no"}]))


def test_rejects_amendment_without_type():
    with pytest.raises(ValueError, match="type"):
        analyze_bid_tabulation(_record(amendments=[{"amount": "1"}]))
