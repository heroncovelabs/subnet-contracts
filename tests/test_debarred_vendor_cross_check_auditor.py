import copy
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.debarred_vendor_cross_check_auditor import (
    DebarredVendorMatch,
    auditDebarredVendorCrossCheck,
    normalize_vendor_name,
)


def _award(vendor, **extra):
    return {"vendor": vendor, **extra}


def _record(name, **extra):
    return {"name": name, **extra}


def test_exports():
    from subnet_contracts.sunlight import debarred_vendor_cross_check_auditor as module

    assert module.__all__ == [
        "DebarredVendorMatch",
        "auditDebarredVendorCrossCheck",
        "normalize_vendor_name",
    ]


def test_module_uses_only_stdlib_imports():
    import ast
    import sys
    from pathlib import Path

    module = sys.modules[
        "subnet_contracts.sunlight.debarred_vendor_cross_check_auditor"
    ]
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}


def test_no_awards_or_no_records_yields_no_matches():
    assert auditDebarredVendorCrossCheck([], [_record("Acme")]) == ()
    assert auditDebarredVendorCrossCheck([_award("Acme")], []) == ()
    assert auditDebarredVendorCrossCheck([], []) == ()


def test_unmatched_vendors_are_not_reported():
    awards = [_award("Acme Paving"), _award("Blue River Supply")]
    records = [_record("Harbor Electric")]
    assert auditDebarredVendorCrossCheck(awards, records) == ()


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
    (match,) = auditDebarredVendorCrossCheck(awards, records)
    assert isinstance(match, DebarredVendorMatch)
    assert match.award_index == 0
    assert match.award_id == "A-1"
    assert match.vendor_name == "Acme Paving, Inc."
    assert match.vendor_id is None
    assert match.award_date == "2024-05-01"
    assert match.exclusion_index == 0
    assert match.exclusion_id == "X-9"
    assert match.excluded_name == "ACME PAVING LLC"
    assert match.excluded_vendor_id is None
    assert match.match_type == "name"
    assert match.normalized_name == "acme paving"
    assert match.start_date == "2024-01-01"
    assert match.end_date == "2026-12-31"
    assert match.reason == "Bid rigging"
    assert match.active is True
    assert match.to_dict() == {
        "award_index": 0,
        "award_id": "A-1",
        "vendor_name": "Acme Paving, Inc.",
        "vendor_id": None,
        "award_date": "2024-05-01",
        "exclusion_index": 0,
        "exclusion_id": "X-9",
        "excluded_name": "ACME PAVING LLC",
        "excluded_vendor_id": None,
        "match_type": "name",
        "normalized_name": "acme paving",
        "start_date": "2024-01-01",
        "end_date": "2026-12-31",
        "reason": "Bid rigging",
        "active": True,
    }


def test_result_is_a_tuple():
    result = auditDebarredVendorCrossCheck([_award("Acme")], [_record("Acme")])
    assert isinstance(result, tuple)


@pytest.mark.parametrize(
    "awarded, listed",
    [
        ("The Acme Co.", "acme"),
        ("Acme L.L.C.", "ACME"),
        ("Smith & Sons Corp", "Smith and Sons"),
        ("  Acme\tPaving  Company Inc ", "acme paving"),
        ("｡ＡＣＭＥ", "acme"),
        ("O'Brien-Hall Ltd", "O Brien Hall"),
        ("Acme Paving, LLP", "ACME PAVING, P.L.L.C."),
        ("The Harbor Electric Corporation", "harbor electric"),
        ("Blue River Supply and Equipment", "Blue River Supply & Equipment"),
        ("Straße Bau GmbH", "STRASSE BAU GMBH"),
        ("Northwind Co., Ltd.", "NORTHWIND LIMITED"),
        ("The Acme Company Ltd Inc", "ACME"),
        ("Acme Limited", "acme"),
        ("Acme Plc", "acme"),
        ("Acme PLLC", "acme"),
        ("Acme LP", "acme"),
    ],
)
def test_name_normalization_variants(awarded, listed):
    (match,) = auditDebarredVendorCrossCheck([_award(awarded)], [_record(listed)])
    assert match.match_type == "name"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Acme Paving Inc.", "acme paving"),
        ("ACME PAVING", "acme paving"),
        ("  Acme   Paving  ", "acme paving"),
        ("The Acme Co.", "acme"),
        ("Acme & Sons", "acme and sons"),
        ("Acme &&& Sons", "acme and sons"),
        ("A & B", "a and b"),
        ("Acme, Inc.", "acme"),
        ("  ", ""),
        ("!!!", ""),
        ("Company", "company"),
        ("The", "the"),
        ("L.L.C.", "llc"),
        ("&", "and"),
        ("Acme Co", "acme"),
        ("Acme Co. Inc. LLC", "acme"),
        ("Ｆｕｌｌｗｉｄｔｈ Ｃｏｒｐ", "fullwidth"),
        ("Smith & Sons, Ltd.", "smith and sons"),
        ("Smith & Sons Remainder", "smith and sons remainder"),
    ],
)
def test_normalize_vendor_name(raw, expected):
    assert normalize_vendor_name(raw) == expected


