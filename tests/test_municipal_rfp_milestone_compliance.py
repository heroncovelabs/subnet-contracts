"""Deterministic tests for the municipal IT-modernization RFP milestone checker."""

import copy
import json
from dataclasses import FrozenInstanceError

import pytest

from subnet_contracts.municipal_rfp_milestone_compliance import (
    COMPLIANCE_STATUSES,
    STATUS_COMPLIANT,
    STATUS_LATE,
    STATUS_NONCOMPLIANT,
    ComplianceRow,
    Milestone,
    check_compliance,
)

REQUIRED = ("project-charter", "independent-test-report")


def _milestone(name, required=REQUIRED, submitted=REQUIRED, due_day=30, completed_day=None):
    return Milestone(
        name=name,
        required=required,
        submitted=submitted,
        due_day=due_day,
        completed_day=completed_day,
    )


# --- constants and value objects ---------------------------------------------


def test_status_constants_and_order():
    assert COMPLIANCE_STATUSES == ("compliant", "late", "noncompliant")
    assert (STATUS_COMPLIANT, STATUS_LATE, STATUS_NONCOMPLIANT) == COMPLIANCE_STATUSES


def test_milestone_normalizes_submission_names():
    milestone = Milestone(
        name="  Kickoff   review ",
        required=["  Status   report ", "risks", "Status report"],
        submitted=["RISKS"],
        due_day=10,
        completed_day=12,
    )
    assert milestone.name == "Kickoff review"
    assert milestone.required == ("Status report", "risks")
    assert milestone.submitted == ("RISKS",)
    assert milestone.due_day == 10
    assert milestone.completed_day == 12
    # Submission names are matched exactly (case-sensitive).
    assert milestone.missing == ("Status report", "risks")
    assert milestone.submissions_complete is False

    complete = Milestone(
        name="Kickoff",
        required=[" Status report ", "risks", "Status report"],
        submitted=[" Status report ", "risks", "risks", "Status report"],
        due_day=10,
    )
    assert complete.required == ("Status report", "risks")
    assert complete.submitted == ("Status report", "risks")
    assert complete.missing == ()
    assert complete.submissions_complete is True


def test_milestone_equality_ignores_submission_order():
    first = Milestone(name="M", required=["b", "a"], submitted=["y", "x"], due_day=1, completed_day=2)
    second = Milestone(name="M", required=("a", "b"), submitted={"x", "y"}, due_day=1, completed_day=2)
    assert first == second
    assert hash(first) == hash(second)


def test_milestone_defaults_and_mutability_guard():
    milestone = Milestone(name="M", due_day=5)
    assert milestone.required == ()
    assert milestone.submitted == ()
    assert milestone.completed_day is None
    assert milestone.submissions_complete is True
    assert milestone.missing == ()
    with pytest.raises(FrozenInstanceError):
        milestone.due_day = 6  # type: ignore[misc]


def test_completed_day_may_be_negative_or_zero():
    # Day zero is a valid completion day and makes a due day of zero compliant.
    milestone = _milestone("Zero day", due_day=0, completed_day=0)
    assert check_compliance([milestone]) == [ComplianceRow("Zero day", STATUS_COMPLIANT, 0)]
    early = _milestone("Early", due_day=0, completed_day=-3)
    assert check_compliance([early]) == [ComplianceRow("Early", STATUS_COMPLIANT, 0)]


def test_compliance_row_is_immutable_and_json_ready():
    row = ComplianceRow(name="M", status=STATUS_LATE, slip_days=4)
    assert row.to_dict() == {"name": "M", "status": "late", "slip_days": 4}
    assert row.as_dict() == row.to_dict() == {"name": "M", "status": "late", "slip_days": 4}
    assert row.to_dict() is not row.to_dict()
    assert row.to_json() == '{"name":"M","slip_days":4,"status":"late"}'
    assert json.loads(row.to_json()) == row.to_dict()
    with pytest.raises(FrozenInstanceError):
        row.slip_days = 0  # type: ignore[misc]


# --- classification ----------------------------------------------------------


def test_compliant_when_completed_on_due_day():
    assert check_compliance([_milestone("Cutover", due_day=30, completed_day=30)]) == [
        ComplianceRow("Cutover", STATUS_COMPLIANT, 0)
    ]


def test_compliant_when_completed_early():
    rows = check_compliance([_milestone("Cutover", due_day=30, completed_day=12)])
    assert rows == [ComplianceRow("Cutover", STATUS_COMPLIANT, 0)]


def test_extra_submissions_do_not_change_status():
    milestone = _milestone(
        "Cutover",
        required=("a",),
        submitted=("a", "extra", "  a  "),
        due_day=10,
        completed_day=11,
    )
    assert check_compliance([milestone]) == [ComplianceRow("Cutover", STATUS_LATE, 1)]


def test_non_required_submission_absence_is_compliant():
    milestone = _milestone("Cutover", required=(), submitted=(), due_day=10, completed_day=10)
    assert check_compliance([milestone]) == [ComplianceRow("Cutover", STATUS_COMPLIANT, 0)]


