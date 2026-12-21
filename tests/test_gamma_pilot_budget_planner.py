"""Deterministic tests for the Gamma pilot budget planner."""

from decimal import Decimal

import pytest

from subnet_contracts.gamma_pilot_budget_planner import plan_pilot_budget

EQUAL = {"small": 1, "medium": 1, "large": 1}


def _alloc(result):
    return {t: result["tiers"][t]["allocation_usd"] for t in result["tiers"]}


def test_default_split():
    r = plan_pilot_budget("1000.00")
    assert _alloc(r) == {
        "small": Decimal("200.00"),
        "medium": Decimal("300.00"),
        "large": Decimal("500.00"),
    }
    assert r["allocated_usd"] == r["total_budget_usd"] == Decimal("1000.00")


def test_int_and_decimal_inputs_agree():
    assert plan_pilot_budget(10) == plan_pilot_budget(Decimal("10.00")) == plan_pilot_budget("10")


def test_remainder_cents_distributed_exactly():
    r = plan_pilot_budget("0.01")
    assert _alloc(r)["large"] == Decimal("0.01")
    r = plan_pilot_budget("1.00", weights=EQUAL)
    assert _alloc(r) == {
        "small": Decimal("0.34"),  # tie goes to the earliest tier
        "medium": Decimal("0.33"),
        "large": Decimal("0.33"),
    }


def test_zero_budget():
    r = plan_pilot_budget(0)
    assert all(v == Decimal("0.00") for v in _alloc(r).values())


def test_zero_weight_tier_gets_nothing():
    r = plan_pilot_budget("100", weights={"small": 0, "medium": 1, "large": 1})
    assert _alloc(r)["small"] == Decimal("0.00")
    assert _alloc(r)["medium"] == Decimal("50.00")


def test_batch_split_is_exact():
    r = plan_pilot_budget("100", batch_counts={"small": 3, "medium": 1, "large": 2})
    small = r["tiers"]["small"]
    assert small["batch_count"] == 3
    assert small["batch_allocations_usd"] == [Decimal("6.67"), Decimal("6.67"), Decimal("6.66")]
    assert sum(small["batch_allocations_usd"]) == small["allocation_usd"]
    assert r["tiers"]["large"]["batch_allocations_usd"] == [Decimal("25.00")] * 2


def test_deterministic():
    assert plan_pilot_budget("123.45") == plan_pilot_budget("123.45")


def test_total_always_preserved():
    weights = {"small": 7, "medium": 11, "large": 13}
    for cents in range(200):
        r = plan_pilot_budget(Decimal(cents) / 100, weights=weights)
        assert sum(_alloc(r).values()) == Decimal(cents) / 100


@pytest.mark.parametrize("bad", [1.5, True, None, [1]])
def test_budget_type_rejected(bad):
    with pytest.raises(TypeError):
        plan_pilot_budget(bad)


@pytest.mark.parametrize("bad", ["-1", "abc", "NaN", "Infinity", "1.005"])
def test_budget_value_rejected(bad):
    with pytest.raises(ValueError):
        plan_pilot_budget(bad)


def test_weights_validation():
    with pytest.raises(ValueError):
        plan_pilot_budget(1, weights={"small": 0, "medium": 0, "large": 0})
    with pytest.raises(ValueError):
        plan_pilot_budget(1, weights={"small": 1, "medium": 1})
    with pytest.raises(ValueError):
        plan_pilot_budget(1, weights={**EQUAL, "huge": 1})
    with pytest.raises(ValueError):
        plan_pilot_budget(1, weights={"small": -1, "medium": 1, "large": 1})
    with pytest.raises(TypeError):
        plan_pilot_budget(1, weights={"small": 1.5, "medium": 1, "large": 1})
    with pytest.raises(TypeError):
        plan_pilot_budget(1, weights=[1, 2, 3])


def test_batch_counts_validation():
    with pytest.raises(ValueError):
        plan_pilot_budget(1, batch_counts={"small": 0, "medium": 1, "large": 1})
    with pytest.raises(TypeError):
        plan_pilot_budget(1, batch_counts={"small": True, "medium": 1, "large": 1})