def test_normalize_vendor_name_is_deterministic_and_idempotent():
    for raw in ["The Acme Paving Co.", "Smith & Sons", "L.L.C.", "  O'Brien-Hall  "]:
        first = normalize_vendor_name(raw)
        assert first == normalize_vendor_name(raw)
        if first:
            assert normalize_vendor_name(first) == first


def test_normalize_vendor_name_rejects_non_strings():
    with pytest.raises(TypeError):
        normalize_vendor_name(None)
    with pytest.raises(TypeError):
        normalize_vendor_name(42)


def test_suffix_only_name_keeps_its_tokens():
    (match,) = auditDebarredVendorCrossCheck([_award("Company")], [_record("company")])
    assert match.normalized_name == "company"
    assert auditDebarredVendorCrossCheck([_award("Company")], [_record("Acme Company")]) == ()
    (match,) = auditDebarredVendorCrossCheck([_award("The")], [_record("THE")])
    assert match.normalized_name == "the"
    assert auditDebarredVendorCrossCheck([_award("The")], [_record("The Acme")]) == ()


def test_similar_but_different_names_do_not_match():
    awards = [_award("Acme Paving"), _award("Acme Paving West")]
    (match,) = auditDebarredVendorCrossCheck(awards, [_record("Acme Paving Inc")])
    assert match.award_index == 0


def test_and_inside_a_name_is_kept():
    assert normalize_vendor_name("Smith and Sons") == "smith and sons"
    assert normalize_vendor_name("Smith & Sons") == "smith and sons"
    assert auditDebarredVendorCrossCheck([_award("Sons")], [_record("Smith and Sons")]) == ()
    assert auditDebarredVendorCrossCheck([_award("Smith")], [_record("Smith & Sons")]) == ()
    assert auditDebarredVendorCrossCheck([_award("And")], [_record("Smith and Sons")]) == ()


def test_normalized_name_is_the_shared_key():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("The Acme Paving Co.")], [_record("ACME PAVING LLC")]
    )
    assert match.normalized_name == "acme paving"


def test_vendor_id_match_overrides_different_names():
    awards = [_award("Acme Holdings", vendor_id="abc123")]
    records = [_record("Totally Different Name", uei=" ABC123 ")]
    (match,) = auditDebarredVendorCrossCheck(awards, records)
    assert match.match_type == "vendor_id"
    assert match.vendor_id == "abc123"
    assert match.excluded_vendor_id == "ABC123"
    assert match.normalized_name == "totally different name"


def test_conflicting_vendor_ids_block_name_match():
    awards = [_award("Acme", vendor_id="111")]
    records = [_record("Acme", vendor_id="222")]
    assert auditDebarredVendorCrossCheck(awards, records) == ()


def test_name_match_used_when_only_one_side_has_vendor_id():
    awards = [_award("Acme", duns=123456789)]
    records = [_record("Acme Inc")]
    (match,) = auditDebarredVendorCrossCheck(awards, records)
    assert match.match_type == "name"
    assert match.vendor_id == "123456789"
    assert match.excluded_vendor_id is None
    assert match.normalized_name == "acme"


@pytest.mark.parametrize(
    "award_extra, record_extra",
    [
        ({"uei": "ABC123"}, {"vendor_id": "abc123"}),
        ({"duns": 123456789}, {"duns": "123456789"}),
        ({"cage": "7K4L2"}, {"cage": " 7k4l2 "}),
        ({"vendor_id": "  V-1 "}, {"uei": "v-1"}),
    ],
)
def test_vendor_id_aliases_match_ignoring_case_and_whitespace(award_extra, record_extra):
    awards = [_award("Acme", **award_extra)]
    records = [_record("Some Other Name", **record_extra)]
    (match,) = auditDebarredVendorCrossCheck(awards, records)
    assert match.match_type == "vendor_id"


