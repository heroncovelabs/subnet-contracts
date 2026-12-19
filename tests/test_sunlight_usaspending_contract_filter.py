from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.usaspending_contract_filter import (
    PILOT_DISTRICTS,
    ContractAward,
    summarize_district_awards,
)


def _award(internal_id: str, **overrides) -> ContractAward:
    fields = {
        "award_id": internal_id.upper(),
        "generated_internal_id": f"CONT_AWD_{internal_id}",
        "recipient": "Hudson Valley Engineering LLC",
        "awarding_agency": "Department of Defense",
        "naics_code": "541330",
        "district": "NY-18",
        "obligation": "1000.00",
    }
    fields.update(overrides)
    return ContractAward(**fields)


@pytest.fixture
def awards() -> list[ContractAward]:
    return [
        _award("a1", obligation="250000.00"),
        _award("a2", awarding_agency="Department of Veterans Affairs", naics_code="621111", obligation=Decimal("75000.5")),
        _award("a3", naics_code="236220", obligation=12000),
        _award("a4", district="NY-01", obligation="999999.99"),
        _award("a5", district="WY-AL", awarding_agency="Department of the Interior", obligation="5000"),
        _award("a6", obligation="-1500.00"),
    ]


def test_pilot_districts_are_locked():
    assert PILOT_DISTRICTS == ("NY-18", "NY-01", "NY-12", "SC-01", "WY-AL")


def test_summary_filters_by_district_and_totals_exactly(awards):
    summary = summarize_district_awards(awards, district="NY-18")

    assert summary["district"] == "NY-18"
    assert summary["filters"] == {"agency": None, "naics": None, "min_obligation": None}
    assert summary["award_count"] == 4
    assert summary["total_obligation"] == Decimal("335500.50")
    assert [row["award_id"] for row in summary["awards"]] == ["A1", "A2", "A3", "A6"]
    assert summary["statement"] == "4 federal contract awards in NY-18 with $335,500.50 obligated."


def test_award_rows_carry_permalinks(awards):
    row = summarize_district_awards(awards, district="NY-18")["awards"][0]

    assert row == {
        "award_id": "A1",
        "recipient": "Hudson Valley Engineering LLC",
        "awarding_agency": "Department of Defense",
        "naics_code": "541330",
        "obligation": Decimal("250000.00"),
        "permalink": "https://www.usaspending.gov/award/CONT_AWD_a1",
    }


def test_breakdowns_by_agency_and_naics(awards):
    summary = summarize_district_awards(awards, district="NY-18")

    assert summary["by_agency"] == {
        "Department of Defense": {"award_count": 3, "total_obligation": Decimal("260500.00")},
        "Department of Veterans Affairs": {"award_count": 1, "total_obligation": Decimal("75000.50")},
    }
    assert list(summary["by_naics"]) == ["236220", "541330", "621111"]
    assert summary["by_naics"]["541330"] == {"award_count": 2, "total_obligation": Decimal("248500.00")}


def test_agency_filter_ignores_case_and_spacing(awards):
    summary = summarize_district_awards(awards, district="NY-18", agency="  department of  VETERANS affairs ")

    assert summary["filters"]["agency"] == "department of VETERANS affairs"
    assert [row["award_id"] for row in summary["awards"]] == ["A2"]


def test_naics_filter_matches_prefix(awards):
    assert summarize_district_awards(awards, district="NY-18", naics="54")["award_count"] == 2
    assert summarize_district_awards(awards, district="NY-18", naics="236220")["award_count"] == 1
    assert summarize_district_awards(awards, district="NY-18", naics="11")["award_count"] == 0


def test_min_obligation_is_inclusive(awards):
    summary = summarize_district_awards(awards, district="NY-18", min_obligation="$75,000.50")

    assert summary["filters"]["min_obligation"] == Decimal("75000.50")
    assert [row["award_id"] for row in summary["awards"]] == ["A1", "A2"]


def test_filters_combine(awards):
    summary = summarize_district_awards(
        awards, district="NY-18", agency="Department of Defense", naics="5413", min_obligation=0
    )

    assert [row["award_id"] for row in summary["awards"]] == ["A1"]


@pytest.mark.parametrize("spelling", ["NY-18", "ny18", "NY 18", " ny-18 "])
def test_district_spellings(awards, spelling):
    assert summarize_district_awards(awards, district=spelling)["district"] == "NY-18"


