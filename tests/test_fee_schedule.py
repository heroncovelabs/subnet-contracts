"""Deterministic tests for the exact Decimal fee breakdown."""

from decimal import Decimal

import pytest

from subnet_contracts.fee_schedule import compute_fee_breakdown

# --- happy paths ---------------------------------------------------------


def test_default_breakdown():
    result = compute_fee_breakdown(Decimal("100.00"))

    assert result == {
        "gross_usd": Decimal("100.00"),
        "platform_fee_bps": 550,
        "platform_fee_usd": Decimal("5.50"),
        "acceptance_fee_usd": Decimal("0.00"),
        "total_fee_usd": Decimal("5.50"),
        "net_usd": Decimal("94.50"),
    }


def test_acceptance_fee_is_added_to_total_fee():
    result = compute_fee_breakdown(
        "250.00", platform_fee_bps=300, acceptance_fee_usd="1.25"
    )

    assert result["platform_fee_usd"] == Decimal("7.50")
    assert result["acceptance_fee_usd"] == Decimal("1.25")
    assert result["total_fee_usd"] == Decimal("8.75")
    assert result["net_usd"] == Decimal("241.25")


@pytest.mark.parametrize("gross", [Decimal("12.34"), 12, "12.3", " 12.30 ", "12.300"])
def test_accepts_decimal_int_and_string_amounts(gross):
    result = compute_fee_breakdown(gross, platform_fee_bps=0)

    assert result["gross_usd"] == Decimal(str(gross).strip())
    assert result["net_usd"] == result["gross_usd"]


def test_all_amounts_have_two_decimal_places():
    result = compute_fee_breakdown(7, acceptance_fee_usd=1)

    for key in ("gross_usd", "platform_fee_usd", "acceptance_fee_usd", "total_fee_usd", "net_usd"):
        assert result[key].as_tuple().exponent == -2, key
    assert str(result["gross_usd"]) == "7.00"
    assert str(result["platform_fee_usd"]) == "0.38"  # 0.385 ties to even
    assert str(result["net_usd"]) == "5.62"


# --- rounding --------------------------------------------------------------


@pytest.mark.parametrize(
    ("gross", "bps", "expected_fee"),
    [
        ("0.10", 500, "0.00"),  # 0.005 ties to even 0.00
        ("0.30", 500, "0.02"),  # 0.015 ties to even 0.02
        ("0.50", 500, "0.02"),  # 0.025 ties to even 0.02
        ("0.70", 500, "0.04"),  # 0.035 ties to even 0.04
        ("0.11", 500, "0.01"),  # 0.0055 rounds up
        ("0.09", 500, "0.00"),  # 0.0045 rounds down
        ("1.00", 1, "0.00"),  # 0.0001 rounds down
    ],
)
def test_platform_fee_uses_round_half_even(gross, bps, expected_fee):
    result = compute_fee_breakdown(gross, platform_fee_bps=bps)

    assert result["platform_fee_usd"] == Decimal(expected_fee)


@pytest.mark.parametrize("gross", ["0.01", "0.99", "1.01", "33.33", "999999.99"])
@pytest.mark.parametrize("bps", [0, 1, 550, 3333, 10_000])
def test_lines_reconcile_exactly(gross, bps):
    result = compute_fee_breakdown(gross, platform_fee_bps=bps, acceptance_fee_usd="0.00")

    assert result["net_usd"] + result["total_fee_usd"] == result["gross_usd"]
    assert result["net_usd"] >= 0


def test_large_amount_is_exact():
    gross = "123456789012345678901234567890.01"
    result = compute_fee_breakdown(gross, platform_fee_bps=10_000)

    assert result["platform_fee_usd"] == Decimal(gross)
    assert result["net_usd"] == Decimal("0.00")


# --- edge cases ------------------------------------------------------------


def test_zero_gross():
    result = compute_fee_breakdown(0)

    assert result["platform_fee_usd"] == Decimal("0.00")
    assert result["net_usd"] == Decimal("0.00")


def test_negative_zero_is_folded_to_positive_zero():
    result = compute_fee_breakdown(Decimal("-0.00"), acceptance_fee_usd="-0")

    assert not result["gross_usd"].is_signed()
    assert not result["acceptance_fee_usd"].is_signed()
    assert not result["net_usd"].is_signed()


def test_fees_equal_to_gross_leave_zero_net():
    result = compute_fee_breakdown("10.00", platform_fee_bps=0, acceptance_fee_usd="10.00")

    assert result["net_usd"] == Decimal("0.00")


def test_fees_exceeding_gross_raise():
    with pytest.raises(ValueError, match="exceed"):
        compute_fee_breakdown("1.00", acceptance_fee_usd="0.95")


def test_inputs_are_not_mutated():
    gross = Decimal("42.00")
    fee = Decimal("1.00")

    compute_fee_breakdown(gross, acceptance_fee_usd=fee)

    assert gross == Decimal("42.00")
    assert fee == Decimal("1.00")


def test_is_deterministic():
    first = compute_fee_breakdown("19.99", platform_fee_bps=725, acceptance_fee_usd="0.30")
    second = compute_fee_breakdown("19.99", platform_fee_bps=725, acceptance_fee_usd="0.30")

    assert first == second
    assert first is not second


# --- validation ------------------------------------------------------------


@pytest.mark.parametrize("bad", [1.5, True, None, b"1.00", [1]])
def test_gross_rejects_wrong_types(bad):
    with pytest.raises(TypeError, match="gross_usd"):
        compute_fee_breakdown(bad)


@pytest.mark.parametrize("bad", [1.5, False, None])
def test_acceptance_fee_rejects_wrong_types(bad):
    with pytest.raises(TypeError, match="acceptance_fee_usd"):
        compute_fee_breakdown("10.00", acceptance_fee_usd=bad)


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ("abc", "not a valid decimal"),
        ("", "not a valid decimal"),
        ("NaN", "finite"),
        ("Infinity", "finite"),
        (Decimal("-Infinity"), "finite"),
        ("-0.01", ">= 0"),
        (-1, ">= 0"),
        ("1.005", "whole number of cents"),
    ],
)
def test_gross_rejects_invalid_values(bad, message):
    with pytest.raises(ValueError, match=message):
        compute_fee_breakdown(bad)


@pytest.mark.parametrize("bad", ["-0.01", "0.001", "NaN"])
def test_acceptance_fee_rejects_invalid_values(bad):
    with pytest.raises(ValueError, match="acceptance_fee_usd"):
        compute_fee_breakdown("10.00", acceptance_fee_usd=bad)


@pytest.mark.parametrize("bad", [5.5, "550", True, None])
def test_bps_rejects_wrong_types(bad):
    with pytest.raises(TypeError, match="platform_fee_bps"):
        compute_fee_breakdown("10.00", platform_fee_bps=bad)


@pytest.mark.parametrize("bad", [-1, 10_001])
def test_bps_rejects_out_of_range(bad):
    with pytest.raises(ValueError, match="platform_fee_bps"):
        compute_fee_breakdown("10.00", platform_fee_bps=bad)


def test_options_are_keyword_only():
    with pytest.raises(TypeError):
        compute_fee_breakdown("10.00", 550)
