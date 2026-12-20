"""Deterministic tests for multi-year appropriation variance tracking."""

from __future__ import annotations

import ast
import copy
import dataclasses
import itertools
from decimal import Decimal, Inexact, localcontext
from pathlib import Path

import pytest

import subnet_contracts.sunlight.multi_year_appropriation_variance_tracker as tracker
from subnet_contracts.sunlight.multi_year_appropriation_variance_tracker import (
    STATUS_ON_TARGET,
    STATUS_OVERSPENT,
    STATUS_UNDERSPENT,
    VARIANCE_STATUSES,
    AppropriationVariance,
    trackMultiYearAppropriationVariance,
)

# (fiscal_year, appropriated, actual, record id)
SAMPLE = [
    (2024, "1000000.00", "950000.00", "police"),
    (2024, "500000.00", "600000.00", "fire"),
    (2025, "1100000", "1150000", "police"),
    (2026, "1000000", "1000000", "police"),
]


def _record(fiscal_year, appropriated, actual=None, appropriation_id=None, **extra):
    record = {"fiscal_year": fiscal_year, "appropriated": appropriated}
    if actual is not None:
        record["actual"] = actual
    if appropriation_id is not None:
        record["appropriation_id"] = appropriation_id
    record.update(extra)
    return record


def _sample_records():
    return [
        _record(year, appropriated, actual, appropriation_id=ident)
        for year, appropriated, actual, ident in SAMPLE
    ]


def _by_year(result):
    return {item.fiscal_year: item for item in result["variances"]}


# --- public API -------------------------------------------------------------


def test_public_api_exports():
    assert tracker.__all__ == [
        "STATUS_ON_TARGET",
        "STATUS_OVERSPENT",
        "STATUS_UNDERSPENT",
        "VARIANCE_STATUSES",
        "AppropriationVariance",
        "trackMultiYearAppropriationVariance",
    ]
    assert VARIANCE_STATUSES == ("overspent", "underspent", "on_target")
    assert (STATUS_OVERSPENT, STATUS_UNDERSPENT, STATUS_ON_TARGET) == VARIANCE_STATUSES


def test_module_uses_only_the_standard_library():
    source = Path(tracker.__file__).read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "collections", "dataclasses", "decimal", "re", "typing"}


def test_module_docstring_documents_the_entry_points():
    doc = tracker.__doc__
    assert doc
    assert "trackMultiYearAppropriationVariance" in doc
    assert "AppropriationVariance" in doc


# --- happy paths ------------------------------------------------------------


def test_sample_per_year_metrics():
    result = trackMultiYearAppropriationVariance(_sample_records())
    assert result["fiscal_years"] == (2024, 2025, 2026)
    by_year = _by_year(result)
    assert sorted(by_year) == [2024, 2025, 2026]

    y2024 = by_year[2024]
    assert isinstance(y2024, AppropriationVariance)
    assert y2024.fiscal_year == 2024
    # Two records in 2024 are aggregated.
    assert y2024.record_count == 2
    assert y2024.appropriated == Decimal("1500000.00")
    assert y2024.actual == Decimal("1550000.00")
    assert y2024.variance == Decimal("50000.00")
    assert y2024.status == STATUS_OVERSPENT
    assert y2024.overspent is True
    assert y2024.underspent is False
    assert y2024.on_target is False

    y2025 = by_year[2025]
    assert y2025.record_count == 1
    assert y2025.appropriated == Decimal("1100000")
    assert y2025.actual == Decimal("1150000")
    assert y2025.variance == Decimal("50000")
    assert y2025.status == STATUS_OVERSPENT

    y2026 = by_year[2026]
    assert y2026.variance == 0
    assert y2026.variance_pct == 0
    assert y2026.status == STATUS_ON_TARGET
    assert y2026.overspent is False
    assert y2026.underspent is False
    assert y2026.on_target is True


