"""Deterministic tests for the fiscal-year rollover tracker."""

from __future__ import annotations

import copy
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight import fiscal_year_rollover_tracker as rollover
from subnet_contracts.sunlight.fiscal_year_rollover_tracker import (
    CARRY_OVER_BASES,
    LINE_STATUSES,
    BudgetLine,
    RolloverLine,
    RolloverReport,
    track_fiscal_year_rollover,
)


def _by_id(report: RolloverReport) -> dict[str, RolloverLine]:
    return {line.line_id: line for line in report.lines}


# --- public API -----------------------------------------------------------


def test_public_api_exports():
    assert set(rollover.__all__) == {
        "CARRY_OVER_BASES",
        "LINE_STATUSES",
        "BudgetLine",
        "RolloverLine",
        "RolloverReport",
        "track_fiscal_year_rollover",
    }
    assert LINE_STATUSES == ("unspent", "over_encumbered", "fully_encumbered")
    assert CARRY_OVER_BASES == ("unspent", "unspent_excluding_capital", "none")


def test_module_uses_only_the_standard_library():
    import ast
    from pathlib import Path

    source = Path(rollover.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {
        "__future__",
        "collections",
        "dataclasses",
        "decimal",
        "typing",
    }


def test_small_decimal_context_does_not_change_results():
    with localcontext() as ctx:
        ctx.prec = 5
        report = track_fiscal_year_rollover(
            [BudgetLine("a", Decimal("12345678901234567890.01"), "0.01")],
            from_year=2026,
            to_year=2027,
        )
        assert ctx.prec == 5
    assert report.total_unspent == Decimal("12345678901234567890.00")


# --- BudgetLine -----------------------------------------------------------


def test_budget_line_normalizes_fields():
    line = BudgetLine(
        "  police-patrol ",
        " 1250000.50 ",
        encumbered=" 1200000.00 ",
        description=" Police   patrol ",
        category="  Capital  ",
    )
    assert line.line_id == "police-patrol"
    assert line.appropriated == Decimal("1250000.50")
    assert line.encumbered == Decimal("1200000.00")
    assert line.description == "Police patrol"
    assert line.category == "capital"
    assert line.unspent == Decimal("50000.50")
    assert line.over_encumbered == 0
    assert line.classify() == "unspent"
    assert line.status == "unspent"


def test_budget_line_defaults_and_integer_identity():
    line = BudgetLine(2900, 100)
    assert line.line_id == "2900"
    assert line.appropriated == Decimal(100)
    assert line.encumbered == 0
    assert line.description is None
    assert line.category is None
    assert line.unspent == 100
    assert line.status == "unspent"


def test_budget_line_signed_zero_is_canonical():
    line = BudgetLine("1", "-0.00", encumbered=Decimal("-0"))
    assert str(line.appropriated) == "0"
    assert str(line.encumbered) == "0"
    assert line.status == "fully_encumbered"


def test_budget_line_balances_are_exact_for_large_mixed_scale_amounts():
    line = BudgetLine(
        "x",
        "12345678901234567890123456789.01",
        encumbered="12345678901234567890123456789.015",
    )
    assert line.unspent == 0
    assert line.over_encumbered == Decimal("0.005")
    assert line.status == "over_encumbered"


def test_budget_line_allows_negative_and_sub_cent_amounts():
    line = BudgetLine("correction", "-80.125", encumbered="-30.25")
    assert line.unspent == 0
    assert line.over_encumbered == Decimal("49.875")
    assert line.status == "over_encumbered"


def test_budget_line_is_frozen_and_hashable():
    line = BudgetLine("a", 10, 10, "A")
    assert hash(line) == hash(BudgetLine("a", Decimal(10), Decimal(10), "A"))
    with pytest.raises(AttributeError):
        line.appropriated = 20  # type: ignore[misc]


@pytest.mark.parametrize("line_id", [None, 1.5, True, [1], ("a",)])
def test_budget_line_rejects_identifier_of_wrong_type(line_id):
    with pytest.raises(TypeError, match="line_id"):
        BudgetLine(line_id, 10)


@pytest.mark.parametrize("line_id", ["", "   ", "\t\n"])
def test_budget_line_rejects_blank_identifier(line_id):
    with pytest.raises(ValueError, match="line_id"):
        BudgetLine(line_id, 10)


@pytest.mark.parametrize("amount", [1.5, True, None, [1], float("nan")])
@pytest.mark.parametrize("field", ["appropriated", "encumbered"])
def test_budget_line_rejects_amount_of_wrong_type(field, amount):
    kwargs = {"appropriated": 10, field: amount}
    with pytest.raises(TypeError, match=field):
        BudgetLine("a", **kwargs)


@pytest.mark.parametrize(
    "amount",
    [
        "",
        "  ",
        "abc",
        "NaN",
        "Infinity",
        "-inf",
        "12,000",
        "$100",
        "1.2.3",
        Decimal("sNaN"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ],
)
@pytest.mark.parametrize("field", ["appropriated", "encumbered"])
def test_budget_line_rejects_invalid_amount_values(field, amount):
    kwargs = {"appropriated": 10, field: amount}
    with pytest.raises(ValueError, match=field):
        BudgetLine("a", **kwargs)


def test_budget_line_rejects_wrong_description_and_category():
    with pytest.raises(TypeError, match="description"):
        BudgetLine("a", 10, description=7)
    with pytest.raises(TypeError, match="category"):
        BudgetLine("a", 10, category=7)
    with pytest.raises(ValueError, match="category"):
        BudgetLine("a", 10, category="   ")
    assert BudgetLine("a", 10, description="   ").description is None


# --- track_fiscal_year_rollover: happy path --------------------------------


def test_rollover_classifies_and_sorts_lines():
    report = track_fiscal_year_rollover(
        [
            BudgetLine("police", "1250000.00", "1100000.00", "Police patrol"),
            BudgetLine("parks", Decimal("300000"), Decimal("300000.00")),
            BudgetLine("fire", 980000, "1015000.25", "Fire apparatus"),
            BudgetLine("library", "50000.00"),
        ],
        from_year=2026,
        to_year=2027,
    )
    assert isinstance(report, RolloverReport)
    assert report.from_year == 2026
    assert report.to_year == 2027
    assert report.carry_over_basis == "unspent"
    assert report.line_count == 4
    assert [line.line_id for line in report.lines] == [
        "fire",
        "library",
        "parks",
        "police",
    ]

    by_id = _by_id(report)
    police = by_id["police"]
    assert police.appropriated == Decimal("1250000.00")
    assert police.encumbered == Decimal("1100000.00")
    assert police.unspent == Decimal("150000.00")
    assert police.over_encumbered == 0
    assert police.balance == Decimal("150000.00")
    assert police.status == "unspent"
    assert police.carry_over == Decimal("150000.00")
    assert police.carry_over_for == Decimal("150000.00")
    assert police.is_unspent and police.flagged
    assert not police.is_over_encumbered and not police.is_fully_encumbered
    assert police.next_year_balance == 0
    assert police.description == "Police patrol"

    parks = by_id["parks"]
    assert parks.unspent == 0
    assert parks.over_encumbered == 0
    assert parks.balance == 0
    assert parks.status == "fully_encumbered"
    assert parks.carry_over == 0
    assert not parks.flagged
    assert parks.is_fully_encumbered

    fire = by_id["fire"]
    assert fire.unspent == 0
    assert fire.over_encumbered == Decimal("35000.25")
    assert fire.balance == Decimal("-35000.25")
    assert fire.status == "over_encumbered"
    assert fire.carry_over == 0
    assert fire.is_over_encumbered and fire.flagged
    assert str(fire.over_encumbered) == "35000.25"

    library = by_id["library"]
    assert library.encumbered == 0
    assert library.unspent == Decimal("50000.00")
    assert library.carry_over == Decimal("50000.00")


def test_rollover_totals_and_flags():
    report = track_fiscal_year_rollover(
        [
            BudgetLine("police", "1250000.00", "1100000.00"),
            BudgetLine("parks", Decimal("300000"), Decimal("300000.00")),
            BudgetLine("fire", 980000, "1015000.25"),
            BudgetLine("library", "50000.00"),
        ],
        from_year=2026,
        to_year=2027,
    )
    assert report.total_appropriated == Decimal("2580000.00")
    assert report.total_encumbered == Decimal("2415000.25")
    assert report.total_unspent == Decimal("200000.00")
    assert report.total_over_encumbered == Decimal("35000.25")
    assert report.total_balance == Decimal("164999.75")
    assert report.total_carry_over == Decimal("200000.00")
    assert report.total_balance == report.total_appropriated - report.total_encumbered
    assert report.unspent == report.total_unspent
    assert report.over_encumbered == report.total_over_encumbered
    assert report.carry_over == report.total_carry_over

    assert report.flags == ("fire", "library", "police")
    assert report.unspent_ids == ("library", "police")
    assert report.over_encumbered_ids == ("fire",)
    assert [line.line_id for line in report.unspent_lines] == ["library", "police"]
    assert [line.line_id for line in report.over_encumbered_lines] == ["fire"]
    assert [line.line_id for line in report.fully_encumbered_lines] == ["parks"]


def test_mapping_inputs_and_key_aliases():
    report = track_fiscal_year_rollover(
        [
            {"line_id": "a", "appropriated": "100.00", "encumbered": "60.00"},
            {"code": 2900, "appropriated": 40, "encumbrance": "45"},
            {"id": " c ", "appropriated": "10", "encumbered_amount": "10"},
        ],
        from_year=2026,
        to_year=2027,
    )
    by_id = _by_id(report)
    assert list(by_id) == ["2900", "a", "c"]
    assert by_id["a"].unspent == Decimal("40.00")
    assert by_id["2900"].over_encumbered == Decimal("5")
    assert by_id["2900"].status == "over_encumbered"
    assert by_id["c"].status == "fully_encumbered"
    # ``line_id`` takes precedence over ``code`` and ``id``.
    mixed = track_fiscal_year_rollover(
        [{"line_id": "x", "id": "y", "code": "z", "appropriated": 5}],
        from_year=2026,
        to_year=2027,
    )
    assert [line.line_id for line in mixed.lines] == ["x"]
    assert mixed.lines[0].unspent == 5


def test_budget_lines_and_mappings_may_be_mixed():
    report = track_fiscal_year_rollover(
        [
            BudgetLine("a", 100, 90),
            {"line_id": "b", "appropriated": 100, "encumbered": 110},
        ],
        from_year=2026,
        to_year=2027,
    )
    assert report.flags == ("a", "b")
    assert report.total_unspent == 10
    assert report.total_over_encumbered == 10


def test_tuple_and_generator_inputs_are_accepted():
    lines = (BudgetLine("b", 1, 0), BudgetLine("a", 2, 0))
    from_tuple = track_fiscal_year_rollover(lines, from_year=2026, to_year=2027)
    from_generator = track_fiscal_year_rollover(
        (line for line in reversed(lines)), from_year=2026, to_year=2027
    )
    assert from_tuple == from_generator
    assert [line.line_id for line in from_tuple.lines] == ["a", "b"]


def test_empty_input_yields_zero_totals():
    report = track_fiscal_year_rollover([], from_year=2026, to_year=2027)
    assert report.lines == ()
    assert report.flags == ()
    assert report.line_count == 0
    assert report.total_appropriated == 0
    assert report.total_encumbered == 0
    assert report.total_unspent == 0
    assert report.total_over_encumbered == 0
    assert report.total_balance == 0
    assert report.total_carry_over == 0
    assert isinstance(report.total_unspent, Decimal)
    assert report.unspent_lines == ()
    assert report.over_encumbered_lines == ()
    assert report.fully_encumbered_lines == ()


def test_report_and_line_are_frozen():
    report = track_fiscal_year_rollover(
        [BudgetLine("a", 10, 4)], from_year=2026, to_year=2027
    )
    assert isinstance(report.lines, tuple)
    assert isinstance(report.lines[0], RolloverLine)
    with pytest.raises(AttributeError):
        report.from_year = 2030  # type: ignore[misc]
    with pytest.raises(AttributeError):
        report.lines[0].carry_over = 0  # type: ignore[misc]
    with pytest.raises(AttributeError):
        report.lines += ()  # type: ignore[misc]


def test_result_is_deterministic_regardless_of_input_order():
    lines = [
        BudgetLine("z", "10.005", "4.00"),
        BudgetLine("a", 5, 9),
        BudgetLine("m", 100, 100),
    ]
    first = track_fiscal_year_rollover(lines, from_year=2026, to_year=2027)
    second = track_fiscal_year_rollover(
        list(reversed(lines)), from_year=2026, to_year=2027
    )
    assert first == second
    assert [line.line_id for line in first.lines] == ["a", "m", "z"]


# --- carry-over bases ------------------------------------------------------


def _mixed_lines():
    return [
        BudgetLine("operating", 1000, 700, category="operating"),
        BudgetLine("capital", 5000, 4000, category="capital"),
        BudgetLine("uncategorised", 200, 100),
        BudgetLine("over", 100, 150, category="operating"),
        BudgetLine("exact", 50, 50, category="capital"),
    ]


def test_default_basis_carries_every_unspent_balance():
    report = track_fiscal_year_rollover(
        _mixed_lines(), from_year=2026, to_year=2027
    )
    carry = {line.line_id: line.carry_over for line in report.lines}
    assert carry == {
        "capital": 1000,
        "exact": 0,
        "operating": 300,
        "over": 0,
        "uncategorised": 100,
    }
    assert report.total_carry_over == 1400
    assert report.total_unspent == 1400


def test_excluding_capital_basis_skips_capital_category_only():
    report = track_fiscal_year_rollover(
        _mixed_lines(),
        from_year=2026,
        to_year=2027,
        carry_over_basis="unspent_excluding_capital",
    )
    assert report.carry_over_basis == "unspent_excluding_capital"
    carry = {line.line_id: line.carry_over for line in report.lines}
    assert carry == {
        "capital": 0,
        "exact": 0,
        "operating": 300,
        "over": 0,
        "uncategorised": 100,
    }
    assert report.total_carry_over == 400
    # The unspent balances are still reported on the lines and in totals.
    assert _by_id(report)["capital"].unspent == 1000
    assert _by_id(report)["capital"].next_year_balance == 1000
    assert report.total_unspent == 1400


def test_category_matching_is_case_and_space_insensitive():
    report = track_fiscal_year_rollover(
        [
            BudgetLine("a", 100, 0, category="  Capital "),
            BudgetLine("b", 100, 0, category="CAPITAL"),
            BudgetLine("c", 100, 0, category="capital-outlay"),
        ],
        from_year=2026,
        to_year=2027,
        carry_over_basis="UNSPENT_EXCLUDING_CAPITAL",
    )
    assert report.carry_over_basis == "unspent_excluding_capital"
    carry = {line.line_id: line.carry_over for line in report.lines}
    assert carry == {"a": 0, "b": 0, "c": 100}


def test_none_basis_carries_nothing_forward():
    report = track_fiscal_year_rollover(
        _mixed_lines(), from_year=2026, to_year=2027, carry_over_basis="none"
    )
    assert report.carry_over_basis == "none"
    assert all(line.carry_over == 0 for line in report.lines)
    assert report.total_carry_over == 0
    assert report.total_unspent == 1400
    assert _by_id(report)["operating"].next_year_balance == 300


# --- multi-year gaps -------------------------------------------------------


def test_carry_over_scales_with_year_gap():
    report = track_fiscal_year_rollover(
        [BudgetLine("a", "100.25", "60.00"), BudgetLine("b", 10, 12)],
        from_year=2024,
        to_year=2027,
    )
    by_id = _by_id(report)
    assert by_id["a"].carry_over == Decimal("120.75")
    assert by_id["a"].unspent == Decimal("40.25")
    assert by_id["a"].next_year_balance == Decimal("-80.50")
    assert by_id["b"].carry_over == 0
    assert report.total_carry_over == Decimal("120.75")
    # Balances themselves are not multiplied.
    assert report.total_unspent == Decimal("40.25")
    assert report.total_over_encumbered == 2


def test_adjacent_years_carry_the_balance_once():
    report = track_fiscal_year_rollover(
        [BudgetLine("a", "40.25", "0.00")], from_year=2026, to_year=2027
    )
    assert report.lines[0].carry_over == Decimal("40.25")
    assert report.lines[0].next_year_balance == 0


# --- edge cases ------------------------------------------------------------


def test_zero_appropriation_with_encumbrance_is_over_encumbered():
    report = track_fiscal_year_rollover(
        [BudgetLine("a", 0, "0.01"), BudgetLine("b", 0, 0)],
        from_year=2026,
        to_year=2027,
    )
    by_id = _by_id(report)
    assert by_id["a"].status == "over_encumbered"
    assert by_id["a"].over_encumbered == Decimal("0.01")
    assert by_id["a"].balance == Decimal("-0.01")
    assert by_id["b"].status == "fully_encumbered"
    assert report.flags == ("a",)


def test_sub_cent_balances_are_kept_exact():
    report = track_fiscal_year_rollover(
        [BudgetLine("m", "0.130", "0.125")], from_year=2026, to_year=2027
    )
    line = report.lines[0]
    assert line.unspent == Decimal("0.005")
    assert line.carry_over == Decimal("0.005")
    assert str(line.balance) == "0.005"


def test_large_mixed_scale_totals_are_exact():
    big = "123456789012345678901234567890.01"
    report = track_fiscal_year_rollover(
        [
            BudgetLine("a", big, "0"),
            BudgetLine("b", "0.0000001", "0"),
            BudgetLine("c", "1", "2.50"),
        ],
        from_year=2026,
        to_year=2027,
    )
    assert report.total_appropriated == Decimal(
        "123456789012345678901234567891.0100001"
    )
    assert report.total_unspent == Decimal("123456789012345678901234567890.0100001")
    assert report.total_encumbered == Decimal("2.50")
    assert report.total_over_encumbered == Decimal("1.50")
    assert report.total_balance == Decimal("123456789012345678901234567888.5100001")


def test_negative_amounts_are_kept_exact():
    report = track_fiscal_year_rollover(
        [BudgetLine("a", "-100", "-60"), BudgetLine("b", -10, -30)],
        from_year=2026,
        to_year=2027,
    )
    by_id = _by_id(report)
    assert by_id["a"].balance == Decimal("-40")
    assert by_id["a"].status == "over_encumbered"
    assert by_id["a"].unspent == 0
    assert by_id["b"].balance == Decimal("20")
    assert by_id["b"].status == "unspent"
    assert by_id["b"].carry_over == 20


def test_identifiers_are_sorted_as_trimmed_strings():
    report = track_fiscal_year_rollover(
        [BudgetLine(" 10 ", 1), BudgetLine("2", 1), BudgetLine(" a", 1)],
        from_year=2026,
        to_year=2027,
    )
    assert [line.line_id for line in report.lines] == ["10", "2", "a"]


def test_integer_and_string_identities_collide():
    with pytest.raises(ValueError, match="duplicate"):
        track_fiscal_year_rollover(
            [BudgetLine(2900, 1), BudgetLine("2900", 2)],
            from_year=2026,
            to_year=2027,
        )


def test_inputs_are_not_mutated():
    lines = [
        {"line_id": "b", "appropriated": " 110 ", "encumbered": "100"},
        {"code": 2900, "appropriated": 50, "description": " Roads "},
        BudgetLine("a", 10, 4),
    ]
    snapshot = copy.deepcopy(lines)
    report = track_fiscal_year_rollover(lines, from_year=2026, to_year=2027)
    assert lines == snapshot
    assert [line.line_id for line in report.lines] == ["2900", "a", "b"]
    assert report.lines[0].description == "Roads"


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize("lines", ["text", b"bytes", bytearray(b"x"), {"a": 1}, 5, None])
def test_rejects_non_iterable_or_textual_input(lines):
    with pytest.raises(TypeError, match="lines"):
        track_fiscal_year_rollover(lines, from_year=2026, to_year=2027)


def test_rejects_non_line_entries():
    with pytest.raises(TypeError, match=r"lines\[1\]"):
        track_fiscal_year_rollover(
            [BudgetLine("a", 1), ["b", 2]], from_year=2026, to_year=2027
        )


@pytest.mark.parametrize("field", ["line_id", "appropriated"])
def test_rejects_missing_mapping_field(field):
    entry = {"line_id": "a", "appropriated": 10}
    del entry[field]
    with pytest.raises(ValueError, match=f"missing {field}"):
        track_fiscal_year_rollover([entry], from_year=2026, to_year=2027)


def test_rejects_mapping_without_any_identifier_alias():
    with pytest.raises(ValueError, match="missing line_id"):
        track_fiscal_year_rollover(
            [{"appropriated": 10}], from_year=2026, to_year=2027
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"from_year": 2026, "to_year": 2026},
        {"from_year": 2027, "to_year": 2026},
        {"from_year": 2028, "to_year": 2026},
    ],
)
def test_rejects_non_increasing_years(kwargs):
    with pytest.raises(ValueError, match="greater than"):
        track_fiscal_year_rollover([], **kwargs)


