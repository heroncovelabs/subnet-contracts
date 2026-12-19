from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.budget_hearing_tracker import (
    ADOPTION,
    AMENDMENT,
    PUBLIC_HEARING,
    TENTATIVE_FILING,
    BudgetLineItem,
    BudgetMilestone,
    BudgetYear,
    compare_budget_years,
    render_budget_summary_md,
)


def _year(fiscal_year, items, milestones=(), jurisdiction="Teton County, WY"):
    return BudgetYear(jurisdiction, fiscal_year, tuple(items), tuple(milestones))


def _calendar():
    return (
        BudgetMilestone(ADOPTION, date(2026, 6, 20), "Resolution 2026-41"),
        BudgetMilestone(PUBLIC_HEARING, date(2026, 6, 2)),
        BudgetMilestone(TENTATIVE_FILING, date(2026, 5, 15)),
        BudgetMilestone(AMENDMENT, date(2026, 6, 9), "Fire apparatus | reserve"),
    )


@pytest.fixture
def comparison():
    prior = _year(
        "FY2026",
        [
            BudgetLineItem("1100", "Police", "1250000.00"),
            BudgetLineItem("1200", "Fire", Decimal("980000")),
            BudgetLineItem("1300", "Parks", 300000),
            BudgetLineItem("1400", "Library", "50000.00"),
        ],
    )
    proposed = _year(
        "FY2027",
        [
            BudgetLineItem("1100", "Police", "1312500.00"),
            BudgetLineItem("1200", "Fire", "931000.00"),
            BudgetLineItem("1300", "Parks", "300000.00"),
            BudgetLineItem("1500", "Broadband", "75000.00"),
        ],
        _calendar(),
    )
    return compare_budget_years(prior, proposed)


# --- line items ---------------------------------------------------------------


def test_line_item_normalizes_amount_and_text():
    item = BudgetLineItem(" 1100 ", "  Police   patrol ", "  1250000.50 ", fund=" General ")
    assert item.code == "1100"
    assert item.description == "Police patrol"
    assert item.amount == Decimal("1250000.50")
    assert item.fund == "General"


def test_line_item_canonicalizes_negative_zero():
    assert str(BudgetLineItem("1", "x", "-0.00").amount) == "0"


@pytest.mark.parametrize("amount", [1.5, True, None, ["1"]])
def test_line_item_rejects_non_decimal_types(amount):
    with pytest.raises(TypeError):
        BudgetLineItem("1", "x", amount)


@pytest.mark.parametrize("amount", ["abc", "", "NaN", "Infinity", Decimal("-Inf")])
def test_line_item_rejects_invalid_amounts(amount):
    with pytest.raises(ValueError):
        BudgetLineItem("1", "x", amount)


@pytest.mark.parametrize("field", ["code", "description"])
def test_line_item_rejects_blank_text(field):
    kwargs = {"code": "1", "description": "x", "amount": 1, field: "   "}
    with pytest.raises(ValueError):
        BudgetLineItem(**kwargs)


# --- milestones -----------------------------------------------------------------


def test_milestones_sorted_and_stage_tracked():
    year = _year("FY2027", [], _calendar())
    assert [m.kind for m in year.milestones] == [
        TENTATIVE_FILING,
        PUBLIC_HEARING,
        AMENDMENT,
        ADOPTION,
    ]
    assert year.stage == ADOPTION
    assert year.is_adopted
    assert year.milestones_of(AMENDMENT)[0].note == "Fire apparatus | reserve"


def test_stage_progression_before_adoption():
    assert _year("FY2027", []).stage is None
    filed = _year("FY2027", [], [BudgetMilestone(TENTATIVE_FILING, date(2026, 5, 1))])
    assert filed.stage == TENTATIVE_FILING
    assert not filed.is_adopted


def test_multiple_hearings_and_amendments_allowed():
    year = _year(
        "FY2027",
        [],
        [
            BudgetMilestone(TENTATIVE_FILING, date(2026, 5, 1)),
            BudgetMilestone(PUBLIC_HEARING, date(2026, 5, 10)),
            BudgetMilestone(AMENDMENT, date(2026, 5, 12)),
            BudgetMilestone(PUBLIC_HEARING, date(2026, 5, 20)),
            BudgetMilestone(AMENDMENT, date(2026, 5, 25)),
        ],
    )
    assert len(year.milestones_of(PUBLIC_HEARING)) == 2
    assert year.stage == AMENDMENT


