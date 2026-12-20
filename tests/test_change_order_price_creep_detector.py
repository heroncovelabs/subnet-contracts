"""Deterministic tests for change-order price creep detection."""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from types import MappingProxyType

import pytest

from subnet_contracts.sunlight.change_order_price_creep_detector import (
    DEFAULT_THRESHOLD_PCT,
    PriceCreepFinding,
    detectChangeOrderPriceCreep,
)


def _contract(**overrides):
    contract = {
        "contract_id": "PW-2026-07",
        "title": "  Road   resurfacing  ",
        "original_amount": "$1,000,000.00",
    }
    contract.update(overrides)
    return contract


# --- happy paths ---------------------------------------------------------


def test_orders_within_threshold_are_not_flagged():
    orders = [
        {"change_order_id": "CO-1", "amount": "25,000.00"},
        {"change_order_id": "CO-2", "amount": "50,000"},
        {"change_order_id": "CO-3", "amount": 25000},
    ]
    assert detectChangeOrderPriceCreep(_contract(), orders) == ()
    assert detectChangeOrderPriceCreep(_contract(), []) == ()


def test_orders_past_threshold_return_full_findings():
    orders = [
        {"change_order_id": "CO-1", "amount": "40,000"},
        {"change_order_id": "CO-2", "amount": "40,000"},
        {"change_order_id": "CO-3", "amount": "60,000"},
        {"change_order_id": "CO-4", "amount": "10,000"},
    ]
    findings = detectChangeOrderPriceCreep(_contract(), orders)

    assert findings == (
        PriceCreepFinding(
            contract_id="PW-2026-07",
            contract_title="Road resurfacing",
            change_order_id="CO-3",
            order_number=3,
            amount="60000.00",
            cumulative_amount="140000.00",
            contract_value="1140000.00",
            original_amount="1000000.00",
            cumulative_pct="14.00",
            growth_pct="14.00",
            threshold_pct="10",
        ),
        PriceCreepFinding(
            contract_id="PW-2026-07",
            contract_title="Road resurfacing",
            change_order_id="CO-4",
            order_number=4,
            amount="10000.00",
            cumulative_amount="150000.00",
            contract_value="1150000.00",
            original_amount="1000000.00",
            cumulative_pct="15.00",
            growth_pct="15.00",
            threshold_pct="10",
        ),
    )
    assert all(isinstance(finding, PriceCreepFinding) for finding in findings)


def test_finding_to_dict_and_json_compatibility():
    findings = detectChangeOrderPriceCreep(_contract(), [{"change_order_id": "CO-1", "amount": "120000"}])
    finding = findings[0]

    assert finding.to_dict() == {
        "contract_id": "PW-2026-07",
        "contract_title": "Road resurfacing",
        "change_order_id": "CO-1",
        "order_number": 1,
        "amount": "120000.00",
        "cumulative_amount": "120000.00",
        "contract_value": "1120000.00",
        "original_amount": "1000000.00",
        "cumulative_pct": "12.00",
        "growth_pct": "12.00",
        "threshold_pct": "10",
    }
    assert json.loads(json.dumps(finding.to_dict())) == finding.to_dict()


def test_contract_can_be_a_bare_amount():
    for contract in ("1,000,000", "$1,000,000.00", " 1000000 ", Decimal("1000000"), 1_000_000):
        findings = detectChangeOrderPriceCreep(contract, [{"amount": "150,000"}])
        assert len(findings) == 1
        assert findings[0].contract_id is None
        assert findings[0].contract_title is None
        assert findings[0].original_amount == "1000000.00"
        assert findings[0].contract_value == "1150000.00"


@pytest.mark.parametrize(
    "field",
    ["original_amount", "original_contract_amount", "amount", "award_amount", "contract_amount"],
)
def test_contract_amount_field_aliases(field):
    findings = detectChangeOrderPriceCreep({field: "500.00"}, [{"amount": "60"}])
    assert [finding.original_amount for finding in findings] == ["500.00"]
    assert findings[0].cumulative_pct == "12.00"


@pytest.mark.parametrize(
    ("alias", "value"),
    [("original_amount", "1000"), ("original_contract_amount", "$1,000"), ("award_amount", Decimal("1000.00"))],
)
def test_equal_contract_amount_fields_agree(alias, value):
    contract = {"original_amount": "1000", alias: value}
    assert detectChangeOrderPriceCreep(contract, [{"amount": "100"}]) == ()


def test_description_is_used_as_title_when_title_absent():
    contract = {"original_amount": "100", "description": "  Library   roof "}
    finding = detectChangeOrderPriceCreep(contract, [{"amount": "20"}])[0]
    assert finding.contract_title == "Library roof"


