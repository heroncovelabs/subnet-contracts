import copy
from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.modification_overrun_tracker import (
    OverrunRecord,
    trackModificationOverruns,
)


def _mod(contract_id="C-1", amount="0", on="2024-01-01", **extra):
    return {"contract_id": contract_id, "amount": amount, "date": on, **extra}


def test_tracks_cumulative_overrun_and_flags_breach():
    mods = [
        _mod(amount="40000", on="2024-01-10", modification_id="M1"),
        _mod(amount="50000", on="2024-02-10", modification_id="M2"),
        _mod(amount="20000", on="2024-03-10", modification_id="M3"),
    ]
    records = trackModificationOverruns(mods, {"ledger": {"C-1": "1000000"}})

    assert [r.modification_id for r in records] == ["M1", "M2", "M3"]
    assert [r.sequence for r in records] == [1, 2, 3]
    assert [r.cumulative_overrun for r in records] == [
        Decimal("40000"),
        Decimal("90000"),
        Decimal("110000"),
    ]
    assert [r.overrun_pct for r in records] == [
        Decimal("4.00"),
        Decimal("9.00"),
        Decimal("11.00"),
    ]
    assert [r.breached for r in records] == [False, False, True]
    assert records[-1] == OverrunRecord(
        contract_id="C-1",
        modification_id="M3",
        sequence=3,
        modified_on=date(2024, 3, 10),
        amount=Decimal("20000"),
        original_amount=Decimal("1000000"),
        cumulative_overrun=Decimal("110000"),
        revised_amount=Decimal("1110000"),
        overrun_pct=Decimal("11.00"),
        threshold_pct=Decimal("10"),
        breached=True,
    )


def test_exactly_at_threshold_is_not_a_breach():
    records = trackModificationOverruns(
        [_mod(amount="100", modification_id="M1"), _mod(amount="0.01", on="2024-01-02")],
        {"ledger": {"C-1": 1000}},
    )
    assert [r.breached for r in records] == [False, True]


def test_custom_threshold_and_fractional_comparison_is_exact():
    ledger = {"C-1": "3"}
    at_limit = trackModificationOverruns([_mod(amount="1")], {"ledger": ledger, "threshold_pct": "33.34"})
    over = trackModificationOverruns([_mod(amount="1")], {"ledger": ledger, "threshold_pct": "33.33"})
    assert at_limit[0].breached is False
    assert over[0].breached is True
    assert over[0].overrun_pct == Decimal("33.33")


def test_zero_threshold_flags_any_positive_overrun():
    records = trackModificationOverruns(
        [_mod(amount="0"), _mod(amount="1", on="2024-01-02")],
        {"ledger": {"C-1": 100}, "threshold_pct": 0},
    )
    assert [r.breached for r in records] == [False, True]


def test_deductive_modification_clears_breach():
    records = trackModificationOverruns(
        [
            _mod(amount="150", on="2024-01-01"),
            _mod(amount="-80", on="2024-02-01"),
        ],
        {"ledger": {"C-1": 1000}},
    )
    assert [r.cumulative_overrun for r in records] == [Decimal("150"), Decimal("70")]
    assert [r.revised_amount for r in records] == [Decimal("1150"), Decimal("1070")]
    assert [r.breached for r in records] == [True, False]


def test_net_savings_report_negative_overrun():
    records = trackModificationOverruns([_mod(amount=-250)], {"ledger": {"C-1": 1000}})
    assert records[0].cumulative_overrun == Decimal("-250")
    assert records[0].overrun_pct == Decimal("-25.00")
    assert records[0].breached is False


def test_orders_by_date_then_input_position_per_contract():
    mods = [
        _mod(amount="1", on="2024-03-01", modification_id="late"),
        _mod(amount="2", on="2024-01-01", modification_id="early-a"),
        _mod(amount="3", on=date(2024, 1, 1), modification_id="early-b"),
    ]
    records = trackModificationOverruns(mods, {"ledger": {"C-1": 100}})
    assert [r.modification_id for r in records] == ["early-a", "early-b", "late"]
    assert [r.cumulative_overrun for r in records] == [Decimal(2), Decimal(5), Decimal(6)]


def test_contracts_tracked_independently_and_sorted():
    mods = [
        _mod("B", amount="20", modification_id="b1"),
        _mod("A", amount="5", modification_id="a1"),
        _mod("B", amount="5", on="2024-01-02", modification_id="b2"),
    ]
    records = trackModificationOverruns(mods, {"ledger": {"A": 100, "B": 100}})
    assert [(r.contract_id, r.modification_id, r.sequence) for r in records] == [
        ("A", "a1", 1),
        ("B", "b1", 1),
        ("B", "b2", 2),
    ]
    assert [r.breached for r in records] == [False, True, True]
    assert records[2].cumulative_overrun == Decimal("25")


