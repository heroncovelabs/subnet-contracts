from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.budget_variance_explainer import (
    BudgetVariance,
    explain_budget_variances,
)


def _line(name="Roads", kind="expenditure", adopted="1000", actual="1200", **extra):
    return {"name": name, "kind": kind, "adopted": adopted, "actual": actual, **extra}


@pytest.mark.parametrize(
    "kind, actual, direction",
    [
        ("expenditure", "1200", "unfavorable"),
        ("expenditure", "800", "favorable"),
        ("revenue", "1200", "favorable"),
        ("revenue", "800", "unfavorable"),
        ("revenue", "1000", "on budget"),
    ],
)
def test_direction_depends_on_kind(kind, actual, direction):
    assert BudgetVariance("Line", kind, "1000", actual).direction == direction


def test_full_text():
    text = explain_budget_variances(
        [_line(adopted="250000", actual="281500", notes=["Culvert repairs", "Salt"])],
        materiality=1000,
    )
    assert text == (
        "Budget variance explanation\n"
        "Materiality cutoff: $1,000.00\n"
        "Lines reviewed: 1; material: 1 (0 favorable, 1 unfavorable); "
        "not material or on budget: 0\n"
        "\n"
        "Roads (expenditure): unfavorable\n"
        "  Adopted $250,000.00; actual $281,500.00.\n"
        "  Variance +$31,500.00 (+12.60%), over the adopted amount.\n"
        "  Drivers: Culvert repairs | Salt\n"
    )


def test_cutoff_is_inclusive_and_order_is_independent_of_input():
    lines = [
        _line("B", actual="1100"),
        _line("Small", actual="1099.99"),
        _line("Big", actual="500"),
        _line("A", actual="1100"),
    ]
    text = explain_budget_variances(lines, materiality="100")
    assert text == explain_budget_variances(lines[::-1], materiality=Decimal("100.00"))
    assert "Small" not in text
    assert text.index("Big (") < text.index("A (") < text.index("B (")
    assert "-$500.00 (-50.00%), under the adopted amount." in text


def test_zero_adopted_missing_notes_and_no_material_lines():
    text = explain_budget_variances([_line(adopted=0, actual=50)], materiality=0)
    assert "percent not defined for a zero adopted amount" in text
    assert "Drivers: no line notes provided" in text
    on_budget = explain_budget_variances([_line(actual="1000")], materiality=0)
    assert on_budget.endswith("\nNo material variances.\n")
    assert explain_budget_variances([], materiality=0).endswith("No material variances.\n")


def test_percent_rounding_and_caller_context():
    line = BudgetVariance("Fees", "revenue", "3", "4")
    with localcontext() as context:
        context.prec = 2
        assert line.percent_variance == Decimal("33.33")
        assert BudgetVariance("X", "revenue", "1234567.89", "1").dollar_variance == Decimal(
            "-1234566.89"
        )
    tiny = explain_budget_variances([_line(adopted="1000000", actual="1000001")], materiality=0)
    assert "(+<0.01%)" in tiny


def test_notes_are_single_line_and_deduplicated():
    line = BudgetVariance("Roads", "expenditure", 1, 2, ["a\nb\x00", " ", "a b"])
    assert line.notes == ("a b",)


@pytest.mark.parametrize(
    "lines, materiality, error",
    [
        ([_line(adopted=1.5)], 0, TypeError),
        ([_line(actual=True)], 0, TypeError),
        ([_line(actual="NaN")], 0, ValueError),
        ([_line(actual="1.005")], 0, ValueError),
        ([_line(actual="1e30")], 0, ValueError),
        ([_line(kind="other")], 0, ValueError),
        ([_line(name=" ")], 0, ValueError),
        ([{"name": "Roads"}], 0, ValueError),
        ([_line(), _line()], 0, ValueError),
        ([], -1, ValueError),
        ([], 0.5, TypeError),
        ("lines", 0, TypeError),
    ],
)
def test_invalid_input(lines, materiality, error):
    with pytest.raises(error):
        explain_budget_variances(lines, materiality=materiality)
