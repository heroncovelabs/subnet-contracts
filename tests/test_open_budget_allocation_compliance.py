from decimal import Decimal, localcontext

import pytest

from subnet_contracts.open_budget_allocation_compliance import (
    Allocation,
    ComplianceRow,
    summarize_compliance,
)


def make_row(account_id, remaining, utilization, compliant):
    return ComplianceRow(
        account_id=account_id,
        remaining_gamma=Decimal(remaining),
        utilization=Decimal(utilization),
        compliant=compliant,
    )


# --- compliant and non-compliant rows -------------------------------------


def test_compliant_allocations_are_summarised_exactly():
    allocations = [
        Allocation("alpha", Decimal("100.00"), Decimal("50.00"), True),
        Allocation("beta", 200, 90, False),
    ]

    rows = summarize_compliance(allocations)

    assert rows == [
        make_row("alpha", "50.00", "0.5000", True),
        make_row("beta", "110.00", "0.4500", True),
    ]
    assert rows[0].remaining_gamma == Decimal("50.00")
    assert rows[0].remaining_gamma.as_tuple().exponent == -2
    assert rows[0].utilization == Decimal("0.5000")
    assert rows[0].utilization.as_tuple().exponent == -4
    assert isinstance(rows[0], ComplianceRow)


def test_rows_that_exceed_budget_are_non_compliant():
    allocations = [
        Allocation("over", Decimal("100.00"), Decimal("100.01"), True),
        Allocation("spent-down", Decimal("10.00"), Decimal("10.00"), True),
    ]

    rows = summarize_compliance(allocations)

    over, spent_down = rows  # "over" sorts before "spent-down"
    assert over.remaining_gamma == Decimal("-0.01")
    assert over.utilization == Decimal("1.0001")
    assert over.compliant is False
    assert spent_down.remaining_gamma == Decimal("0.00")
    assert spent_down.utilization == Decimal("1.0000")
    assert spent_down.compliant is False


@pytest.mark.parametrize(
    "recurring, spent, expected_compliant",
    [
        (True, "90.00", True),
        (True, "90.01", False),
        (False, "90.00", True),
        (False, "90.01", False),
        (False, "100.00", False),
        (False, "100.01", False),
    ],
)
def test_non_recurring_spend_stays_within_budget_and_limit(
    recurring, spent, expected_compliant
):
    allocation = Allocation("acct", Decimal("100.00"), Decimal(spent), recurring)

    (row,) = summarize_compliance([allocation])

    assert row.compliant is expected_compliant
    assert row.remaining_gamma == Decimal("100.00") - Decimal(spent)
    assert row.utilization == (Decimal(spent) / Decimal("100.00")).quantize(
        Decimal("0.0001")
    )
    assert row.remaining_gamma.as_tuple().exponent == -2
    assert row.utilization.as_tuple().exponent == -4


def test_spend_within_budget_above_limit_is_non_compliant_for_any_kind():
    allocations = [
        Allocation("bounded", Decimal("100"), Decimal("95"), False),
        Allocation("recurring", Decimal("100"), Decimal("95"), True),
    ]

    rows = summarize_compliance(allocations)

    assert [row.compliant for row in rows] == [False, False]
    assert rows[0].remaining_gamma == Decimal("5.00")
    assert rows[0].utilization == Decimal("0.9500")


def test_rows_cover_compliant_and_non_compliant_accounts_together():
    allocations = [
        Allocation("ok-recurring", Decimal("100"), Decimal("50"), True),
        Allocation("ok-bounded", Decimal("100"), Decimal("90"), False),
        Allocation("over-limit", Decimal("100"), Decimal("95"), True),
        Allocation("over-budget", Decimal("100"), Decimal("120"), False),
    ]

    rows = summarize_compliance(allocations)

    assert rows == [
        make_row("ok-bounded", "10.00", "0.9000", True),
        make_row("ok-recurring", "50.00", "0.5000", True),
        make_row("over-budget", "-20.00", "1.2000", False),
        make_row("over-limit", "5.00", "0.9500", False),
    ]