def test_threshold_boundary_is_strictly_exceeded():
    contract = {"original_amount": "1000.00"}
    assert detectChangeOrderPriceCreep(contract, [{"amount": "100.00"}]) == ()
    assert detectChangeOrderPriceCreep(contract, [{"amount": "100.01"}])[0].cumulative_pct == "10.00"
    # Default threshold is ten percent.
    assert DEFAULT_THRESHOLD_PCT == Decimal("10")
    assert detectChangeOrderPriceCreep(contract, [{"amount": "100.00"}], DEFAULT_THRESHOLD_PCT) == ()
    assert len(detectChangeOrderPriceCreep(contract, [{"amount": "100.01"}], DEFAULT_THRESHOLD_PCT)) == 1


def test_custom_threshold_changes_when_creep_starts():
    orders = [
        {"change_order_id": "CO-1", "amount": "4,000"},
        {"change_order_id": "CO-2", "amount": "4,000"},
        {"change_order_id": "CO-3", "amount": "4,000"},
    ]
    assert detectChangeOrderPriceCreep("1,000,000", orders) == ()
    # 12,000 is 1.2% of the original: 1.2% is over 1% and under 5%.
    assert [finding.change_order_id for finding in detectChangeOrderPriceCreep("1,000,000", orders, 1)] == [
        "CO-3"
    ]
    assert [finding.change_order_id for finding in detectChangeOrderPriceCreep("1,000,000", orders, 2)] == []
    loose = detectChangeOrderPriceCreep("1,000,000", orders, "0.5")
    # 4,000 is 0.4% of the original: under 0.5%; 8,000 and 12,000 are over.
    assert [finding.change_order_id for finding in loose] == ["CO-2", "CO-3"]
    assert {finding.threshold_pct for finding in loose} == {"0.5"}


def test_zero_threshold_flags_orders_that_keep_a_positive_cumulative_total():
    orders = [{"amount": "10"}, {"amount": "1"}, {"amount": "-11"}, {"amount": "0.5"}]
    findings = detectChangeOrderPriceCreep(100, orders, 0)
    # Order 1 (+10), order 2 (+11) are above the limit; the deduction brings
    # the total back to zero and the last order (+0.5) is above it again.
    assert [finding.order_number for finding in findings] == [1, 2, 4]
    assert findings[0].threshold_pct == "0"
    assert findings[0].contract_value == "110.00"
    assert findings[0].cumulative_pct == "10.00"
    assert findings[2].cumulative_amount == "0.50"
    assert findings[2].cumulative_pct == "0.50"


def test_zero_amount_order_is_kept_in_sequence_order():
    orders = [
        {"change_order_id": "CO-1", "amount": "150"},
        {"change_order_id": "CO-2", "amount": 0},
    ]
    findings = detectChangeOrderPriceCreep("1000", orders)
    # CO-2 does not add growth, but the cumulative total still exceeds 10%.
    assert [(f.change_order_id, f.order_number, f.amount) for f in findings] == [
        ("CO-1", 1, "150.00"),
        ("CO-2", 2, "0.00"),
    ]


# --- cumulative growth and deductive orders -------------------------------


def test_individual_orders_below_threshold_accumulate_into_creep():
    orders = [
        {"change_order_id": "CO-1", "amount": "3,000"},
        {"change_order_id": "CO-2", "amount": "3,000"},
        {"change_order_id": "CO-3", "amount": "3,000"},
        {"change_order_id": "CO-4", "amount": "3,000"},
    ]
    findings = detectChangeOrderPriceCreep("10,000", orders)
    assert [(f.change_order_id, f.order_number, f.cumulative_amount) for f in findings] == [
        ("CO-1", 1, "3000.00"),
        ("CO-2", 2, "6000.00"),
        ("CO-3", 3, "9000.00"),
        ("CO-4", 4, "12000.00"),
    ]
    assert [f.cumulative_pct for f in findings] == ["30.00", "60.00", "90.00", "120.00"]


def test_deductive_orders_lower_the_running_total():
    orders = [
        {"change_order_id": "CO-1", "amount": "150,000"},
        {"change_order_id": "CO-2", "amount": "(60,000.00)"},
        {"change_order_id": "CO-3", "amount": "-20000"},
    ]
    findings = detectChangeOrderPriceCreep("1,000,000", orders)
    assert [finding.change_order_id for finding in findings] == ["CO-1"]
    assert findings[0].cumulative_amount == "150000.00"