def test_sample_cumulative_metrics():
    result = trackMultiYearAppropriationVariance(_sample_records())
    by_year = _by_year(result)

    assert by_year[2024].cumulative_appropriated == Decimal("1500000.00")
    assert by_year[2024].cumulative_actual == Decimal("1550000.00")
    assert by_year[2024].cumulative_variance == Decimal("50000.00")

    assert by_year[2025].cumulative_appropriated == Decimal("2600000.00")
    assert by_year[2025].cumulative_actual == Decimal("2700000.00")
    assert by_year[2025].cumulative_variance == Decimal("100000.00")

    assert by_year[2026].cumulative_appropriated == Decimal("3600000.00")
    assert by_year[2026].cumulative_actual == Decimal("3700000.00")
    assert by_year[2026].cumulative_variance == Decimal("100000.00")

    # Cumulative percentages are computed from the cumulative totals.
    assert str(by_year[2024].cumulative_variance_pct) == "3.333333333333333333333333333"
    assert str(by_year[2025].cumulative_variance_pct) == "3.846153846153846153846153846"
    assert str(by_year[2026].cumulative_variance_pct) == "2.777777777777777777777777778"


def test_sample_summary():
    result = trackMultiYearAppropriationVariance(_sample_records())
    assert result["summary"] == {
        "fiscal_year_count": 3,
        "record_count": 4,
        "first_fiscal_year": 2024,
        "last_fiscal_year": 2026,
        "total_appropriated": Decimal("3600000.00"),
        "total_actual": Decimal("3700000.00"),
        "total_variance": Decimal("100000.00"),
        "total_variance_pct": Decimal("2.777777777777777777777777778"),
        "status_counts": {"overspent": 2, "underspent": 0, "on_target": 1},
        "overspent_years": (2024, 2025),
        "underspent_years": (),
        "on_target_years": (2026,),
    }


def test_single_year_equals_its_own_cumulative():
    result = trackMultiYearAppropriationVariance(
        [_record(2026, "200.00", "150.00")]
    )
    (item,) = result["variances"]
    assert item.variance == Decimal("-50.00")
    assert item.variance_pct == Decimal("-25")
    assert item.cumulative_appropriated == item.appropriated
    assert item.cumulative_actual == item.actual
    assert item.cumulative_variance == item.variance
    assert item.cumulative_variance_pct == item.variance_pct
    assert item.status == STATUS_UNDERSPENT
    assert item.underspent is True
    assert result["summary"]["underspent_years"] == (2026,)
    assert result["summary"]["overspent_years"] == ()
    assert result["summary"]["on_target_years"] == ()


def test_underspent_percentage_is_negative():
    result = trackMultiYearAppropriationVariance(
        [_record(2025, "800.00", "600.00")]
    )
    (item,) = result["variances"]
    assert item.variance == Decimal("-200.00")
    assert item.variance_pct == Decimal("-25")
    assert item.status == STATUS_UNDERSPENT


def test_zero_variance_has_zero_percentage():
    result = trackMultiYearAppropriationVariance(
        [_record(2025, "500.00", "500.00")]
    )
    (item,) = result["variances"]
    assert item.variance == 0
    assert item.variance_pct == 0
    assert item.status == STATUS_ON_TARGET


def test_records_can_be_given_in_any_order():
    records = _sample_records()
    expected = trackMultiYearAppropriationVariance(records)
    for permutation in itertools.permutations(records):
        assert trackMultiYearAppropriationVariance(list(permutation)) == expected


def test_repeated_calls_are_identical():
    records = _sample_records()
    first = trackMultiYearAppropriationVariance(records)
    second = trackMultiYearAppropriationVariance(records)
    assert first == second
    assert first["variances"] == second["variances"]


def test_fiscal_years_are_reported_ascending():
    records = [
        _record(2028, "10", "10"),
        _record(2024, "10", "10"),
        _record(2026, "10", "10"),
    ]
    result = trackMultiYearAppropriationVariance(records)
    assert result["fiscal_years"] == (2024, 2026, 2028)
    assert [item.fiscal_year for item in result["variances"]] == [2024, 2026, 2028]


