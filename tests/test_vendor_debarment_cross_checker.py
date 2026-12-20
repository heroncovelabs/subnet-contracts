import copy
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.vendor_debarment_cross_checker import (
    DebarmentMatch,
    crossCheckVendorDebarment,
)


def _award(vendor, **extra):
    return {"vendor": vendor, **extra}


def _record(name, **extra):
    return {"name": name, **extra}


def test_exports():
    from subnet_contracts.sunlight import vendor_debarment_cross_checker as module

    assert module.__all__ == ["DebarmentMatch", "crossCheckVendorDebarment"]


def test_no_awards_or_no_records_yields_no_matches():
    assert crossCheckVendorDebarment([], [_record("Acme")]) == ()
    assert crossCheckVendorDebarment([_award("Acme")], []) == ()


def test_unmatched_vendors_are_not_reported():
    awards = [_award("Acme Paving"), _award("Blue River Supply")]
    records = [_record("Harbor Electric")]
    assert crossCheckVendorDebarment(awards, records) == ()


def test_name_match_happy_path_reports_full_record():
    awards = [
        _award("Acme Paving, Inc.", award_id="A-1", award_date="2024-05-01"),
    ]
    records = [
        _record(
            "ACME PAVING LLC",
            exclusion_id="X-9",
            start_date="2024-01-01",
            end_date="2026-12-31",
            reason="  Bid   rigging ",
        )
    ]
    (match,) = crossCheckVendorDebarment(awards, records)
    assert isinstance(match, DebarmentMatch)
    assert match.to_dict() == {
        "award_index": 0,
        "award_id": "A-1",
        "vendor_name": "Acme Paving, Inc.",
        "vendor_id": None,
        "award_date": "2024-05-01",
        "exclusion_index": 0,
        "exclusion_id": "X-9",
        "excluded_name": "ACME PAVING LLC",
        "match_type": "name",
        "normalized_name": "acme paving",
        "start_date": "2024-01-01",
        "end_date": "2026-12-31",
        "reason": "Bid rigging",
        "active": True,
    }


@pytest.mark.parametrize(
    "awarded, listed",
    [
        ("The Acme Co.", "acme"),
        ("Acme L.L.C.", "ACME"),
        ("Smith & Sons Corp", "Smith and Sons"),
        ("  Acme\tPaving  Company Inc ", "acme paving"),
        ("｡ＡＣＭＥ", "acme"),
        ("O'Brien-Hall Ltd", "O Brien Hall"),
    ],
)
def test_name_normalization_variants(awarded, listed):
    (match,) = crossCheckVendorDebarment([_award(awarded)], [_record(listed)])
    assert match.match_type == "name"


def test_suffix_only_name_keeps_its_tokens():
    (match,) = crossCheckVendorDebarment([_award("Company")], [_record("company")])
    assert match.normalized_name == "company"
    assert crossCheckVendorDebarment([_award("Company")], [_record("Acme Company")]) == ()


def test_similar_but_different_names_do_not_match():
    awards = [_award("Acme Paving"), _award("Acme Paving West")]
    (match,) = crossCheckVendorDebarment(awards, [_record("Acme Paving Inc")])
    assert match.award_index == 0


def test_vendor_id_match_overrides_different_names():
    awards = [_award("Acme Holdings", vendor_id="abc123")]
    records = [_record("Totally Different Name", uei=" ABC123 ")]
    (match,) = crossCheckVendorDebarment(awards, records)
    assert match.match_type == "vendor_id"
    assert match.vendor_id == "abc123"


def test_conflicting_vendor_ids_block_name_match():
    awards = [_award("Acme", vendor_id="111")]
    records = [_record("Acme", vendor_id="222")]
    assert crossCheckVendorDebarment(awards, records) == ()


def test_name_match_used_when_only_one_side_has_vendor_id():
    awards = [_award("Acme", duns=123456789)]
    records = [_record("Acme Inc")]
    (match,) = crossCheckVendorDebarment(awards, records)
    assert match.match_type == "name"
    assert match.vendor_id == "123456789"


@pytest.mark.parametrize(
    "award_date, expected",
    [
        ("2023-12-31", False),
        ("2024-01-01", True),
        ("2025-06-15", True),
        ("2025-12-31", True),
        ("2026-01-01", False),
        (None, None),
    ],
)
def test_active_window_is_inclusive(award_date, expected):
    awards = [_award("Acme", award_date=award_date)]
    records = [_record("Acme", start_date="2024-01-01", end_date="2025-12-31")]
    (match,) = crossCheckVendorDebarment(awards, records)
    assert match.active is expected