def test_order_brought_back_to_threshold_by_deduction_is_not_flagged():
    orders = [
        {"change_order_id": "CO-1", "amount": "150,000"},
        {"change_order_id": "CO-2", "amount": "-50,000"},
    ]
    # CO-1 crosses the default threshold; CO-2 brings the total to exactly
    # 10% of the original amount, which is not above the threshold.
    findings = detectChangeOrderPriceCreep("1,000,000", orders)
    assert [finding.change_order_id for finding in findings] == ["CO-1"]
    assert [f.change_order_id for f in detectChangeOrderPriceCreep("1,000,000", orders, "9.999")] == [
        "CO-1",
        "CO-2",
    ]


def test_net_zero_sequence_never_flags():
    orders = [
        {"change_order_id": "CO-1", "amount": "90,000"},
        {"change_order_id": "CO-2", "amount": "-100,000"},
        {"change_order_id": "CO-3", "amount": "10,000"},
    ]
    findings = detectChangeOrderPriceCreep("1,000,000", orders)
    assert findings == ()
    assert len(detectChangeOrderPriceCreep("1,000,000", orders, "0")) == 1


def test_redemption_of_creep_stops_further_flags():
    orders = [
        {"change_order_id": "CO-1", "amount": "150,000"},
        {"change_order_id": "CO-2", "amount": "-100,000"},
        {"change_order_id": "CO-3", "amount": "40,000"},
    ]
    findings = detectChangeOrderPriceCreep("1,000,000", orders)
    # CO-1 crosses (15%); CO-2 and CO-3 stay under 10% (5% and 9%).
    assert [finding.change_order_id for finding in findings] == ["CO-1"]


def test_negative_only_sequence_returns_empty():
    orders = [{"amount": "-5,000"}, {"amount": "-1"}]
    assert detectChangeOrderPriceCreep("500", orders) == ()
    assert detectChangeOrderPriceCreep("500", orders, 0) == ()


def test_deduction_larger_than_positive_total_never_flags():
    # A large deduction moves the contract value below the original amount,
    # so the cumulative total is negative: the original amount is the
    # reference, never the current value.
    orders = [
        {"change_order_id": "CO-1", "amount": "-25"},
        {"change_order_id": "CO-2", "amount": "30"},
    ]
    assert detectChangeOrderPriceCreep("100", orders) == ()
    # With a zero threshold the resulting +5 transaction is above the limit.
    assert [f.change_order_id for f in detectChangeOrderPriceCreep("100", orders, 0)] == ["CO-2"]


def test_repeated_reversals_are_evaluated_each_order():
    orders = [
        {"change_order_id": "CO-1", "amount": "150"},
        {"change_order_id": "CO-2", "amount": "-100"},
        {"change_order_id": "CO-3", "amount": "10"},
    ]
    first = detectChangeOrderPriceCreep("1000", orders)
    assert [f.change_order_id for f in first] == ["CO-1"]
    assert first[0].cumulative_pct == "15.00"
    tighter = detectChangeOrderPriceCreep("1000", orders, "4")
    assert [(f.change_order_id, f.cumulative_pct) for f in tighter] == [
        ("CO-1", "15.00"),
        ("CO-2", "5.00"),
        ("CO-3", "6.00"),
    ]
    # At 5%: CO-1 (15%) and CO-3 (6%) cross; CO-2 lands exactly on 5%.
    at_five = detectChangeOrderPriceCreep("1000", orders, "5")
    assert [f.change_order_id for f in at_five] == ["CO-1", "CO-3"]


# --- ordering --------------------------------------------------------------


def test_order_number_reorders_input():
    orders = [
        {"change_order_id": "CO-3", "order_number": 3, "amount": "60,000"},
        {"change_order_id": "CO-1", "order_number": 1, "amount": "40,000"},
        {"change_order_id": "CO-2", "order_number": 2, "amount": "40,000"},
    ]
    findings = detectChangeOrderPriceCreep("1,000,000", orders)
    # In real order the total is 140,000 by CO-3; only CO-3 crosses 10%.
    assert findings == (
        PriceCreepFinding(
            contract_id=None,
            contract_title=None,
            change_order_id="CO-3",
            order_number=3,
            amount="60000.00",
            cumulative_amount="140000.00",
            contract_value="1140000.00",
            original_amount="1000000.00",
            cumulative_pct="14.00",
            growth_pct="14.00",
            threshold_pct="10",
        ),
    )


