"""Tests for the subcontractor pass-through tracer."""

from __future__ import annotations

import copy
import dataclasses
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.subcontractor_pass_through_tracer import (
    PassThroughTrace,
    SubcontractorFlow,
    traceSubcontractorPassThrough,
)


def _awards() -> list[dict]:
    return [
        {"award_id": "W912-002", "prime": "Acme Builders", "amount": "$1,000,000.00"},
        {"award_id": "W912-001", "prime": "Bolt Engineering", "amount": 300000},
        {"award_id": "W912-003", "prime": "Civic Paving", "amount": Decimal("50000")},
    ]


def _subawards() -> list[dict]:
    return [
        {"award_id": "W912-002", "subcontractor": "Delta Electric", "amount": "250000"},
        {"award_id": "W912-002", "subcontractor": "Echo Concrete", "amount": 400000},
        {"award_id": "W912-002", "subcontractor": "Delta Electric", "amount": Decimal("150000")},
        {"award_id": "W912-001", "subcontractor": "Fox Surveying", "amount": "100000.25"},
    ]


def test_happy_path_one_trace_per_award_sorted_by_award_id():
    traces = traceSubcontractorPassThrough(_awards(), _subawards())

    assert isinstance(traces, tuple)
    assert all(isinstance(trace, PassThroughTrace) for trace in traces)
    assert [trace.award_id for trace in traces] == ["W912-001", "W912-002", "W912-003"]


def test_happy_path_totals_and_ratios():
    by_id = {trace.award_id: trace for trace in traceSubcontractorPassThrough(_awards(), _subawards())}

    acme = by_id["W912-002"]
    assert acme.prime == "Acme Builders"
    assert acme.award_amount == "1000000.00"
    assert acme.pass_through_amount == "800000.00"
    assert acme.retained_amount == "200000.00"
    assert acme.pass_through_ratio == "0.8000"
    assert acme.over_allocated is False
    assert acme.subaward_count == 3

    bolt = by_id["W912-001"]
    assert bolt.pass_through_amount == "100000.25"
    assert bolt.retained_amount == "199999.75"
    assert bolt.pass_through_ratio == "0.3333"
    assert bolt.subaward_count == 1


def test_subcontractors_aggregated_and_ordered_by_amount_then_name():
    acme = traceSubcontractorPassThrough(_awards(), _subawards())[1]

    assert acme.subcontractors == (
        SubcontractorFlow(subcontractor="Delta Electric", amount="400000.00", ratio="0.4000", subaward_count=2),
        SubcontractorFlow(subcontractor="Echo Concrete", amount="400000.00", ratio="0.4000", subaward_count=1),
    )


def test_award_without_subawards_retains_everything():
    civic = traceSubcontractorPassThrough(_awards(), _subawards())[2]

    assert civic.award_amount == "50000.00"
    assert civic.pass_through_amount == "0.00"
    assert civic.retained_amount == "50000.00"
    assert civic.pass_through_ratio == "0.0000"
    assert civic.subaward_count == 0
    assert civic.subcontractors == ()


def test_empty_inputs_return_empty_tuple():
    assert traceSubcontractorPassThrough([], []) == ()
    assert traceSubcontractorPassThrough(iter([]), iter([])) == ()


def test_over_allocated_award_reports_negative_retained():
    awards = [{"award_id": "A", "prime": "Prime", "amount": "100"}]
    subawards = [{"award_id": "A", "subcontractor": "Sub", "amount": "150"}]

    (trace,) = traceSubcontractorPassThrough(awards, subawards)

    assert trace.over_allocated is True
    assert trace.retained_amount == "-50.00"
    assert trace.pass_through_ratio == "1.5000"


def test_zero_award_amount_yields_zero_ratio():
    awards = [{"award_id": "A", "prime": "Prime", "amount": 0}]
    subawards = [{"award_id": "A", "subcontractor": "Sub", "amount": "10"}]

    (trace,) = traceSubcontractorPassThrough(awards, subawards)

    assert trace.pass_through_ratio == "0.0000"
    assert trace.subcontractors[0].ratio == "0.0000"
    assert trace.over_allocated is True


def test_ratio_rounds_half_up():
    awards = [{"award_id": "A", "prime": "Prime", "amount": "20000"}]
    subawards = [{"award_id": "A", "subcontractor": "Sub", "amount": "1"}]

    (trace,) = traceSubcontractorPassThrough(awards, subawards)

    assert trace.pass_through_ratio == "0.0001"


def test_identifiers_are_whitespace_normalized():
    awards = [{"award_id": "  A-1 ", "prime": "Acme  Builders", "amount": "10"}]
    subawards = [{"award_id": "A-1", "subcontractor": " Delta\tElectric ", "amount": "5"}]

    (trace,) = traceSubcontractorPassThrough(awards, subawards)

    assert trace.award_id == "A-1"
    assert trace.prime == "Acme Builders"
    assert trace.subcontractors[0].subcontractor == "Delta Electric"


