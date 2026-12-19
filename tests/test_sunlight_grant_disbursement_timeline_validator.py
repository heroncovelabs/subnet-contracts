"""Deterministic tests for the grant disbursement timeline validator."""

import copy
from datetime import date, datetime
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.grant_disbursement_timeline_validator import (
    AWARD_CEILING_EXCEEDED,
    MISSING_MILESTONE,
    MISSING_PHASE,
    OUT_OF_PERIOD,
    PHASE_ORDER,
    VIOLATION_CODES,
    DisbursementViolation,
    validate_grant_disbursement_timeline,
)


def _grant(**overrides):
    grant = {
        "grant_id": "G-2026-001",
        "award_ceiling": "100000.00",
        "period_start": "2026-01-01",
        "period_end": "2026-12-31",
        "phases": [
            {"name": "planning", "milestone": "plan_approved"},
            {"name": "implementation", "milestone": "kickoff_complete"},
            {"name": "closeout", "milestone": "final_report"},
        ],
    }
    grant.update(overrides)
    return grant


def _disbursement(disbursement_id, phase, when, amount, milestone=None):
    record = {
        "disbursement_id": disbursement_id,
        "phase": phase,
        "date": when,
        "amount": amount,
    }
    if milestone is not None:
        record["milestone"] = milestone
    return record


def _codes(violations):
    return [violation.code for violation in violations]


def _milestone(name, **extra):
    record = {"name": name}
    record.update(extra)
    return record


def _single_phase_grant(**overrides):
    return _grant(
        phases=[{"name": "planning", "milestone": "plan_approved"}],
        **overrides,
    )


SAMPLE = [
    _disbursement("D-001", "planning", "2026-02-01", "20000.00", _milestone("plan_approved", status="completed")),
    _disbursement("D-002", "implementation", "2026-05-01", "50000.00", _milestone("kickoff_complete")),
    _disbursement("D-003", "closeout", "2026-11-30", "30000.00", "final_report"),
]


# --- happy paths -----------------------------------------------------------


def test_valid_timeline_returns_empty_list():
    assert validate_grant_disbursement_timeline(_grant(), SAMPLE) == []


def test_valid_timeline_accepts_date_objects_and_decimal_amounts():
    grant = _grant(
        award_ceiling=Decimal("100.50"),
        period_start=date(2026, 1, 1),
        period_end=date(2026, 12, 31),
        phases=[{"name": "only", "milestone": "m1"}, {"name": "second", "milestone": "m2"}],
    )
    disbursements = [
        _disbursement("D-1", "only", date(2026, 3, 1), Decimal("50.25"), "m1"),
        _disbursement("D-2", "second", date(2026, 4, 1), Decimal("50.25"), {"name": "m2"}),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_disbursement_exactly_equal_to_ceiling_is_allowed():
    grant = _grant(award_ceiling="1000.00")
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "600.00", "plan_approved"),
        _disbursement("D-2", "implementation", "2026-04-01", "400.00", "kickoff_complete"),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_first_and_last_performance_period_days_are_inclusive():
    grant = _grant(period_start="2026-01-01", period_end="2026-12-31")
    disbursements = [
        _disbursement("D-1", "planning", "2026-01-01", "10.00", "plan_approved"),
        _disbursement("D-2", "implementation", "2026-12-31", "10.00", "kickoff_complete"),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_amount_forms_are_parsed_exactly():
    grant = _grant(award_ceiling="3,000.00")
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", 1000, "plan_approved"),
        _disbursement("D-2", "implementation", "2026-03-01", "$1,000.50", "kickoff_complete"),
        _disbursement("D-3", "closeout", "2026-04-01", Decimal("999.50"), "final_report"),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_multiple_disbursements_in_the_same_phase_in_date_order_are_allowed():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"),
        _disbursement("D-2", "planning", "2026-02-15", "100.00", "plan_approved"),
        _disbursement("D-3", "implementation", "2026-04-01", "100.00", "kickoff_complete"),
    ]
    assert validate_grant_disbursement_timeline(_grant(), disbursements) == []