def test_same_identifier_may_recur_in_different_years():
    records = [
        _record(2024, "100", "100", appropriation_id="police"),
        _record(2025, "100", "110", appropriation_id="police"),
    ]
    result = trackMultiYearAppropriationVariance(records)
    assert result["summary"]["record_count"] == 2
    assert [item.record_count for item in result["variances"]] == [1, 1]


def test_records_without_identifier_are_allowed_and_aggregated():
    result = trackMultiYearAppropriationVariance(
        [
            _record(2025, "100", "90"),
            _record(2025, "50", "60"),
        ]
    )
    (item,) = result["variances"]
    assert item.record_count == 2
    assert item.appropriated == 150
    assert item.actual == 150
    assert item.variance == 0


def test_actual_defaults_to_zero_when_omitted():
    result = trackMultiYearAppropriationVariance([_record(2025, "125.50")])
    (item,) = result["variances"]
    assert item.actual == 0
    assert item.variance == Decimal("-125.50")
    assert item.variance_pct == Decimal("-100")


def test_inputs_are_not_mutated():
    records = _sample_records()
    snapshot = copy.deepcopy(records)
    trackMultiYearAppropriationVariance(records)
    assert records == snapshot


def test_accepts_any_iterable_of_mappings():
    records = _sample_records()
    assert trackMultiYearAppropriationVariance(iter(records)) == (
        trackMultiYearAppropriationVariance(records)
    )
    assert trackMultiYearAppropriationVariance(tuple(records)) == (
        trackMultiYearAppropriationVariance(records)
    )


# --- fiscal year parsing ----------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        (2026, 2026),
        ("2026", 2026),
        (" 2026 ", 2026),
        ("FY2026", 2026),
        ("fy2026", 2026),
        ("FY 2026", 2026),
        ("FY-2026", 2026),
        ("2025-26", 2026),
        ("FY2025-26", 2026),
        ("FY 2025-2026", 2026),
        ("2025/2026", 2026),
        ("FY1999-00", 2000),
    ],
)
def test_fiscal_year_forms(raw, expected):
    result = trackMultiYearAppropriationVariance([_record(raw, "10", "10")])
    assert result["fiscal_years"] == (expected,)


@pytest.mark.parametrize(
    "raw",
    [True, False, 1.5, Decimal("2026"), None, b"2026", [], object()],
)
def test_fiscal_year_rejects_wrong_types(raw):
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance([_record(raw, "10", "10")])


@pytest.mark.parametrize(
    "raw",
    [0, -1, -2026, "", "   ", "abc", "F", "FY", "FY26", "202", "20266",
     "FY-2026x", "2025/2025", "FY2026-2025", "FY2026-2024"],
)
def test_fiscal_year_rejects_invalid_values(raw):
    with pytest.raises(ValueError):
        trackMultiYearAppropriationVariance([_record(raw, "10", "10")])


def test_fiscal_year_alias_year_is_accepted():
    result = trackMultiYearAppropriationVariance(
        [{"year": 2026, "appropriated": "10", "actual": "12"}]
    )
    assert result["fiscal_years"] == (2026,)
    result = trackMultiYearAppropriationVariance(
        [{"fy": "FY2027", "appropriated": "10", "actual": "12"}]
    )
    assert result["fiscal_years"] == (2027,)


def test_fiscal_year_alias_conflict_is_rejected():
    with pytest.raises(ValueError, match="conflicts"):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "year": 2026, "appropriated": "10"}]
        )


def test_fiscal_year_alias_agreement_is_accepted():
    result = trackMultiYearAppropriationVariance(
        [{"fiscal_year": 2025, "year": "FY2025", "appropriated": "10"}]
    )
    assert result["fiscal_years"] == (2025,)