def test_wyoming_at_large_alias(awards):
    assert _award("w", district="WY-00").district == "WY-AL"
    summary = summarize_district_awards(awards, district="wy-al")

    assert summary["award_count"] == 1
    assert summary["statement"] == "1 federal contract award in WY-AL with $5,000.00 obligated."


def test_single_digit_district_is_zero_padded():
    assert _award("s", district="SC-1").district == "SC-01"


def test_empty_district_summary(awards):
    summary = summarize_district_awards(awards, district="NY-12")

    assert summary["award_count"] == 0
    assert summary["total_obligation"] == Decimal("0.00")
    assert summary["by_agency"] == {}
    assert summary["by_naics"] == {}
    assert summary["awards"] == []
    assert summary["statement"] == "0 federal contract awards in NY-12 with $0.00 obligated."


def test_negative_total_statement():
    summary = summarize_district_awards([_award("n", obligation="-1500")], district="NY-18")

    assert summary["total_obligation"] == Decimal("-1500.00")
    assert summary["statement"] == "1 federal contract award in NY-18 with -$1,500.00 obligated."


def test_sort_ties_break_on_award_id():
    awards = [_award("b", obligation=10), _award("a", obligation=10), _award("c", obligation=20)]

    assert [row["award_id"] for row in summarize_district_awards(awards, district="NY-18")["awards"]] == ["C", "A", "B"]


def test_accepts_generator_input(awards):
    assert summarize_district_awards((a for a in awards), district="NY-18")["award_count"] == 4


def test_summary_is_deterministic(awards):
    first = summarize_district_awards(awards, district="NY-18")
    second = summarize_district_awards(list(reversed(awards)), district="NY-18")

    assert first == second


def test_contract_award_normalizes_fields():
    award = _award("x", recipient="  Acme   Corp ", naics_code=" 541330 ", obligation=Decimal("12.5"))

    assert award.recipient == "Acme Corp"
    assert award.naics_code == "541330"
    assert award.obligation == Decimal("12.50")
    assert str(award.obligation) == "12.50"
    with pytest.raises(dataclasses.FrozenInstanceError):
        award.obligation = Decimal("1")  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    [
        {"award_id": " "},
        {"generated_internal_id": ""},
        {"generated_internal_id": "CONT/AWD"},
        {"recipient": None},
        {"awarding_agency": ""},
        {"naics_code": "5"},
        {"naics_code": "5413301"},
        {"naics_code": "54A"},
        {"district": "CA-12"},
        {"district": "New York 18"},
        {"obligation": "abc"},
        {"obligation": "NaN"},
        {"obligation": "1.005"},
    ],
)
def test_contract_award_rejects_invalid_values(overrides):
    with pytest.raises(ValueError):
        _award("bad", **overrides)


@pytest.mark.parametrize("obligation", [1.5, True, None, [1]])
def test_contract_award_rejects_inexact_obligation_types(obligation):
    with pytest.raises(TypeError):
        _award("bad", obligation=obligation)


def test_district_must_be_string():
    with pytest.raises(TypeError):
        _award("bad", district=18)
    with pytest.raises(TypeError):
        summarize_district_awards([], district=None)


def test_rejects_non_pilot_district_filter(awards):
    with pytest.raises(ValueError, match="must be one of"):
        summarize_district_awards(awards, district="TX-07")


@pytest.mark.parametrize(
    "filters",
    [{"agency": "  "}, {"naics": "x"}, {"min_obligation": "lots"}],
)
def test_rejects_invalid_filters(awards, filters):
    with pytest.raises(ValueError):
        summarize_district_awards(awards, district="NY-18", **filters)


def test_rejects_float_threshold(awards):
    with pytest.raises(TypeError):
        summarize_district_awards(awards, district="NY-18", min_obligation=1.0)


@pytest.mark.parametrize("bad", [{"award_id": "A1"}, "NY-18", b"x"])
def test_rejects_non_iterable_of_awards(bad):
    with pytest.raises(TypeError):
        summarize_district_awards(bad, district="NY-18")


def test_rejects_non_award_items():
    with pytest.raises(TypeError, match="award 0"):
        summarize_district_awards([{"award_id": "A1"}], district="NY-18")


def test_rejects_duplicate_internal_ids_even_outside_district():
    awards = [_award("d", district="SC-01"), _award("d", district="SC-01", award_id="OTHER")]

    with pytest.raises(ValueError, match="duplicate generated_internal_id"):
        summarize_district_awards(awards, district="NY-18")
