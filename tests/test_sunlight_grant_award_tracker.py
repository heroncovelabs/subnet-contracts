"""Deterministic tests for regional grant award normalization and totals."""

import copy
from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.grant_award_tracker import (
    FUNDING_LEVELS,
    PERIOD_STATUSES,
    PILOT_REGIONS,
    summarize_regional_grants,
)

AS_OF = "2026-06-30"


def _award(award_id, region, level="federal", amount="1000.00", start="2026-01-01", end="2026-12-31"):
    return {
        "award_id": award_id,
        "region": region,
        "level": level,
        "amount": amount,
        "period_start": start,
        "period_end": end,
    }


SAMPLE = [
    _award("FED-001", "Orange County, NY", "federal", "250000.10"),
    _award("ST-002", "orange county ny", "state", Decimal("0.20"), "2025-01-01", "2025-12-31"),
    _award("FED-003", "Suffolk County NY", "federal", 1_500_000, "2026-07-01", "2028-06-30"),
    _award("ST-004", "New York County", "state", "$12,345.67"),
    _award("FED-005", "Beaufort County, SC", "Federal", "0.10"),
    _award("ST-006", "wy-county-teton", "STATE", "99.99", "2024-01-01", "2026-06-30"),
]


# --- roster ---------------------------------------------------------------


def test_pilot_regions_cover_five_counties_and_districts():
    assert [(r.region_id, r.state) for r in PILOT_REGIONS] == [
        ("ny-county-orange", "NY"),
        ("ny-county-suffolk", "NY"),
        ("ny-borough-manhattan", "NY"),
        ("sc-county-beaufort", "SC"),
        ("wy-county-teton", "WY"),
    ]
    assert FUNDING_LEVELS == ("federal", "state")
    assert PERIOD_STATUSES == ("upcoming", "active", "completed")


# --- totals ---------------------------------------------------------------


def test_totals_are_exact_decimals():
    result = summarize_regional_grants(SAMPLE, as_of=AS_OF)
    assert result["as_of"] == "2026-06-30"
    assert result["award_count"] == 6
    assert result["total_amount"] == Decimal("1762446.06")
    assert isinstance(result["total_amount"], Decimal)
    assert result["by_level"] == {
        "federal": Decimal("1750000.20"),
        "state": Decimal("12445.86"),
    }


def test_cent_amounts_sum_without_float_drift():
    records = [_award(f"A-{i}", "Teton County, WY", amount="0.10") for i in range(3)]
    result = summarize_regional_grants(records, as_of=AS_OF)
    assert result["total_amount"] == Decimal("0.30")
    assert str(result["regions"]["wy-county-teton"]["total_amount"]) == "0.30"


def test_region_summary_details():
    regions = summarize_regional_grants(SAMPLE, as_of=AS_OF)["regions"]
    assert list(regions) == [r.region_id for r in PILOT_REGIONS]
    assert regions["ny-county-orange"] == {
        "name": "Orange County",
        "state": "NY",
        "award_count": 2,
        "total_amount": Decimal("250000.30"),
        "by_level": {"federal": Decimal("250000.10"), "state": Decimal("0.20")},
        "by_status": {"upcoming": 0, "active": 1, "completed": 1},
        "active_amount": Decimal("250000.10"),
        "earliest_start": "2025-01-01",
        "latest_end": "2026-12-31",
    }
    assert regions["ny-borough-manhattan"]["total_amount"] == Decimal("12345.67")
    assert regions["ny-county-suffolk"]["by_status"] == {"upcoming": 1, "active": 0, "completed": 0}
    assert regions["ny-county-suffolk"]["active_amount"] == Decimal("0.00")


def test_regions_without_awards_are_reported_as_zero():
    result = summarize_regional_grants([_award("X-1", "Manhattan")], as_of=AS_OF)
    beaufort = result["regions"]["sc-county-beaufort"]
    assert beaufort["award_count"] == 0
    assert beaufort["total_amount"] == Decimal("0.00")
    assert beaufort["by_level"] == {"federal": Decimal("0.00"), "state": Decimal("0.00")}
    assert beaufort["earliest_start"] is None
    assert beaufort["latest_end"] is None