def test_late_when_only_due_day_is_missed():
    milestone = _milestone("Cutover", due_day=30, completed_day=31)
    assert check_compliance([milestone]) == [ComplianceRow("Cutover", STATUS_LATE, 1)]


def test_slip_days_math_crosses_month_and_year_boundaries():
    rows = check_compliance(
        [
            _milestone("December", due_day=350, completed_day=366),
            _milestone("Leap day", due_day=59, completed_day=60),
        ]
    )
    assert rows == [
        ComplianceRow("December", STATUS_LATE, 16),
        ComplianceRow("Leap day", STATUS_LATE, 1),
    ]


def test_slip_days_clamped_to_zero_for_early_completion():
    milestone = _milestone("Very early", due_day=100, completed_day=1)
    (row,) = check_compliance([milestone])
    assert row.slip_days == 0
    assert row.status == STATUS_COMPLIANT


def test_noncompliant_when_a_required_submission_is_missing():
    milestone = _milestone(
        "Integration",
        required=("a", "b"),
        submitted=("a",),
        due_day=30,
        completed_day=20,
    )
    (row,) = check_compliance([milestone])
    assert row == ComplianceRow("Integration", STATUS_NONCOMPLIANT, 0)


def test_missing_submission_beats_late_due_day():
    milestone = _milestone(
        "Integration",
        required=("a", "b"),
        submitted=("a",),
        due_day=30,
        completed_day=45,
    )
    (row,) = check_compliance([milestone])
    assert row.status == STATUS_NONCOMPLIANT
    assert row.slip_days == 15


def test_noncompliant_when_no_submissions_received_at_all():
    milestone = _milestone("Integration", required=("a",), submitted=(), due_day=5, completed_day=6)
    (row,) = check_compliance([milestone])
    assert row == ComplianceRow("Integration", STATUS_NONCOMPLIANT, 1)


def test_noncompliant_when_required_submissions_not_completed():
    milestone = _milestone("Go-live", required=("signoff",), submitted=("signoff",), due_day=30)
    (row,) = check_compliance([milestone])
    assert row == ComplianceRow("Go-live", STATUS_NONCOMPLIANT, 0)


def test_uncompleted_milestone_with_no_required_submissions_is_compliant():
    milestone = _milestone("Optional training", required=(), submitted=(), due_day=30)
    assert check_compliance([milestone]) == [ComplianceRow("Optional training", STATUS_COMPLIANT, 0)]


def test_noncompliance_takes_precedence_over_non_completion():
    milestone = _milestone(
        "Go-live",
        required=("signoff", "runbook"),
        submitted=("signoff",),
        due_day=30,
    )
    (row,) = check_compliance([milestone])
    assert row == ComplianceRow("Go-live", STATUS_NONCOMPLIANT, 0)


# --- ordering ----------------------------------------------------------------


def test_rows_sorted_by_descending_slip_then_ascending_name():
    milestones = [
        _milestone("Late small", due_day=10, completed_day=12),
        _milestone("On time b", due_day=10, completed_day=9),
        _milestone("Late large", due_day=10, completed_day=21),
        _milestone("Missing", required=("a",), submitted=(), due_day=10, completed_day=15),
        _milestone("On time a", due_day=10, completed_day=10),
    ]
    rows = check_compliance(milestones)
    assert [(row.name, row.status, row.slip_days) for row in rows] == [
        ("Late large", STATUS_LATE, 11),
        ("Missing", STATUS_NONCOMPLIANT, 5),
        ("Late small", STATUS_LATE, 2),
        ("On time a", STATUS_COMPLIANT, 0),
        ("On time b", STATUS_COMPLIANT, 0),
    ]


def test_name_tie_break_is_case_sensitive_code_point_order():
    milestones = [
        _milestone("beta", due_day=5),
        _milestone("Alpha", due_day=5),
        _milestone("alpha", due_day=5),
    ]
    names = [row.name for row in check_compliance(milestones)]
    assert names == ["Alpha", "alpha", "beta"]


def test_output_is_independent_of_input_order():
    milestones = [
        _milestone("Zeta", due_day=1, completed_day=4),
        _milestone("Alpha", due_day=1, completed_day=4),
        _milestone("Mid", due_day=1, completed_day=2),
    ]
    forward = check_compliance(milestones)
    backward = check_compliance(list(reversed(milestones)))
    assert forward == backward
    assert [row.name for row in forward] == ["Alpha", "Zeta", "Mid"]


# --- determinism and input handling -------------------------------------------


def test_empty_input_returns_empty_list():
    assert check_compliance([]) == []
    assert check_compliance(iter(())) == []


def test_accepts_any_iterable_of_milestones():
    milestones = [
        _milestone("A", due_day=5, completed_day=7),
        _milestone("B", due_day=5, completed_day=5),
    ]
    assert check_compliance(item for item in milestones) == check_compliance(tuple(milestones))


def test_mapping_records_are_accepted_and_converted():
    records = [
        {
            "name": "Portal",
            "required": ["design-doc"],
            "submitted": ["design-doc"],
            "due_day": 10,
            "completed_day": 13,
        },
        {
            "name": "Training",
            "required": [],
            "submitted": [],
            "due_day": 10,
            "completed_day": None,
        },
    ]
    rows = check_compliance(records)
    assert rows == [
        ComplianceRow("Portal", STATUS_LATE, 3),
        ComplianceRow("Training", STATUS_COMPLIANT, 0),
    ]


