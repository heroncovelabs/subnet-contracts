import dataclasses
import json
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.contract_trail import (
    AwardChange,
    AwardRecord,
    diff_award_records,
    filter_award_records,
    normalize_award_record,
)

def award(award_id="CONT_AWD_0001", **overrides):
    values = {
        "generated_internal_id": award_id,
        "modification_number": "P00001",
        "total_obligation": "125000.50",
        "base_and_all_options_value": "500000.00",
        "action_date": "2026-03-01",
        "recipient": {"recipient_name": "Example Services LLC"},
        "place_of_performance": {
            "state_code": "CA",
            "county_code": "037",
            "congressional_code": "12",
        },
    }
    values.update(overrides)
    return values

def subaward(number="SUB-1", **overrides):
    values = {
        "award_id": "ASST_NON_0002",
        "subaward_number": number,
        "amount": 2500,
        "sub_action_date": "2026-04-15T00:00:00",
        "place_of_performance": {"state_code": "tx", "county_code": "201"},
    }
    values.update(overrides)
    return values

def test_normalize_award_keeps_exact_amounts_and_codes():
    record = normalize_award_record(award())
    assert record == AwardRecord(
        award_id="CONT_AWD_0001",
        subaward_number="",
        modification_number="P00001",
        obligation=Decimal("125000.50"),
        ceiling=Decimal("500000.00"),
        action_date="2026-03-01",
        state_code="CA",
        county_code="037",
        congressional_code="12",
    )
    assert record.key == ("CONT_AWD_0001", "")
    assert record.county == "CA-037"
    assert record.district == "CA-12"
    assert "Example" not in repr(record)
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.obligation = Decimal("0")

def test_normalize_subaward_and_defaults():
    record = normalize_award_record(subaward())
    assert record.key == ("ASST_NON_0002", "SUB-1")
    assert record.obligation == Decimal("2500.00")
    assert record.ceiling is None
    assert record.modification_number == "0"
    assert record.action_date == "2026-04-15"
    assert record.state_code == "TX"
    assert record.county == "TX-201"
    assert record.district is None
    assert normalize_award_record(record) is record

@pytest.mark.parametrize("value, expected", [
    ("1000", Decimal("1000.00")),
    (" -42.1 ", Decimal("-42.10")),
    (0.1, Decimal("0.10")),
    (Decimal("19.99"), Decimal("19.99")),
    (7, Decimal("7.00")),
])
def test_obligation_parsing_is_exact(value, expected):
    record = normalize_award_record(award(total_obligation=value))
    assert record.obligation == expected
    assert str(record.obligation) == str(expected)

def test_json_decimal_parsing_matches_string_input():
    payload = '{"Award ID": "A-1", "Award Amount": 1234567.89}'
    record = normalize_award_record(json.loads(payload, parse_float=Decimal))
    assert record.obligation == Decimal("1234567.89")

@pytest.mark.parametrize("value", [
    "abc", "1.005", "NaN", "Infinity", float("inf"), float("nan"), True, None, [],
])
def test_invalid_obligations_are_rejected(value):
    with pytest.raises(ValueError):
        normalize_award_record(award(total_obligation=value))

@pytest.mark.parametrize("overrides", [
    {"generated_internal_id": None},
    {"generated_internal_id": "  "},
    {"Award ID": "OTHER"},
    {"base_and_all_options_value": "-1.00"},
    {"action_date": "03/01/2026"},
    {"action_date": 20260301},
    {"modification_number": ["P1"]},
    {"place_of_performance": "CA"},
    {"place_of_performance": {"state_code": "California"}},
    {"place_of_performance": {"state_code": "CA", "county_code": "37A"}},
    {"place_of_performance": {"state_code": "CA", "congressional_code": "123"}},
])
def test_invalid_fields_are_rejected(overrides):
    with pytest.raises(ValueError):
        normalize_award_record(award(**overrides))

def test_non_mapping_record_is_rejected():
    with pytest.raises(TypeError):
        normalize_award_record(["CONT_AWD_0001"])

def test_matching_aliases_are_accepted():
    record = normalize_award_record({**award(), "Award ID": "CONT_AWD_0001"})
    assert record.award_id == "CONT_AWD_0001"

def test_identical_snapshots_have_no_changes():
    records = [award("A"), award("B"), subaward()]
    assert diff_award_records(records, list(reversed(records))) == []
    assert diff_award_records([], []) == []

