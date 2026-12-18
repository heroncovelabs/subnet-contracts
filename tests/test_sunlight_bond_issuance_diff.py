"""Deterministic tests for Sunlight capital bond resolution diffs.

Fixtures describe public bond resolutions and debt-authorization notices
only; no personal names are kept.
"""
import copy
from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.bond_issuance_diff import (
    COMPARED_FIELDS,
    diff_bond_resolutions,
    normalize_bond_resolution,
)

URL = "https://records.example.gov/resolutions/2026-14.pdf"


def _record(resolution_id="2026-14", **fields):
    record = {
        "resolution_number": resolution_id,
        "jurisdiction": "Suffolk County, NY",
        "document_type": "Bond Resolution",
        "purpose": "Road reconstruction",
        "principal_amount": "4500000.00",
        "maturity_years": [2027, 2028],
        "adopted_on": "2026-03-10",
        "resolution_url": URL,
    }
    record.update(fields)
    return record


def test_normalize_full_record():
    result = normalize_bond_resolution(
        _record(
            jurisdiction="  Town of  Bluffton ",
            principal_amount="$1,250,000.50",
            maturity_years=["2030", 2028, 2029, 2028],
        )
    )
    assert result == {
        "resolution_id": "2026-14",
        "jurisdiction": "Town of Bluffton",
        "document_type": "bond_resolution",
        "purpose": "Road reconstruction",
        "principal_amount": Decimal("1250000.50"),
        "maturity_years": [2028, 2029, 2030],
        "final_maturity_year": 2030,
        "adopted_on": "2026-03-10",
        "resolution_url": URL,
    }


def test_normalize_minimal_record_and_aliases():
    result = normalize_bond_resolution(
        {"id": 17, "principal": 2000000, "url": " http://county.example.gov/n/17 "}
    )
    assert result["resolution_id"] == "17"
    assert result["jurisdiction"] is None
    assert result["document_type"] == "bond_resolution"
    assert result["purpose"] is None
    assert result["principal_amount"] == Decimal(2000000)
    assert result["maturity_years"] == []
    assert result["final_maturity_year"] is None
    assert result["adopted_on"] is None
    assert result["resolution_url"] == "http://county.example.gov/n/17"


def test_identity_field_precedence():
    record = {**_record("R-1"), "resolution_id": "R-2", "id": "R-3"}
    assert normalize_bond_resolution(record)["resolution_id"] == "R-2"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Notice of Debt Authorization", "debt_authorization_notice"),
        ("ESTOPPEL NOTICE", "debt_authorization_notice"),
        ("Bond Resolution", "bond_resolution"),
        (None, "bond_resolution"),
    ],
)
def test_document_type_classification(raw, expected):
    assert normalize_bond_resolution(_record(document_type=raw))["document_type"] == expected


def test_type_alias_for_document_type():
    record = _record()
    del record["document_type"]
    record["type"] = "Debt authorization notice"
    assert normalize_bond_resolution(record)["document_type"] == "debt_authorization_notice"


@pytest.mark.parametrize(
    "raw, expected",
    [
        (Decimal("0.10"), Decimal("0.10")),
        ("12345678901234567890123456789.01", Decimal("12345678901234567890123456789.01")),
        ("$999", Decimal(999)),
        ("1,000", Decimal(1000)),
        (0, Decimal(0)),
    ],
)
def test_principal_amounts_are_exact(raw, expected):
    amount = normalize_bond_resolution(_record(principal_amount=raw))["principal_amount"]
    assert isinstance(amount, Decimal)
    assert amount == expected
    assert str(amount) == str(expected)


def test_negative_zero_decimal_is_canonicalized():
    amount = normalize_bond_resolution(_record(principal_amount=Decimal("-0")))
    assert str(amount["principal_amount"]) == "0"


@pytest.mark.parametrize(
    "raw, error",
    [
        (1.5, TypeError),
        (True, TypeError),
        (None, ValueError),
        ("", ValueError),
        ("1,00", ValueError),
        ("12a", ValueError),
        ("-5", ValueError),
        (Decimal("-5"), ValueError),
        (Decimal("NaN"), ValueError),
        (Decimal("Infinity"), ValueError),
    ],
)
def test_invalid_principal_rejected(raw, error):
    with pytest.raises(error):
        normalize_bond_resolution(_record(principal_amount=raw))