def test_same_day_milestones_ordered_by_process():
    day = date(2026, 6, 1)
    year = _year(
        "FY2027",
        [],
        [BudgetMilestone(ADOPTION, day), BudgetMilestone(PUBLIC_HEARING, day)],
    )
    assert year.stage == ADOPTION


@pytest.mark.parametrize(
    "milestones, message",
    [
        (
            [
                BudgetMilestone(PUBLIC_HEARING, date(2026, 5, 1)),
                BudgetMilestone(TENTATIVE_FILING, date(2026, 5, 2)),
            ],
            "tentative_filing must precede",
        ),
        (
            [
                BudgetMilestone(PUBLIC_HEARING, date(2026, 5, 1)),
                BudgetMilestone(ADOPTION, date(2026, 5, 2)),
                BudgetMilestone(AMENDMENT, date(2026, 5, 3)),
            ],
            "adoption must be the final",
        ),
        (
            [BudgetMilestone(ADOPTION, date(2026, 5, 2))],
            "requires a public hearing",
        ),
        (
            [
                BudgetMilestone(TENTATIVE_FILING, date(2026, 5, 1)),
                BudgetMilestone(TENTATIVE_FILING, date(2026, 5, 2)),
            ],
            "only once",
        ),
    ],
)
def test_invalid_milestone_calendars_rejected(milestones, message):
    with pytest.raises(ValueError, match=message):
        _year("FY2027", [], milestones)