def test_missing_fiscal_year_is_rejected():
    with pytest.raises(ValueError, match="missing fiscal_year"):
        trackMultiYearAppropriationVariance([{"appropriated": "10"}])


def test_missing_appropriated_is_rejected():
    with pytest.raises(ValueError, match="missing appropriated"):
        trackMultiYearAppropriationVariance([{"fiscal_year": 2025}])


# --- amounts ---------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        (Decimal("10.25"), Decimal("10.25")),
        (Decimal("-0.00"), Decimal("0")),
        (0, Decimal("0")),
        (100, Decimal("100")),
        ("10.25", Decimal("10.25")),
        (" 10.25 ", Decimal("10.25")),
        ("$1,250,000.00", Decimal("1250000.00")),
        (" 1,250,000 ", Decimal("1250000")),
        ("$ 500.50", Decimal("500.50")),
        ("0", Decimal("0")),
        ("0.0", Decimal("0.0")),
    ],
)
def test_amount_forms(value, expected):
    result = trackMultiYearAppropriationVariance(
        [_record(2025, value, "0")]
    )
    assert result["variances"][0].appropriated == expected


@pytest.mark.parametrize("value", [1.5, True, False, None, b"10", [], object()])
def test_amount_rejects_wrong_types(value):
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": value, "actual": "0"}]
        )
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": "10", "actual": value}]
        )


@pytest.mark.parametrize(
    "value",
    ["abc", "", "   ", "$", "$ , ", "NaN", "sNaN", "Infinity", "-Infinity", "1e", "--5"],
)
def test_amount_rejects_malformed_strings(value):
    with pytest.raises(ValueError):
        trackMultiYearAppropriationVariance([_record(2025, value, "0")])
    with pytest.raises(ValueError):
        trackMultiYearAppropriationVariance([_record(2025, "10", value)])


@pytest.mark.parametrize("value", [-1, Decimal("-0.01"), "-5", "-$1.00", Decimal("-0.0001")])
def test_amount_rejects_negative_values(value):
    with pytest.raises(ValueError, match="negative"):
        trackMultiYearAppropriationVariance([_record(2025, value, "0")])
    with pytest.raises(ValueError, match="negative"):
        trackMultiYearAppropriationVariance([_record(2025, "10", value)])


def test_signed_zero_is_canonicalized():
    result = trackMultiYearAppropriationVariance(
        [_record(2025, "-0.00", "-0.0")]
    )
    item = result["variances"][0]
    assert str(item.appropriated) == "0"
    assert item.appropriated.as_tuple().sign == 0
    assert str(item.actual) == "0"
    assert item.variance == 0


@pytest.mark.parametrize(
    "field",
    [
        "appropriated_amount",
        "appropriation",
        "appropriation_amount",
        "budgeted_amount",
        "budget",
        "budget_amount",
    ],
)
def test_appropriation_field_aliases(field):
    result = trackMultiYearAppropriationVariance(
        [{"fiscal_year": 2025, field: "1000", "actual": "900"}]
    )
    (item,) = result["variances"]
    assert item.appropriated == 1000
    assert item.variance == -100


@pytest.mark.parametrize(
    "field",
    [
        "actual_amount",
        "actual_expenditure",
        "actual_spending",
        "expended",
        "expenditure",
        "expenditures",
        "spent",
        "spent_amount",
        "spending",
    ],
)
def test_actual_field_aliases(field):
    result = trackMultiYearAppropriationVariance(
        [{"fiscal_year": 2025, "appropriated": "1000", field: "1100"}]
    )
    (item,) = result["variances"]
    assert item.actual == 1100
    assert item.variance == 100


def test_conflicting_amount_aliases_are_rejected():
    with pytest.raises(ValueError, match="conflicts"):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": "100", "budget": "200"}]
        )
    with pytest.raises(ValueError, match="conflicts"):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": "100", "actual": "50", "spent": "60"}]
        )