def test_sequence_alias_and_effective_date_break_ties():
    orders = [
        {"id": "C", "sequence": 1, "date": "2026-01-15", "amount": "50"},
        {"id": "B", "sequence": 2, "effective_date": "2026-02-01", "amount": "60"},
        {"id": "A", "order_number": 3, "amount": "50"},
        {"id": "D", "order_number": 4, "amount": "10"},
    ]
    findings = detectChangeOrderPriceCreep("1000", orders)
    # Order: C (50), B (110), A (160), D (170): B, A and D cross 10%.
    assert [(f.change_order_id, f.order_number, f.cumulative_amount) for f in findings] == [
        ("B", 2, "110.00"),
        ("A", 3, "160.00"),
        ("D", 4, "170.00"),
    ]
    with pytest.raises(ValueError, match="permutation"):
        detectChangeOrderPriceCreep("1000", orders + [{"id": "E", "order_number": 6, "amount": "1"}])


def test_equal_positions_are_ordered_by_effective_date():
    # A partial set of positions is not required to be 1..N, so the two
    # position-2 orders are ordered by effective date ahead of the
    # unpositioned order, which keeps its input position last.
    orders = [
        {"id": "LATE", "sequence": 2, "date": "2026-02-01", "amount": "60"},
        {"id": "EARLY", "sequence": 2, "effective_date": "2026-01-15", "amount": "50"},
        {"id": "TAIL", "amount": "40"},
    ]
    findings = detectChangeOrderPriceCreep("1000", orders)
    # EARLY (50), LATE (110), TAIL (150): LATE and TAIL cross 10%.
    assert [(f.change_order_id, f.order_number, f.cumulative_amount) for f in findings] == [
        ("LATE", 2, "110.00"),
        ("TAIL", 3, "150.00"),
    ]


def test_unpositioned_orders_keep_input_order_after_positioned():
    orders = [
        {"change_order_id": "X", "amount": "50"},
        {"change_order_id": "CO-2", "order_number": 2, "amount": "60"},
        {"change_order_id": "CO-1", "order_number": 1, "amount": "40"},
    ]
    findings = detectChangeOrderPriceCreep("1000", orders)
    # Sequence: CO-1 (40), CO-2 (100), X (150) -> only X crosses 10%.
    assert [finding.change_order_id for finding in findings] == ["X"]
    assert findings[0].order_number == 3


def test_unpositioned_orders_tie_break_on_effective_date():
    orders = [
        {"change_order_id": "LATE", "effective_date": date(2026, 3, 1), "amount": "100"},
        {"change_order_id": "EARLY", "effective_date": "2026-01-05", "amount": "50"},
    ]
    # EARLY runs first (50, 5%), then LATE (150, 15%): only the second order,
    # the earlier-dated one, is flagged.
    findings = detectChangeOrderPriceCreep("1000", orders)
    assert [(f.change_order_id, f.order_number, f.cumulative_amount) for f in findings] == [
        ("EARLY", 2, "150.00"),
    ]


def test_date_objects_are_accepted_for_effective_date():
    orders = [
        {"change_order_id": "SECOND", "order_number": 2, "effective_date": date(2026, 4, 1), "amount": "60"},
        {"change_order_id": "FIRST", "order_number": 1, "effective_date": date(2026, 3, 1), "amount": "50"},
    ]
    findings = detectChangeOrderPriceCreep("1000", orders)
    assert [f.change_order_id for f in findings] == ["SECOND"]


def test_duplicate_positions_are_allowed_only_when_partial():
    complete = [
        {"change_order_id": "B", "order_number": 1, "amount": "60"},
        {"change_order_id": "A", "order_number": 1, "amount": "50"},
    ]
    with pytest.raises(ValueError, match="permutation"):
        detectChangeOrderPriceCreep("1000", complete)

    partial = [
        {"change_order_id": "B", "order_number": 1, "amount": "60"},
        {"change_order_id": "A", "order_number": 1, "amount": "50"},
        {"change_order_id": "C", "amount": "100"},
    ]
    findings = detectChangeOrderPriceCreep("1000", partial)
    # B (60), A (110), C (210): the equal-position pair keeps input order and
    # A, C exceed 10%.
    assert [f.change_order_id for f in findings] == ["A", "C"]
    tight = detectChangeOrderPriceCreep("1000", partial, 5)
    assert [f.change_order_id for f in tight] == ["B", "A", "C"]


# --- determinism and immutability -----------------------------------------


def test_inputs_are_not_mutated_and_results_repeat():
    contract = _contract()
    orders = [
        {"change_order_id": "CO-2", "order_number": 2, "amount": "60,000"},
        {"change_order_id": "CO-1", "order_number": 1, "amount": "40,000"},
    ]
    contract_snapshot = copy.deepcopy(contract)
    orders_snapshot = copy.deepcopy(orders)
    first = detectChangeOrderPriceCreep(contract, orders)
    second = detectChangeOrderPriceCreep(contract, orders)
    assert contract == contract_snapshot
    assert orders == orders_snapshot
    assert first == second