@pytest.mark.parametrize(
    "budget, spent, remaining",
    [
        ("1.005", "0", "1.00"),
        ("1.015", "0", "1.02"),
        ("0.125", "0", "0.12"),
        ("0.135", "0", "0.14"),
        ("1.004", "1.004", "0.00"),
    ],
)
def test_remaining_gamma_rounds_half_even_to_two_decimals(budget, spent, remaining):
    allocation = Allocation("acct", budget, spent, True)

    (row,) = summarize_compliance([allocation])

    assert row.remaining_gamma == Decimal(remaining)
    assert row.remaining_gamma.as_tuple().exponent == -2
    assert not row.remaining_gamma.is_signed()


def test_rounding_does_not_depend_on_the_thread_local_decimal_context():
    allocation = Allocation("acct", Decimal("3"), Decimal("2"), True)
    expected = summarize_compliance([allocation])

    with localcontext() as ctx:
        ctx.prec = 2
        ctx.rounding = "ROUND_DOWN"
        assert summarize_compliance([allocation]) == expected

    assert summarize_compliance([allocation]) == expected


def test_max_utilization_above_one_compliant_only_within_budget():
    allocations = [
        Allocation("bounded-ok", Decimal("100"), Decimal("100"), False),
        Allocation("bounded-over", Decimal("100"), Decimal("100.01"), False),
        Allocation("recurring-ok", Decimal("100"), Decimal("100"), True),
        Allocation("recurring-over", Decimal("100"), Decimal("100.01"), True),
    ]

    rows = summarize_compliance(allocations, max_utilization=Decimal("1.5"))

    assert [row.compliant for row in rows] == [True, False, True, False]


def test_recurring_defaults_to_true():
    implicit = Allocation("acct", Decimal("100"), Decimal("90"))
    explicit = Allocation("acct", Decimal("100"), Decimal("90"), True)

    assert implicit.recurring is True
    assert summarize_compliance([implicit]) == summarize_compliance([explicit])
    assert summarize_compliance([implicit]) == [
        make_row("acct", "10.00", "0.9000", True)
    ]


# --- utilisation boundary --------------------------------------------------


@pytest.mark.parametrize(
    "spent, max_utilization, expected",
    [
        ("90.00", "0.9", True),
        ("90.00", Decimal("0.9000"), True),
        ("90.00", "0.8999", False),
        ("90.01", "0.9", False),
        ("89.99", "0.9", True),
        ("0.00", "0.0", True),
    ],
)
def test_default_and_custom_utilization_boundary(spent, max_utilization, expected):
    allocation = Allocation("acct", Decimal("100.00"), Decimal(spent), True)

    (row,) = summarize_compliance([allocation], max_utilization=max_utilization)

    assert row.compliant is expected


def test_default_max_utilization_accepts_the_boundary_inclusively():
    boundary = Allocation("at-limit", Decimal("100"), Decimal("90"), True)
    just_over = Allocation("over-limit", Decimal("100"), Decimal("90.01"), True)

    rows = summarize_compliance([boundary, just_over])

    assert [row.account_id for row in rows] == ["at-limit", "over-limit"]
    assert [row.compliant for row in rows] == [True, False]
    assert rows[0].utilization == Decimal("0.9000")
    assert rows[1].utilization == Decimal("0.9001")


@pytest.mark.parametrize(
    "spent, utilization, expected",
    [
        ("90004", "0.9000", True),  # raw 0.90004, at the inclusive limit
        ("90005", "0.9000", True),  # raw 0.90005, half-even rounds down
        ("90006", "0.9001", False),  # raw 0.90006, over the limit
    ],
)
def test_utilization_is_compared_after_four_decimal_rounding(
    spent, utilization, expected
):
    allocation = Allocation("acct", Decimal("100000"), Decimal(spent), True)

    (row,) = summarize_compliance([allocation])

    assert row.utilization == Decimal(utilization)
    assert row.utilization.as_tuple().exponent == -4
    assert row.compliant is expected


def test_utilization_rounds_half_even_to_four_decimals():
    allocation = Allocation("acct", Decimal("3"), Decimal("2"), True)

    (row,) = summarize_compliance([allocation], max_utilization=1)

    assert row.utilization == Decimal("0.6667")
    assert row.remaining_gamma == Decimal("1.00")
    assert row.compliant is True


def test_max_utilization_accepts_float_and_int_values():
    allocation = Allocation("acct", Decimal("100"), Decimal("75"), True)

    (from_float,) = summarize_compliance([allocation], max_utilization=0.75)
    (from_int,) = summarize_compliance([allocation], max_utilization=1)

    assert from_float.compliant is True
    assert from_int.compliant is True