def test_agreeing_amount_aliases_are_accepted():
    result = trackMultiYearAppropriationVariance(
        [
            {
                "fiscal_year": 2025,
                "appropriated": "100.00",
                "budgeted_amount": 100,
                "actual": "90",
                "spent": "90.0",
            }
        ]
    )
    (item,) = result["variances"]
    assert item.appropriated == 100
    assert item.actual == 90


# --- identifiers -------------------------------------------------------------


def test_identifier_aliases_and_normalization():
    for field in ("appropriation_id", "line_id", "id", "account_code", "code"):
        result = trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": "10", field: "  line-1  "}]
        )
        assert result["summary"]["record_count"] == 1


def test_integer_identifier_is_accepted():
    result = trackMultiYearAppropriationVariance(
        [{"fiscal_year": 2025, "appropriated": "10", "account_code": 3100}]
    )
    assert result["summary"]["record_count"] == 1


@pytest.mark.parametrize("value", [True, False, 1.5, [], {}])
def test_identifier_rejects_wrong_types(value):
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": "10", "appropriation_id": value}]
        )


@pytest.mark.parametrize("value", ["", "   ", "\t", "a\x00b", "a\nb", "a\x7fb"])
def test_identifier_rejects_blank_or_control_characters(value):
    with pytest.raises(ValueError):
        trackMultiYearAppropriationVariance(
            [{"fiscal_year": 2025, "appropriated": "10", "appropriation_id": value}]
        )


def test_duplicate_identifier_within_a_year_is_rejected():
    with pytest.raises(ValueError, match="duplicate appropriation_id"):
        trackMultiYearAppropriationVariance(
            [
                _record(2025, "10", "10", appropriation_id="police"),
                _record(2025, "20", "20", appropriation_id=" police "),
            ]
        )


# --- container and record validation -----------------------------------------


@pytest.mark.parametrize(
    "value", ["abc", b"abc", bytearray(b"x"), {"fiscal_year": 2025}, 42, None]
)
def test_appropriations_must_be_an_iterable(value):
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance(value)


@pytest.mark.parametrize("value", [42, "x", ["x"], None, b"x"])
def test_records_must_be_mappings(value):
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance([value])


def test_non_string_keys_are_rejected():
    with pytest.raises(TypeError):
        trackMultiYearAppropriationVariance([{2025: "10", "appropriated": "10"}])


def test_unknown_keys_are_ignored():
    result = trackMultiYearAppropriationVariance(
        [
            {
                "fiscal_year": 2025,
                "appropriated": "100",
                "actual": "120",
                "source_url": "https://records.example.gov/fy2025.pdf",
                "title": "General Fund",
                "notes": ["anything"],
            }
        ]
    )
    (item,) = result["variances"]
    assert item.variance == 20


# --- edge cases --------------------------------------------------------------


def test_empty_input_returns_empty_zero_summary():
    result = trackMultiYearAppropriationVariance([])
    assert result == {
        "fiscal_years": (),
        "variances": (),
        "summary": {
            "fiscal_year_count": 0,
            "record_count": 0,
            "first_fiscal_year": None,
            "last_fiscal_year": None,
            "total_appropriated": 0,
            "total_actual": 0,
            "total_variance": 0,
            "total_variance_pct": None,
            "status_counts": {"overspent": 0, "underspent": 0, "on_target": 0},
            "overspent_years": (),
            "underspent_years": (),
            "on_target_years": (),
        },
    }
    assert isinstance(result["summary"]["total_appropriated"], Decimal)


def test_zero_appropriation_has_no_percentage():
    result = trackMultiYearAppropriationVariance(
        [_record(2025, "0", "25")]
    )
    (item,) = result["variances"]
    assert item.appropriated == 0
    assert item.actual == 25
    assert item.variance == 25
    assert item.variance_pct is None
    assert item.cumulative_variance_pct is None
    assert item.status == STATUS_OVERSPENT
    assert result["summary"]["total_variance_pct"] is None