def test_accepts_generators_for_contract_and_orders():
    orders = (order for order in [{"change_order_id": "CO-1", "amount": "120"}])
    contract = (item for item in _contract(original_amount="100").items())
    findings = detectChangeOrderPriceCreep(dict(contract), orders)
    assert [finding.change_order_id for finding in findings] == ["CO-1"]


def test_accepts_tuple_and_arbitrary_mapping_types():
    contract = MappingProxyType({"original_amount": "100"})
    orders = (MappingProxyType({"change_order_id": "CO-1", "amount": "15"}),)
    assert len(detectChangeOrderPriceCreep(contract, orders)) == 1


def test_result_does_not_depend_on_caller_decimal_context():
    contract = {"original_amount": "123456789012345678901234567890"}
    orders = [{"amount": "12345678901234567890123456790"}]
    with localcontext() as context:
        context.prec = 4
        context.clear_traps()
        findings = detectChangeOrderPriceCreep(contract, orders)
    assert len(findings) == 1
    assert findings[0].cumulative_pct == "10.00"
    assert findings[0].contract_value == "135802467913580246791358024680.00"


def test_noisy_string_amounts_are_parsed_exactly():
    original = "1" + "0" * 30
    order = "1" + "0" * 29 + "1"  # ten percent of the original, plus one cent
    with localcontext() as context:
        context.prec = 6
        findings = detectChangeOrderPriceCreep(original, [{"amount": order}])
    assert len(findings) == 1
    assert findings[0].original_amount == "1" + "0" * 30 + ".00"
    assert findings[0].cumulative_amount == "1" + "0" * 29 + "1.00"
    assert findings[0].contract_value == str(int(original) + int(order)) + ".00"


def test_sub_cent_decimal_amounts_are_quantized_for_reporting():
    contract = {"original_amount": Decimal("1." + "0" * 60)}
    orders = [{"amount": "0.100000000000000000001"}]
    findings = detectChangeOrderPriceCreep(contract, orders)
    assert [f.cumulative_pct for f in findings] == ["10.00"]
    assert findings[0].threshold_pct == "10"
    assert findings[0].amount == "0.10"
    assert findings[0].contract_value == "1.10"


# --- rounding and precision -------------------------------------------------


def test_money_is_quantized_to_cents_half_up():
    contract = {"original_amount": "10"}
    findings = detectChangeOrderPriceCreep(contract, [{"amount": "1.005"}, {"amount": "0.004"}])
    assert len(findings) == 2
    assert [f.amount for f in findings] == ["1.01", "0.00"]
    assert [f.cumulative_amount for f in findings] == ["1.01", "1.01"]
    assert [f.contract_value for f in findings] == ["11.01", "11.01"]


def test_percentages_quantize_half_up():
    findings = detectChangeOrderPriceCreep("3", [{"amount": "1"}])
    assert findings[0].cumulative_pct == "33.33"
    findings = detectChangeOrderPriceCreep("800", [{"amount": "80.04"}])
    assert findings[0].cumulative_pct == "10.01"


def test_fractional_boundary_is_compared_exactly():
    assert detectChangeOrderPriceCreep("3", [{"amount": "0.3"}], "10") == ()
    assert len(detectChangeOrderPriceCreep("3", [{"amount": "0.3000001"}], "10")) == 1
    assert detectChangeOrderPriceCreep("1000", [{"amount": "3.33"}], Decimal(1) / Decimal(3)) == ()
    assert len(detectChangeOrderPriceCreep("1000", [{"amount": "3.34"}], Decimal(1) / Decimal(3))) == 1


def test_sub_cent_amounts_keep_exact_totals_and_round_for_reporting():
    orders = [{"amount": "100.005"}, {"amount": "0.005"}]
    findings = detectChangeOrderPriceCreep("1000", orders)
    assert [f.amount for f in findings] == ["100.01", "0.01"]
    assert [f.cumulative_amount for f in findings] == ["100.01", "100.01"]
    assert findings[0].cumulative_pct == "10.00"


def test_exact_threshold_with_fractional_percentage_is_respected():
    # Fractional thresholds compare without rounding: 2.5% of 3000 is exactly
    # 75, so 75 sits on the threshold and 75.01 is over it.
    assert detectChangeOrderPriceCreep("3000", [{"amount": "75"}], "2.5") == ()
    assert len(detectChangeOrderPriceCreep("3000", [{"amount": "75.01"}], "2.5")) == 1
    # 3 * 10% is 0.3 exactly; a hair above it is flagged.
    assert detectChangeOrderPriceCreep("3", [{"amount": "0.3"}], "10") == ()
    assert len(detectChangeOrderPriceCreep("3", [{"amount": "0.3000000001"}], "10")) == 1
    # A repeating quotient is compared at its stored precision.
    repeating = Decimal(1) / Decimal(3)
    assert detectChangeOrderPriceCreep("1000", [{"amount": "3.33"}], repeating) == ()
    assert len(detectChangeOrderPriceCreep("1000", [{"amount": "3.34"}], repeating)) == 1


