"""Deterministic tests for fiscal-year property tax levy notice comparisons."""
import copy
from decimal import Decimal

import pytest

import subnet_contracts.sunlight.tax_levy_tracker as tax_levy_tracker
from subnet_contracts.sunlight.tax_levy_tracker import compare_tax_levies


def _notice(jurisdiction_id, fiscal_year, levy_amount, kind="municipal", **extra):
    notice = {
        "jurisdiction_id": jurisdiction_id,
        "jurisdiction_type": kind,
        "fiscal_year": fiscal_year,
        "levy_amount": levy_amount,
        "notice_url": f"https://records.example.gov/{jurisdiction_id}/fy{fiscal_year}.pdf",
    }
    notice.update(extra)
    return notice


def _by_id(result):
    return {item["jurisdiction_id"]: item for item in result["jurisdictions"]}


# --- public API -----------------------------------------------------------


def test_public_api_exports():
    assert tax_levy_tracker.__all__ == ["compare_tax_levies"]


# --- normal comparisons ---------------------------------------------------


def test_year_over_year_exact_dollar_and_percentage_deltas():
    result = compare_tax_levies(
        [
            _notice("example-city", 2025, "1000000.00"),
            _notice("example-city", 2026, "1035000.50"),
        ]
    )
    (change,) = _by_id(result)["example-city"]["changes"]
    assert change["from_fiscal_year"] == 2025
    assert change["to_fiscal_year"] == 2026
    assert change["years_between"] == 1
    assert change["prior_levy"] == Decimal("1000000.00")
    assert change["current_levy"] == Decimal("1035000.50")
    assert change["delta"] == Decimal("35000.50")
    assert str(change["delta"]) == "35000.50"
    assert change["percentage"] == Decimal("3.50005")


def test_decrease_has_negative_delta_and_percentage():
    result = compare_tax_levies(
        [
            _notice("example-schools", 2025, "800.00", kind="school_district"),
            _notice("example-schools", 2026, "600.00", kind="school_district"),
        ]
    )
    (change,) = _by_id(result)["example-schools"]["changes"]
    assert change["delta"] == Decimal("-200.00")
    assert change["percentage"] == Decimal("-25")


def test_unchanged_levy_has_zero_delta():
    result = compare_tax_levies(
        [_notice("town", 2025, "500"), _notice("town", 2026, Decimal("500.00"))]
    )
    (change,) = _by_id(result)["town"]["changes"]
    assert change["delta"] == 0
    assert change["percentage"] == 0


def test_notices_are_sorted_by_fiscal_year_and_chained():
    result = compare_tax_levies(
        [
            _notice("example-county", 2027, "330", kind="county"),
            _notice("example-county", 2025, "300", kind="county"),
            _notice("example-county", 2026, "300", kind="county"),
        ]
    )
    county = _by_id(result)["example-county"]
    assert [item["fiscal_year"] for item in county["notices"]] == [2025, 2026, 2027]
    assert [
        (c["from_fiscal_year"], c["to_fiscal_year"], c["delta"])
        for c in county["changes"]
    ] == [(2025, 2026, Decimal(0)), (2026, 2027, Decimal(30))]
    assert county["changes"][1]["percentage"] == Decimal(10)


def test_fiscal_year_gap_is_reported():
    result = compare_tax_levies(
        [_notice("town", 2022, "100"), _notice("town", 2026, "150")]
    )
    (change,) = _by_id(result)["town"]["changes"]
    assert change["years_between"] == 4
    assert change["percentage"] == Decimal(50)


def test_official_notice_links_are_carried_through():
    prior = _notice(
        "town",
        2025,
        "100",
        notice_title=" FY2025 Levy Notice ",
        published_at="2024-09-01",
    )
    current = _notice("town", 2026, "110")
    result = compare_tax_levies([prior, current])
    town = _by_id(result)["town"]
    (change,) = town["changes"]
    assert change["prior_notice"] == {
        "notice_url": "https://records.example.gov/town/fy2025.pdf",
        "title": "FY2025 Levy Notice",
        "published_at": "2024-09-01",
    }
    assert change["current_notice"] == {
        "notice_url": "https://records.example.gov/town/fy2026.pdf",
        "title": None,
        "published_at": None,
    }
    assert town["notices"][0]["notice"] == change["prior_notice"]


def test_multiple_jurisdiction_types_sorted_with_summary():
    result = compare_tax_levies(
        [
            _notice("b-schools", 2025, "10", kind="school_district"),
            _notice("a-county", 2025, "20", kind="county"),
            _notice("a-county", 2026, "25", kind="county"),
            _notice("c-city", 2026, "30"),
        ]
    )
    assert [item["jurisdiction_id"] for item in result["jurisdictions"]] == [
        "a-county",
        "b-schools",
        "c-city",
    ]
    assert result["summary"] == {
        "jurisdiction_count": 3,
        "notice_count": 4,
        "change_count": 1,
        "by_type": {"municipal": 1, "county": 1, "school_district": 1},
    }


# --- edge cases -----------------------------------------------------------


def test_empty_input():
    assert compare_tax_levies([]) == {
        "jurisdictions": [],
        "summary": {
            "jurisdiction_count": 0,
            "notice_count": 0,
            "change_count": 0,
            "by_type": {"municipal": 0, "county": 0, "school_district": 0},
        },
    }


def test_single_notice_has_no_changes():
    result = compare_tax_levies([_notice("town", 2026, "100")])
    assert _by_id(result)["town"]["changes"] == []


