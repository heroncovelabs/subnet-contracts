"""Deterministic tests for the grant disbursement lag analyzer."""

import copy
from dataclasses import FrozenInstanceError
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.grant_disbursement_lag_analyzer import (
    DEFAULT_LATE_THRESHOLD_DAYS,
    DEFAULT_PHASE,
    GrantLagSummary,
    analyzeGrantDisbursementLag,
)


def _grant(grant_id, award_date, *disbursements):
    return {"grant_id": grant_id, "award_date": award_date, "disbursements": list(disbursements)}


def _paid(day, phase=None, **extra):
    entry = {"disbursement_date": day, "phase": phase}
    entry.update(extra)
    return entry


LEDGER = [
    _grant(
        "G-1",
        "2026-01-01",
        _paid("2026-01-11", "advance", disbursement_id="d-1"),
        _paid("2026-05-01", "final", disbursement_id="d-2"),
    ),
    _grant(
        "G-2",
        date(2026, 2, 1),
        _paid("2026-02-21", "advance"),
        _paid("2026-03-03", "interim"),
        _paid(date(2026, 3, 31), "final"),
    ),
    _grant(
        "G-3",
        "2026-03-01",
        _paid("2026-03-01", "advance"),
        _paid("2026-03-16"),
    ),
    {"grant_id": "G-4", "award_date": "2026-04-01"},
]


def _by_phase(summaries):
    return {summary.phase: summary for summary in summaries}


# --- happy paths ------------------------------------------------------------


def test_summaries_are_sorted_by_phase():
    summaries = analyzeGrantDisbursementLag(LEDGER, None)
    assert isinstance(summaries, tuple)
    assert [s.phase for s in summaries] == ["advance", "final", "interim", DEFAULT_PHASE]
    assert all(isinstance(s, GrantLagSummary) for s in summaries)


def test_per_phase_lag_figures():
    phases = _by_phase(analyzeGrantDisbursementLag(LEDGER, None))
    assert phases["advance"] == GrantLagSummary(
        phase="advance",
        grant_count=3,
        disbursement_count=3,
        min_lag_days=0,
        max_lag_days=20,
        mean_lag_days="10.00",
        median_lag_days="10.00",
        late_count=0,
        late_threshold_days=DEFAULT_LATE_THRESHOLD_DAYS,
    )
    final = phases["final"]
    assert (final.min_lag_days, final.max_lag_days) == (58, 120)
    assert final.mean_lag_days == "89.00"
    assert final.median_lag_days == "89.00"
    assert final.late_count == 1
    assert phases["interim"].mean_lag_days == "30.00"
    assert phases[DEFAULT_PHASE].min_lag_days == 15


def test_to_dict_round_trip():
    summary = _by_phase(analyzeGrantDisbursementLag(LEDGER))["interim"]
    assert summary.to_dict() == {
        "phase": "interim",
        "grant_count": 1,
        "disbursement_count": 1,
        "min_lag_days": 30,
        "max_lag_days": 30,
        "mean_lag_days": "30.00",
        "median_lag_days": "30.00",
        "late_count": 0,
        "late_threshold_days": 90,
    }


def test_summary_is_frozen():
    summary = analyzeGrantDisbursementLag(LEDGER)[0]
    with pytest.raises(FrozenInstanceError):
        summary.phase = "changed"


def test_grant_count_counts_distinct_grants():
    ledger = [
        _grant("G-1", "2026-01-01", _paid("2026-01-02", "tranche"), _paid("2026-01-05", "tranche")),
        _grant("G-2", "2026-01-01", _paid("2026-01-03", "tranche")),
    ]
    (summary,) = analyzeGrantDisbursementLag(ledger)
    assert summary.grant_count == 2
    assert summary.disbursement_count == 3


def test_even_count_median_and_half_up_mean():
    ledger = [
        _grant("G-1", "2026-01-01", _paid("2026-01-02"), _paid("2026-01-03"), _paid("2026-01-05")),
        _grant("G-2", "2026-01-01", _paid("2026-01-06")),
    ]
    # Lags 1, 2, 4, 5: median 3, mean 3.
    (summary,) = analyzeGrantDisbursementLag(ledger)
    assert summary.median_lag_days == "3.00"
    assert summary.mean_lag_days == "3.00"

    ledger = [_grant("G-1", "2026-01-01", _paid("2026-01-01"), _paid("2026-01-02"), _paid("2026-01-02"))]
    # Lags 0, 1, 1: mean 0.666... rounds to 0.67.
    (summary,) = analyzeGrantDisbursementLag(ledger)
    assert summary.mean_lag_days == "0.67"
    assert summary.median_lag_days == "1.00"

    ledger = [_grant("G-1", "2026-01-01", _paid("2026-01-01"), _paid("2026-01-02"))]
    (summary,) = analyzeGrantDisbursementLag(ledger)
    assert summary.median_lag_days == "0.50"
    assert summary.mean_lag_days == "0.50"


def test_late_threshold_option_is_strictly_exceeded():
    ledger = [_grant("G-1", "2026-01-01", _paid("2026-01-31"), _paid("2026-02-01"))]
    (summary,) = analyzeGrantDisbursementLag(ledger, {"lateThresholdDays": 30})
    assert summary.late_threshold_days == 30
    assert summary.late_count == 1
    (summary,) = analyzeGrantDisbursementLag(ledger, {"lateThresholdDays": 0})
    assert summary.late_count == 2
    (summary,) = analyzeGrantDisbursementLag(ledger, {})
    assert summary.late_threshold_days == DEFAULT_LATE_THRESHOLD_DAYS
    assert summary.late_count == 0