@pytest.mark.parametrize(
    "value", [Decimal("-0.1"), -1, "-0.0001", -0.5]
)
def test_max_utilization_must_be_non_negative(value):
    allocation = Allocation("acct", Decimal("100"), Decimal("10"), True)

    with pytest.raises(ValueError):
        summarize_compliance([allocation], max_utilization=value)


# --- zero budgets ----------------------------------------------------------


def test_zero_budget_with_no_spend_reports_zero_utilization():
    allocation = Allocation("empty", Decimal("0"), Decimal("0"), True)

    (row,) = summarize_compliance([allocation])

    assert row.remaining_gamma == Decimal("0.00")
    assert row.utilization == Decimal("0")
    assert row.utilization.is_zero()
    assert row.compliant is True


def test_zero_budget_with_spend_is_not_dividing_by_zero():
    recurring = Allocation("recurring", Decimal("0.00"), Decimal("0.01"), True)
    non_recurring = Allocation("bounded", Decimal("0.00"), Decimal("0.01"), False)

    rows = summarize_compliance([recurring, non_recurring])

    bounded, recurring_row = rows
    assert bounded.utilization == Decimal("0")
    assert bounded.remaining_gamma == Decimal("-0.01")
    assert bounded.compliant is False
    assert recurring_row.utilization == Decimal("0")
    assert recurring_row.remaining_gamma == Decimal("-0.01")
    assert recurring_row.compliant is False


def test_zero_budget_spend_is_non_compliant_even_with_max_utilization():
    allocation = Allocation("empty", Decimal("0"), Decimal("1"), True)

    (row,) = summarize_compliance([allocation], max_utilization=2)

    assert row.utilization == Decimal("0")
    assert row.compliant is False


# --- sort order ------------------------------------------------------------


def test_rows_are_sorted_by_account_id():
    allocations = [
        Allocation("zeta", Decimal("10"), Decimal("1"), True),
        Allocation("alpha", Decimal("10"), Decimal("2"), True),
        Allocation("Mike", Decimal("10"), Decimal("3"), True),
        Allocation("beta", Decimal("10"), Decimal("4"), True),
    ]

    rows = summarize_compliance(allocations)

    assert [row.account_id for row in rows] == ["Mike", "alpha", "beta", "zeta"]


def test_sort_order_is_independent_of_input_order():
    allocations = [
        Allocation("b", Decimal("20"), Decimal("10"), True),
        Allocation("a", Decimal("30"), Decimal("15"), False),
        Allocation("c", Decimal("40"), Decimal("20"), True),
    ]

    forward = summarize_compliance(allocations)
    backward = summarize_compliance(list(reversed(allocations)))

    assert [row.account_id for row in forward] == ["a", "b", "c"]
    assert forward == backward


def test_duplicate_account_ids_keep_input_order():
    allocations = [
        Allocation("dup", Decimal("100"), Decimal("10"), True),
        Allocation("dup", Decimal("100"), Decimal("20"), True),
    ]

    rows = summarize_compliance(allocations)

    assert [row.remaining_gamma for row in rows] == [Decimal("90.00"), Decimal("80.00")]
    assert [row.utilization for row in rows] == [Decimal("0.1000"), Decimal("0.2000")]


def test_empty_input_yields_no_rows():
    assert summarize_compliance([]) == []


def test_inputs_are_not_mutated_and_repeated_calls_agree():
    allocations = [
        Allocation("b", Decimal("20"), Decimal("10"), True),
        Allocation("a", Decimal("30"), Decimal("31"), False),
    ]
    snapshot = list(allocations)

    first = summarize_compliance(allocations)

    assert allocations == snapshot
    assert summarize_compliance(allocations) == first


def test_allocations_accept_numeric_strings_and_floats():
    allocation = Allocation("acct", "100.00", 0.5, True)

    (row,) = summarize_compliance([allocation])

    assert row.remaining_gamma == Decimal("99.50")
    assert row.remaining_gamma.as_tuple().exponent == -2
    assert row.utilization == Decimal("0.0050")
    assert row.utilization.as_tuple().exponent == -4
    assert row.compliant is True