def test_unicode_case_folding_for_vendor_ids():
    awards = [_award("Acme", vendor_id="straße")]
    records = [_record("Acme", vendor_id="STRASSE")]
    (match,) = auditDebarredVendorCrossCheck(awards, records)
    assert match.match_type == "vendor_id"


@pytest.mark.parametrize(
    "award_date, expected",
    [
        ("2023-12-31", False),
        ("2024-01-01", True),
        ("2025-06-15", True),
        ("2025-12-31", True),
        ("2026-01-01", False),
        (date(2024, 1, 1), True),
        (date(2023, 12, 31), False),
        (None, None),
    ],
)
def test_active_window_is_inclusive(award_date, expected):
    awards = [_award("Acme", award_date=award_date)]
    records = [_record("Acme", start_date="2024-01-01", end_date="2025-12-31")]
    (match,) = auditDebarredVendorCrossCheck(awards, records)
    assert match.active is expected


def test_missing_award_date_is_recorded_as_none():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("Acme")], [_record("Acme", start_date="2024-01-01")]
    )
    assert match.award_date is None
    assert match.active is None


def test_single_day_window():
    records = [_record("Acme", start_date=date(2024, 6, 1), end_date=date(2024, 6, 1))]
    awards = [
        _award("Acme", award_date="2024-05-31"),
        _award("Acme", award_date="2024-06-01"),
        _award("Acme", award_date="2024-06-02"),
    ]
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [m.active for m in matches] == [False, True, False]


def test_open_ended_windows():
    awards = [_award("Acme", date=date(1990, 1, 1)), _award("Acme", date="2999-01-01")]
    records = [
        _record("Acme", effective_date="2000-01-01"),
        _record("Acme", termination_date="2000-01-01"),
        _record("Acme"),
    ]
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [(m.award_index, m.exclusion_index, m.active) for m in matches] == [
        (0, 0, False),
        (0, 1, True),
        (0, 2, True),
        (1, 0, True),
        (1, 1, False),
        (1, 2, True),
    ]


def test_dates_are_normalized_to_iso_strings():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("Acme", award_date=date(2024, 2, 3))],
        [_record("Acme", start_date=date(2024, 1, 1), end_date="2024-12-31")],
    )
    assert (match.award_date, match.start_date, match.end_date) == (
        "2024-02-03",
        "2024-01-01",
        "2024-12-31",
    )
    assert match.active is True


def test_whitespace_around_dates_is_ignored():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("Acme", award_date=" 2024-02-03 ")],
        [_record("Acme", start_date=" 2024-02-01 ", end_date=" 2024-02-28 ")],
    )
    assert (match.award_date, match.start_date, match.end_date) == (
        "2024-02-03",
        "2024-02-01",
        "2024-02-28",
    )


def test_order_follows_award_then_record_input_order():
    awards = [
        _award("Zeta Corp", award_id="A-2"),
        _award("Alpha LLC", award_id="A-1"),
        _award("Zeta", award_id="A-3"),
    ]
    records = [_record("Alpha", id="R-2"), _record("Zeta", id="R-1")]
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [(m.award_id, m.exclusion_id) for m in matches] == [
        ("A-2", "R-1"),
        ("A-1", "R-2"),
        ("A-3", "R-1"),
    ]
    assert [m.award_index for m in matches] == [0, 1, 2]
    assert [m.exclusion_index for m in matches] == [1, 0, 1]


def test_one_award_matching_several_records():
    awards = [_award("Acme", vendor_id="V1")]
    records = [_record("Other", vendor_id="v1"), _record("Acme"), _record("Acme", vendor_id="V2")]
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [(m.exclusion_index, m.match_type) for m in matches] == [
        (0, "vendor_id"),
        (1, "name"),
    ]


def test_several_awards_matching_one_record():
    awards = [_award("Acme Inc"), _award("Other"), _award("THE ACME LLC")]
    records = [_record("Acme")]
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [(m.award_index, m.exclusion_index) for m in matches] == [(0, 0), (2, 0)]


def test_aliases_and_generators_are_accepted():
    awards = (
        award
        for award in [
            {"vendor_name": "Acme", "contract_id": 7, "date": "2024-03-01", "uei": "U1"},
            {"name": "Beta", "date": "2024-03-01"},
            {"recipient": "Gamma", "id": "G-1"},
            {"recipient_name": "Delta", "award_id": "D-1"},
        ]
    )
    records = iter(
        [
            {"vendor": "Beta", "record_id": "R-B", "effective_date": "2024-01-01"},
            {"vendor_name": "Acme", "debarment_id": "R-A", "uei": "u1", "reason": "fraud"},
            {"excluded_name": "Gamma"},
            {"name": "Delta"},
        ]
    )
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [
        (m.award_index, m.award_id, m.exclusion_index, m.exclusion_id, m.match_type)
        for m in matches
    ] == [
        (0, "7", 1, "R-A", "vendor_id"),
        (1, None, 0, "R-B", "name"),
        (2, "G-1", 2, None, "name"),
        (3, "D-1", 3, None, "name"),
    ]
    assert matches[0].reason == "fraud"
    assert matches[1].active is True
    assert matches[2].active is None
    assert matches[3].active is None