def test_single_maturity_year_and_bounds():
    assert normalize_bond_resolution(_record(maturity_years=2046))["maturity_years"] == [2046]
    assert normalize_bond_resolution(_record(maturity_years=(1900, 2200)))[
        "final_maturity_year"
    ] == 2200


@pytest.mark.parametrize(
    "raw, error",
    [
        ([1899], ValueError),
        ([2201], ValueError),
        ([True], TypeError),
        ([2027.0], TypeError),
        (["twenty"], TypeError),
        ({"2027": 1}, TypeError),
        (2027.5, TypeError),
    ],
)
def test_invalid_maturity_years_rejected(raw, error):
    with pytest.raises(error):
        normalize_bond_resolution(_record(maturity_years=raw))


def test_adopted_on_accepts_date_datetime_and_timestamp():
    assert normalize_bond_resolution(_record(adopted_on=date(2026, 1, 5)))["adopted_on"] == "2026-01-05"
    assert normalize_bond_resolution(
        _record(adopted_on=datetime(2026, 1, 5, 19, 30))
    )["adopted_on"] == "2026-01-05"
    assert normalize_bond_resolution(
        _record(adopted_on="2026-01-05T19:30:00Z")
    )["adopted_on"] == "2026-01-05"


@pytest.mark.parametrize("raw, error", [("01/05/2026", ValueError), (20260105, TypeError)])
def test_invalid_adopted_on_rejected(raw, error):
    with pytest.raises(error):
        normalize_bond_resolution(_record(adopted_on=raw))


@pytest.mark.parametrize(
    "raw, error",
    [
        (None, ValueError),
        (42, TypeError),
        ("", ValueError),
        ("records.example.gov/r.pdf", ValueError),
        ("ftp://records.example.gov/r.pdf", ValueError),
        ("https://records.example.gov/a b.pdf", ValueError),
        ("https://user:hunter2@records.example.gov/r.pdf", ValueError),
        ("https://records.example.gov:99999/r.pdf", ValueError),
    ],
)
def test_invalid_resolution_url_rejected(raw, error):
    with pytest.raises(error):
        normalize_bond_resolution(_record(resolution_url=raw))


def test_url_alias_precedence():
    record = _record(source_url="https://other.example.gov/x")
    assert normalize_bond_resolution(record)["resolution_url"] == URL
    del record["resolution_url"]
    assert normalize_bond_resolution(record)["resolution_url"] == "https://other.example.gov/x"


@pytest.mark.parametrize(
    "record, error",
    [
        ("not a mapping", TypeError),
        ({"principal_amount": "1", "resolution_url": URL}, ValueError),
        ({"id": "  ", "principal_amount": "1", "resolution_url": URL}, ValueError),
        ({"id": True, "principal_amount": "1", "resolution_url": URL}, TypeError),
        ({"id": "1", "principal_amount": "1", "resolution_url": URL, "purpose": 5}, TypeError),
    ],
)
def test_invalid_records_rejected(record, error):
    with pytest.raises(error):
        normalize_bond_resolution(record)


def test_normalize_does_not_mutate_input():
    record = _record(maturity_years=[2029, 2027])
    snapshot = copy.deepcopy(record)
    normalize_bond_resolution(record)
    assert record == snapshot


def test_diff_reports_added_removed_changed_unchanged():
    before = [
        _record("A-1", principal_amount="1000000.00"),
        _record("B-2", principal_amount="250000"),
        _record("C-3", principal_amount="75000.25"),
    ]
    after = [
        _record("C-3", principal_amount="75000.25"),
        _record("A-1", principal_amount="1200000.10", maturity_years=[2027, 2028, 2029]),
        _record("D-4", principal_amount="5000", document_type="Notice of Debt Authorization"),
    ]
    result = diff_bond_resolutions(before, after)

    assert [r["resolution_id"] for r in result["added"]] == ["D-4"]
    assert result["added"][0]["document_type"] == "debt_authorization_notice"
    assert [r["resolution_id"] for r in result["removed"]] == ["B-2"]
    assert result["unchanged"] == [
        {"jurisdiction": "Suffolk County, NY", "resolution_id": "C-3"}
    ]

    (change,) = result["changed"]
    assert change["resolution_id"] == "A-1"
    assert change["jurisdiction"] == "Suffolk County, NY"
    assert change["changes"] == {
        "principal_amount": {
            "before": Decimal("1000000.00"),
            "after": Decimal("1200000.10"),
        },
        "maturity_years": {"before": [2027, 2028], "after": [2027, 2028, 2029]},
    }
    assert change["principal_delta"] == Decimal("200000.10")
    assert change["before"]["final_maturity_year"] == 2028
    assert change["after"]["final_maturity_year"] == 2029

    assert result["totals"] == {
        "before": Decimal("1325000.25"),
        "after": Decimal("1280000.35"),
        "delta": Decimal("-44999.90"),
    }


