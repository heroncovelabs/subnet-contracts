"""Deterministic tests for the credit balance runway guard."""

import copy
from decimal import Decimal

import pytest

from subnet_contracts.credit_balance_runway_guard import RunwayError, check_runway


def w(wave_id, quote):
    return {"wave_id": wave_id, "quote": quote}


def test_ok_when_plenty_of_credit():
    r = check_runway("100", [w("a", "10"), w("b", "20.50")])
    assert r["status"] == "ok"
    assert r["total"] == "30.50"
    assert r["remaining"] == "69.50"
    assert r["shortfall"] == "0"
    assert r["affordable"] == ["a", "b"]
    assert r["blocked"] == []
    assert r["warnings"] == []


def test_exact_balance_is_affordable_and_low():
    r = check_runway(10, [w("a", 4), w("b", 6)])
    assert r["status"] == "low"
    assert r["blocked"] == []
    assert r["remaining"] == "0"


def test_insufficient_blocks_from_first_overflow():
    r = check_runway("10", [w("a", "6"), w("b", "6"), w("c", "0")])
    assert r["status"] == "insufficient"
    assert r["affordable"] == ["a"]
    assert r["blocked"] == ["b", "c"]
    assert r["shortfall"] == "2"
    assert r["remaining"] == "0"
    assert "first wave over budget: b" in r["warnings"][0]


def test_low_balance_ratio_custom():
    assert check_runway(100, [w("a", 50)], low_balance_ratio="0.5")["status"] == "ok"
    assert check_runway(100, [w("a", 51)], low_balance_ratio="0.5")["status"] == "low"


def test_empty_waves_ok():
    r = check_runway(0, [])
    assert r["status"] == "ok"
    assert r["total"] == "0"


def test_zero_balance_with_quote():
    r = check_runway(0, [w("a", "0.01")])
    assert r["status"] == "insufficient"
    assert r["blocked"] == ["a"]


def test_gamma_currency_and_case():
    r = check_runway("5", [w("a", "9")], currency="gamma")
    assert r["currency"] == "GAMMA"
    assert "GAMMA" in r["warnings"][0]


def test_pair_waves_and_decimal_input():
    r = check_runway(Decimal("1.10"), [("a", Decimal("0.1")), ("b", "1.0")])
    assert r["status"] == "low"
    assert r["total"] == "1.1"


def test_exact_decimal_arithmetic():
    r = check_runway("0.3", [w("a", "0.1"), w("b", "0.2")])
    assert r["blocked"] == []


def test_inputs_not_mutated_and_deterministic():
    waves = [w("a", "1"), w("b", "2")]
    before = copy.deepcopy(waves)
    assert check_runway("2", waves) == check_runway("2", waves)
    assert waves == before


@pytest.mark.parametrize("bad", [1.5, True, None, "abc", "-1", "NaN", "Infinity", [1]])
def test_invalid_balance(bad):
    with pytest.raises(RunwayError):
        check_runway(bad, [])


@pytest.mark.parametrize("bad", [1.5, False, None, "x", -1, "Infinity"])
def test_invalid_quote(bad):
    with pytest.raises(RunwayError):
        check_runway(10, [w("a", bad)])


def test_invalid_waves():
    for bad in ("abc", None, 5):
        with pytest.raises(RunwayError):
            check_runway(10, bad)
    with pytest.raises(RunwayError):
        check_runway(10, [{"wave_id": "a"}])
    with pytest.raises(RunwayError):
        check_runway(10, [{"wave_id": "", "quote": 1}])
    with pytest.raises(RunwayError):
        check_runway(10, [5])
    with pytest.raises(RunwayError):
        check_runway(10, [w("a", 1), w("a", 1)])


def test_invalid_currency_and_ratio():
    with pytest.raises(RunwayError):
        check_runway(10, [], currency="EUR")
    with pytest.raises(RunwayError):
        check_runway(10, [], currency=None)
    with pytest.raises(RunwayError):
        check_runway(10, [], low_balance_ratio="1.5")
