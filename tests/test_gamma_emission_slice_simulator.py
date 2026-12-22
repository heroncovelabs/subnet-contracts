import decimal
from decimal import Decimal

import pytest

from subnet_contracts.gamma_emission_slice_simulator import (
    EmissionSliceProjection,
    render_projection_summary,
    simulate_emission_slice,
    sweep_emission_slices,
)

BASE = {"daily_emission_tokens": "7200", "token_price_usd": "3.25", "graded_task_price_usd": "7"}


def test_basic_projection():
    result = simulate_emission_slice("0.5", **BASE)
    assert result == EmissionSliceProjection(
        emission_percent=Decimal("0.5"),
        days_per_month=30,
        monthly_slice_tokens=Decimal("1080.000000000"),
        monthly_slice_usd=Decimal("3510.00"),
        graded_task_price_usd=Decimal("7"),
        funded_public_repo_graded_tasks=501,
    )


def test_large_slice_exact_task_count():
    result = simulate_emission_slice(18, 7200, 400, "2.50")
    assert result.monthly_slice_tokens == Decimal("38880")
    assert result.monthly_slice_usd == Decimal("15552000")
    assert result.funded_public_repo_graded_tasks == 6220800


def test_zero_percent_funds_nothing():
    result = simulate_emission_slice(0, **BASE)
    assert result.monthly_slice_usd == Decimal("0")
    assert result.funded_public_repo_graded_tasks == 0


def test_full_emission_and_custom_month_length():
    result = simulate_emission_slice(100, "10", "2", "3", days_per_month=31)
    assert result.monthly_slice_tokens == Decimal("310")
    assert result.monthly_slice_usd == Decimal("620")
    assert result.funded_public_repo_graded_tasks == 206


def test_task_count_floors_and_figures_round_down():
    result = simulate_emission_slice("33.333333333333", "1", "0.333", "1", days_per_month=1)
    assert result.monthly_slice_tokens == Decimal("0.333333333")
    assert result.monthly_slice_usd == Decimal("0.11")
    assert result.funded_public_repo_graded_tasks == 0


def test_exact_boundary_is_funded():
    result = simulate_emission_slice("1", "100", "1", "30", days_per_month=30)
    assert result.monthly_slice_usd == Decimal("30")
    assert result.funded_public_repo_graded_tasks == 1


def test_scales_monotonically_with_percent():
    counts = [simulate_emission_slice(p, **BASE).funded_public_repo_graded_tasks for p in range(0, 101, 10)]
    assert counts == sorted(counts)
    assert counts[0] == 0 and counts[-1] > 0


def test_deterministic_and_independent_of_caller_context():
    first = simulate_emission_slice("12.5", **BASE)
    with decimal.localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = decimal.ROUND_UP
        second = simulate_emission_slice("12.5", **BASE)
    assert first == second
    assert first.to_dict() == second.to_dict()


def test_string_inputs_are_stripped():
    assert simulate_emission_slice(" 0.5 ", **BASE) == simulate_emission_slice("0.5", **BASE)


def test_to_dict_is_json_friendly():
    assert simulate_emission_slice("0.5", **BASE).to_dict() == {
        "emission_percent": "0.5",
        "days_per_month": 30,
        "monthly_slice_tokens": "1080.000000000",
        "monthly_slice_usd": "3510.00",
        "graded_task_price_usd": "7",
        "funded_public_repo_graded_tasks": 501,
    }


@pytest.mark.parametrize("percent", ["-0.01", "100.01", -1, 101])
def test_rejects_out_of_range_percent(percent):
    with pytest.raises(ValueError, match="emission_percent"):
        simulate_emission_slice(percent, **BASE)


@pytest.mark.parametrize("field", ["daily_emission_tokens", "token_price_usd", "graded_task_price_usd"])
@pytest.mark.parametrize("value", [0, "-1", Decimal("-0.5")])
def test_rejects_non_positive_inputs(field, value):
    kwargs = dict(BASE, **{field: value})
    with pytest.raises(ValueError, match=field):
        simulate_emission_slice(10, **kwargs)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", Decimal("NaN"), "abc", ""])
def test_rejects_non_finite_or_malformed_numbers(value):
    with pytest.raises(ValueError, match="emission_percent"):
        simulate_emission_slice(value, **BASE)


@pytest.mark.parametrize("value", [True, 1.5, None, [1]])
def test_rejects_non_numeric_types(value):
    with pytest.raises(TypeError, match="token_price_usd"):
        simulate_emission_slice(10, "7200", value, "7")


@pytest.mark.parametrize("days", [0, 32, -5])
def test_rejects_out_of_range_days(days):
    with pytest.raises(ValueError, match="days_per_month"):
        simulate_emission_slice(10, **BASE, days_per_month=days)


@pytest.mark.parametrize("days", [True, 30.0, "30"])
def test_rejects_non_int_days(days):
    with pytest.raises(TypeError, match="days_per_month"):
        simulate_emission_slice(10, **BASE, days_per_month=days)


def test_sweep_sorts_by_percent():
    results = sweep_emission_slices(["20", 5, Decimal("10")], **BASE)
    assert [r.emission_percent for r in results] == [Decimal("5"), Decimal("10"), Decimal("20")]
    assert results[1] == simulate_emission_slice(10, **BASE)


def test_sweep_rejects_empty_and_duplicates():
    with pytest.raises(ValueError, match="empty"):
        sweep_emission_slices([], **BASE)
    with pytest.raises(ValueError, match="duplicate"):
        sweep_emission_slices(["10", "10.0"], **BASE)


def test_summary_text():
    summary = render_projection_summary(sweep_emission_slices(["0.5", "1"], **BASE))
    assert summary == (
        "Subnet Gamma emission-slice projection (public repo Graded tasks per month)\n"
        "- 0.5% of emission over 30 days: 3510.00 USD funds 501 public repo Graded tasks at 7 USD each\n"
        "- 1% of emission over 30 days: 7020.00 USD funds 1002 public repo Graded tasks at 7 USD each\n"
        "Private repo work is not included in this projection.\n"
        "-- The Ormas team\n"
    )


def test_summary_rejects_empty():
    with pytest.raises(ValueError, match="empty"):
        render_projection_summary([])