def test_diff_detects_link_and_date_changes_with_zero_principal_delta():
    after_url = "https://records.example.gov/resolutions/2026-14-amended.pdf"
    result = diff_bond_resolutions(
        [_record()], [_record(resolution_url=after_url, adopted_on="2026-04-01")]
    )
    (change,) = result["changed"]
    assert set(change["changes"]) == {"resolution_url", "adopted_on"}
    assert change["changes"]["resolution_url"] == {"before": URL, "after": after_url}
    assert change["principal_delta"] == Decimal("0.00")
    assert result["totals"]["delta"] == 0


def test_diff_treats_equal_decimal_scales_as_unchanged():
    result = diff_bond_resolutions(
        [_record(principal_amount="4500000")],
        [_record(principal_amount="$4,500,000.00", maturity_years=[2028, 2027, 2027])],
    )
    assert result["changed"] == []
    assert len(result["unchanged"]) == 1


def test_diff_keys_by_jurisdiction_and_id():
    before = [_record("1", jurisdiction="Town A"), _record("1", jurisdiction="Town B")]
    after = [_record("1", jurisdiction="Town B"), _record("1", jurisdiction=None)]
    result = diff_bond_resolutions(before, after)
    assert [r["jurisdiction"] for r in result["added"]] == [None]
    assert [r["jurisdiction"] for r in result["removed"]] == ["Town A"]
    assert result["unchanged"] == [{"jurisdiction": "Town B", "resolution_id": "1"}]


def test_diff_output_is_sorted_and_order_independent():
    before = [_record("Z"), _record("M"), _record("A")]
    after = [_record("Q"), _record("B")]
    first = diff_bond_resolutions(before, after)
    second = diff_bond_resolutions(list(reversed(before)), list(reversed(after)))
    assert first == second
    assert [r["resolution_id"] for r in first["removed"]] == ["A", "M", "Z"]
    assert [r["resolution_id"] for r in first["added"]] == ["B", "Q"]


def test_diff_empty_inputs():
    assert diff_bond_resolutions([], []) == {
        "added": [],
        "removed": [],
        "changed": [],
        "unchanged": [],
        "totals": {"before": Decimal(0), "after": Decimal(0), "delta": Decimal(0)},
    }


def test_diff_totals_are_exact_for_large_mixed_scale_amounts():
    before = [_record("A", principal_amount="99999999999999999999999999999999.99")]
    after = [
        _record("A", principal_amount="99999999999999999999999999999999.99"),
        _record("B", principal_amount="0.01"),
    ]
    totals = diff_bond_resolutions(before, after)["totals"]
    assert totals["after"] == Decimal("100000000000000000000000000000000.00")
    assert totals["delta"] == Decimal("0.01")


def test_diff_rejects_duplicates_and_bad_containers():
    with pytest.raises(ValueError, match="duplicate"):
        diff_bond_resolutions([_record("A"), _record(" A ")], [])
    with pytest.raises(TypeError):
        diff_bond_resolutions("records", [])
    with pytest.raises(TypeError):
        diff_bond_resolutions([], {"id": "A"})


def test_diff_does_not_mutate_inputs():
    before = [_record("A", maturity_years=[2030, 2027])]
    after = [_record("A", principal_amount="1")]
    snapshots = copy.deepcopy((before, after))
    diff_bond_resolutions(before, after)
    assert (before, after) == snapshots


def test_compared_fields_are_stable():
    assert COMPARED_FIELDS == (
        "document_type",
        "purpose",
        "principal_amount",
        "maturity_years",
        "adopted_on",
        "resolution_url",
    )