def test_open_ended_windows():
    awards = [_award("Acme", date=date(1990, 1, 1)), _award("Acme", date="2999-01-01")]
    records = [
        _record("Acme", effective_date="2000-01-01"),
        _record("Acme", termination_date="2000-01-01"),
        _record("Acme"),
    ]
    matches = crossCheckVendorDebarment(awards, records)
    assert [(m.award_index, m.exclusion_index, m.active) for m in matches] == [
        (0, 0, False),
        (0, 1, True),
        (0, 2, True),
        (1, 0, True),
        (1, 1, False),
        (1, 2, True),
    ]


def test_order_follows_award_then_record_input_order():
    awards = [
        _award("Zeta Corp", award_id="A-2"),
        _award("Alpha LLC", award_id="A-1"),
        _award("Zeta", award_id="A-3"),
    ]
    records = [_record("Alpha", id="R-2"), _record("Zeta", id="R-1")]
    matches = crossCheckVendorDebarment(awards, records)
    assert [(m.award_id, m.exclusion_id) for m in matches] == [
        ("A-2", "R-1"),
        ("A-1", "R-2"),
        ("A-3", "R-1"),
    ]


def test_one_award_matching_several_records():
    awards = [_award("Acme", vendor_id="V1")]
    records = [_record("Other", vendor_id="v1"), _record("Acme"), _record("Acme", vendor_id="V2")]
    matches = crossCheckVendorDebarment(awards, records)
    assert [(m.exclusion_index, m.match_type) for m in matches] == [
        (0, "vendor_id"),
        (1, "name"),
    ]


def test_aliases_and_generators_are_accepted():
    awards = (a for a in [{"vendor_name": "Acme", "contract_id": 7}, {"name": "Beta"}])
    records = iter([{"vendor": "Beta", "record_id": "R"}, {"vendor_name": "Acme"}])
    matches = crossCheckVendorDebarment(awards, records)
    assert [(m.award_id, m.exclusion_id, m.vendor_name) for m in matches] == [
        ("7", None, "Acme"),
        (None, "R", "Beta"),
    ]


def test_inputs_are_not_mutated_and_result_is_deterministic():
    awards = [_award("Acme Inc", award_id="A", award_date="2024-02-02")]
    records = [_record("ACME", start_date="2024-01-01")]
    snapshot = (copy.deepcopy(awards), copy.deepcopy(records))
    first = crossCheckVendorDebarment(awards, records)
    second = crossCheckVendorDebarment(awards, records)
    assert first == second
    assert (awards, records) == snapshot


def test_match_is_frozen():
    (match,) = crossCheckVendorDebarment([_award("Acme")], [_record("Acme")])
    with pytest.raises(AttributeError):
        match.active = False


@pytest.mark.parametrize("bad", [None, 5, "Acme", b"Acme", {"vendor": "Acme"}])
def test_non_iterable_collections_rejected(bad):
    with pytest.raises(TypeError):
        crossCheckVendorDebarment(bad, [])
    with pytest.raises(TypeError):
        crossCheckVendorDebarment([], bad)


@pytest.mark.parametrize(
    "award, error",
    [
        ("Acme", TypeError),
        ({1: "Acme"}, TypeError),
        ({}, ValueError),
        ({"vendor": None}, ValueError),
        ({"vendor": "   "}, ValueError),
        ({"vendor": "!!!"}, ValueError),
        ({"vendor": 42}, TypeError),
        ({"vendor": "Acme", "award_id": ""}, ValueError),
        ({"vendor": "Acme", "award_id": True}, TypeError),
        ({"vendor": "Acme", "vendor_id": "a\nb"}, ValueError),
        ({"vendor": "Acme", "award_date": "05/01/2024"}, ValueError),
        ({"vendor": "Acme", "award_date": datetime(2024, 5, 1)}, TypeError),
        ({"vendor": "Acme", "award_date": 20240501}, TypeError),
    ],
)
def test_malformed_awards_rejected(award, error):
    with pytest.raises(error):
        crossCheckVendorDebarment([award], [_record("Acme")])


@pytest.mark.parametrize(
    "record, error",
    [
        ([], TypeError),
        ({"reason": "fraud"}, ValueError),
        ({"name": "Acme", "reason": 3}, TypeError),
        ({"name": "Acme", "start_date": "2025-01-01", "end_date": "2024-01-01"}, ValueError),
        ({"name": "Acme", "end_date": "not-a-date"}, ValueError),
    ],
)
def test_malformed_records_rejected(record, error):
    with pytest.raises(error):
        crossCheckVendorDebarment([_award("Acme")], [record])


def test_duplicate_identifiers_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        crossCheckVendorDebarment([_award("A", award_id="1"), _award("B", id=" 1 ")], [])
    with pytest.raises(ValueError, match="duplicate"):
        crossCheckVendorDebarment([], [_record("A", exclusion_id="X"), _record("B", id="X")])


def test_same_identifier_allowed_across_awards_and_records():
    (match,) = crossCheckVendorDebarment([_award("Acme", id="1")], [_record("Acme", id="1")])
    assert (match.award_id, match.exclusion_id) == ("1", "1")