def test_exponent_notated_and_high_precision_amounts():
    allocation = Allocation("acct", "1E+3", "2.5000", True)

    (row,) = summarize_compliance([allocation])

    assert row.remaining_gamma == Decimal("997.50")
    assert row.utilization == Decimal("0.0025")

    precise = Allocation("acct", "1000.00", "250.0049", True)
    (precise_row,) = summarize_compliance([precise])
    assert precise_row.remaining_gamma == Decimal("750.00")
    assert precise_row.utilization == Decimal("0.2500")
    assert precise_row.compliant is True

    huge = Allocation("whale", "1E+30", "1E+4", True)
    (huge_row,) = summarize_compliance([huge])
    assert huge_row.remaining_gamma == Decimal("1E+30") - Decimal("1E+4")
    assert huge_row.remaining_gamma.as_tuple().exponent == -2
    assert huge_row.utilization == Decimal("0.0000")
    assert huge_row.compliant is True


def test_allocations_accept_four_tuples():
    rows = summarize_compliance([("acct", "100.00", "90.00", True)])

    assert rows == [make_row("acct", "10.00", "0.9000", True)]


# --- errors ----------------------------------------------------------------


@pytest.mark.parametrize(
    "budget, spent",
    [
        (Decimal("-0.01"), Decimal("0")),
        (Decimal("0"), Decimal("-0.01")),
        (-1, 0),
        (100, -1),
        ("-1", "0"),
        ("100", "-0.0001"),
    ],
)
def test_negative_amounts_raise_value_error(budget, spent):
    with pytest.raises(ValueError):
        Allocation("acct", budget, spent, True)


def test_negative_amount_inside_summarize_compliance_raises_value_error():
    allocation = Allocation("acct", 10, 10, True)
    # A corrupted attribute is still rejected by the summary function.
    object.__setattr__(allocation, "spent_gamma", Decimal("-5"))

    with pytest.raises(ValueError):
        summarize_compliance([allocation])


@pytest.mark.parametrize(
    "budget, spent",
    [
        ("abc", "0"),
        ("0", ""),
        (Decimal("NaN"), Decimal("0")),
        (Decimal("Infinity"), Decimal("0")),
        (Decimal("0"), Decimal("-Infinity")),
        (float("nan"), 0),
        (10, float("inf")),
    ],
)
def test_malformed_or_non_finite_amounts_raise_value_error(budget, spent):
    with pytest.raises(ValueError):
        Allocation("acct", budget, spent, True)


@pytest.mark.parametrize("value", [None, [1], {"a": 1}, object(), True, False])
def test_unsupported_amount_types_raise_type_error(value):
    with pytest.raises(TypeError):
        Allocation("acct", value, 0, True)
    with pytest.raises(TypeError):
        Allocation("acct", 0, value, True)


@pytest.mark.parametrize("account_id", ["", None, 5])
def test_invalid_account_id_raises_value_error(account_id):
    with pytest.raises(ValueError):
        Allocation(account_id, 10, 1, True)


@pytest.mark.parametrize("recurring", [1, 0, None, 0.5])
def test_non_boolean_recurring_flag_raises_type_error(recurring):
    with pytest.raises(TypeError):
        Allocation("acct", 10, 1, recurring)


@pytest.mark.parametrize("recurring", ["maybe", "", " yes "])
def test_unrecognised_recurring_string_raises_value_error(recurring):
    with pytest.raises(ValueError):
        Allocation("acct", 10, 1, recurring)


@pytest.mark.parametrize(
    "text, expected", [("true", True), ("FALSE", False), (" False ", False)]
)
def test_recurring_strings_are_parsed(text, expected):
    assert Allocation("acct", 10, 1, text).recurring is expected


@pytest.mark.parametrize("value", ["abc", Decimal("NaN"), float("-inf")])
def test_invalid_max_utilization_raises_value_error(value):
    allocation = Allocation("acct", 10, 1, True)
    with pytest.raises(ValueError):
        summarize_compliance([allocation], max_utilization=value)


@pytest.mark.parametrize("value", [None, [], object(), True])
def test_unsupported_max_utilization_type_raises_type_error(value):
    allocation = Allocation("acct", 10, 1, True)
    with pytest.raises(TypeError):
        summarize_compliance([allocation], max_utilization=value)


@pytest.mark.parametrize("allocation", [None, "acct", ("acct", 10), 42, ("acct", 10, 1, True, "extra")])
def test_invalid_allocations_raise_type_error(allocation):
    with pytest.raises(TypeError):
        summarize_compliance([allocation])


def test_tuple_with_invalid_amount_propagates_value_error():
    with pytest.raises(ValueError):
        summarize_compliance([("acct", -10, 0, True)])
