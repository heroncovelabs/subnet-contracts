from decimal import Decimal

import pytest

from subnet_contracts.teutonic_eval_contract_builder import (
    build_eval_contract,
    contract_json,
    verify_eval_contract,
)

CMDS = ["pytest -q b", "pytest -q a"]
FLOORS = {"zeta": "0.90", "alpha": 1, "mid": Decimal("0.5"), "low": 0.25}


def test_basic_structure_and_order():
    c = build_eval_contract("sn3", CMDS, FLOORS)
    assert c["policy_version"] == "graded-v0-shadow"
    assert c["signed_by"] == "The Ormas team"
    ids = [x["id"] for x in c["criteria"]]
    assert ids == [f"C{i}" for i in range(1, 7)]
    assert [x["command"] for x in c["criteria"][:2]] == ["pytest -q a", "pytest -q b"]
    assert [x["baseline"] for x in c["criteria"][2:]] == ["alpha", "low", "mid", "zeta"]
    rates = {x["baseline"]: x["min_pass_rate"] for x in c["criteria"][2:]}
    assert rates == {"alpha": "1", "low": "0.25", "mid": "0.5", "zeta": "0.9"}


def test_deterministic_and_order_independent():
    a = build_eval_contract("sn3", CMDS, FLOORS)
    b = build_eval_contract("sn3", list(reversed(CMDS)) + ["pytest -q a "], dict(reversed(list(FLOORS.items()))))
    assert a == b
    assert contract_json(a) == contract_json(b)


def test_verify_detects_tamper():
    c = build_eval_contract("sn3", CMDS, FLOORS)
    assert verify_eval_contract(c) is True
    c["criteria"][0]["command"] = "other"
    assert verify_eval_contract(c) is False
    with pytest.raises(ValueError):
        verify_eval_contract({})
    with pytest.raises(TypeError):
        verify_eval_contract([])


def test_zero_floor():
    c = build_eval_contract("s", ["x"], {"b": "0.000"})
    assert c["criteria"][1]["min_pass_rate"] == "0"


@pytest.mark.parametrize("suite", ["", "  ", "a\nb"])
def test_bad_suite_value(suite):
    with pytest.raises(ValueError):
        build_eval_contract(suite, CMDS, FLOORS)


def test_bad_types():
    with pytest.raises(TypeError):
        build_eval_contract(1, CMDS, FLOORS)
    with pytest.raises(TypeError):
        build_eval_contract("s", "cmd", FLOORS)
    with pytest.raises(TypeError):
        build_eval_contract("s", [1], FLOORS)
    with pytest.raises(TypeError):
        build_eval_contract("s", CMDS, [("a", 1)])
    with pytest.raises(TypeError):
        build_eval_contract("s", CMDS, {"a": True})
    with pytest.raises(TypeError):
        build_eval_contract("s", CMDS, {1: 0.5})
    with pytest.raises(TypeError):
        build_eval_contract("s", CMDS, {"a": None})


def test_bad_values():
    with pytest.raises(ValueError):
        build_eval_contract("s", [], FLOORS)
    with pytest.raises(ValueError):
        build_eval_contract("s", ["  "], FLOORS)
    with pytest.raises(ValueError):
        build_eval_contract("s", ["a\nb"], FLOORS)
    with pytest.raises(ValueError):
        build_eval_contract("s", CMDS, {})
    for bad in ("abc", "1.01", -0.1, float("nan"), float("inf"), "NaN"):
        with pytest.raises(ValueError):
            build_eval_contract("s", CMDS, {"a": bad})
    with pytest.raises(ValueError):
        build_eval_contract("s", CMDS, {"a": 1, " a ": 1})