def test_integer_contract_ids_match_string_ledger_keys():
    records = trackModificationOverruns([_mod(7, amount="1")], {"ledger": {"7": 10}})
    assert records[0].contract_id == "7"


def test_default_modification_id_is_input_position():
    records = trackModificationOverruns(
        [_mod("A", amount="1"), _mod("B", amount="1")], {"ledger": {"A": 10, "B": 10}}
    )
    assert [r.modification_id for r in records] == ["0", "1"]


def test_empty_modifications_returns_empty_list():
    assert trackModificationOverruns([], {"ledger": {"C-1": 100}}) == []
    assert trackModificationOverruns(iter(()), {"ledger": {}}) == []


def test_overrun_pct_rounds_half_up():
    records = trackModificationOverruns([_mod(amount="1")], {"ledger": {"C-1": 8000}})
    assert records[0].overrun_pct == Decimal("0.01")


def test_inputs_not_mutated_and_result_deterministic():
    mods = [_mod(amount="5", on="2024-02-01"), _mod(amount="7", on="2024-01-01")]
    options = {"ledger": {"C-1": 50}, "threshold_pct": "15"}
    mods_copy, options_copy = copy.deepcopy(mods), copy.deepcopy(options)
    first = trackModificationOverruns(mods, options)
    second = trackModificationOverruns(mods, options)
    assert first == second
    assert mods == mods_copy
    assert options == options_copy


def test_records_are_frozen():
    record = trackModificationOverruns([_mod(amount="1")], {"ledger": {"C-1": 10}})[0]
    with pytest.raises(AttributeError):
        record.breached = False


@pytest.mark.parametrize(
    "options, error",
    [
        (None, TypeError),
        ({}, ValueError),
        ({"ledger": {"C-1": 10}, "extra": 1}, ValueError),
        ({"ledger": [("C-1", 10)]}, TypeError),
        ({"ledger": {"C-1": 0}}, ValueError),
        ({"ledger": {"C-1": -5}}, ValueError),
        ({"ledger": {"C-1": 1.5}}, TypeError),
        ({"ledger": {"C-1": "abc"}}, ValueError),
        ({"ledger": {" ": 10}}, ValueError),
        ({"ledger": {"7": 10, 7: 10}}, ValueError),
        ({"ledger": {"C-1": 10}, "threshold_pct": -1}, ValueError),
        ({"ledger": {"C-1": 10}, "threshold_pct": True}, TypeError),
        ({"ledger": {"C-1": 10}, "threshold_pct": "NaN"}, ValueError),
    ],
)
def test_invalid_options_rejected(options, error):
    with pytest.raises(error):
        trackModificationOverruns([], options)


@pytest.mark.parametrize(
    "modification, error",
    [
        ("not a mapping", TypeError),
        ({"amount": "1", "date": "2024-01-01"}, ValueError),
        ({"contract_id": "C-1", "date": "2024-01-01"}, ValueError),
        ({"contract_id": "C-1", "amount": "1"}, ValueError),
        (_mod("UNKNOWN", amount="1"), ValueError),
        (_mod(amount=1.0), TypeError),
        (_mod(amount=True), TypeError),
        (_mod(amount="lots"), ValueError),
        (_mod(amount="Infinity"), ValueError),
        (_mod(on="2024-13-01"), ValueError),
        (_mod(on=datetime(2024, 1, 1)), TypeError),
        (_mod(on=20240101), TypeError),
        (_mod(modification_id=""), ValueError),
        (_mod(modification_id=None), TypeError),
    ],
)
def test_invalid_modifications_rejected(modification, error):
    with pytest.raises(error):
        trackModificationOverruns([modification], {"ledger": {"C-1": 10}})


@pytest.mark.parametrize("modifications", [{"contract_id": "C-1"}, "C-1", 42])
def test_modifications_must_be_iterable_of_mappings(modifications):
    with pytest.raises(TypeError):
        trackModificationOverruns(modifications, {"ledger": {"C-1": 10}})


def test_duplicate_modification_id_within_contract_rejected():
    mods = [_mod(modification_id="M1"), _mod(modification_id="M1", on="2024-02-01")]
    with pytest.raises(ValueError, match="duplicate modification_id"):
        trackModificationOverruns(mods, {"ledger": {"C-1": 10}})


def test_same_modification_id_allowed_across_contracts():
    mods = [_mod("A", modification_id="M1"), _mod("B", modification_id="M1")]
    records = trackModificationOverruns(mods, {"ledger": {"A": 10, "B": 10}})
    assert [r.contract_id for r in records] == ["A", "B"]
