"""Tests for the grant sub-recipient pass-through tracer."""

from __future__ import annotations

import copy
import dataclasses
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.grant_subrecipient_passthrough_tracer import (
    PassthroughTrace,
    traceGrantSubrecipientPassthrough,
)


def _sample() -> list[dict]:
    return [
        {"primary_recipient": "State DOT", "subrecipient": "City A", "amount": "400000"},
        {"primary_recipient": "State DOT", "subrecipient": "City B", "amount": 250000},
        {"primary_recipient": "State DOT", "subrecipient": "City A", "amount": Decimal("100000")},
        {"primary_recipient": "State DOT", "amount": "$250,000.00"},
        {"primary_recipient": "Housing Authority", "subrecipient": "Nonprofit X", "amount": "75000.50"},
        {"primary_recipient": "Housing Authority", "subrecipient": None, "amount": "24999.50"},
    ]


def test_happy_path_totals_and_shares():
    trace = traceGrantSubrecipientPassthrough(_sample())

    assert isinstance(trace, PassthroughTrace)
    assert trace.total_amount == "1100000.00"
    assert trace.passthrough_amount == "825000.50"
    assert trace.retained_amount == "274999.50"
    assert trace.passthrough_share_pct == "75.00"
    assert trace.disbursement_count == 6


def test_primaries_sorted_with_subrecipient_breakdown():
    trace = traceGrantSubrecipientPassthrough(_sample())

    assert [p.primary_recipient for p in trace.primaries] == ["Housing Authority", "State DOT"]
    housing, dot = trace.primaries

    assert housing.total_amount == "100000.00"
    assert housing.passthrough_amount == "75000.50"
    assert housing.retained_amount == "24999.50"
    assert housing.passthrough_share_pct == "75.00"

    assert dot.total_amount == "1000000.00"
    assert dot.passthrough_amount == "750000.00"
    assert dot.retained_amount == "250000.00"
    assert dot.passthrough_share_pct == "75.00"
    assert [(s.subrecipient, s.amount, s.share_pct, s.disbursement_count) for s in dot.subrecipients] == [
        ("City A", "500000.00", "50.00", 2),
        ("City B", "250000.00", "25.00", 1),
    ]


def test_subrecipients_tie_broken_by_name():
    trace = traceGrantSubrecipientPassthrough(
        [
            {"primary_recipient": "P", "subrecipient": "Zeta", "amount": 10},
            {"primary_recipient": "P", "subrecipient": "Alpha", "amount": 10},
            {"primary_recipient": "P", "subrecipient": "Mid", "amount": 30},
        ]
    )
    assert [s.subrecipient for s in trace.primaries[0].subrecipients] == ["Mid", "Alpha", "Zeta"]


def test_result_independent_of_input_order():
    forward = traceGrantSubrecipientPassthrough(_sample())
    backward = traceGrantSubrecipientPassthrough(list(reversed(_sample())))
    assert forward == backward


def test_to_dict_round_trip():
    payload = traceGrantSubrecipientPassthrough(_sample()).to_dict()
    assert payload["passthrough_share_pct"] == "75.00"
    assert payload["primaries"][1]["subrecipients"][0] == {
        "subrecipient": "City A",
        "amount": "500000.00",
        "share_pct": "50.00",
        "disbursement_count": 2,
    }


def test_empty_input_yields_zero_trace():
    trace = traceGrantSubrecipientPassthrough([])
    assert trace == PassthroughTrace(
        total_amount="0.00",
        passthrough_amount="0.00",
        retained_amount="0.00",
        passthrough_share_pct="0.00",
        disbursement_count=0,
        primaries=(),
    )


def test_zero_amounts_report_zero_share():
    trace = traceGrantSubrecipientPassthrough(
        [{"primary_recipient": "P", "subrecipient": "S", "amount": 0}]
    )
    assert trace.passthrough_share_pct == "0.00"
    assert trace.primaries[0].subrecipients[0].share_pct == "0.00"