def test_vendor_name_aliases_prefer_the_documented_order():
    (match,) = auditDebarredVendorCrossCheck(
        [{"vendor": "Acme", "name": "Something Else"}], [{"name": "Acme"}]
    )
    assert match.vendor_name == "Acme"


def test_none_alias_falls_through_to_next_name_field():
    (match,) = auditDebarredVendorCrossCheck(
        [{"vendor": None, "name": "Acme"}], [_record("Acme")]
    )
    assert match.vendor_name == "Acme"


def test_optional_fields_default_to_none():
    (match,) = auditDebarredVendorCrossCheck([_award("Acme")], [_record("Acme")])
    assert match.to_dict() == {
        "award_index": 0,
        "award_id": None,
        "vendor_name": "Acme",
        "vendor_id": None,
        "award_date": None,
        "exclusion_index": 0,
        "exclusion_id": None,
        "excluded_name": "Acme",
        "excluded_vendor_id": None,
        "match_type": "name",
        "normalized_name": "acme",
        "start_date": None,
        "end_date": None,
        "reason": None,
        "active": None,
    }


def test_blank_optional_text_is_treated_as_none():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("Acme", award_id="  A-1  ")],
        [_record("Acme", exclusion_id=" X ", reason="   ")],
    )
    assert match.award_id == "A-1"
    assert match.exclusion_id == "X"
    assert match.reason is None
    with pytest.raises(ValueError):
        auditDebarredVendorCrossCheck([_award("Acme", vendor_id="  ")], [_record("Acme")])


def test_names_are_whitespace_collapsed_and_recorded_as_given():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("  Acme\tPaving  Inc.  ")], [_record("ACME   PAVING, LLC")]
    )
    assert match.vendor_name == "Acme Paving Inc."
    assert match.excluded_name == "ACME PAVING, LLC"


def test_integer_identifiers_are_recorded_as_strings():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("Acme", award_id=5, vendor_id=99)], [_record("Acme", exclusion_id=6)]
    )
    assert match.award_id == "5"
    assert match.vendor_id == "99"
    assert match.exclusion_id == "6"
    assert match.match_type == "name"


def test_inputs_are_not_mutated_and_result_is_deterministic():
    awards = [_award("Acme Inc", award_id="A", award_date="2024-02-02", vendor_id="V1")]
    records = [_record("ACME", start_date="2024-01-01", reason=" fraud ", vendor_id="v1")]
    snapshot = (copy.deepcopy(awards), copy.deepcopy(records))
    first = auditDebarredVendorCrossCheck(awards, records)
    second = auditDebarredVendorCrossCheck(awards, records)
    assert first == second
    assert all(a.to_dict() == b.to_dict() for a, b in zip(first, second))
    assert (awards, records) == snapshot


def test_match_is_frozen():
    (match,) = auditDebarredVendorCrossCheck([_award("Acme")], [_record("Acme")])
    with pytest.raises(AttributeError):
        match.active = False


def test_to_dict_returns_a_fresh_dict():
    (match,) = auditDebarredVendorCrossCheck([_award("Acme")], [_record("Acme")])
    first = match.to_dict()
    first["active"] = "changed"
    assert match.to_dict()["active"] is None


@pytest.mark.parametrize("bad", [None, 5, "Acme", b"Acme", bytearray(b"Acme"), {"vendor": "Acme"}])
def test_non_iterable_collections_rejected(bad):
    with pytest.raises(TypeError):
        auditDebarredVendorCrossCheck(bad, [])
    with pytest.raises(TypeError):
        auditDebarredVendorCrossCheck([], bad)


