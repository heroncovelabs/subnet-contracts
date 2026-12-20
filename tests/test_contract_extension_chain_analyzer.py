"""Deterministic tests for contract extension chain analysis."""

from __future__ import annotations

import copy
import dataclasses
from datetime import date, datetime
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.contract_extension_chain_analyzer import (
    ExtensionChainRecord,
    analyzeExtensionChains,
)


def _base(**overrides):
    base = {
        "type": "base",
        "award_id": "AW-2026-01",
        "modification_id": "BASE",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "amount": "$1,000,000.00",
    }
    base.update(overrides)
    return base


def _mod(modification_id, effective_date, **fields):
    return {"modification_id": modification_id, "effective_date": effective_date, **fields}


# --- happy paths ---------------------------------------------------------


def test_chain_reports_cumulative_duration_and_value_growth():
    records = analyzeExtensionChains(
        [
            _base(),
            _mod("P00001", "2026-11-01", end_date="2027-03-31", amount="100,000"),
            _mod("P00002", "2027-03-01", end_date="2027-06-30", amount=50000),
        ]
    )

    assert [r.modification_id for r in records] == ["P00001", "P00002"]
    first, second = records
    assert first == ExtensionChainRecord(
        award_id="AW-2026-01",
        modification_id="P00001",
        modification_type="modification",
        position=1,
        effective_date="2026-11-01",
        is_extension=True,
        consecutive_extensions=1,
        extension_count=1,
        previous_end_date="2026-12-31",
        end_date="2027-03-31",
        days_added=90,
        cumulative_days_added=90,
        duration_days=454,
        duration_growth_pct="24.73",
        value_change="100000.00",
        cumulative_value_change="100000.00",
        contract_value="1100000.00",
        value_growth_pct="10.00",
    )
    assert second.position == 2
    assert second.previous_end_date == "2027-03-31"
    assert second.days_added == 91
    assert second.cumulative_days_added == 181
    assert second.duration_days == 545
    assert second.duration_growth_pct == "49.73"
    assert second.consecutive_extensions == 2
    assert second.extension_count == 2
    assert second.cumulative_value_change == "150000.00"
    assert second.contract_value == "1150000.00"
    assert second.value_growth_pct == "15.00"


def test_value_only_modification_breaks_extension_run():
    records = analyzeExtensionChains(
        [
            _base(),
            _mod("M1", "2026-06-01", end_date="2027-01-31"),
            _mod("M2", "2026-07-01", amount="25000", type="Scope Change"),
            _mod("M3", "2026-08-01", end_date="2027-02-28"),
        ]
    )

    assert [r.is_extension for r in records] == [True, False, True]
    assert [r.consecutive_extensions for r in records] == [1, 0, 1]
    assert [r.extension_count for r in records] == [1, 1, 2]
    assert records[1].modification_type == "scope change"
    assert records[1].days_added == 0
    assert records[1].end_date == "2027-01-31"
    assert records[1].value_change == "25000.00"
    assert records[2].cumulative_days_added == 59


def test_shortening_and_deductive_modifications():
    records = analyzeExtensionChains(
        [
            _base(),
            _mod("M1", "2026-05-01", end_date="2026-11-30", amount="(200,000.00)"),
        ]
    )

    (record,) = records
    assert record.is_extension is False
    assert record.days_added == -31
    assert record.cumulative_days_added == -31
    assert record.duration_growth_pct == "-8.52"
    assert record.value_change == "-200000.00"
    assert record.contract_value == "800000.00"
    assert record.value_growth_pct == "-20.00"


def test_end_date_equal_to_current_end_is_not_an_extension():
    (record,) = analyzeExtensionChains([_base(), _mod("M1", "2026-03-01", end_date="2026-12-31")])

    assert record.is_extension is False
    assert record.days_added == 0


def test_chain_order_uses_date_then_number_then_input_order():
    records = analyzeExtensionChains(
        [
            _mod("late", "2026-09-01"),
            _mod("unnumbered", "2026-03-01"),
            _mod("second", "2026-03-01", modification_number=2),
            _base(),
            _mod("first", "2026-03-01", modification_number=1),
            _mod("unnumbered-2", "2026-03-01"),
        ]
    )

    assert [r.modification_id for r in records] == [
        "first",
        "second",
        "unnumbered",
        "unnumbered-2",
        "late",
    ]
    assert [r.position for r in records] == [1, 2, 3, 4, 5]