def test_milestone_mapping_with_phase_name_and_completed_status_forms():
    disbursements = [
        _disbursement(
            "D-1",
            "planning",
            "2026-02-01",
            "100.00",
            {"phase": "planning", "completed": True},
        ),
        _disbursement(
            "D-2",
            "implementation",
            "2026-04-01",
            "100.00",
            {"milestone": "kickoff_complete", "status": "Met"},
        ),
        _disbursement(
            "D-3",
            "closeout",
            "2026-10-01",
            "100.00",
            _milestone("final_report", completed=True),
        ),
    ]
    assert validate_grant_disbursement_timeline(_grant(), disbursements) == []


def test_milestone_name_must_match_the_phase_milestone():
    disbursements = [
        _disbursement(
            "D-1",
            "planning",
            "2026-02-01",
            "100.00",
            _milestone("anything", phase="planning", completed=True),
        )
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [(MISSING_MILESTONE, "D-1")]


def test_empty_timeline_is_valid():
    assert validate_grant_disbursement_timeline(_grant(), []) == []


def test_accepts_generator_timelines():
    violations = validate_grant_disbursement_timeline(_grant(), (record for record in SAMPLE))
    assert violations == []


# --- dates -----------------------------------------------------------------


def test_date_before_period_start_is_out_of_period():
    disbursements = [_disbursement("D-1", "planning", "2025-12-31", "100.00", "plan_approved")]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [v.code for v in violations] == [OUT_OF_PERIOD]
    violation = violations[0]
    assert violation.disbursement_id == "D-1"
    assert violation.phase == "planning"
    assert violation.date == "2025-12-31"
    assert violation.amount == "100.00"
    assert "2026-01-01" in violation.message and "2026-12-31" in violation.message


def test_date_after_period_end_is_out_of_period():
    disbursements = [_disbursement("D-1", "planning", "2027-01-01", "100.00", "plan_approved")]
    assert _codes(validate_grant_disbursement_timeline(_grant(), disbursements)) == [OUT_OF_PERIOD]


def test_every_disbursement_outside_period_is_reported():
    disbursements = [
        _disbursement("D-1", "planning", "2025-06-01", "100.00", "plan_approved"),
        _disbursement("D-2", "planning", "2026-06-01", "100.00", "plan_approved"),
        _disbursement("D-3", "implementation", "2027-06-01", "100.00", "kickoff_complete"),
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [
        (OUT_OF_PERIOD, "D-1"),
        (OUT_OF_PERIOD, "D-3"),
    ]


def test_out_of_period_does_not_suppress_other_checks():
    grant = _single_phase_grant(award_ceiling="50.00")
    disbursements = [_disbursement("D-1", "planning", "2025-01-01", "100.00")]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert _codes(violations) == [OUT_OF_PERIOD, AWARD_CEILING_EXCEEDED, MISSING_MILESTONE]


# --- phase order -----------------------------------------------------------


def test_disbursement_for_earlier_phase_after_later_phase_is_phase_order():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"),
        _disbursement("D-2", "implementation", "2026-04-01", "100.00", "kickoff_complete"),
        _disbursement("D-3", "planning", "2026-05-01", "100.00", "plan_approved"),
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [(PHASE_ORDER, "D-3")]
    assert violations[0].phase == "planning"
    assert "implementation" in violations[0].message


def test_skipping_a_phase_is_phase_order_and_leaves_the_phase_missing():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"),
        _disbursement("D-2", "closeout", "2026-10-01", "100.00", "final_report"),
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (PHASE_ORDER, "D-2", "closeout"),
        (MISSING_PHASE, None, "implementation"),
    ]
    assert "implementation" in violations[0].message


def test_disbursement_in_the_same_phase_is_not_phase_order():
    disbursements = [
        _disbursement("D-1", "planning", "2026-03-01", "100.00", "plan_approved"),
        _disbursement("D-2", "planning", "2026-02-01", "100.00", "plan_approved"),
    ]
    assert validate_grant_disbursement_timeline(_grant(), disbursements) == []


def test_same_phase_same_date_is_not_phase_order():
    disbursements = [
        _disbursement("D-1", "planning", "2026-03-01", "100.00", "plan_approved"),
        _disbursement("D-2", "planning", "2026-03-01", "100.00", "plan_approved"),
    ]
    assert validate_grant_disbursement_timeline(_grant(), disbursements) == []


def test_first_disbursement_naming_a_later_phase_is_phase_order():
    disbursements = [
        _disbursement("D-1", "closeout", "2026-10-01", "100.00", "final_report"),
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (PHASE_ORDER, "D-1", "closeout"),
        (MISSING_PHASE, None, "planning"),
        (MISSING_PHASE, None, "implementation"),
    ]
    assert "planning" in violations[0].message


def test_first_disbursement_after_the_first_phase_skips_it():
    grant = _grant(
        phases=[
            {"name": "a", "milestone": "ma"},
            {"name": "b", "milestone": "mb"},
            {"name": "c", "milestone": "mc"},
        ]
    )
    disbursements = [_disbursement("D-1", "b", "2026-04-01", "100.00", "mb")]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (PHASE_ORDER, "D-1", "b"),
        (MISSING_PHASE, None, "a"),
    ]