def test_threshold_formatting():
    assert detectChangeOrderPriceCreep("100", [{"amount": "50"}], "10.00")[0].threshold_pct == "10"
    assert detectChangeOrderPriceCreep("100", [{"amount": "50"}], Decimal("2.50"))[0].threshold_pct == "2.5"
    assert detectChangeOrderPriceCreep("100", [{"amount": "50"}], "0.1000")[0].threshold_pct == "0.1"
    assert detectChangeOrderPriceCreep("100", [{"amount": "50"}], DEFAULT_THRESHOLD_PCT)[0].threshold_pct == "10"
    assert detectChangeOrderPriceCreep("100", [{"amount": "50"}], 25)[0].threshold_pct == "25"
    assert detectChangeOrderPriceCreep("100", [{"amount": "50"}], "0")[0].threshold_pct == "0"


def test_huge_amounts_are_exact():
    original = "9" * 40
    order = "9" * 40  # the whole original amount, one order
    findings = detectChangeOrderPriceCreep(original, [{"amount": order}])
    assert len(findings) == 1
    assert findings[0].cumulative_pct == "100.00"
    assert findings[0].cumulative_amount == order + ".00"
    assert findings[0].contract_value == str(int(original) + int(order)) + ".00"
    assert len(findings[0].cumulative_amount.split(".")[0]) == 40


def test_ten_percent_boundary_is_exact_for_huge_amounts():
    original = "9" * 40  # 10^40 - 1
    exact_limit = "9" * 39 + ".9"  # exactly 10% of the original
    assert len(exact_limit.replace(".", "")) == 40
    assert detectChangeOrderPriceCreep(original, [{"amount": exact_limit}]) == ()
    over_by_a_cent = "9" * 39 + ".91"
    findings = detectChangeOrderPriceCreep(original, [{"amount": over_by_a_cent}])
    assert len(findings) == 1
    # The reported percentage rounds to 10.00 while the order is still flagged.
    assert findings[0].cumulative_pct == "10.00"
    assert findings[0].cumulative_amount == over_by_a_cent


# --- PriceCreepFinding contract --------------------------------------------


def test_finding_is_frozen_and_compares_by_value():
    finding = PriceCreepFinding(
        contract_id=None,
        contract_title=None,
        change_order_id="CO-1",
        order_number=1,
        amount="1.00",
        cumulative_amount="1.00",
        contract_value="11.00",
        original_amount="10.00",
        cumulative_pct="10.00",
        growth_pct="10.00",
        threshold_pct="10",
    )
    assert finding == dataclasses.replace(finding)
    assert hash(finding) == hash(dataclasses.replace(finding))
    with pytest.raises(dataclasses.FrozenInstanceError):
        finding.amount = "2.00"  # type: ignore[misc]


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("value", [1.5, True, False, None, ["1000"], b"1000"])
def test_rejects_unsupported_contract_amount_types(value):
    with pytest.raises(TypeError, match="contract"):
        detectChangeOrderPriceCreep(value, [{"amount": "1"}])


@pytest.mark.parametrize(
    "value",
    ["abc", "", "   ", "nan", "NaN", "Infinity", "-Infinity", "-5", "(5)", "$", "1e999999999999999999999"],
)
def test_rejects_invalid_contract_amount_values(value):
    with pytest.raises(ValueError, match="contract"):
        detectChangeOrderPriceCreep(value, [{"amount": "1"}])


@pytest.mark.parametrize("value", [0, "0.00", -1, "$-0.01"])
def test_rejects_non_positive_original_amount(value):
    with pytest.raises(ValueError, match="positive"):
        detectChangeOrderPriceCreep({"original_amount": value}, [])


def test_rejects_contract_mapping_without_amount():
    with pytest.raises(ValueError, match="original amount"):
        detectChangeOrderPriceCreep({"contract_id": "C-1"}, [{"amount": "1"}])


def test_rejects_conflicting_contract_amount_fields():
    for contract in (
        {"original_amount": "1000", "award_amount": "1000.01"},
        {"contract_amount": "5", "amount": "6"},
    ):
        with pytest.raises(ValueError, match="conflicts"):
            detectChangeOrderPriceCreep(contract, [{"amount": "1"}])


