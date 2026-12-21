"""Deterministic tests for the cross-partner Graded receipt rollup."""

import copy
import itertools
from decimal import Decimal

import pytest

from subnet_contracts.multi_subnet_receipt_rollup import rollup_accepted_receipts


def r(partner, passed=True, wall="1", status="accepted", **extra):
    return {"partner_id": partner, "status": status, "passed": passed,
            "wall_seconds": wall, **extra}


def test_empty():
    out = rollup_accepted_receipts([])
    assert out["partner_count"] == 0
    assert out["partners"] == {}
    assert out["overall"] == {"completed_count": 0, "passed_count": 0,
                              "pass_rate": None, "median_wall_seconds": None}


def test_basic_rollup():
    out = rollup_accepted_receipts([
        r("b", True, "10"), r("b", False, "20"), r("b", True, "30"),
        r("a", True, "4"), r("a", True, "5"),
    ])
    assert list(out["partners"]) == ["partner-01", "partner-02"]
    a, b = out["partners"]["partner-01"], out["partners"]["partner-02"]
    assert a == {"completed_count": 2, "passed_count": 2,
                 "pass_rate": Decimal("1.0000"),
                 "median_wall_seconds": Decimal("4.5")}
    assert b["pass_rate"] == Decimal("0.6667")
    assert b["median_wall_seconds"] == Decimal("20")
    assert out["overall"]["completed_count"] == 5
    assert out["overall"]["passed_count"] == 4
    assert out["overall"]["pass_rate"] == Decimal("0.8000")
    assert out["overall"]["median_wall_seconds"] == Decimal("10")


def test_non_accepted_skipped_but_partner_listed():
    out = rollup_accepted_receipts([
        r("x", status="rejected", wall=None, passed=None),
        r("y", status=" ACCEPTED ", wall=Decimal("2.50")),
    ])
    assert out["partner_count"] == 2
    assert out["partners"]["partner-01"]["completed_count"] == 0
    assert out["partners"]["partner-01"]["pass_rate"] is None
    assert out["partners"]["partner-02"]["median_wall_seconds"] == Decimal("2.50")


def test_raw_ids_and_extras_not_leaked():
    out = rollup_accepted_receipts([r("secret-name", note="private repo")])
    assert "secret-name" not in repr(out)
    assert "private repo" not in repr(out)


def test_order_independent():
    rows = [r("a", True, "1"), r("b", False, "2.0"), r("a", False, "2.00"),
            r("c", True, "3"), r("b", True, "5")]
    base = rollup_accepted_receipts(rows)
    for perm in itertools.permutations(rows):
        assert rollup_accepted_receipts(list(perm)) == base


def test_inputs_not_mutated_and_accepts_iterator():
    rows = [r("a"), r("b")]
    snap = copy.deepcopy(rows)
    rollup_accepted_receipts(iter(rows))
    assert rows == snap


def test_partner_id_whitespace_merged():
    out = rollup_accepted_receipts([r("a"), r(" a ")])
    assert out["partner_count"] == 1
    assert out["partners"]["partner-01"]["completed_count"] == 2


def test_label_width_grows():
    out = rollup_accepted_receipts([r(f"p{i:03d}") for i in range(100)])
    assert "partner-001" in out["partners"] and "partner-100" in out["partners"]


@pytest.mark.parametrize("bad", [None, "abc", b"x", {"a": 1}, 5])
def test_bad_container(bad):
    with pytest.raises(TypeError):
        rollup_accepted_receipts(bad)


@pytest.mark.parametrize("row,exc", [
    ("nope", TypeError),
    ({"status": "accepted", "passed": True, "wall_seconds": 1}, TypeError),
    (r(""), ValueError),
    (r(5), TypeError),
    ({"partner_id": "a", "passed": True, "wall_seconds": 1}, TypeError),
    (r("a", passed=1), TypeError),
    (r("a", passed=None), TypeError),
    (r("a", wall=None), TypeError),
    (r("a", wall=1.5), TypeError),
    (r("a", wall=True), TypeError),
    (r("a", wall="abc"), ValueError),
    (r("a", wall="-1"), ValueError),
    (r("a", wall="NaN"), ValueError),
    (r("a", wall="Infinity"), ValueError),
])
def test_invalid_receipts(row, exc):
    with pytest.raises(exc):
        rollup_accepted_receipts([row])