def test_zero_prior_levy_has_no_percentage():
    result = compare_tax_levies(
        [_notice("town", 2025, "-0"), _notice("town", 2026, "250.00")]
    )
    town = _by_id(result)["town"]
    assert str(town["notices"][0]["levy_amount"]) == "0"
    (change,) = town["changes"]
    assert change["delta"] == Decimal("250.00")
    assert change["percentage"] is None


def test_large_mixed_scale_amounts_are_exact():
    result = compare_tax_levies(
        [
            _notice("town", 2025, "12345678901234567890123456789.01"),
            _notice("town", 2026, "12345678901234567890123456790.015"),
        ]
    )
    (change,) = _by_id(result)["town"]["changes"]
    assert change["delta"] == Decimal("1.005")


def test_repeating_percentage_uses_fixed_precision():
    result = compare_tax_levies(
        [_notice("town", 2025, "3"), _notice("town", 2026, "4")]
    )
    (change,) = _by_id(result)["town"]["changes"]
    assert change["percentage"] == Decimal("33.33333333333333333333333333")


def test_input_is_not_mutated():
    notices = [
        _notice("town", 2026, " 110 ", notice_title="FY2026"),
        _notice("town", 2025, 100),
    ]
    snapshot = copy.deepcopy(notices)
    compare_tax_levies(notices)
    assert notices == snapshot


def test_tuple_input_is_accepted():
    result = compare_tax_levies((_notice("town", 2025, 1), _notice("town", 2026, 2)))
    assert result["summary"]["change_count"] == 1


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize("notices", ["text", b"bytes", {"a": 1}, 5, None])
def test_rejects_non_sequence_input(notices):
    with pytest.raises(TypeError):
        compare_tax_levies(notices)


def test_rejects_non_mapping_notice():
    with pytest.raises(TypeError, match=r"notices\[0\]"):
        compare_tax_levies([["town", 2025]])


@pytest.mark.parametrize(
    "field",
    ["jurisdiction_id", "jurisdiction_type", "fiscal_year", "levy_amount", "notice_url"],
)
def test_rejects_missing_required_field(field):
    notice = _notice("town", 2025, "1")
    del notice[field]
    with pytest.raises(ValueError, match=f"missing {field}"):
        compare_tax_levies([notice])


@pytest.mark.parametrize("amount", [1.5, True, None, [1]])
def test_rejects_amount_of_wrong_type(amount):
    with pytest.raises(TypeError, match="levy_amount"):
        compare_tax_levies([_notice("town", 2025, amount)])


@pytest.mark.parametrize("amount", ["", "  ", "abc", "NaN", "Infinity", "-1", Decimal("-0.01")])
def test_rejects_invalid_amount_values(amount):
    with pytest.raises(ValueError, match="levy_amount"):
        compare_tax_levies([_notice("town", 2025, amount)])


@pytest.mark.parametrize("year", ["2025", 2025.0, True])
def test_rejects_fiscal_year_of_wrong_type(year):
    with pytest.raises(TypeError, match="fiscal_year"):
        compare_tax_levies([_notice("town", year, "1")])


@pytest.mark.parametrize("year", [0, -2025])
def test_rejects_non_positive_fiscal_year(year):
    with pytest.raises(ValueError, match="fiscal_year"):
        compare_tax_levies([_notice("town", year, "1")])


def test_rejects_unknown_jurisdiction_type():
    with pytest.raises(ValueError, match="unknown type"):
        compare_tax_levies([_notice("town", 2025, "1", kind="township")])


def test_rejects_conflicting_jurisdiction_type():
    with pytest.raises(ValueError, match="conflicts"):
        compare_tax_levies(
            [_notice("x", 2025, "1"), _notice("x", 2026, "1", kind="county")]
        )


def test_rejects_duplicate_fiscal_year():
    with pytest.raises(ValueError, match="duplicate fiscal year 2025"):
        compare_tax_levies([_notice("town", 2025, "1"), _notice("town", 2025, "2")])


def test_same_year_in_different_jurisdictions_is_allowed():
    result = compare_tax_levies([_notice("a", 2025, "1"), _notice("b", 2025, "2")])
    assert result["summary"]["notice_count"] == 2


@pytest.mark.parametrize("value", ["", "   ", 7])
def test_rejects_blank_or_non_string_jurisdiction_id(value):
    with pytest.raises((TypeError, ValueError), match="jurisdiction_id"):
        compare_tax_levies([_notice(value, 2025, "1")])


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://records.example.gov/notice.pdf",
        "records.example.gov/notice.pdf",
        "https:///notice.pdf",
        "https://records.example.gov/a notice.pdf",
        "https://user:hunter2@records.example.gov/notice.pdf",
        "https://records.example.gov:99999/notice.pdf",
    ],
)
def test_rejects_invalid_notice_url(url):
    with pytest.raises(ValueError, match="notice_url"):
        compare_tax_levies([_notice("town", 2025, "1", notice_url=url)])


def test_rejects_non_string_notice_url():
    with pytest.raises(TypeError, match="notice_url"):
        compare_tax_levies([_notice("town", 2025, "1", notice_url=None)])


@pytest.mark.parametrize("field", ["notice_title", "published_at"])
def test_rejects_blank_optional_text(field):
    with pytest.raises(ValueError, match=field):
        compare_tax_levies([_notice("town", 2025, "1", **{field: " "})])