def test_aliases_and_phase_normalization():
    ledger = [
        _grant(
            7,
            "2026-01-01",
            {"date": "2026-01-04", "phase": "  Final   draw ", "id": 1},
            {"date": " 2026-01-08 ", "id": 2},
        )
    ]
    phases = _by_phase(analyzeGrantDisbursementLag(ledger))
    assert set(phases) == {"Final draw", DEFAULT_PHASE}
    assert phases["Final draw"].min_lag_days == 3
    assert phases[DEFAULT_PHASE].min_lag_days == 7


def test_same_disbursement_id_allowed_across_grants():
    ledger = [
        _grant("G-1", "2026-01-01", _paid("2026-01-02", disbursement_id="d-1")),
        _grant("G-2", "2026-01-01", _paid("2026-01-03", disbursement_id="d-1")),
    ]
    (summary,) = analyzeGrantDisbursementLag(ledger)
    assert summary.disbursement_count == 2


def test_lag_spans_leap_day():
    ledger = [_grant("G-1", "2028-02-28", _paid("2028-03-01"))]
    assert analyzeGrantDisbursementLag(ledger)[0].max_lag_days == 2


# --- edge cases -------------------------------------------------------------


def test_empty_ledger_and_grants_without_disbursements():
    assert analyzeGrantDisbursementLag([]) == ()
    assert analyzeGrantDisbursementLag(iter([])) == ()
    ledger = [
        {"grant_id": "G-1", "award_date": "2026-01-01", "disbursements": None},
        {"grant_id": "G-2", "award_date": "2026-01-01", "disbursements": []},
    ]
    assert analyzeGrantDisbursementLag(ledger) == ()


def test_input_is_not_mutated_and_result_is_deterministic():
    snapshot = copy.deepcopy(LEDGER)
    first = analyzeGrantDisbursementLag(LEDGER, {"lateThresholdDays": 45})
    second = analyzeGrantDisbursementLag(list(reversed(LEDGER)), {"lateThresholdDays": 45})
    assert LEDGER == snapshot
    assert first == second


@pytest.mark.parametrize("grants", [{"grant_id": "G-1"}, "G-1", b"G-1", 42, None])
def test_rejects_non_iterable_ledger(grants):
    with pytest.raises(TypeError):
        analyzeGrantDisbursementLag(grants)


@pytest.mark.parametrize(
    "grant, error",
    [
        ("G-1", TypeError),
        ({"award_date": "2026-01-01"}, ValueError),
        ({"grant_id": None, "award_date": "2026-01-01"}, ValueError),
        ({"grant_id": True, "award_date": "2026-01-01"}, TypeError),
        ({"grant_id": "  ", "award_date": "2026-01-01"}, ValueError),
        ({"grant_id": "G\n1", "award_date": "2026-01-01"}, ValueError),
        ({"grant_id": "G-1"}, ValueError),
        ({"grant_id": "G-1", "award_date": "2026-13-01"}, ValueError),
        ({"grant_id": "G-1", "award_date": datetime(2026, 1, 1)}, TypeError),
        ({"grant_id": "G-1", "award_date": 20260101}, TypeError),
        ({"grant_id": "G-1", "award_date": "2026-01-01", "disbursements": "d"}, TypeError),
        ({"grant_id": "G-1", "award_date": "2026-01-01", "disbursements": {"date": "x"}}, TypeError),
    ],
)
def test_rejects_malformed_grants(grant, error):
    with pytest.raises(error):
        analyzeGrantDisbursementLag([grant])


@pytest.mark.parametrize(
    "entry, error",
    [
        ("2026-01-02", TypeError),
        ({"phase": "advance"}, ValueError),
        ({"disbursement_date": None}, ValueError),
        ({"disbursement_date": "not-a-date"}, ValueError),
        ({"disbursement_date": "2026-01-02", "phase": 3}, TypeError),
        ({"disbursement_date": "2026-01-02", "phase": "   "}, ValueError),
        ({"disbursement_date": "2026-01-02", "disbursement_id": 1.5}, TypeError),
    ],
)
def test_rejects_malformed_disbursements(entry, error):
    with pytest.raises(error):
        analyzeGrantDisbursementLag([_grant("G-1", "2026-01-01", entry)])


def test_rejects_disbursement_before_award():
    with pytest.raises(ValueError, match="precedes award_date"):
        analyzeGrantDisbursementLag([_grant("G-1", "2026-01-02", _paid("2026-01-01"))])


def test_rejects_duplicate_grant_ids():
    ledger = [_grant("G-1", "2026-01-01"), _grant(" G-1 ", "2026-02-01")]
    with pytest.raises(ValueError, match="duplicate grant_id"):
        analyzeGrantDisbursementLag(ledger)


def test_rejects_duplicate_disbursement_ids_within_grant():
    ledger = [
        _grant(
            "G-1",
            "2026-01-01",
            _paid("2026-01-02", disbursement_id="d-1"),
            _paid("2026-01-03", disbursement_id="d-1"),
        )
    ]
    with pytest.raises(ValueError, match="duplicate disbursement_id"):
        analyzeGrantDisbursementLag(ledger)


@pytest.mark.parametrize(
    "options, error",
    [
        ([("lateThresholdDays", 5)], TypeError),
        ({"lateThresholdDays": -1}, ValueError),
        ({"lateThresholdDays": True}, TypeError),
        ({"lateThresholdDays": 1.5}, TypeError),
        ({"lateThresholdDays": "30"}, TypeError),
        ({"asOf": "2026-01-01"}, ValueError),
    ],
)
def test_rejects_invalid_options(options, error):
    with pytest.raises(error):
        analyzeGrantDisbursementLag(LEDGER, options)