def test_modification_obligation_and_ceiling_increase():
    before = [award()]
    after = [award(
        modification_number="P00002",
        total_obligation="150000.50",
        base_and_all_options_value="750000.00",
    )]
    assert diff_award_records(before, after) == [
        AwardChange("modification", "CONT_AWD_0001", "", "P00001", "P00002", None),
        AwardChange(
            "obligation_changed", "CONT_AWD_0001", "",
            Decimal("125000.50"), Decimal("150000.50"), Decimal("25000.00"),
        ),
        AwardChange(
            "ceiling_increased", "CONT_AWD_0001", "",
            Decimal("500000.00"), Decimal("750000.00"), Decimal("250000.00"),
        ),
    ]

def test_deobligation_and_ceiling_decrease():
    before = [award()]
    after = [award(total_obligation="100000.50", base_and_all_options_value="400000")]
    kinds = [(c.kind, c.delta) for c in diff_award_records(before, after)]
    assert kinds == [
        ("obligation_changed", Decimal("-25000.00")),
        ("ceiling_decreased", Decimal("-100000.00")),
    ]

def test_ceiling_presence_change_has_no_delta():
    before = [award(base_and_all_options_value=None)]
    after = [award()]
    assert diff_award_records(before, after) == [
        AwardChange(
            "ceiling_changed", "CONT_AWD_0001", "", None, Decimal("500000.00"), None
        ),
    ]

def test_equal_amounts_with_different_precision_are_unchanged():
    before = [award(total_obligation="10", base_and_all_options_value=10)]
    after = [award(total_obligation="10.00", base_and_all_options_value="10.0")]
    assert diff_award_records(before, after) == []

def test_added_and_removed_records_are_sorted():
    before = [award("B"), subaward("SUB-2"), award("A")]
    after = [award("A"), subaward("SUB-1"), award("C")]
    changes = diff_award_records(before, after)
    assert [(c.kind, c.award_id, c.subaward_number) for c in changes] == [
        ("added", "ASST_NON_0002", "SUB-1"),
        ("removed", "ASST_NON_0002", "SUB-2"),
        ("removed", "B", ""),
        ("added", "C", ""),
    ]
    assert changes[0].after == normalize_award_record(subaward("SUB-1"))
    assert changes[1].before == normalize_award_record(subaward("SUB-2"))

def test_diff_is_deterministic_regardless_of_input_order():
    before = [award("A"), award("B", total_obligation="1")]
    after = [award("B", total_obligation="2"), award("A", modification_number="P9")]
    first = diff_award_records(before, after)
    second = diff_award_records(list(reversed(before)), list(reversed(after)))
    assert first == second
    assert [c.award_id for c in first] == ["A", "B"]

def test_diff_rejects_duplicates_and_bad_inputs():
    with pytest.raises(ValueError):
        diff_award_records([award(), award(modification_number="P2")], [])
    with pytest.raises(TypeError):
        diff_award_records(award(), [])
    with pytest.raises(TypeError):
        diff_award_records([], "records")

def test_filter_by_state_county_and_district():
    records = [
        award("CA-LA", place_of_performance={
            "state_code": "CA", "county_code": "037", "congressional_code": "30",
        }),
        award("CA-SF", place_of_performance={
            "state_code": "CA", "county_code": "075", "congressional_code": "11",
        }),
        award("NY", place_of_performance={
            "state_code": "NY", "county_code": "061", "congressional_code": "10",
        }),
        award("NOWHERE", place_of_performance=None),
        subaward(),
    ]
    ids = lambda selected: [r.award_id for r in selected]
    assert ids(filter_award_records(records, states=["ca"])) == ["CA-LA", "CA-SF"]
    assert ids(filter_award_records(records, counties=["CA-37"])) == ["CA-LA"]
    assert ids(filter_award_records(records, districts=["NY-10"])) == ["NY"]
    assert ids(filter_award_records(
        records, counties=["TX-201"], districts=["CA-11"]
    )) == ["CA-SF", "ASST_NON_0002"]
    assert filter_award_records(records, states=["WA"]) == []

def test_filter_does_not_confuse_county_and_district_codes():
    records = [award(place_of_performance={
        "state_code": "CA", "county_code": "012", "congressional_code": "01",
    })]
    assert filter_award_records(records, districts=["CA-12"]) == []
    assert len(filter_award_records(records, counties=["CA-12"])) == 1
    assert len(filter_award_records(records, districts=["CA-1"])) == 1

@pytest.mark.parametrize("selectors, error", [
    ({}, ValueError),
    ({"states": "CA"}, TypeError),
    ({"states": ["CA-037"]}, ValueError),
    ({"counties": ["CA"]}, ValueError),
    ({"counties": ["CA-1234"]}, ValueError),
    ({"districts": ["12"]}, ValueError),
    ({"districts": [12]}, ValueError),
])
def test_filter_rejects_invalid_selectors(selectors, error):
    with pytest.raises(error):
        filter_award_records([award()], **selectors)