def test_fully_retained_and_fully_passed_through():
    trace = traceGrantSubrecipientPassthrough(
        [
            {"primary_recipient": "Keeper", "amount": 500},
            {"primary_recipient": "Passer", "subrecipient": "S", "amount": 500},
        ]
    )
    keeper, passer = trace.primaries
    assert keeper.passthrough_share_pct == "0.00"
    assert keeper.subrecipients == ()
    assert passer.passthrough_share_pct == "100.00"
    assert passer.retained_amount == "0.00"
    assert trace.passthrough_share_pct == "50.00"


def test_rounding_is_half_up_and_context_independent():
    records = [
        {"primary_recipient": "P", "subrecipient": "S", "amount": "1"},
        {"primary_recipient": "P", "amount": "2"},
        {"primary_recipient": "Q", "amount": "0.005"},
    ]
    with localcontext() as ctx:
        ctx.prec = 3
        trace = traceGrantSubrecipientPassthrough(records)
    assert trace.primaries[0].passthrough_share_pct == "33.33"
    assert trace.primaries[1].total_amount == "0.01"


def test_identifiers_are_whitespace_normalised():
    trace = traceGrantSubrecipientPassthrough(
        [
            {"primary_recipient": " State  DOT ", "subrecipient": "City A", "amount": 1},
            {"primary_recipient": "State DOT", "subrecipient": " City A", "amount": 1},
        ]
    )
    assert len(trace.primaries) == 1
    assert trace.primaries[0].subrecipients[0].disbursement_count == 2


def test_input_is_not_mutated_and_result_is_frozen():
    records = _sample()
    snapshot = copy.deepcopy(records)
    trace = traceGrantSubrecipientPassthrough(records)
    assert records == snapshot
    with pytest.raises(dataclasses.FrozenInstanceError):
        trace.total_amount = "0"  # type: ignore[misc]


def test_accepts_generator():
    trace = traceGrantSubrecipientPassthrough(record for record in _sample())
    assert trace.disbursement_count == 6


@pytest.mark.parametrize("bad", [None, "records", {"primary_recipient": "P"}, 42])
def test_rejects_non_iterable_input(bad):
    with pytest.raises(TypeError):
        traceGrantSubrecipientPassthrough(bad)


def test_rejects_non_mapping_record():
    with pytest.raises(TypeError, match=r"disbursements\[0\]"):
        traceGrantSubrecipientPassthrough([("P", 1)])


@pytest.mark.parametrize("missing", ["primary_recipient", "amount"])
def test_rejects_missing_required_fields(missing):
    record = {"primary_recipient": "P", "amount": 1}
    del record[missing]
    with pytest.raises(ValueError, match=missing):
        traceGrantSubrecipientPassthrough([record])


@pytest.mark.parametrize("amount", [1.5, True])
def test_rejects_inexact_amount_types(amount):
    with pytest.raises(TypeError):
        traceGrantSubrecipientPassthrough([{"primary_recipient": "P", "amount": amount}])


@pytest.mark.parametrize("amount", ["abc", "", "NaN", "Infinity", "-5", Decimal("-0.01")])
def test_rejects_invalid_amount_values(amount):
    with pytest.raises(ValueError):
        traceGrantSubrecipientPassthrough([{"primary_recipient": "P", "amount": amount}])


@pytest.mark.parametrize("field", ["primary_recipient", "subrecipient"])
def test_rejects_blank_identifiers(field):
    record = {"primary_recipient": "P", "subrecipient": "S", "amount": 1, field: "   "}
    with pytest.raises(ValueError, match="blank"):
        traceGrantSubrecipientPassthrough([record])


def test_rejects_non_string_identifier():
    with pytest.raises(TypeError):
        traceGrantSubrecipientPassthrough([{"primary_recipient": 7, "amount": 1}])


def test_rejects_self_passthrough():
    with pytest.raises(ValueError, match="differ"):
        traceGrantSubrecipientPassthrough(
            [{"primary_recipient": "P", "subrecipient": " P ", "amount": 1}]
        )