def test_disbursement_for_the_first_phase_is_never_phase_order():
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved")]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert all(v.code != PHASE_ORDER for v in violations)


def test_returning_to_a_skipped_phase_reports_phase_order_against_latest_reached():
    grant = _grant(
        phases=[
            {"name": "a", "milestone": "ma"},
            {"name": "b", "milestone": "mb"},
            {"name": "c", "milestone": "mc"},
        ]
    )
    disbursements = [
        _disbursement("D-1", "c", "2026-04-01", "100.00", "mc"),
        _disbursement("D-2", "b", "2026-05-01", "100.00", "mb"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (PHASE_ORDER, "D-1", "c"),
        (PHASE_ORDER, "D-2", "b"),
        (MISSING_PHASE, None, "a"),
    ]


def test_phase_order_is_measured_against_the_latest_phase_ever_reached():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"),
        _disbursement("D-2", "closeout", "2026-10-01", "100.00", "final_report"),
        _disbursement("D-3", "implementation", "2026-11-01", "100.00", "kickoff_complete"),
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [
        (PHASE_ORDER, "D-2"),
        (PHASE_ORDER, "D-3"),
    ]
    assert "implementation" in violations[0].message
    assert "closeout" in violations[1].message


def test_each_disbursement_gets_at_most_one_phase_order_violation():
    disbursements = [
        _disbursement("D-1", "closeout", "2026-10-01", "100.00", "final_report"),
        _disbursement("D-2", "implementation", "2026-11-01", "100.00", "kickoff_complete"),
        _disbursement("D-3", "planning", "2026-12-01", "100.00", "plan_approved"),
    ]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [
        (PHASE_ORDER, "D-1"),
        (PHASE_ORDER, "D-2"),
        (PHASE_ORDER, "D-3"),
    ]


# --- award ceiling ---------------------------------------------------------


def test_cumulative_amount_over_ceiling_is_reported_on_the_breaching_record():
    grant = _grant(award_ceiling="1000.00")
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "600.00", "plan_approved"),
        _disbursement("D-2", "implementation", "2026-04-01", "400.01", "kickoff_complete"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id, v.amount) for v in violations] == [
        (AWARD_CEILING_EXCEEDED, "D-2", "400.01")
    ]
    assert "1000.01" in violations[0].message
    assert "1000.00" in violations[0].message


def test_every_record_after_the_ceiling_is_breached_is_reported():
    grant = _grant(award_ceiling="100.00")
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "80.00", "plan_approved"),
        _disbursement("D-2", "planning", "2026-03-01", "30.00", "plan_approved"),
        _disbursement("D-3", "implementation", "2026-04-01", "10.00", "kickoff_complete"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [
        (AWARD_CEILING_EXCEEDED, "D-2"),
        (AWARD_CEILING_EXCEEDED, "D-3"),
    ]


def test_zero_ceiling_rejects_any_positive_disbursement():
    grant = _grant(award_ceiling=0)
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "0.01", "plan_approved")]
    assert _codes(validate_grant_disbursement_timeline(grant, disbursements)) == [AWARD_CEILING_EXCEEDED]


def test_sub_cent_amounts_are_rejected_rather_than_accumulated():
    grant = _grant(award_ceiling="1.00")
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "0.001", "plan_approved")]
    with pytest.raises(ValueError, match="whole number of cents"):
        validate_grant_disbursement_timeline(grant, disbursements)


# --- milestones ------------------------------------------------------------


def test_missing_milestone_key_is_reported():
    grant = _single_phase_grant()
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "100.00")]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (MISSING_MILESTONE, "D-1", "planning")
    ]
    assert "plan_approved" in violations[0].message


def test_wrong_milestone_name_is_reported():
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "100.00", "something_else")]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