def test_cumulative_percentage_undefined_until_appropriation_is_positive():
    result = trackMultiYearAppropriationVariance(
        [
            _record(2024, "0", "10"),
            _record(2025, "100", "100"),
            _record(2026, "100", "120"),
        ]
    )
    by_year = _by_year(result)
    assert by_year[2024].variance_pct is None
    assert by_year[2024].cumulative_variance_pct is None
    assert by_year[2025].variance_pct == 0
    assert by_year[2025].cumulative_variance_pct == Decimal("10.00")
    assert by_year[2026].cumulative_variance_pct == Decimal("15.00")
    assert result["summary"]["total_variance_pct"] == Decimal("15.00")


def test_non_contiguous_fiscal_years_accumulate_only_present_years():
    result = trackMultiYearAppropriationVariance(
        [
            _record(2020, "100", "80"),
            _record(2024, "200", "250"),
        ]
    )
    assert result["fiscal_years"] == (2020, 2024)
    by_year = _by_year(result)
    assert by_year[2020].cumulative_variance == -20
    assert by_year[2024].cumulative_variance == 30
    assert by_year[2024].cumulative_appropriated == 300
    assert by_year[2024].cumulative_actual == 330
    assert "years_between" not in by_year[2024].to_dict()


def test_all_zero_appropriations_keep_metrics_defined():
    result = trackMultiYearAppropriationVariance(
        [_record(2024, "0", "0"), _record(2025, "0", "0")]
    )
    for item in result["variances"]:
        assert item.variance == 0
        assert item.variance_pct is None
        assert item.cumulative_variance_pct is None
        assert item.status == STATUS_ON_TARGET
    assert result["summary"]["status_counts"]["on_target"] == 2


def test_exact_decimal_arithmetic_with_large_and_sub_cent_amounts():
    big = "123456789012345678901234567890.01"
    result = trackMultiYearAppropriationVariance(
        [
            _record(2025, big, "123456789012345678901234567890.00"),
            _record(2026, "0.005", "0.010"),
        ]
    )
    by_year = _by_year(result)
    assert by_year[2025].variance == Decimal("-0.01")
    assert by_year[2026].variance == Decimal("0.005")
    assert by_year[2026].cumulative_appropriated == Decimal(
        "123456789012345678901234567890.015"
    )
    assert by_year[2026].cumulative_variance == Decimal("-0.005")


def test_small_decimal_context_does_not_change_results():
    records = _sample_records()
    expected = trackMultiYearAppropriationVariance(records)
    with localcontext() as ctx:
        ctx.prec = 5
        result = trackMultiYearAppropriationVariance(records)
        assert ctx.prec == 5
    assert result == expected


def test_large_decimal_context_does_not_change_results():
    records = _sample_records()
    expected = trackMultiYearAppropriationVariance(records)
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.traps[Inexact] = True
        result = trackMultiYearAppropriationVariance(records)
        assert ctx.traps[Inexact] is True
    assert result == expected


def test_repeating_percentage_uses_fixed_precision():
    result = trackMultiYearAppropriationVariance(
        [_record(2025, "3", "4")]
    )
    (item,) = result["variances"]
    assert item.variance == 1
    assert str(item.variance_pct) == "33.33333333333333333333333333"
    assert item.cumulative_variance_pct == item.variance_pct


def test_result_top_level_shape():
    result = trackMultiYearAppropriationVariance(_sample_records())
    assert list(result) == ["fiscal_years", "variances", "summary"]
    assert isinstance(result["fiscal_years"], tuple)
    assert isinstance(result["variances"], tuple)
    assert isinstance(result["summary"], dict)
    assert list(result["summary"]) == [
        "fiscal_year_count",
        "record_count",
        "first_fiscal_year",
        "last_fiscal_year",
        "total_appropriated",
        "total_actual",
        "total_variance",
        "total_variance_pct",
        "status_counts",
        "overspent_years",
        "underspent_years",
        "on_target_years",
    ]