def test_empty_input():
    result = summarize_regional_grants([], as_of=date(2026, 1, 1))
    assert result["as_of"] == "2026-01-01"
    assert result["award_count"] == 0
    assert result["total_amount"] == Decimal("0.00")
    assert result["awards"] == []
    assert len(result["regions"]) == 5


# --- normalization ----------------------------------------------------------


@pytest.mark.parametrize(
    "region, expected",
    [
        ("ny-county-orange", "ny-county-orange"),
        ("  ORANGE COUNTY, NY ", "ny-county-orange"),
        ("Suffolk, NY", "ny-county-suffolk"),
        ("Manhattan", "ny-borough-manhattan"),
        ("Manhattan, NY", "ny-borough-manhattan"),
        ("New York County, NY", "ny-borough-manhattan"),
        ("Beaufort SC", "sc-county-beaufort"),
        ("Teton County, WY", "wy-county-teton"),
        ("WY-COUNTY-TETON", "wy-county-teton"),
    ],
)
def test_region_aliases(region, expected):
    award = summarize_regional_grants([_award("A", region)], as_of=AS_OF)["awards"][0]
    assert award["region_id"] == expected


def test_normalized_award_fields():
    awards = summarize_regional_grants(SAMPLE, as_of=AS_OF)["awards"]
    assert awards[0] == {
        "award_id": "ST-002",
        "region_id": "ny-county-orange",
        "level": "state",
        "amount": Decimal("0.20"),
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "performance_days": 365,
        "status": "completed",
    }
    assert [a["award_id"] for a in awards] == ["ST-002", "FED-001", "FED-003", "ST-004", "FED-005", "ST-006"]
    assert awards[4]["level"] == "federal"
    assert awards[5]["level"] == "state"


def test_amount_forms_are_quantized_to_cents():
    records = [
        _award("A", "Manhattan", amount=5),
        _award("B", "Manhattan", amount=Decimal("7.5")),
        _award("C", "Manhattan", amount=" $1,000 "),
    ]
    amounts = [a["amount"] for a in summarize_regional_grants(records, as_of=AS_OF)["awards"]]
    assert [str(a) for a in amounts] == ["5.00", "7.50", "1000.00"]


def test_dates_accept_date_objects():
    record = _award("A", "Manhattan", start=date(2026, 2, 1), end=date(2026, 2, 28))
    award = summarize_regional_grants([record], as_of=AS_OF)["awards"][0]
    assert award["period_start"] == "2026-02-01"
    assert award["performance_days"] == 28


# --- period of performance --------------------------------------------------


@pytest.mark.parametrize(
    "as_of, expected",
    [
        ("2026-02-28", "upcoming"),
        ("2026-03-01", "active"),
        ("2026-04-15", "active"),
        ("2026-05-31", "active"),
        ("2026-06-01", "completed"),
    ],
)
def test_period_status_boundaries_are_inclusive(as_of, expected):
    record = _award("A", "Manhattan", start="2026-03-01", end="2026-05-31")
    assert summarize_regional_grants([record], as_of=as_of)["awards"][0]["status"] == expected


def test_single_day_period():
    record = _award("A", "Manhattan", start="2026-06-30", end="2026-06-30")
    award = summarize_regional_grants([record], as_of=AS_OF)["awards"][0]
    assert award["performance_days"] == 1
    assert award["status"] == "active"


def test_input_is_not_mutated_and_result_is_deterministic():
    original = copy.deepcopy(SAMPLE)
    first = summarize_regional_grants(SAMPLE, as_of=AS_OF)
    second = summarize_regional_grants(list(reversed(SAMPLE)), as_of=AS_OF)
    assert SAMPLE == original
    assert first == second