@pytest.mark.parametrize("field", ["from_year", "to_year"])
@pytest.mark.parametrize("value", ["2026", 2026.0, True, None, Decimal(2026)])
def test_rejects_year_of_wrong_type(field, value):
    kwargs = {"from_year": 2026, "to_year": 2027}
    kwargs[field] = value
    with pytest.raises(TypeError, match=field):
        track_fiscal_year_rollover([], **kwargs)


@pytest.mark.parametrize("field", ["from_year", "to_year"])
@pytest.mark.parametrize("value", [0, -1, -2026])
def test_rejects_non_positive_year(field, value):
    kwargs = {"from_year": 2026, "to_year": 2027}
    kwargs[field] = value
    with pytest.raises(ValueError, match=field):
        track_fiscal_year_rollover([], **kwargs)


def test_years_are_keyword_only():
    with pytest.raises(TypeError):
        track_fiscal_year_rollover([], 2026, 2027)  # type: ignore[misc]
    with pytest.raises(TypeError):
        track_fiscal_year_rollover([], 2026, to_year=2027)  # type: ignore[misc]


@pytest.mark.parametrize(
    "basis", ["fiscal", "", "   ", "full", "unspent capital", "capital"]
)
def test_rejects_unknown_carry_over_basis(basis):
    with pytest.raises(ValueError, match="carry_over_basis"):
        track_fiscal_year_rollover(
            [], from_year=2026, to_year=2027, carry_over_basis=basis
        )


@pytest.mark.parametrize("basis", [None, 1, True])
def test_rejects_non_string_carry_over_basis(basis):
    with pytest.raises(TypeError, match="carry_over_basis"):
        track_fiscal_year_rollover(
            [], from_year=2026, to_year=2027, carry_over_basis=basis
        )