def test_read_only_mappings_are_accepted():
    from types import MappingProxyType

    record = MappingProxyType({"fiscal_year": 2025, "appropriated": "100", "actual": "120"})
    result = trackMultiYearAppropriationVariance([record])
    (item,) = result["variances"]
    assert item.variance == 20


def test_rounding_mode_of_caller_context_does_not_change_results():
    from decimal import ROUND_DOWN

    records = [_record(2025, "3", "4")]
    expected = trackMultiYearAppropriationVariance(records)
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_DOWN
        result = trackMultiYearAppropriationVariance(records)
    assert result == expected
    assert str(result["variances"][0].variance_pct) == "33.33333333333333333333333333"


def test_status_counts_cover_every_status():
    result = trackMultiYearAppropriationVariance(
        [
            _record(2024, "100", "90"),
            _record(2025, "100", "100"),
            _record(2026, "100", "130"),
        ]
    )
    summary = result["summary"]
    assert list(summary["status_counts"]) == list(VARIANCE_STATUSES)
    assert summary["status_counts"] == {
        "overspent": 1,
        "underspent": 1,
        "on_target": 1,
    }
    assert summary["overspent_years"] == (2026,)
    assert summary["underspent_years"] == (2024,)
    assert summary["on_target_years"] == (2025,)


# --- AppropriationVariance value object ---------------------------------------


def test_variance_record_is_frozen_and_hashable():
    result = trackMultiYearAppropriationVariance(_sample_records())
    item = result["variances"][0]
    assert hash(item) == hash(copy.copy(item))
    assert item == result["variances"][0]
    assert item != result["variances"][1]
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.appropriated = Decimal("1")  # type: ignore[misc]


def test_variance_record_fields():
    names = [field.name for field in dataclasses.fields(AppropriationVariance)]
    assert names == [
        "fiscal_year",
        "appropriated",
        "actual",
        "variance",
        "variance_pct",
        "cumulative_appropriated",
        "cumulative_actual",
        "cumulative_variance",
        "cumulative_variance_pct",
        "record_count",
    ]


def test_variance_to_dict():
    result = trackMultiYearAppropriationVariance(_sample_records())
    item = result["variances"][0]
    assert item.to_dict() == {
        "fiscal_year": 2024,
        "appropriated": Decimal("1500000.00"),
        "actual": Decimal("1550000.00"),
        "variance": Decimal("50000.00"),
        "variance_pct": Decimal("3.333333333333333333333333333"),
        "cumulative_appropriated": Decimal("1500000.00"),
        "cumulative_actual": Decimal("1550000.00"),
        "cumulative_variance": Decimal("50000.00"),
        "cumulative_variance_pct": Decimal("3.333333333333333333333333333"),
        "record_count": 2,
        "status": "overspent",
    }


def test_variance_record_status_properties_are_consistent():
    for variant, status, flags in (
        (("100", "90"), STATUS_UNDERSPENT, (False, True, False)),
        (("100", "100"), STATUS_ON_TARGET, (False, False, True)),
        (("100", "110"), STATUS_OVERSPENT, (True, False, False)),
    ):
        result = trackMultiYearAppropriationVariance(
            [_record(2025, variant[0], variant[1])]
        )
        item = result["variances"][0]
        assert item.status == status
        assert (item.overspent, item.underspent, item.on_target) == flags


def test_previously_returned_variance_records_can_be_re_aggregated():
    first = trackMultiYearAppropriationVariance(
        [_record(2025, "100", "120", appropriation_id="a")]
    )
    second = trackMultiYearAppropriationVariance(first["variances"])
    assert second["fiscal_years"] == (2025,)
    item = second["variances"][0]
    assert item.appropriated == 100
    assert item.actual == 120
    assert item.variance == 20
    assert item.record_count == 1
    # Cumulative totals restart from the supplied records.
    assert item.cumulative_appropriated == 100