def test_milestone_for_a_different_phase_is_reported():
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "100.00", "final_report")]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


def test_pending_milestone_status_is_reported():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", _milestone("plan_approved", status="pending"))
    ]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


@pytest.mark.parametrize("status", ["not_started", "Not Started", "outstanding", "unstarted"])
def test_pending_status_aliases_are_reported(status):
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", _milestone("plan_approved", status=status))
    ]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


def test_milestone_with_completed_false_is_reported():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", _milestone("plan_approved", completed=False))
    ]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


def test_milestone_mapping_without_status_is_satisfied():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", {"name": "plan_approved"})
    ]
    assert validate_grant_disbursement_timeline(_single_phase_grant(), disbursements) == []


def test_phase_name_is_accepted_when_milestone_name_is_not_configured():
    grant = _grant(phases=[{"name": "planning"}, {"name": "closeout"}])
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "planning"),
        _disbursement("D-2", "closeout", "2026-10-01", "100.00", _milestone("closeout")),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_satisfied_milestone_in_the_timeline_covers_its_phase():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00"),
        _disbursement("D-2", "planning", "2026-02-15", "100.00", "plan_approved"),
        _disbursement("D-3", "planning", "2026-03-01", "100.00"),
    ]
    violations = validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)
    assert violations == []


def test_missing_phases_are_reported_in_agreement_order():
    grant = _grant(
        phases=[
            {"name": "phase_a", "milestone": "a"},
            {"name": "phase_b", "milestone": "b"},
            {"name": "phase_c", "milestone": "c"},
            {"name": "phase_d", "milestone": "d"},
        ]
    )
    disbursements = [
        _disbursement("D-1", "phase_a", "2026-01-15", "10.00", "a"),
        _disbursement("D-2", "phase_b", "2026-02-01", "10.00", "b"),
        _disbursement("D-3", "phase_b", "2026-02-15", "10.00", "b"),
        _disbursement("D-4", "phase_d", "2026-03-01", "10.00", "d"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.phase) for v in violations] == [
        (PHASE_ORDER, "phase_d"),
        (MISSING_PHASE, "phase_c"),
    ]


def test_phases_after_the_latest_phase_reached_are_not_missing():
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved")]
    violations = validate_grant_disbursement_timeline(_grant(), disbursements)
    assert violations == []


def test_missing_milestone_on_latest_phase_is_not_repeated_as_missing_phase():
    grant = _grant(phases=[{"name": "only", "milestone": "m"}])
    disbursements = [_disbursement("D-1", "only", "2026-02-01", "100.00")]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (MISSING_MILESTONE, "D-1", "only")
    ]


# --- ordering and determinism ---------------------------------------------


def test_violations_within_one_record_follow_code_order():
    grant = _single_phase_grant(award_ceiling="50.00")
    disbursements = [_disbursement("D-1", "planning", "2025-06-01", "100.00")]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert _codes(violations) == [OUT_OF_PERIOD, AWARD_CEILING_EXCEEDED, MISSING_MILESTONE]
    positions = [_CODE_POSITION[code] for code in _codes(violations)]
    assert positions == sorted(positions)


_CODE_POSITION = {code: index for index, code in enumerate(VIOLATION_CODES)}


def test_violations_follow_input_order_then_missing_phases():
    grant = _grant(award_ceiling="100.00")
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "60.00", "plan_approved"),
        _disbursement("D-2", "closeout", "2026-04-01", "60.00"),
        _disbursement("D-3", "planning", "2026-05-01", "10.00", "plan_approved"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id, v.phase) for v in violations] == [
        (PHASE_ORDER, "D-2", "closeout"),
        (AWARD_CEILING_EXCEEDED, "D-2", "closeout"),
        (MISSING_MILESTONE, "D-2", "closeout"),
        (PHASE_ORDER, "D-3", "planning"),
        (AWARD_CEILING_EXCEEDED, "D-3", "planning"),
        (MISSING_PHASE, None, "implementation"),
    ]


def test_result_is_repeatable_and_inputs_are_not_mutated():
    grant = _grant(award_ceiling="100.00")
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "60.00", "plan_approved"),
        _disbursement("D-2", "closeout", "2026-09-01", "60.00", _milestone("final_report", status="pending")),
    ]
    original_grant = copy.deepcopy(grant)
    original_disbursements = copy.deepcopy(disbursements)
    first = validate_grant_disbursement_timeline(grant, disbursements)
    second = validate_grant_disbursement_timeline(grant, disbursements)
    assert first == second
    assert [type(v) for v in first] == [DisbursementViolation] * len(first)
    assert grant == original_grant
    assert disbursements == original_disbursements