def test_accepts_generator():
    result = summarize_regional_grants((r for r in SAMPLE), as_of=AS_OF)
    assert result["award_count"] == 6


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("records", [{"award_id": "A"}, "records", b"records"])
def test_rejects_non_iterable_of_mappings(records):
    with pytest.raises(TypeError):
        summarize_regional_grants(records, as_of=AS_OF)


def test_rejects_non_mapping_record():
    with pytest.raises(TypeError, match="record 0 must be a mapping"):
        summarize_regional_grants([("A", "Manhattan")], as_of=AS_OF)


@pytest.mark.parametrize("key", ["award_id", "region", "level", "amount", "period_start", "period_end"])
def test_rejects_missing_field(key):
    record = _award("A", "Manhattan")
    del record[key]
    with pytest.raises(ValueError, match=key):
        summarize_regional_grants([record], as_of=AS_OF)


@pytest.mark.parametrize("award_id", ["", "   ", None, 7])
def test_rejects_bad_award_id(award_id):
    with pytest.raises(ValueError, match="award_id"):
        summarize_regional_grants([_award(award_id, "Manhattan")], as_of=AS_OF)


def test_rejects_duplicate_award_id():
    records = [_award("A", "Manhattan"), _award(" A ", "Teton County, WY")]
    with pytest.raises(ValueError, match="duplicate award_id"):
        summarize_regional_grants(records, as_of=AS_OF)


@pytest.mark.parametrize("region", ["Kings County, NY", "Orange County, FL", "", "teton"])
def test_rejects_non_pilot_region(region):
    with pytest.raises(ValueError, match="not a pilot region"):
        summarize_regional_grants([_award("A", region)], as_of=AS_OF)


def test_rejects_non_string_region():
    with pytest.raises(TypeError, match="region"):
        summarize_regional_grants([_award("A", 36071)], as_of=AS_OF)


@pytest.mark.parametrize("level", ["local", "", "fed"])
def test_rejects_unknown_level(level):
    with pytest.raises(ValueError, match="level"):
        summarize_regional_grants([_award("A", "Manhattan", level=level)], as_of=AS_OF)


@pytest.mark.parametrize("amount", [1.5, True, None, ["1"]])
def test_rejects_inexact_or_non_numeric_amount_types(amount):
    with pytest.raises(TypeError, match="amount"):
        summarize_regional_grants([_award("A", "Manhattan", amount=amount)], as_of=AS_OF)


@pytest.mark.parametrize("amount", ["abc", "", "-1.00", Decimal("-0.01"), "0.001", "NaN", Decimal("Infinity")])
def test_rejects_invalid_amount_values(amount):
    with pytest.raises(ValueError, match="amount"):
        summarize_regional_grants([_award("A", "Manhattan", amount=amount)], as_of=AS_OF)


def test_rejects_period_end_before_start():
    record = _award("A", "Manhattan", start="2026-05-01", end="2026-04-30")
    with pytest.raises(ValueError, match="period_end precedes period_start"):
        summarize_regional_grants([record], as_of=AS_OF)


@pytest.mark.parametrize("value", ["2026-13-01", "06/30/2026", "not a date"])
def test_rejects_invalid_date_strings(value):
    with pytest.raises(ValueError, match="period_start"):
        summarize_regional_grants([_award("A", "Manhattan", start=value)], as_of=AS_OF)


@pytest.mark.parametrize("value", [20260101, None, datetime(2026, 1, 1, 12, 0)])
def test_rejects_invalid_date_types(value):
    with pytest.raises(TypeError, match="period_end"):
        summarize_regional_grants([_award("A", "Manhattan", end=value)], as_of=AS_OF)


def test_as_of_is_required_and_validated():
    with pytest.raises(TypeError):
        summarize_regional_grants([])
    with pytest.raises(ValueError, match="as_of"):
        summarize_regional_grants([], as_of="yesterday")
    with pytest.raises(TypeError, match="as_of"):
        summarize_regional_grants([], as_of=None)