@pytest.mark.parametrize(
    "award, error",
    [
        ("Acme", TypeError),
        ([], TypeError),
        ({1: "Acme"}, TypeError),
        ({}, ValueError),
        ({"vendor": None}, ValueError),
        ({"vendor": "   "}, ValueError),
        ({"vendor": "!!!"}, ValueError),
        ({"vendor": "\u3000"}, ValueError),
        ({"vendor": 42}, TypeError),
        ({"vendor": "Acme", "award_id": ""}, ValueError),
        ({"vendor": "Acme", "award_id": True}, TypeError),
        ({"vendor": "Acme", "award_id": 1.5}, TypeError),
        ({"vendor": "Acme", "vendor_id": "a\nb"}, ValueError),
        ({"vendor": "Acme", "vendor_id": False}, TypeError),
        ({"vendor": "Acme", "award_date": "05/01/2024"}, ValueError),
        ({"vendor": "Acme", "award_date": "2024-13-01"}, ValueError),
        ({"vendor": "Acme", "award_date": ""}, ValueError),
        ({"vendor": "Acme", "award_date": datetime(2024, 5, 1)}, TypeError),
        ({"vendor": "Acme", "award_date": 20240501}, TypeError),
    ],
)
def test_malformed_awards_rejected(award, error):
    with pytest.raises(error):
        auditDebarredVendorCrossCheck([award], [_record("Acme")])


@pytest.mark.parametrize(
    "record, error",
    [
        ([], TypeError),
        ({}, ValueError),
        ({"reason": "fraud"}, ValueError),
        ({"name": 3}, TypeError),
        ({"name": "Acme", "reason": 3}, TypeError),
        ({"name": "Acme", "reason": False}, TypeError),
        ({"name": "Acme", "start_date": "2025-01-01", "end_date": "2024-01-01"}, ValueError),
        ({"name": "Acme", "end_date": "not-a-date"}, ValueError),
        ({"name": "Acme", "start_date": datetime(2024, 1, 1)}, TypeError),
        ({"name": "Acme", "exclusion_id": []}, TypeError),
        ({"name": "Acme", "exclusion_id": " "}, ValueError),
        ({"name": "Acme", "uei": True}, TypeError),
    ],
)
def test_malformed_records_rejected(record, error):
    with pytest.raises(error):
        auditDebarredVendorCrossCheck([_award("Acme")], [record])


def test_exclusion_window_may_start_and_end_on_the_same_day():
    (match,) = auditDebarredVendorCrossCheck(
        [_award("Acme", award_date="2024-01-01")],
        [_record("Acme", start_date="2024-01-01", end_date="2024-01-01")],
    )
    assert match.active is True


def test_duplicate_identifiers_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        auditDebarredVendorCrossCheck([_award("A", award_id="1"), _award("B", id=" 1 ")], [])
    with pytest.raises(ValueError, match="duplicate"):
        auditDebarredVendorCrossCheck([], [_record("A", exclusion_id="X"), _record("B", id="X")])
    with pytest.raises(ValueError, match="duplicate"):
        auditDebarredVendorCrossCheck(
            [_award("A", award_id=7), _award("B", contract_id="7")], []
        )


def test_duplicate_identifiers_rejected_even_without_matches():
    with pytest.raises(ValueError):
        auditDebarredVendorCrossCheck(
            [_award("Unrelated", award_id="D"), _award("Other", award_id="D")], []
        )


def test_same_identifier_allowed_across_awards_and_records():
    (match,) = auditDebarredVendorCrossCheck([_award("Acme", id="1")], [_record("Acme", id="1")])
    assert (match.award_id, match.exclusion_id) == ("1", "1")


def test_entries_without_identifiers_never_collide():
    awards = [_award("Acme"), _award("Acme")]
    records = [_record("Acme"), _record("Acme")]
    matches = auditDebarredVendorCrossCheck(awards, records)
    assert [(m.award_index, m.exclusion_index) for m in matches] == [
        (0, 0),
        (0, 1),
        (1, 0),
        (1, 1),
    ]


def test_matching_is_case_insensitive_for_names_and_ids_together():
    awards = [_award("ACME, INC.", vendor_id="D1")]
    records = [
        _record("acme", vendor_id="d1"),
        _record("Acme", vendor_id="D2"),
        _record("Other", vendor_id="d1"),
    ]
    matches = auditDebarredVendorCrossCheck(awards, records)
    # Record 1 is blocked by the conflicting id; record 2 matches on id alone.
    assert [(m.exclusion_index, m.match_type) for m in matches] == [
        (0, "vendor_id"),
        (2, "vendor_id"),
    ]


def test_repeated_calls_with_dict_order_variance_are_equal():
    first = auditDebarredVendorCrossCheck(
        [{"vendor": "Acme", "award_date": "2024-01-01"}], [{"name": "ACME"}]
    )
    second = auditDebarredVendorCrossCheck(
        [{"award_date": "2024-01-01", "vendor": "Acme"}], [{"name": "ACME"}]
    )
    assert first == second