def test_rejects_non_string_contract_keys_and_bad_metadata():
    with pytest.raises(TypeError, match="keys"):
        detectChangeOrderPriceCreep({1: "100"}, [])
    with pytest.raises(TypeError, match="contract_id"):
        detectChangeOrderPriceCreep(_contract(contract_id=True), [])
    with pytest.raises(TypeError, match="contract_id"):
        detectChangeOrderPriceCreep(_contract(contract_id=1.5), [])
    with pytest.raises(ValueError, match="contract_id"):
        detectChangeOrderPriceCreep(_contract(contract_id="  "), [])
    with pytest.raises(ValueError, match="contract_id"):
        detectChangeOrderPriceCreep(_contract(contract_id="C\x001"), [])
    with pytest.raises(TypeError, match="title"):
        detectChangeOrderPriceCreep(_contract(title=5), [])
    with pytest.raises(TypeError, match="description"):
        detectChangeOrderPriceCreep({"original_amount": "5", "description": ["x"]}, [])
    assert detectChangeOrderPriceCreep(_contract(title="   "), [{"amount": "200000"}])[0].contract_title is None


@pytest.mark.parametrize("field", ["original_amount", "amount"])
def test_rejects_null_contract_amount(field):
    with pytest.raises(ValueError, match=field):
        detectChangeOrderPriceCreep({field: None}, [])


@pytest.mark.parametrize(
    "orders",
    [{"change_order_id": "CO-1", "amount": "1"}, "orders", b"orders", 5, None],
)
def test_rejects_non_iterable_or_non_collection_orders(orders):
    with pytest.raises(TypeError, match="orders must be"):
        detectChangeOrderPriceCreep("100", orders)


@pytest.mark.parametrize(
    "orders",
    [[["CO-1", "10"]], ["CO-1"], [None], [(("id", "CO-1"), ("amount", "1"))]],
)
def test_rejects_non_mapping_order_entries(orders):
    with pytest.raises(TypeError, match=r"orders\[0\] must be a mapping"):
        detectChangeOrderPriceCreep("100", orders)


def test_error_names_the_offending_order_index():
    orders = [{"amount": "1"}, {"amount": "2"}, {"amount": ["3"]}]
    with pytest.raises(TypeError, match=r"orders\[2\]\.amount"):
        detectChangeOrderPriceCreep("100", orders)


def test_rejects_non_string_order_keys():
    with pytest.raises(TypeError, match="keys"):
        detectChangeOrderPriceCreep("100", [{1: "10"}])


@pytest.mark.parametrize("value", [1.5, True, False, ["10"], {"amount": "1"}, b"10"])
def test_rejects_unsupported_order_amount_types(value):
    with pytest.raises(TypeError, match="amount"):
        detectChangeOrderPriceCreep("100", [{"amount": value}])


@pytest.mark.parametrize("value", ["abc", "", "  ", "nan", "Infinity", "-Infinity", "(abc)", "1e999999999999999999999"])
def test_rejects_invalid_order_amount_values(value):
    with pytest.raises(ValueError, match="amount"):
        detectChangeOrderPriceCreep("100", [{"amount": value}])


@pytest.mark.parametrize("orders", [[{"change_order_id": "CO-1"}], [{"change_order_id": "CO-1", "amount": None}]])
def test_rejects_order_without_amount(orders):
    with pytest.raises(ValueError, match="amount"):
        detectChangeOrderPriceCreep("100", orders)


@pytest.mark.parametrize("value", [True, 1.5, ["CO-1"], object()])
def test_rejects_bad_change_order_ids(value):
    with pytest.raises(TypeError, match="change_order_id"):
        detectChangeOrderPriceCreep("100", [{"change_order_id": value, "amount": "1"}])


@pytest.mark.parametrize("value", ["", "  ", "CO\n1", "CO\x001"])
def test_rejects_blank_or_control_character_ids(value):
    with pytest.raises(ValueError, match="change_order_id"):
        detectChangeOrderPriceCreep("100", [{"change_order_id": value, "amount": "1"}])


def test_integer_and_aliased_ids_are_accepted_and_duplicates_rejected():
    orders = [
        {"change_order_id": 7, "amount": "1"},
        {"order_id": " 8 ", "amount": "1"},
        {"id": "CO-9", "amount": "1"},
    ]
    assert detectChangeOrderPriceCreep("100", orders) == ()
    findings = detectChangeOrderPriceCreep("100", [{"change_order_id": 7, "amount": "50"}])
    assert findings[0].change_order_id == "7"
    with pytest.raises(ValueError, match="duplicate"):
        detectChangeOrderPriceCreep("100", [{"change_order_id": "7", "amount": "1"}, {"id": 7, "amount": "1"}])