def test_milestone_validation():
    with pytest.raises(ValueError):
        BudgetMilestone("veto", date(2026, 1, 1))
    with pytest.raises(TypeError):
        BudgetMilestone(ADOPTION, "2026-01-01")
    with pytest.raises(TypeError):
        BudgetMilestone(ADOPTION, datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        _year("FY2027", []).milestones_of("veto")


def test_budget_year_rejects_duplicate_codes_and_bad_entries():
    with pytest.raises(ValueError, match="duplicate"):
        _year("FY2027", [BudgetLineItem("1", "a", 1), BudgetLineItem("1", "b", 2)])
    with pytest.raises(TypeError):
        _year("FY2027", [{"code": "1"}])
    with pytest.raises(TypeError):
        _year("FY2027", [], ["adoption"])
    with pytest.raises(ValueError):
        _year(" ", [])


# --- comparison -------------------------------------------------------------------


def test_compare_line_deltas(comparison):
    by_code = {line.code: line for line in comparison.lines}
    assert [line.code for line in comparison.lines] == ["1100", "1200", "1300", "1400", "1500"]

    police = by_code["1100"]
    assert police.status == "changed"
    assert police.delta == Decimal("62500.00")
    assert police.percent == Decimal("5.00")

    fire = by_code["1200"]
    assert fire.delta == Decimal("-49000.00")
    assert fire.percent == Decimal("-5.00")

    parks = by_code["1300"]
    assert parks.status == "unchanged"
    assert parks.delta == 0
    assert parks.percent == Decimal("0.00")

    library = by_code["1400"]
    assert library.status == "removed"
    assert library.proposed is None
    assert library.delta == Decimal("-50000.00")
    assert library.percent == Decimal("-100.00")

    broadband = by_code["1500"]
    assert broadband.status == "added"
    assert broadband.prior is None
    assert broadband.delta == Decimal("75000.00")
    assert broadband.percent is None


def test_compare_totals(comparison):
    assert comparison.prior_total == Decimal("2580000.00")
    assert comparison.proposed_total == Decimal("2618500.00")
    assert comparison.total_delta == Decimal("38500.00")
    assert comparison.total_percent == Decimal("1.49")
    assert comparison.prior_year == "FY2026"
    assert comparison.proposed_year == "FY2027"
    assert comparison.milestones[-1].kind == ADOPTION


def test_percent_rounds_half_even():
    # 1/8 % = 0.125 -> 0.12 ; 3/8 % = 0.375 -> 0.38
    prior = _year("FY1", [BudgetLineItem("a", "A", 800), BudgetLineItem("b", "B", 800)])
    proposed = _year("FY2", [BudgetLineItem("a", "A", "801"), BudgetLineItem("b", "B", "803")])
    lines = compare_budget_years(prior, proposed).lines
    assert lines[0].percent == Decimal("0.12")
    assert lines[1].percent == Decimal("0.38")


def test_negative_prior_uses_absolute_base():
    prior = _year("FY1", [BudgetLineItem("t", "Transfer", "-200")])
    proposed = _year("FY2", [BudgetLineItem("t", "Transfer", "-100")])
    line = compare_budget_years(prior, proposed).lines[0]
    assert line.delta == Decimal("100")
    assert line.percent == Decimal("50.00")


def test_zero_prior_and_empty_years():
    prior = _year("FY1", [BudgetLineItem("z", "Zero", 0)])
    proposed = _year("FY2", [BudgetLineItem("z", "Zero", "10.00")])
    result = compare_budget_years(prior, proposed)
    assert result.lines[0].percent is None
    assert result.total_percent is None

    empty = compare_budget_years(_year("FY1", []), _year("FY2", []))
    assert empty.lines == ()
    assert empty.total_delta == 0
    assert empty.total_percent is None


def test_large_amounts_stay_exact():
    big = "123456789012345678901234567890.01"
    prior = _year("FY1", [BudgetLineItem("x", "X", big)])
    proposed = _year("FY2", [BudgetLineItem("x", "X", big[:-1] + "2")])
    assert compare_budget_years(prior, proposed).lines[0].delta == Decimal("0.01")


def test_compare_rejects_mismatched_inputs():
    a = _year("FY1", [])
    with pytest.raises(ValueError, match="jurisdiction"):
        compare_budget_years(a, _year("FY2", [], jurisdiction="Bluffton, SC"))
    with pytest.raises(ValueError, match="different fiscal years"):
        compare_budget_years(a, _year("FY1", []))
    with pytest.raises(TypeError):
        compare_budget_years([], a)


# --- rendering ------------------------------------------------------------------


def test_render_markdown(comparison):
    md = render_budget_summary_md(comparison)
    assert md.startswith("# Teton County, WY budget: FY2027 vs FY2026\n")
    assert "| 2026-05-15 | Tentative budget filed |  |" in md
    assert "| 2026-06-09 | Amendment | Fire apparatus \\| reserve |" in md
    assert "| 2026-06-20 | Adopted | Resolution 2026-41 |" in md
    assert "| 1100 | Police | $1,250,000.00 | $1,312,500.00 | +$62,500.00 | +5.00% | changed |" in md
    assert "| 1200 | Fire | $980,000.00 | $931,000.00 | -$49,000.00 | -5.00% | changed |" in md
    assert "| 1300 | Parks | $300,000.00 | $300,000.00 | $0.00 | 0.00% | unchanged |" in md
    assert "| 1400 | Library | $50,000.00 | — | -$50,000.00 | -100.00% | removed |" in md
    assert "| 1500 | Broadband | — | $75,000.00 | +$75,000.00 | n/a | added |" in md
    assert md.endswith(
        "| **Total** | | $2,580,000.00 | $2,618,500.00 | +$38,500.00 | +1.49% | |\n"
    )


def test_render_is_deterministic_and_keeps_sub_cent_precision(comparison):
    assert render_budget_summary_md(comparison) == render_budget_summary_md(comparison)
    prior = _year("FY1", [BudgetLineItem("m", "Mill|rate", "0.125")])
    proposed = _year("FY2", [BudgetLineItem("m", "Mill|rate", "0.130")])
    md = render_budget_summary_md(compare_budget_years(prior, proposed))
    assert "No milestones recorded." in md
    assert "| m | Mill\\|rate | $0.125 | $0.130 | +$0.005 | +4.00% | changed |" in md


def test_render_rejects_non_comparison():
    with pytest.raises(TypeError):
        render_budget_summary_md({"lines": []})