def test_mapping_without_completed_day_is_treated_as_open():
    records = [{"name": "Training", "required": [], "submitted": [], "due_day": 10}]
    assert check_compliance(records) == [ComplianceRow("Training", STATUS_COMPLIANT, 0)]


def test_inputs_are_not_mutated():
    required = ["a", "b"]
    submitted = ["b", "a"]
    milestone = Milestone("M", required=required, submitted=submitted, due_day=5, completed_day=7)
    records = [{"name": "N", "required": ["x"], "submitted": ["x"], "due_day": 1, "completed_day": 2}]
    records_before = copy.deepcopy(records)
    milestones = [milestone]
    check_compliance(milestones)
    check_compliance(records)
    assert required == ["a", "b"]
    assert submitted == ["b", "a"]
    assert milestones == [milestone]
    assert records == records_before


def test_repeated_calls_return_equal_but_distinct_rows():
    milestones = [_milestone("M", due_day=5, completed_day=7)]
    first = check_compliance(milestones)
    second = check_compliance(milestones)
    assert first == second
    assert first is not second
    assert first[0] is not second[0]


# --- invalid input ------------------------------------------------------------


@pytest.mark.parametrize("bad", [None, 5, 3.5, "milestone", b"milestone", {"name": "M"}])
def test_rejects_non_iterable_or_mapping_outer_collection(bad):
    with pytest.raises(TypeError):
        check_compliance(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [None, "M", 5, ["not-a-milestone"], (m for m in [42])])
def test_rejects_items_that_are_not_milestones(bad):
    if isinstance(bad, list) or hasattr(bad, "__next__"):
        with pytest.raises(TypeError, match=r"milestones\[0\]"):
            check_compliance(bad)  # type: ignore[arg-type]
    else:
        with pytest.raises(TypeError):
            check_compliance([bad])  # type: ignore[list-item]


def test_rejects_mapping_with_missing_required_keys():
    with pytest.raises(ValueError, match="name"):
        check_compliance([{"required": [], "submitted": [], "due_day": 1}])
    with pytest.raises(ValueError, match="due_day"):
        check_compliance([{"name": "M", "required": [], "submitted": []}])


def test_rejects_duplicate_milestone_names():
    milestones = [
        _milestone("Duplicate", due_day=1, completed_day=1),
        _milestone("Duplicate", due_day=2, completed_day=2),
    ]
    with pytest.raises(ValueError, match="duplicate milestone name 'Duplicate'"):
        check_compliance(milestones)


def test_duplicate_detection_uses_normalized_names():
    milestones = [
        _milestone("Kickoff", due_day=1, completed_day=1),
        _milestone("  Kickoff  ", due_day=2, completed_day=2),
    ]
    with pytest.raises(ValueError, match="duplicate milestone name"):
        check_compliance(milestones)


@pytest.mark.parametrize("bad", ["", "   ", "\t\n", None, 5, b"name"])
def test_rejects_invalid_names(bad):
    expected = TypeError if not isinstance(bad, str) else ValueError
    with pytest.raises(expected):
        Milestone(name=bad, due_day=1)  # type: ignore[arg-type]
    with pytest.raises(expected):
        check_compliance([{"name": bad, "required": [], "submitted": [], "due_day": 1}])


@pytest.mark.parametrize("bad", [True, False, 1.0, "10", None, [10]])
def test_rejects_invalid_due_day(bad):
    with pytest.raises(TypeError):
        Milestone(name="M", due_day=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [True, False, 1.0, "10", [10], {"day": 10}])
def test_rejects_invalid_completed_day(bad):
    with pytest.raises(TypeError):
        Milestone(name="M", due_day=10, completed_day=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["a", "project-charter", b"a", {"a": 1}, 5, None])
def test_rejects_invalid_submission_collections(bad):
    with pytest.raises(TypeError):
        Milestone(name="M", required=bad, due_day=1)
    with pytest.raises(TypeError):
        Milestone(name="M", submitted=bad, due_day=1)


@pytest.mark.parametrize("bad", ["", "   ", None, 5])
def test_rejects_invalid_submission_entries(bad):
    expected = ValueError if isinstance(bad, str) else TypeError
    with pytest.raises(expected):
        Milestone(name="M", required=["ok", bad], due_day=1)
    with pytest.raises(expected):
        Milestone(name="M", submitted=["ok", bad], due_day=1)


def test_error_from_mapping_record_names_the_index():
    with pytest.raises(TypeError, match=r"milestones\[1\]"):
        check_compliance(
            [
                {"name": "First", "required": [], "submitted": [], "due_day": 1},
                {"name": "Second", "required": [], "submitted": [], "due_day": "soon"},
            ]
        )


def test_mapping_record_type_error_names_the_index():
    with pytest.raises(TypeError, match=r"milestones\[0\]"):
        check_compliance([{"name": "First", "required": ["a"], "submitted": "a", "due_day": 1}])
