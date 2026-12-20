"""Deterministic tests for procurement vendor concentration analysis."""

from __future__ import annotations

from decimal import Decimal

import pytest

from subnet_contracts.procurement_vendor_concentration import Award, analyze_concentration


def _two(top, rest):
    return [Award("A", "x", top, None), Award("B", "x", rest, None)]


def test_share_math_and_total():
    r = analyze_concentration(
        [Award("A", "x", 1, None), Award("A", "y", 1, None), Award("B", "x", 1, None)]
    )
    assert r.total_gamma == Decimal(3)
    assert r.top_vendor == "A"
    assert r.top_share_pct == 66.67
    assert r.concentration == "high"


@pytest.mark.parametrize(
    "top,rest,level,pct",
    [
        (2499, 7501, "low", 24.99),
        (2500, 7500, "moderate", 25.0),
        (4999, 5001, "moderate", 49.99),
        (5000, 5000, "high", 50.0),
    ],
)
def test_boundaries(top, rest, level, pct):
    # Second vendor split so it never exceeds the top vendor.
    awards = [Award("A", "x", top, None)]
    remaining = rest
    n = 0
    while remaining > 0:
        part = min(remaining, top - 1 if top > 1 else 1)
        if top == rest:
            part = min(remaining, top)
        awards.append(Award(f"V{n}", "x", part, None))
        remaining -= part
        n += 1
    r = analyze_concentration(awards)
    assert r.top_vendor == "A"
    assert r.top_share_pct == pct
    assert r.concentration == level


def test_rounding_does_not_promote_level():
    r = analyze_concentration(_two(Decimal("49.999"), Decimal("50.001")))
    assert r.top_vendor == "B"
    r = analyze_concentration(
        [Award("A", "x", Decimal("24.999"), None)]
        + [Award(f"V{i}", "x", Decimal("24.99"), None) for i in range(3)]
        + [Award("W", "x", Decimal("0.031"), None)]
    )
    assert r.top_share_pct == 25.0
    assert r.concentration == "low"


def test_renewal_chains():
    awards = [
        Award("A", "x", 1, None, "a1"),
        Award("A", "x", 1, "a1", "a2"),
        Award("B", "x", 1, "a2", "a3"),
        Award("B", "x", 1, "", "a4"),
        Award("B", "x", 1, "a5", "a5"),
    ]
    assert analyze_concentration(awards).renewal_chains == 2


def test_zero_total_and_empty():
    for awards in ([], [Award("A", "x", 0, None)]):
        r = analyze_concentration(awards)
        assert r.total_gamma == 0
        assert r.top_vendor is None
        assert r.top_share_pct == 0.0
        assert r.concentration == "low"


def test_tie_is_deterministic_and_input_untouched():
    awards = [Award("B", "x", 5, None), Award("A", "x", 5, None)]
    assert analyze_concentration(awards).top_vendor == "A"
    assert [a.vendor_id for a in awards] == ["B", "A"]


def test_errors():
    with pytest.raises(ValueError):
        analyze_concentration([Award("A", "x", -1, None)])
    with pytest.raises(TypeError):
        analyze_concentration([Award("A", "x", "5", None)])
    with pytest.raises(TypeError):
        analyze_concentration([Award("A", "x", True, None)])
    with pytest.raises(ValueError):
        analyze_concentration([Award("A", "x", float("nan"), None)])
    with pytest.raises(ValueError):
        analyze_concentration([Award("", "x", 1, None)])
    with pytest.raises(TypeError):
        analyze_concentration([("A", "x", 1, None)])