def test_disbursement_mapping_with_extra_keys_is_accepted():
    disbursements = [
        {**_disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"), "note": "extra"}
    ]
    assert validate_grant_disbursement_timeline(_single_phase_grant(), disbursements) == []


def test_violation_str_contains_code_and_message():
    violation = DisbursementViolation(code=OUT_OF_PERIOD, message="bad date")
    assert str(violation) == "out_of_period: bad date"
    assert violation.disbursement_id is None


# --- input validation -------------------------------------------------------


@pytest.mark.parametrize("grant", [None, [], "grant", 7])
def test_grant_must_be_a_mapping(grant):
    with pytest.raises(TypeError, match="grant must be a mapping"):
        validate_grant_disbursement_timeline(grant, [])


@pytest.mark.parametrize("key", ["grant_id", "award_ceiling", "period_start", "period_end", "phases"])
def test_grant_missing_field(key):
    grant = _grant()
    del grant[key]
    with pytest.raises(ValueError, match=key):
        validate_grant_disbursement_timeline(grant, [])


@pytest.mark.parametrize("grant_id", ["", "   ", None, 3])
def test_grant_id_must_be_non_empty_text(grant_id):
    with pytest.raises((TypeError, ValueError), match="grant_id"):
        validate_grant_disbursement_timeline(_grant(grant_id=grant_id), [])


@pytest.mark.parametrize("ceiling", [1.5, True, None, ["1"]])
def test_award_ceiling_rejects_wrong_types(ceiling):
    with pytest.raises(TypeError, match="award_ceiling"):
        validate_grant_disbursement_timeline(_grant(award_ceiling=ceiling), [])


@pytest.mark.parametrize("ceiling", ["abc", "", "-1.00", Decimal("NaN"), "0.001"])
def test_award_ceiling_rejects_invalid_values(ceiling):
    with pytest.raises(ValueError, match="award_ceiling"):
        validate_grant_disbursement_timeline(_grant(award_ceiling=ceiling), [])


@pytest.mark.parametrize("field", ["period_start", "period_end"])
@pytest.mark.parametrize("value", ["2026-13-01", "06/30/2026", "not a date"])
def test_period_rejects_invalid_date_strings(field, value):
    with pytest.raises(ValueError, match=field):
        validate_grant_disbursement_timeline(_grant(**{field: value}), [])


@pytest.mark.parametrize("field", ["period_start", "period_end"])
@pytest.mark.parametrize("value", [20260101, None, datetime(2026, 1, 1, 12, 0)])
def test_period_rejects_invalid_date_types(field, value):
    with pytest.raises(TypeError, match=field):
        validate_grant_disbursement_timeline(_grant(**{field: value}), [])


def test_period_end_before_start_is_rejected():
    grant = _grant(period_start="2026-12-31", period_end="2026-01-01")
    with pytest.raises(ValueError, match="period_end precedes period_start"):
        validate_grant_disbursement_timeline(grant, [])


@pytest.mark.parametrize("phases", [[], {}, "planning", None])
def test_phases_must_be_a_non_empty_sequence(phases):
    with pytest.raises((TypeError, ValueError)):
        validate_grant_disbursement_timeline(_grant(phases=phases), [])


def test_phase_entries_must_be_mappings():
    with pytest.raises(TypeError, match=r"phases.*\[1\] must be a mapping"):
        validate_grant_disbursement_timeline(_grant(phases=[{"name": "a"}, "b"]), [])


def test_phase_requires_a_name():
    with pytest.raises(ValueError, match="name"):
        validate_grant_disbursement_timeline(_grant(phases=[{"milestone": "m"}]), [])


@pytest.mark.parametrize("name", ["", "  ", None, 5])
def test_phase_name_must_be_non_empty_text(name):
    with pytest.raises((TypeError, ValueError), match="name"):
        validate_grant_disbursement_timeline(_grant(phases=[{"name": name}]), [])


def test_duplicate_phase_name_is_rejected():
    phases = [{"name": "a"}, {"name": " a "}]
    with pytest.raises(ValueError, match="duplicates the phase"):
        validate_grant_disbursement_timeline(_grant(phases=phases), [])


def test_phase_milestone_must_be_text_when_present():
    with pytest.raises(TypeError, match="milestone"):
        validate_grant_disbursement_timeline(_grant(phases=[{"name": "a", "milestone": 5}]), [])


def test_phase_end_date_before_start_date_is_rejected():
    phases = [{"name": "a", "start_date": "2026-05-01", "end_date": "2026-04-30"}]
    with pytest.raises(ValueError, match="end_date precedes start_date"):
        validate_grant_disbursement_timeline(_grant(phases=phases), [])


@pytest.mark.parametrize("disbursements", [{}, "records", b"records", None])
def test_disbursements_must_be_an_iterable_of_mappings(disbursements):
    with pytest.raises(TypeError, match="disbursements"):
        validate_grant_disbursement_timeline(_grant(), disbursements)


def test_disbursement_entry_must_be_a_mapping():
    with pytest.raises(TypeError, match=r"disbursements\[0\] must be a mapping"):
        validate_grant_disbursement_timeline(_grant(), [("D-1", "planning")])


@pytest.mark.parametrize("key", ["disbursement_id", "phase", "date", "amount"])
def test_disbursement_missing_field(key):
    record = _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved")
    del record[key]
    with pytest.raises(ValueError, match=key):
        validate_grant_disbursement_timeline(_grant(), [record])


@pytest.mark.parametrize("key", ["disbursement_id", "phase"])
@pytest.mark.parametrize("value", ["", "   ", None, 4])
def test_disbursement_text_fields_must_be_non_empty(key, value):
    record = _disbursement("D-1", "planning", "2026-02-01", "100.00")
    record[key] = value
    with pytest.raises((TypeError, ValueError), match=key):
        validate_grant_disbursement_timeline(_grant(), [record])


def test_unknown_phase_is_rejected():
    record = _disbursement("D-1", "procurement", "2026-02-01", "100.00", "x")
    with pytest.raises(ValueError, match="unknown phase"):
        validate_grant_disbursement_timeline(_grant(), [record])


@pytest.mark.parametrize("value", ["2026-13-01", "02/01/2026", ""])
def test_disbursement_rejects_invalid_date_strings(value):
    record = _disbursement("D-1", "planning", value, "100.00")
    with pytest.raises(ValueError, match="date"):
        validate_grant_disbursement_timeline(_grant(), [record])


@pytest.mark.parametrize("value", [20260201, None, datetime(2026, 2, 1, 9, 0)])
def test_disbursement_rejects_invalid_date_types(value):
    record = _disbursement("D-1", "planning", value, "100.00")
    with pytest.raises(TypeError, match="date"):
        validate_grant_disbursement_timeline(_grant(), [record])


@pytest.mark.parametrize("amount", [1.5, True, None, ["1"]])
def test_disbursement_rejects_wrong_amount_types(amount):
    record = _disbursement("D-1", "planning", "2026-02-01", amount)
    with pytest.raises(TypeError, match="amount"):
        validate_grant_disbursement_timeline(_grant(), [record])


@pytest.mark.parametrize("amount", ["abc", "", "0", "0.00", "-1.00", Decimal("-0.01"), "NaN", "1.005"])
def test_disbursement_rejects_invalid_amount_values(amount):
    record = _disbursement("D-1", "planning", "2026-02-01", amount)
    with pytest.raises(ValueError, match="amount"):
        validate_grant_disbursement_timeline(_grant(), [record])


@pytest.mark.parametrize("milestone", [5, 1.5, ["plan_approved"]])
def test_disbursement_rejects_unsupported_milestone_records(milestone):
    record = _disbursement("D-1", "planning", "2026-02-01", "100.00", milestone)
    with pytest.raises(TypeError, match="milestone"):
        validate_grant_disbursement_timeline(_grant(), [record])


def test_grant_errors_are_reported_before_disbursement_errors():
    grant = _grant(period_start="2026-12-31", period_end="2026-01-01")
    bad_record = {"disbursement_id": "D-1"}
    with pytest.raises(ValueError, match="period_end precedes period_start"):
        validate_grant_disbursement_timeline(grant, [bad_record])


def test_validation_happens_before_any_result_is_returned():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"),
        {"disbursement_id": "D-2", "phase": "implementation", "date": "2026-04-01"},
    ]
    with pytest.raises(ValueError, match="amount"):
        validate_grant_disbursement_timeline(_grant(), disbursements)


