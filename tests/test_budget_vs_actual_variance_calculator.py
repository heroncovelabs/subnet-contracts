from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.budget_vs_actual_variance_calculator import (
    BAND_MINOR,
    BAND_MODERATE,
    BAND_ON_BUDGET,
    BAND_SEVERE,
    BAND_SIGNIFICANT,
    BAND_UNBUDGETED,
    VARIANCE_BANDS,
    BudgetVarianceRecord,
    calculateBudgetActualVariance,
)


def _one(budget, actual, line_item="L1"):
    (record,) = calculateBudgetActualVariance(
        [{"line_item": line_item, "budget": budget, "actual": actual}]
    )
    return record


def test_happy_path_reports_amounts_percent_and_band_in_input_order():
    records = calculateBudgetActualVariance(
        [
            {"line_item": "parks", "budget": "1,000.00", "actual": "1,120.50"},
            {"line_item": "roads", "budget": 2000, "actual": 1900},
            {"line_item": "library", "budget": Decimal("500"), "actual": "500"},
        ]
    )
    assert isinstance(records, tuple)
    assert [r.line_item for r in records] == ["parks", "roads", "library"]
    parks, roads, library = records
    assert parks == BudgetVarianceRecord(
        line_item="parks",
        budget=Decimal("1000.00"),
        actual=Decimal("1120.50"),
        variance=Decimal("120.50"),
        variance_pct=Decimal("12.05"),
        band=BAND_SIGNIFICANT,
    )
    assert parks.over_budget and not parks.under_budget
    assert roads.variance == Decimal(-100)
    assert roads.variance_pct == Decimal("-5.00")
    assert roads.band == BAND_MINOR
    assert roads.under_budget and not roads.over_budget
    assert library.variance == 0
    assert library.variance_pct == Decimal("0.00")
    assert library.band == BAND_ON_BUDGET


@pytest.mark.parametrize(
    ("actual", "band"),
    [
        ("100", BAND_ON_BUDGET),
        ("100.01", BAND_MINOR),
        ("105", BAND_MINOR),
        ("105.01", BAND_MODERATE),
        ("110", BAND_MODERATE),
        ("110.01", BAND_SIGNIFICANT),
        ("125", BAND_SIGNIFICANT),
        ("125.01", BAND_SEVERE),
        ("74.99", BAND_SEVERE),
        ("75", BAND_SIGNIFICANT),
        ("0", BAND_SEVERE),
    ],
)
def test_band_boundaries_are_inclusive_and_symmetric(actual, band):
    assert _one("100", actual).band == band


def test_percent_rounds_half_up_to_two_places():
    assert _one("3", "4").variance_pct == Decimal("33.33")
    assert _one("3", "5").variance_pct == Decimal("66.67")
    assert _one("200000", "200001").variance_pct == Decimal("0.00")
    assert _one("80000", "80001").variance_pct == Decimal("0.00")
    assert _one("8000", "8001").variance_pct == Decimal("0.01")


def test_tiny_negative_variance_reports_unsigned_zero_percent():
    record = _one("1000000", "999999.99")
    assert record.variance == Decimal("-0.01")
    assert str(record.variance_pct) == "0.00"
    assert record.band == BAND_MINOR


def test_zero_budget():
    unbudgeted = _one(0, "250")
    assert unbudgeted.variance == Decimal(250)
    assert unbudgeted.variance_pct is None
    assert unbudgeted.band == BAND_UNBUDGETED
    both_zero = _one("0.00", "-0")
    assert both_zero.variance_pct is None
    assert both_zero.band == BAND_ON_BUDGET
    assert str(both_zero.actual) == "0"


def test_aliases_and_integer_identifiers_are_accepted():
    (record,) = calculateBudgetActualVariance(
        [{"id": 42, "budgeted": " $1,000 ", "spent": "900", "note": "ignored"}]
    )
    assert record.line_item == "42"
    assert record.budget == Decimal(1000)
    assert record.variance == Decimal(-100)
    assert record.band == BAND_MODERATE


def test_empty_input_and_generators():
    assert calculateBudgetActualVariance([]) == ()
    gen = ({"code": f"C{i}", "budget": 10, "actual": 10 + i} for i in range(2))
    assert [r.band for r in calculateBudgetActualVariance(gen)] == [
        BAND_ON_BUDGET,
        BAND_MODERATE,
    ]


def test_results_are_deterministic_and_inputs_not_mutated():
    items = [{"line_item": "a", "budget": "7", "actual": "9"}]
    snapshot = [dict(item) for item in items]
    first = calculateBudgetActualVariance(items)
    with localcontext() as ctx:
        ctx.prec = 3
        second = calculateBudgetActualVariance(items)
    assert first == second
    assert first[0].variance_pct == Decimal("28.57")
    assert items == snapshot


def test_large_amounts_are_exact():
    record = _one("123456789012345678901234567890.01", "123456789012345678901234567891.02")
    assert record.variance == Decimal("1.01")


def test_huge_percentage_is_quantized_without_error():
    record = _one("0.01", "1e30")
    assert record.variance_pct == Decimal("1e34")
    assert record.variance_pct.as_tuple().exponent == -2
    assert record.band == BAND_SEVERE


def test_to_dict_and_band_constants():
    assert _one("10", "11").to_dict() == {
        "line_item": "L1",
        "budget": Decimal(10),
        "actual": Decimal(11),
        "variance": Decimal(1),
        "variance_pct": Decimal("10.00"),
        "band": BAND_MODERATE,
    }
    assert len(set(VARIANCE_BANDS)) == 6


@pytest.mark.parametrize("bad", ["items", b"items", {"line_item": "a"}, 5, None])
def test_rejects_non_iterable_containers(bad):
    with pytest.raises(TypeError):
        calculateBudgetActualVariance(bad)


def test_rejects_non_mapping_item():
    with pytest.raises(TypeError, match=r"lineItems\[0\]"):
        calculateBudgetActualVariance([("a", 1, 2)])


@pytest.mark.parametrize(
    ("item", "error"),
    [
        ({"budget": 1, "actual": 1}, ValueError),
        ({"line_item": "a", "actual": 1}, ValueError),
        ({"line_item": "a", "budget": 1}, ValueError),
        ({"line_item": "  ", "budget": 1, "actual": 1}, ValueError),
        ({"line_item": True, "budget": 1, "actual": 1}, TypeError),
        ({"line_item": "a", "budget": 1.5, "actual": 1}, TypeError),
        ({"line_item": "a", "budget": True, "actual": 1}, TypeError),
        ({"line_item": "a", "budget": None, "actual": 1}, TypeError),
        ({"line_item": "a", "budget": "", "actual": 1}, ValueError),
        ({"line_item": "a", "budget": "abc", "actual": 1}, ValueError),
        ({"line_item": "a", "budget": "NaN", "actual": 1}, ValueError),
        ({"line_item": "a", "budget": Decimal("Infinity"), "actual": 1}, ValueError),
        ({"line_item": "a", "budget": 1, "actual": "-5"}, ValueError),
    ],
)
def test_rejects_malformed_line_items(item, error):
    with pytest.raises(error):
        calculateBudgetActualVariance([item])


def test_rejects_duplicate_line_items():
    with pytest.raises(ValueError, match="duplicate line_item 'a'"):
        calculateBudgetActualVariance(
            [
                {"line_item": "a", "budget": 1, "actual": 1},
                {"line_item": " a ", "budget": 2, "actual": 2},
            ]
        )
