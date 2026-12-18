"""Deterministic tests for the tiered rate card contract."""

import copy
from decimal import Decimal

import pytest

from subnet_contracts.rate_card import quote_rate_card, validate_rate_card


def band(min_units, max_units, unit_price):
    return {"min_units": min_units, "max_units": max_units, "unit_price": unit_price}


def make_card():
    return {
        "currency": "USD",
        "tiers": {
            "standard": [
                band(0, 100, "0.10"),
                band(100, 1000, "0.08"),
                band(1000, None, "0.05"),
            ],
            "premium": [
                band(0, 10, Decimal("0")),
                band(10, 50, 2),
            ],
        },
    }


# --- validation: happy paths ---------------------------------------------


def test_validate_returns_normalized_copy():
    result = validate_rate_card(make_card())

    assert result == {
        "currency": "USD",
        "tiers": {
            "premium": [
                {"min_units": 0, "max_units": 10, "unit_price": Decimal("0")},
                {"min_units": 10, "max_units": 50, "unit_price": Decimal("2")},
            ],
            "standard": [
                {"min_units": 0, "max_units": 100, "unit_price": Decimal("0.10")},
                {"min_units": 100, "max_units": 1000, "unit_price": Decimal("0.08")},
                {"min_units": 1000, "max_units": None, "unit_price": Decimal("0.05")},
            ],
        },
    }
    assert list(result["tiers"]) == ["premium", "standard"]
    for bands in result["tiers"].values():
        for entry in bands:
            assert isinstance(entry["unit_price"], Decimal)


def test_validate_sorts_bands_and_defaults_optional_fields():
    card = {
        "tiers": {
            "standard": [
                {"min_units": 5, "unit_price": "1"},
                band(0, 5, "2"),
            ]
        }
    }

    result = validate_rate_card(card)

    assert result["currency"] is None
    assert result["tiers"]["standard"] == [
        {"min_units": 0, "max_units": 5, "unit_price": Decimal("2")},
        {"min_units": 5, "max_units": None, "unit_price": Decimal("1")},
    ]


def test_validate_preserves_price_scale_and_folds_negative_zero():
    card = {"tiers": {"standard": [band(0, None, "-0.00")]}}

    price = validate_rate_card(card)["tiers"]["standard"][0]["unit_price"]

    assert str(price) == "0.00"
    assert not price.is_signed()


def test_validate_does_not_mutate_input():
    card = make_card()
    before = copy.deepcopy(card)

    validate_rate_card(card)
    quote_rate_card(card, units=1500)

    assert card == before


# --- validation: errors ----------------------------------------------------


@pytest.mark.parametrize(
    "card",
    [
        None,
        [],
        "card",
        {"tiers": None},
        {"tiers": [band(0, None, "1")]},
        {"tiers": {"standard": band(0, None, "1")}},
        {"tiers": {"standard": "bands"}},
        {"tiers": {"standard": ["not-a-band"]}},
    ],
    ids=[
        "none",
        "list",
        "string",
        "tiers-none",
        "tiers-list",
        "bands-mapping",
        "bands-string",
        "band-not-mapping",
    ],
)
def test_validate_rejects_wrong_shapes(card):
    with pytest.raises(TypeError):
        validate_rate_card(card)


@pytest.mark.parametrize(
    "card",
    [
        {"tiers": {}},
        {"tiers": {"standard": []}},
        {"tiers": {"": [band(0, None, "1")]}},
        {"tiers": {1: [band(0, None, "1")]}},
        {"currency": "", "tiers": {"standard": [band(0, None, "1")]}},
        {"currency": 840, "tiers": {"standard": [band(0, None, "1")]}},
        {"tiers": {"standard": [{"max_units": 5, "unit_price": "1"}]}},
        {"tiers": {"standard": [{"min_units": 0, "max_units": 5}]}},
    ],
    ids=[
        "no-tiers",
        "no-bands",
        "empty-tier-name",
        "non-string-tier-name",
        "empty-currency",
        "non-string-currency",
        "missing-min-units",
        "missing-unit-price",
    ],
)
def test_validate_rejects_missing_or_empty_values(card):
    with pytest.raises(ValueError):
        validate_rate_card(card)


@pytest.mark.parametrize(
    ("bands", "message"),
    [
        ([band(0, 10, "1"), band(5, None, "1")], "overlaps"),
        ([band(0, 10, "1"), band(0, 20, "1")], "overlaps"),
        ([band(0, 10, "1"), band(12, None, "1")], "gap"),
        ([band(1, None, "1")], "gap"),
        ([band(0, None, "1"), band(10, None, "1")], "unbounded"),
        ([band(0, 5, "1"), band(5, 5, "1")], "greater than"),
        ([band(10, 5, "1")], "greater than"),
    ],
    ids=[
        "partial-overlap",
        "same-start",
        "gap-between-bands",
        "does-not-start-at-zero",
        "unbounded-not-last",
        "empty-band",
        "inverted-band",
    ],
)
def test_validate_rejects_bad_band_layout(bands, message):
    with pytest.raises(ValueError, match=message):
        validate_rate_card({"tiers": {"standard": bands}})