def test_later_unknown_phase_is_rejected_even_if_earlier_records_are_valid():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "plan_approved"),
        _disbursement("D-2", "reporting", "2026-04-01", "100.00", "x"),
    ]
    with pytest.raises(ValueError, match="unknown phase"):
        validate_grant_disbursement_timeline(_grant(), disbursements)


def test_phase_order_violations_are_emitted_per_record_not_accumulated():
    grant = _grant(
        phases=[
            {"name": "a", "milestone": "ma"},
            {"name": "b", "milestone": "mb"},
            {"name": "c", "milestone": "mc"},
        ]
    )
    disbursements = [
        _disbursement("D-1", "a", "2026-01-10", "10.00", "ma"),
        _disbursement("D-2", "b", "2026-02-10", "10.00", "mb"),
        _disbursement("D-3", "a", "2026-03-10", "10.00", "ma"),
        _disbursement("D-4", "b", "2026-04-10", "10.00", "mb"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [(v.code, v.disbursement_id) for v in violations] == [
        (PHASE_ORDER, "D-3"),
    ]
    assert violations[0].disbursement_id == "D-3"
    assert violations[0].phase == "a"


def test_ceiling_uses_exact_decimal_arithmetic_not_binary_floats():
    grant = _grant(award_ceiling="0.30", phases=[{"name": "only", "milestone": "m"}])
    disbursements = [
        _disbursement("D-1", "only", "2026-02-01", "0.10", "m"),
        _disbursement("D-2", "only", "2026-02-02", "0.10", "m"),
        _disbursement("D-3", "only", "2026-02-03", "0.10", "m"),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_large_amounts_format_without_exponent_notation():
    grant = _grant(award_ceiling="100000000000000000000.00", phases=[{"name": "only", "milestone": "m"}])
    disbursements = [_disbursement("D-1", "only", "2026-02-01", "100000000000000000001.00", "m")]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert [v.code for v in violations] == [AWARD_CEILING_EXCEEDED]
    assert "100000000000000000001.00" in violations[0].message
    assert "E+" not in violations[0].message
    assert violations[0].amount == "100000000000000000001.00"


def test_milestone_name_is_whitespace_collapsed():
    disbursements = [
        _disbursement("D-1", "planning", "2026-02-01", "100.00", "  plan_approved  ")
    ]
    assert validate_grant_disbursement_timeline(_single_phase_grant(), disbursements) == []


def test_phase_and_disbursement_text_fields_are_whitespace_collapsed():
    grant = _grant(phases=[{"name": "  planning ", "milestone": "plan_approved"}])
    disbursements = [
        _disbursement(" D-1 ", " planning ", "2026-02-01", "100.00", "plan_approved"),
    ]
    violations = validate_grant_disbursement_timeline(grant, disbursements)
    assert violations == []


def test_pending_status_wins_over_completed_true():
    disbursements = [
        _disbursement(
            "D-1",
            "planning",
            "2026-02-01",
            "100.00",
            _milestone("plan_approved", status="pending", completed=True),
        )
    ]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


def test_milestone_mapping_with_phase_pointing_to_other_phase_is_reported():
    disbursements = [
        _disbursement(
            "D-1",
            "planning",
            "2026-02-01",
            "100.00",
            {"name": "plan_approved", "phase": "closeout", "status": "completed"},
        )
    ]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]


def test_phase_window_dates_are_optional_and_unused_by_date_checks():
    grant = _grant(
        phases=[
            {"name": "planning", "milestone": "plan_approved", "start_date": "2026-03-01", "end_date": "2026-03-31"},
            {"name": "closeout", "milestone": "final_report"},
        ]
    )
    disbursements = [
        _disbursement("D-1", "planning", "2026-01-05", "100.00", "plan_approved"),
        _disbursement("D-2", "closeout", "2026-12-30", "100.00", "final_report"),
    ]
    assert validate_grant_disbursement_timeline(grant, disbursements) == []


def test_empty_string_milestone_is_not_satisfied():
    disbursements = [_disbursement("D-1", "planning", "2026-02-01", "100.00", "")]
    assert _codes(validate_grant_disbursement_timeline(_single_phase_grant(), disbursements)) == [
        MISSING_MILESTONE
    ]