def test_repeated_anonymous_orders_are_allowed():
    orders = [{"amount": "1"}, {"amount": "2"}, {"amount": "1"}]
    findings = detectChangeOrderPriceCreep("10", orders)
    assert [(f.order_number, f.change_order_id) for f in findings] == [
        (2, None),
        (3, None),
    ]


@pytest.mark.parametrize("value", [True, 1.5, "1", ["1"]])
def test_rejects_non_integer_positions(value):
    with pytest.raises(TypeError, match="order_number"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "order_number": value}])


@pytest.mark.parametrize("value", [0, -1])
def test_rejects_out_of_range_positions(value):
    with pytest.raises(ValueError, match="order_number"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "order_number": value}])


def test_sequence_alias_is_validated_with_its_name():
    with pytest.raises(TypeError, match="sequence"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "sequence": "1"}])
    with pytest.raises(ValueError, match="sequence"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "sequence": 0}])


@pytest.mark.parametrize(
    "positions",
    [[1, 1], [2, 2], [1, 3], [2, 3], [1, 2, 4]],
)
def test_rejects_positions_that_are_not_a_permutation(positions):
    orders = [{"order_number": position, "amount": "1"} for position in positions]
    with pytest.raises(ValueError, match="permutation"):
        detectChangeOrderPriceCreep("100", orders)


def test_permutation_validation_message():
    orders = [{"order_number": 1, "amount": "1"}, {"order_number": 3, "amount": "1"}]
    with pytest.raises(ValueError, match=r"permutation of 1\.\.2"):
        detectChangeOrderPriceCreep("100", orders)


def test_contract_mapping_rejects_nested_amount_mappings():
    with pytest.raises(TypeError, match=r"contract\.amount"):
        detectChangeOrderPriceCreep({"amount": {"value": "100"}}, [])
    with pytest.raises(TypeError, match=r"contract\.original_amount"):
        detectChangeOrderPriceCreep({"original_amount": {"value": "100"}}, [])


@pytest.mark.parametrize("value", [datetime(2026, 1, 1, 12, 0), 20260101, True, 1.5])
def test_rejects_bad_effective_dates(value):
    with pytest.raises(TypeError, match="effective_date"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "effective_date": value}])


@pytest.mark.parametrize("value", ["2026-13-01", "01/02/2026", "", "not-a-date"])
def test_rejects_malformed_effective_date_strings(value):
    with pytest.raises(ValueError, match="effective_date"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "effective_date": value}])


def test_date_alias_is_validated_with_its_name():
    with pytest.raises(ValueError, match="date"):
        detectChangeOrderPriceCreep("100", [{"amount": "1", "date": "yesterday"}])


@pytest.mark.parametrize("value", [-1, "-0.01", "(1)", Decimal("-0.0001")])
def test_rejects_negative_threshold(value):
    with pytest.raises(ValueError, match="threshold"):
        detectChangeOrderPriceCreep("100", [{"amount": "1"}], value)


@pytest.mark.parametrize("value", [1.5, True, None, ["10"], "abc", "NaN", "Infinity"])
def test_rejects_bad_threshold_values(value):
    with pytest.raises((TypeError, ValueError), match="threshold"):
        detectChangeOrderPriceCreep("100", [{"amount": "1"}], value)


def test_empty_order_sequence_returns_empty_tuple():
    assert detectChangeOrderPriceCreep("100", []) == ()
    assert detectChangeOrderPriceCreep(_contract(), ()) == ()


def test_module_exports_are_locked():
    import subnet_contracts.sunlight.change_order_price_creep_detector as module

    assert module.__all__ == [
        "DEFAULT_THRESHOLD_PCT",
        "PriceCreepFinding",
        "detectChangeOrderPriceCreep",
    ]
    assert module.PriceCreepFinding is PriceCreepFinding
    assert module.detectChangeOrderPriceCreep is detectChangeOrderPriceCreep
    assert module.DEFAULT_THRESHOLD_PCT is DEFAULT_THRESHOLD_PCT


def test_camel_case_entry_point_is_implemented_in_camel_case_module():
    assert detectChangeOrderPriceCreep.__module__ == (
        "subnet_contracts.sunlight.change_order_price_creep_detector"
    )


def test_detector_uses_only_the_standard_library():
    import ast
    import sys

    source = Path(detectChangeOrderPriceCreep.__code__.co_filename).resolve()
    tree = ast.parse(source.read_text())
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    assert modules <= set(sys.stdlib_module_names) | {"__future__"}
