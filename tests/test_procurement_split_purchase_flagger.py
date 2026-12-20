from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.procurement_split_purchase_flagger import (
    SplitPurchaseFlag,
    flagSplitPurchases,
)

OPTIONS = {"threshold": 10000}


def award(vendor, amount, on, award_id=None):
    record = {"vendor": vendor, "amount": amount, "date": on}
    if award_id is not None:
        record["id"] = award_id
    return record


def test_flags_repeated_sub_threshold_awards_summing_above_threshold():
    awards = [
        award("Acme Paving", 6000, "2026-03-01", "A1"),
        award("Acme Paving", 5000, "2026-03-10", "A2"),
    ]

    assert flagSplitPurchases(awards, OPTIONS) == [
        SplitPurchaseFlag(
            vendor="Acme Paving",
            award_ids=("A1", "A2"),
            award_count=2,
            total_amount=Decimal("11000"),
            threshold=Decimal("10000"),
            excess_amount=Decimal("1000"),
            start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 10),
            span_days=9,
        )
    ]


def test_total_equal_to_threshold_is_not_flagged():
    awards = [award("Acme", 5000, "2026-03-01"), award("Acme", 5000, "2026-03-02")]

    assert flagSplitPurchases(awards, OPTIONS) == []


def test_awards_at_or_above_threshold_are_ignored():
    awards = [
        award("Acme", 10000, "2026-03-01", "big"),
        award("Acme", 4000, "2026-03-02", "s1"),
        award("Acme", 7000, "2026-03-03", "s2"),
    ]

    (flag,) = flagSplitPurchases(awards, OPTIONS)
    assert flag.award_ids == ("s1", "s2")
    assert flag.total_amount == Decimal("11000")


def test_different_vendors_are_not_combined():
    awards = [award("Acme", 6000, "2026-03-01"), award("Beta", 6000, "2026-03-01")]

    assert flagSplitPurchases(awards, OPTIONS) == []


def test_vendor_names_group_case_and_whitespace_insensitively():
    awards = [
        award("  ACME   Paving ", 6000, "2026-03-01", "A1"),
        award("acme paving", 6000, "2026-03-02", "A2"),
    ]

    (flag,) = flagSplitPurchases(awards, OPTIONS)
    assert flag.vendor == "ACME Paving"
    assert flag.award_ids == ("A1", "A2")


def test_awards_outside_window_are_not_combined():
    awards = [award("Acme", 6000, "2026-01-01"), award("Acme", 6000, "2026-01-31")]

    assert len(flagSplitPurchases(awards, OPTIONS)) == 1
    assert flagSplitPurchases(awards, {**OPTIONS, "window_days": 29}) == []


def test_window_slides_past_non_qualifying_start():
    awards = [
        award("Acme", 1000, "2026-01-01", "a"),
        award("Acme", 4000, "2026-01-25", "b"),
        award("Acme", 7000, "2026-02-10", "c"),
    ]

    (flag,) = flagSplitPurchases(awards, OPTIONS)
    assert flag.award_ids == ("b", "c")
    assert flag.start_date == date(2026, 1, 25)


def test_flags_do_not_share_awards():
    awards = [award("Acme", 6000, f"2026-01-{day:02d}", f"a{day}") for day in (1, 2, 3, 4)]

    flags = flagSplitPurchases(awards, {**OPTIONS, "window_days": 1})
    assert [f.award_ids for f in flags] == [("a1", "a2"), ("a3", "a4")]


def test_min_awards_requires_more_awards():
    awards = [award("Acme", 6000, "2026-03-01"), award("Acme", 6000, "2026-03-02")]

    assert flagSplitPurchases(awards, {**OPTIONS, "min_awards": 3}) == []
    awards.append(award("Acme", 100, "2026-03-03"))
    (flag,) = flagSplitPurchases(awards, {**OPTIONS, "min_awards": 3})
    assert flag.award_count == 3


def test_min_awards_is_never_below_two():
    awards = [award("Acme", 9999, "2026-03-01")]

    assert flagSplitPurchases(awards, {**OPTIONS, "min_awards": 1}) == []


def test_output_is_independent_of_input_order():
    awards = [
        award("Zeta", 6000, "2026-03-05", "z2"),
        award("Acme", 6000, "2026-03-01", "a1"),
        award("Zeta", 6000, "2026-03-01", "z1"),
        award("Acme", 6000, "2026-03-01", "a0"),
    ]

    forward = flagSplitPurchases(awards, OPTIONS)
    assert forward == flagSplitPurchases(list(reversed(awards)), OPTIONS)
    assert [(f.vendor, f.award_ids) for f in forward] == [
        ("Acme", ("a0", "a1")),
        ("Zeta", ("z1", "z2")),
    ]


def test_decimal_aggregation_is_exact():
    awards = [award("Acme", 0.1, "2026-03-01"), award("Acme", 0.2, "2026-03-01")]

    (flag,) = flagSplitPurchases(awards, {"threshold": "0.29"})
    assert flag.total_amount == Decimal("0.3")
    assert flag.excess_amount == Decimal("0.01")
    assert flagSplitPurchases(awards, {"threshold": Decimal("0.3")}) == []


def test_accepts_date_objects_and_default_ids():
    awards = [
        award("Acme", "6000.50", date(2026, 3, 1)),
        award("Acme", Decimal("5000"), datetime(2026, 3, 2, 15, 30)),
    ]

    (flag,) = flagSplitPurchases(awards, OPTIONS)
    assert flag.award_ids == ("0", "1")
    assert flag.end_date == date(2026, 3, 2)
    assert flag.total_amount == Decimal("11000.50")


def test_empty_awards_returns_empty_list():
    assert flagSplitPurchases([], OPTIONS) == []
    assert flagSplitPurchases(iter(()), OPTIONS) == []


@pytest.mark.parametrize(
    "options, error",
    [
        (None, TypeError),
        ({}, ValueError),
        ({"threshold": 0}, ValueError),
        ({"threshold": -1}, ValueError),
        ({"threshold": True}, TypeError),
        ({"threshold": 100, "window_days": -1}, ValueError),
        ({"threshold": 100, "window_days": 1.5}, TypeError),
        ({"threshold": 100, "min_awards": "2"}, TypeError),
        ({"threshold": 100, "unknown": 1}, ValueError),
    ],
)
def test_invalid_options_are_rejected(options, error):
    with pytest.raises(error):
        flagSplitPurchases([], options)


@pytest.mark.parametrize(
    "awards, error",
    [
        ({"vendor": "Acme"}, TypeError),
        ("not awards", TypeError),
        (["not a mapping"], TypeError),
        ([{"vendor": "Acme", "amount": 1}], ValueError),
        ([award("  ", 1, "2026-03-01")], ValueError),
        ([award("Acme", -1, "2026-03-01")], ValueError),
        ([award("Acme", float("nan"), "2026-03-01")], ValueError),
        ([award("Acme", "Infinity", "2026-03-01")], ValueError),
        ([award("Acme", "lots", "2026-03-01")], ValueError),
        ([award("Acme", True, "2026-03-01")], TypeError),
        ([award("Acme", 1, "03/01/2026")], ValueError),
        ([award("Acme", 1, 20260301)], TypeError),
        ([award("Acme", 1, "2026-03-01", 1.5)], TypeError),
    ],
)
def test_invalid_awards_are_rejected(awards, error):
    with pytest.raises(error):
        flagSplitPurchases(awards, OPTIONS)