def test_to_dict_is_plain_data():
    trace = traceSubcontractorPassThrough(_awards(), _subawards())[0]

    assert trace.to_dict() == {
        "award_id": "W912-001",
        "prime": "Bolt Engineering",
        "award_amount": "300000.00",
        "pass_through_amount": "100000.25",
        "retained_amount": "199999.75",
        "pass_through_ratio": "0.3333",
        "over_allocated": False,
        "subaward_count": 1,
        "subcontractors": [
            {"subcontractor": "Fox Surveying", "amount": "100000.25", "ratio": "0.3333", "subaward_count": 1}
        ],
    }


def test_deterministic_and_order_independent():
    first = traceSubcontractorPassThrough(_awards(), _subawards())
    second = traceSubcontractorPassThrough(list(reversed(_awards())), list(reversed(_subawards())))

    assert first == second


def test_inputs_not_mutated():
    awards, subawards = _awards(), _subawards()
    awards_before, subawards_before = copy.deepcopy(awards), copy.deepcopy(subawards)

    traceSubcontractorPassThrough(awards, subawards)

    assert awards == awards_before
    assert subawards == subawards_before


def test_independent_of_caller_decimal_context():
    expected = traceSubcontractorPassThrough(_awards(), _subawards())
    with localcontext() as ctx:
        ctx.prec = 3
        assert traceSubcontractorPassThrough(_awards(), _subawards()) == expected


def test_records_are_frozen():
    trace = traceSubcontractorPassThrough(_awards(), _subawards())[0]

    with pytest.raises(dataclasses.FrozenInstanceError):
        trace.award_amount = "0.00"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("awards", "subawards"),
    [
        ({"award_id": "A"}, []),
        ("awards", []),
        (None, []),
        ([], {"award_id": "A"}),
        ([], 42),
        (["not a mapping"], []),
        ([], [("A", "Sub", 1)]),
    ],
)
def test_rejects_non_iterable_or_non_mapping_records(awards, subawards):
    with pytest.raises(TypeError):
        traceSubcontractorPassThrough(awards, subawards)


@pytest.mark.parametrize("missing", ["award_id", "prime", "amount"])
def test_rejects_award_missing_field(missing):
    award = {"award_id": "A", "prime": "Prime", "amount": "1"}
    del award[missing]

    with pytest.raises(ValueError, match=missing):
        traceSubcontractorPassThrough([award], [])


@pytest.mark.parametrize("missing", ["award_id", "subcontractor", "amount"])
def test_rejects_subaward_missing_field(missing):
    subaward = {"award_id": "A", "subcontractor": "Sub", "amount": "1"}
    subaward[missing] = None

    with pytest.raises(ValueError, match=missing):
        traceSubcontractorPassThrough([{"award_id": "A", "prime": "Prime", "amount": "1"}], [subaward])


@pytest.mark.parametrize(
    ("amount", "error"),
    [
        (1.5, TypeError),
        (True, TypeError),
        ([1], TypeError),
        ("abc", ValueError),
        ("NaN", ValueError),
        ("Infinity", ValueError),
        ("-1", ValueError),
        (-5, ValueError),
    ],
)
def test_rejects_bad_amounts(amount, error):
    with pytest.raises(error):
        traceSubcontractorPassThrough([{"award_id": "A", "prime": "Prime", "amount": amount}], [])
    with pytest.raises(error):
        traceSubcontractorPassThrough(
            [{"award_id": "A", "prime": "Prime", "amount": "100"}],
            [{"award_id": "A", "subcontractor": "Sub", "amount": amount}],
        )


@pytest.mark.parametrize("identifier", ["", "   ", 7])
def test_rejects_bad_identifiers(identifier):
    with pytest.raises((TypeError, ValueError)):
        traceSubcontractorPassThrough([{"award_id": identifier, "prime": "Prime", "amount": "1"}], [])
    with pytest.raises((TypeError, ValueError)):
        traceSubcontractorPassThrough(
            [{"award_id": "A", "prime": "Prime", "amount": "1"}],
            [{"award_id": "A", "subcontractor": identifier, "amount": "1"}],
        )


def test_rejects_duplicate_award_id():
    awards = [
        {"award_id": "A", "prime": "Prime", "amount": "1"},
        {"award_id": " A ", "prime": "Other", "amount": "2"},
    ]

    with pytest.raises(ValueError, match="duplicate award_id"):
        traceSubcontractorPassThrough(awards, [])


def test_rejects_subaward_for_unknown_award():
    with pytest.raises(ValueError, match="unknown award_id"):
        traceSubcontractorPassThrough(
            [{"award_id": "A", "prime": "Prime", "amount": "1"}],
            [{"award_id": "B", "subcontractor": "Sub", "amount": "1"}],
        )


def test_rejects_subaward_paid_to_own_prime():
    with pytest.raises(ValueError, match="must differ"):
        traceSubcontractorPassThrough(
            [{"award_id": "A", "prime": "Prime Co", "amount": "1"}],
            [{"award_id": "A", "subcontractor": " Prime  Co", "amount": "1"}],
        )