@pytest.mark.parametrize(
    ("field", "bad", "error"),
    [
        ("min_units", -1, ValueError),
        ("min_units", 1.0, TypeError),
        ("min_units", "0", TypeError),
        ("min_units", False, TypeError),
        ("max_units", -5, ValueError),
        ("max_units", 10.5, TypeError),
        ("max_units", True, TypeError),
        ("unit_price", "-0.01", ValueError),
        ("unit_price", Decimal("-1"), ValueError),
        ("unit_price", -1, ValueError),
        ("unit_price", "NaN", ValueError),
        ("unit_price", "Infinity", ValueError),
        ("unit_price", Decimal("sNaN"), ValueError),
        ("unit_price", "abc", ValueError),
        ("unit_price", "", ValueError),
        ("unit_price", 0.1, TypeError),
        ("unit_price", True, TypeError),
        ("unit_price", None, TypeError),
    ],
)
def test_validate_rejects_bad_band_values(field, bad, error):
    entry = band(0, None, "1")
    entry[field] = bad
    with pytest.raises(error):
        validate_rate_card({"tiers": {"standard": [entry]}})


# --- quoting ---------------------------------------------------------------


def test_quote_within_first_band():
    assert quote_rate_card(make_card(), units=7) == {
        "tier": "standard",
        "units": 7,
        "currency": "USD",
        "lines": [
            {
                "min_units": 0,
                "max_units": 100,
                "units": 7,
                "unit_price": Decimal("0.10"),
                "amount": Decimal("0.70"),
            }
        ],
        "total": Decimal("0.70"),
    }


def test_quote_spans_bands_with_graduated_pricing():
    result = quote_rate_card(make_card(), units=1500)

    assert [line["units"] for line in result["lines"]] == [100, 900, 500]
    assert [line["amount"] for line in result["lines"]] == [
        Decimal("10.00"),
        Decimal("72.00"),
        Decimal("25.00"),
    ]
    assert result["total"] == Decimal("107.00")
    assert str(result["total"]) == "107.00"


def test_quote_at_exact_band_boundaries():
    card = make_card()

    at_first_edge = quote_rate_card(card, units=100)
    assert len(at_first_edge["lines"]) == 1
    assert at_first_edge["total"] == Decimal("10.00")

    past_first_edge = quote_rate_card(card, units=101)
    assert [line["units"] for line in past_first_edge["lines"]] == [100, 1]
    assert past_first_edge["total"] == Decimal("10.08")


def test_quote_zero_units():
    result = quote_rate_card(make_card(), units=0)

    assert result["lines"] == []
    assert result["total"] == Decimal("0")


def test_quote_named_tier_with_free_band():
    result = quote_rate_card(make_card(), units=50, tier="premium")

    assert result["tier"] == "premium"
    assert [line["amount"] for line in result["lines"]] == [Decimal("0"), Decimal("80")]
    assert result["total"] == Decimal("80")


def test_quote_up_to_bounded_maximum_and_beyond():
    assert quote_rate_card(make_card(), units=50, tier="premium")["units"] == 50
    with pytest.raises(ValueError, match="exceeds"):
        quote_rate_card(make_card(), units=51, tier="premium")


def test_quote_is_exact_where_floats_are_not():
    card = {"tiers": {"standard": [band(0, None, "0.1")]}}
    assert quote_rate_card(card, units=3)["total"] == Decimal("0.3")

    precise = {"tiers": {"standard": [band(0, None, "0.000000000000000000000000000001")]}}
    total = quote_rate_card(precise, units=10**40 + 1)["total"]
    assert total == Decimal("10000000000.000000000000000000000000000001")


def test_quote_without_currency():
    card = {"tiers": {"standard": [band(0, None, 3)]}}
    result = quote_rate_card(card, units=4)

    assert result["currency"] is None
    assert result["total"] == Decimal("12")


def test_quote_unknown_tier():
    with pytest.raises(ValueError, match="unknown tier"):
        quote_rate_card(make_card(), units=1, tier="enterprise")


@pytest.mark.parametrize(
    ("units", "error"),
    [
        (-1, ValueError),
        (1.0, TypeError),
        ("5", TypeError),
        (True, TypeError),
        (None, TypeError),
    ],
)
def test_quote_rejects_bad_units(units, error):
    with pytest.raises(error):
        quote_rate_card(make_card(), units=units)


def test_quote_validates_card():
    with pytest.raises(ValueError):
        quote_rate_card({"tiers": {"standard": [band(1, None, "1")]}}, units=1)


def test_quote_arguments_are_keyword_only():
    with pytest.raises(TypeError):
        quote_rate_card(make_card(), 5)
    with pytest.raises(TypeError):
        quote_rate_card(make_card())


def test_quote_is_deterministic_under_band_order():
    card = make_card()
    reordered = copy.deepcopy(card)
    reordered["tiers"]["standard"].reverse()

    baseline = quote_rate_card(card, units=1234)
    for _ in range(5):
        assert quote_rate_card(card, units=1234) == baseline
    assert quote_rate_card(reordered, units=1234) == baseline