def test_accepts_date_objects_decimal_and_integer_ids():
    records = analyzeExtensionChains(
        [
            _base(start_date=date(2026, 1, 1), end_date=date(2026, 1, 11), amount=Decimal("1000")),
            {
                "modification_id": 7,
                "effective_date": date(2026, 1, 5),
                "end_date": date(2026, 1, 16),
                "amount": Decimal("0.125"),
            },
        ]
    )

    (record,) = records
    assert record.modification_id == "7"
    assert record.duration_growth_pct == "50.00"
    assert record.value_change == "0.13"
    assert record.value_growth_pct == "0.01"


def test_zero_base_value_and_duration_report_no_growth_percentage():
    (record,) = analyzeExtensionChains(
        [
            _base(end_date="2026-01-01", amount=0),
            _mod("M1", "2026-01-01", end_date="2026-01-31", amount="500"),
        ]
    )

    assert record.duration_growth_pct is None
    assert record.value_growth_pct is None
    assert record.duration_days == 30
    assert record.contract_value == "500.00"


def test_award_id_is_optional_and_shared():
    (record,) = analyzeExtensionChains([_base(award_id=None), _mod("M1", "2026-02-01")])
    assert record.award_id is None

    (record,) = analyzeExtensionChains(
        [_base(award_id=None), _mod("M1", "2026-02-01", award_id=" AW-9 ")]
    )
    assert record.award_id == "AW-9"


def test_empty_input_and_base_only_return_empty_tuple():
    assert analyzeExtensionChains([]) == ()
    assert analyzeExtensionChains([_base()]) == ()
    assert analyzeExtensionChains(iter([_base()])) == ()


def test_to_dict_and_record_is_frozen():
    (record,) = analyzeExtensionChains([_base(), _mod("M1", "2026-02-01", amount="1")])

    assert record.to_dict() == dataclasses.asdict(record)
    assert record.to_dict()["value_growth_pct"] == "0.00"
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.position = 9  # type: ignore[misc]


def test_deterministic_inputs_unmodified_and_context_independent():
    entries = [
        _base(amount="3"),
        _mod("M2", "2026-04-01", amount="1", end_date="2027-01-15"),
        _mod("M1", "2026-02-01", amount="1"),
    ]
    snapshot = copy.deepcopy(entries)

    first = analyzeExtensionChains(entries)
    with localcontext() as ctx:
        ctx.prec = 3
        second = analyzeExtensionChains(entries)

    assert first == second
    assert entries == snapshot
    assert first[0].value_growth_pct == "33.33"
    assert first[1].value_growth_pct == "66.67"


# --- validation ----------------------------------------------------------


@pytest.mark.parametrize("value", [None, "text", {"type": "base"}, 5])
def test_rejects_non_iterable_input(value):
    with pytest.raises(TypeError):
        analyzeExtensionChains(value)


def test_rejects_non_mapping_entry():
    with pytest.raises(TypeError, match=r"modifications\[1\]"):
        analyzeExtensionChains([_base(), ["M1"]])


@pytest.mark.parametrize(
    "entries, message",
    [
        ([_mod("M1", "2026-02-01")], "exactly one base"),
        ([_base(), _base(modification_id="BASE-2")], "exactly one base"),
        ([_base(), _mod("BASE", "2026-02-01")], "duplicate modification_id"),
        ([_base(), _mod("M1", "2026-02-01", award_id="OTHER")], "multiple awards"),
        ([_base(), {"modification_id": "M1"}], "effective_date"),
        ([_base(), {"effective_date": "2026-02-01"}], "modification_id"),
        ([_base(start_date=None)], "start_date"),
        ([_base(amount=None)], "amount"),
        ([_base(end_date="2025-12-31")], "before start_date"),
        ([_base(amount="-1")], "must not be negative"),
        ([_base(), _mod("M1", "2026-02-30")], "valid YYYY-MM-DD"),
        ([_base(), _mod("M1", "2026-02-01", amount="12abc")], "valid amount"),
        ([_base(), _mod("M1", "2026-02-01", amount="NaN")], "finite"),
        ([_base(), _mod(" ", "2026-02-01")], "blank"),
        ([_base(), _mod("M1", "2026-02-01", modification_number=-1)], "negative"),
    ],
)
def test_rejects_invalid_values(entries, message):
    with pytest.raises(ValueError, match=message):
        analyzeExtensionChains(entries)


@pytest.mark.parametrize(
    "entry",
    [
        _mod("M1", "2026-02-01", amount=1.5),
        _mod("M1", "2026-02-01", amount=True),
        _mod("M1", datetime(2026, 2, 1)),
        _mod("M1", 20260201),
        _mod("M1", "2026-02-01", modification_number="1"),
        _mod("M1", "2026-02-01", type=3),
        {"modification_id": 1.0, "effective_date": "2026-02-01"},
    ],
)
def test_rejects_invalid_types(entry):
    with pytest.raises(TypeError):
        analyzeExtensionChains([_base(), entry])
