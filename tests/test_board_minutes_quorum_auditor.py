"""Deterministic tests for the board-minutes quorum auditor (Sunlight)."""

import copy
import dataclasses
import json
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.board_minutes_quorum_auditor import (
    ABSENT_VALUES,
    ATTENDANCE_FIELD_ALIASES,
    CLOSED_STATUSES,
    DEFAULT_QUORUM_POLICY,
    HELD_STATUSES,
    MEETING_STATUSES,
    MEMBERS_TOTAL_FIELDS,
    OUTCOMES,
    PRESENT_VALUES,
    QUORUM_FIELDS,
    QUORUM_POLICY_TEXT,
    STATUS_CANCELLED,
    STATUS_HELD,
    STATUS_POSTPONED,
    QuorumFinding,
    auditBoardMinutesQuorum,
    audit_to_dict,
    findings_to_dicts,
)

FINDING_FIELDS = [field.name for field in dataclasses.fields(QuorumFinding)]
FINDING_DICT_KEYS = set(FINDING_FIELDS) | {"flagged"}


def roster(present=5, absent=2, *, name="Member"):
    """A roster of distinct named entries marked present or absent."""
    return [{"name": f"{name} P{index}", "present": True} for index in range(present)] + [
        {"name": f"{name} A{index}", "present": False} for index in range(absent)
    ]


def meeting(**overrides):
    base = {
        "meeting_id": "m-1",
        "body": "Planning Board",
        "meeting_date": "2026-03-10",
        "attendance": roster(present=5, absent=2),
    }
    base.update(overrides)
    return base


# --- happy paths -----------------------------------------------------------


def test_held_meeting_with_quorum_is_not_flagged():
    (finding,) = auditBoardMinutesQuorum([meeting()])

    assert isinstance(finding, QuorumFinding)
    assert finding.meeting_id == "m-1"
    assert finding.body == "Planning Board"
    assert finding.meeting_date == "2026-03-10"
    assert finding.status == STATUS_HELD
    assert finding.attendance_count == 5
    assert finding.quorum_threshold == 4
    assert finding.quorum_met is True
    assert finding.shortfall == 0
    assert finding.flagged is False
    assert finding.passed is True
    assert finding.members_present == 5
    assert finding.members_absent == 2


def test_held_meeting_below_quorum_is_flagged():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=2, absent=3))]
    )

    assert finding.attendance_count == 2
    assert finding.quorum_threshold == 3  # simple majority of 5 recorded members
    assert finding.quorum_met is False
    assert finding.flagged is True
    assert finding.passed is False
    assert finding.shortfall == 1


def test_exact_threshold_counts_as_quorum_met():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=roster(present=4, absent=3))])

    assert finding.quorum_threshold == 4
    assert finding.quorum_met is True
    assert finding.shortfall == 0


def test_explicit_fixed_threshold_overrides_default():
    meetings = [
        meeting(
            meeting_id="a",
            attendance=roster(present=4, absent=3),
            quorum_threshold=5,
        ),
        meeting(
            meeting_id="b",
            attendance=roster(present=5, absent=2),
            quorum_threshold=5,
        ),
    ]
    low, high = auditBoardMinutesQuorum(meetings)

    assert (low.quorum_threshold, low.quorum_met, low.shortfall) == (5, False, 1)
    assert (high.quorum_threshold, high.quorum_met, high.shortfall) == (5, True, 0)
    assert high.quorum_policy == "fixed"


def test_finding_is_frozen_dataclass_and_equal_for_equal_inputs():
    (first,) = auditBoardMinutesQuorum([meeting()])
    (second,) = auditBoardMinutesQuorum([meeting()])
    other = copy.deepcopy(meeting())
    other["body"] = "Town Council"
    (third,) = auditBoardMinutesQuorum([other])

    assert dataclasses.is_dataclass(first)
    assert first == second
    assert hash(first) == hash(second)
    assert first != third
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.quorum_met = False  # type: ignore[misc]


# --- default quorum policy -------------------------------------------------


@pytest.mark.parametrize(
    ("present", "absent", "threshold", "met"),
    [
        (5, 2, 4, True),  # 5 >= 4
        (4, 3, 4, True),  # exact
        (3, 4, 4, False),
        (3, 0, 2, True),  # recorded 3 -> 2
        (2, 0, 2, True),
        (1, 0, 1, True),  # single member board
        (4, 4, 5, False),  # recorded 8 -> 5
        (7, 0, 4, True),  # recorded 7 -> 4
        (0, 5, 3, False),  # nobody present
    ],
)
def test_default_simple_majority_of_recorded_members(present, absent, threshold, met):
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=present, absent=absent))]
    )
    assert finding.quorum_threshold == threshold
    assert finding.quorum_met is met
    assert finding.quorum_policy == DEFAULT_QUORUM_POLICY
    assert finding.shortfall == (0 if met else threshold - present)


def test_default_policy_recorded_members_are_present_plus_absent():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance={"present": 3, "absent": 2})]
    )
    assert finding.attendance_count == 3
    assert finding.members_absent == 2
    assert finding.quorum_threshold == 3  # majority of 5 recorded
    assert finding.quorum_met is True


# --- explicit threshold forms ---------------------------------------------


@pytest.mark.parametrize(
    ("value", "threshold", "policy"),
    [
        (4, 4, "fixed"),
        ("4", 4, "fixed"),
        (" 6 ", 6, "fixed"),
        (0.5, 4, "fraction"),  # ceil(0.5 * 7) = 4
        (0.6, 5, "fraction"),  # ceil(0.6 * 7) = 5
        ("2/3", 5, "fraction"),  # ceil(14/3) = 5
        ("two thirds", 5, "fraction"),
        ("two-thirds", 5, "fraction"),
        ("2/3 of the members", 5, "fraction"),
        ("simple majority", 4, "majority"),
        ("majority", 4, "majority"),
        ("unanimous", 7, "unanimous"),
        ("all", 7, "unanimous"),
        ({"count": 5}, 5, "fixed"),
        ({"numerator": 2, "denominator": 3}, 5, "fraction"),
    ],
)
def test_threshold_forms_are_normalized(value, threshold, policy):
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=4, absent=3), quorum_threshold=value)]
    )
    assert finding.quorum_threshold == threshold
    assert finding.quorum_policy == policy
    assert finding.quorum_met == (finding.attendance_count >= threshold)


@pytest.mark.parametrize(
    ("value", "threshold", "policy"),
    [
        ("thirds", 3, "fraction"),  # 1/3 of 9 recorded
        ("2 thirds", 6, "fraction"),
        ("2 thirds of the board", 6, "fraction"),
        ("three fifths", 6, "fraction"),
        ("one third", 3, "fraction"),
        ("2 quarters", 5, "fraction"),  # 1/2 of 9, rounded up
        ("all members", 9, "unanimous"),
        ("all of the members", 9, "unanimous"),
        ("3 of 5 trustees", 6, "fraction"),
        ("6 of 9 seats", 6, "fraction"),
    ],
)
def test_ordinal_fraction_thresholds_on_nine_recorded(value, threshold, policy):
    recorded = roster(present=4, absent=5)
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=recorded, quorum_threshold=value)]
    )
    assert finding.quorum_threshold == threshold
    assert finding.quorum_policy == policy


def test_threshold_alias_priority_first_non_none_wins():
    record = meeting(quorum_required=2, quorum=7)
    record["quorum_threshold"] = 6
    (finding,) = auditBoardMinutesQuorum([record])
    assert finding.quorum_threshold == 6

    # None and missing values fall through to the next alias in the tuple.
    second = QUORUM_FIELDS[1]
    third = QUORUM_FIELDS[2]
    record = meeting(**{second: None, third: 2})
    (finding,) = auditBoardMinutesQuorum([record])
    assert finding.quorum_threshold == 2


def test_threshold_may_name_a_field_on_the_meeting():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=5, absent=2), seats=9, quorum_threshold="seats")]
    )
    assert finding.quorum_threshold == 9
    assert finding.quorum_policy == "fixed"
    assert finding.quorum_met is False
    assert finding.shortfall == 4
    assert finding.declared_threshold == "seats"


def test_threshold_larger_than_roster_is_unreachable_and_flags():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=5, absent=2), quorum_threshold=99)]
    )
    assert finding.quorum_threshold == 99
    assert finding.quorum_met is False
    assert finding.shortfall == 94


def test_membership_total_widens_majority_base():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=5, absent=2), members_total=9)]
    )
    assert finding.quorum_threshold == 5  # majority of 9
    assert finding.quorum_met is True


@pytest.mark.parametrize("field_name", MEMBERS_TOTAL_FIELDS)
def test_each_membership_total_alias_is_accepted(field_name):
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=roster(present=5, absent=2), **{field_name: 9})]
    )
    assert finding.quorum_threshold == 5


@pytest.mark.parametrize("field_name", QUORUM_FIELDS)
def test_each_threshold_alias_is_accepted(field_name):
    (finding,) = auditBoardMinutesQuorum([meeting(**{field_name: 6})])
    assert finding.quorum_threshold == 6
    assert finding.quorum_policy == "fixed"


# --- attendance forms ------------------------------------------------------


def test_roster_of_plain_names_counts_every_member_present():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=["Alvarez", "Brooks", "Chen", "Diaz", "Evans", "Fox", "Grant"])]
    )
    assert finding.attendance_count == 7
    assert finding.members_absent == 0
    assert finding.quorum_threshold == 4
    assert finding.quorum_met is True


def test_roster_accepts_tuples_and_generators():
    entries = tuple({"name": f"M{i}", "present": i < 3} for i in range(5))
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=(entry for entry in entries))]
    )
    assert finding.attendance_count == 3
    assert finding.members_absent == 2
    assert finding.quorum_threshold == 3
    assert finding.quorum_met is True


@pytest.mark.parametrize(
    ("value", "present"),
    [
        (True, True),
        (False, False),
        (1, True),
        (0, False),
        ("present", True),
        ("PRESENT", True),
        ("P", True),
        ("yes", True),
        ("y", True),
        ("true", True),
        ("attended", True),
        ("in attendance", True),
        ("absent", False),
        ("A", False),
        ("no", False),
        ("n", False),
        ("false", False),
        ("excused", False),
        ("not present", False),
        ("apologies", False),
        ("regrets", False),
    ],
)
def test_roster_entry_present_values(value, present):
    entry = {"name": "Member", "present": value}
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=[entry, {"name": "Other", "present": True}])]
    )
    assert finding.attendance_count == (2 if present else 1)


@pytest.mark.parametrize("field_name", ATTENDANCE_FIELD_ALIASES["present"])
def test_present_field_aliases(field_name):
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=[{"name": "A", field_name: True}, {"name": "B", field_name: False}])]
    )
    assert finding.attendance_count == 1


@pytest.mark.parametrize("field_name", ATTENDANCE_FIELD_ALIASES["absent"])
def test_absent_field_aliases(field_name):
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=[{"name": "A", field_name: False}, {"name": "B", field_name: True}])]
    )
    # An absence field marks the member absent when truthy.
    assert finding.attendance_count == 1


def test_present_field_wins_over_absence_field():
    entry = {"name": "A", "present": True, "absent": True}
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=[entry, {"name": "B", "present": True}])]
    )
    assert finding.attendance_count == 2


def test_roster_mapping_with_only_a_name_counts_as_present():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=[{"name": "A"}, {"member": "B"}])]
    )
    assert finding.attendance_count == 2
    assert finding.members_absent == 0


@pytest.mark.parametrize(
    ("entry", "present"),
    [
        ({"name": "A", "absent": True}, False),
        ({"name": "A", "absent": False}, True),
        ({"name": "A", "excused": True}, False),
        ({"name": "A", "excused": False}, True),
        ({"name": "A", "attendance_status": "excused"}, False),
        ({"name": "A", "attendance_status": "present"}, True),
        ({"name": "A", "status": "absent"}, False),
        ({"name": "A", "state": "present"}, True),
        ({"name": "A", "absent": 1}, False),
        ({"name": "A", "absent": 0}, True),
        ({"name": "A", "status": "  "}, True),  # blank falls through to default present
    ],
)
def test_absence_field_aliases_interpreted_correctly(entry, present):
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=[entry])])
    assert finding.attendance_count == (1 if present else 0)


def test_rejects_unrecognized_absence_field_value():
    with pytest.raises(ValueError, match="recognized attendance value"):
        auditBoardMinutesQuorum([meeting(attendance=[{"name": "A", "status": "maybe"}])])


def test_rejects_non_boolean_non_string_absence_field():
    with pytest.raises(ValueError, match="must be a boolean"):
        auditBoardMinutesQuorum([meeting(attendance=[{"name": "A", "absent": 3}])])


def test_roster_entries_without_a_name_are_counted_separately():
    attendance = [{"present": True}, {"present": True}, {"present": False}]
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=attendance)])
    assert finding.attendance_count == 2
    assert finding.members_absent == 1


def test_rejects_non_string_member_name_field():
    with pytest.raises(TypeError, match="must be a string"):
        auditBoardMinutesQuorum([meeting(attendance=[{"name": 7, "present": True}])])


def test_blank_presence_value_falls_back_to_absence_field():
    entry = {"name": "A", "present": "", "status": "excused"}
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance=[entry, {"name": "B", "present": "present"}])]
    )
    # A blank presence value is skipped and the status field marks A absent.
    assert finding.attendance_count == 1
    assert finding.members_absent == 1


def test_duplicate_member_names_count_once_and_any_present_wins():
    attendance = [
        "Alvarez",
        "alvarez",  # same member, different case
        {"name": "Brooks", "present": False},
        {"name": "Brooks", "present": True},
        "Chen",
    ]
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=attendance)])
    assert finding.attendance_count == 3  # Alvarez, Brooks, Chen
    assert finding.members_absent == 0


def test_duplicate_names_with_only_absent_entries_count_once():
    attendance = [
        {"name": "Alvarez", "present": False},
        {"name": "ALVAREZ", "present": False},
        {"name": "Brooks", "present": True},
    ]
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=attendance)])
    assert finding.attendance_count == 1  # absent duplicate stays absent, Brooks present
    assert finding.members_absent == 1


def test_head_count_integer_is_accepted():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=5, seats=7)])
    assert finding.attendance_count == 5
    assert finding.members_present == 5
    assert finding.quorum_threshold == 4  # majority of 7 seats
    assert finding.quorum_met is True


def test_head_count_integer_without_membership_uses_present_count_as_base():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=5)])
    assert finding.quorum_threshold == 3  # majority of 5 counted present
    assert finding.quorum_policy == QUORUM_POLICY_TEXT


def test_head_count_with_members_absent_adds_up():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=3, members_absent=2)])
    assert finding.attendance_count == 3
    assert finding.members_absent == 2
    assert finding.quorum_threshold == 3  # majority of 5 recorded
    assert finding.quorum_met is True


def test_head_count_zero_is_allowed_and_flags():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance=0, seats=5)])
    assert finding.attendance_count == 0
    assert finding.quorum_threshold == 3
    assert finding.quorum_met is False
    assert finding.shortfall == 3


def test_attendance_mapping_of_head_counts():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance={"present": 4, "absent": 3})])
    assert finding.attendance_count == 4
    assert finding.members_absent == 3
    assert finding.quorum_threshold == 4
    assert finding.quorum_met is True


def test_attendance_mapping_aliases():
    (finding,) = auditBoardMinutesQuorum(
        [meeting(attendance={"members_present": 2, "members_absent": 3})]
    )
    assert finding.attendance_count == 2
    assert finding.quorum_threshold == 3
    assert finding.quorum_met is False


def test_attendance_mapping_must_agree_with_declared_counts():
    with pytest.raises(ValueError, match="members_present"):
        auditBoardMinutesQuorum(
            [meeting(attendance={"present": 2, "absent": 3}, members_present=4)]
        )
    with pytest.raises(ValueError, match="members_absent"):
        auditBoardMinutesQuorum(
            [meeting(attendance={"present": 2, "absent": 3}, members_absent=1)]
        )


def test_attendance_mapping_absent_defaults_to_zero():
    (finding,) = auditBoardMinutesQuorum([meeting(attendance={"present": 3})])
    assert finding.members_absent == 0
    assert finding.quorum_threshold == 2  # majority of 3 recorded members
    assert finding.quorum_met is True


# --- statuses --------------------------------------------------------------


@pytest.mark.parametrize("status", ["cancelled", "canceled", "CANCELED", "  cancelled "])
def test_cancelled_meetings_have_no_quorum_classification(status):
    (finding,) = auditBoardMinutesQuorum(
        [{"meeting_id": "c1", "body": "ZBA", "status": status}]
    )
    assert finding.status == STATUS_CANCELLED
    assert finding.attendance_count is None
    assert finding.quorum_threshold is None
    assert finding.quorum_met is None
    assert finding.shortfall is None
    assert finding.flagged is False
    assert finding.passed is False


@pytest.mark.parametrize("status", ["postponed", "deferred", "rescheduled"])
def test_postponed_meetings_have_no_quorum_classification(status):
    (finding,) = auditBoardMinutesQuorum(
        [{"meeting_id": "p1", "status": status}]
    )
    assert finding.status == STATUS_POSTPONED
    assert finding.quorum_met is None
    assert finding.flagged is False


def test_cancelled_meeting_skips_attendance_validation():
    # Attendance that would fail validation for a held meeting is ignored.
    (finding,) = auditBoardMinutesQuorum(
        [{"meeting_id": "c1", "status": "cancelled", "attendance": "not a roster"}]
    )
    assert finding.status == STATUS_CANCELLED


def test_status_defaults_to_held_and_aliases_are_accepted():
    for value, expected in [
        (None, STATUS_HELD),
        ("held", STATUS_HELD),
        ("convened", STATUS_HELD),
        ("completed", STATUS_HELD),
    ]:
        record = meeting()
        if value is None:
            record.pop("status", None)
        else:
            record["status"] = value
        (finding,) = auditBoardMinutesQuorum([record])
        assert finding.status == expected


def test_status_constants_are_consistent():
    assert STATUS_HELD in MEETING_STATUSES
    assert STATUS_CANCELLED in MEETING_STATUSES
    assert STATUS_POSTPONED in MEETING_STATUSES
    assert set(CLOSED_STATUSES) == {STATUS_CANCELLED, STATUS_POSTPONED}
    assert HELD_STATUSES == (STATUS_HELD,)
    assert OUTCOMES == ("quorum_met", "quorum_not_met")
    assert PRESENT_VALUES.isdisjoint(ABSENT_VALUES)


# --- fields and metadata ---------------------------------------------------


def test_optional_metadata_is_preserved_and_normalized():
    (finding,) = auditBoardMinutesQuorum(
        [
            meeting(
                body="  Town   Council ",
                minutes_url="https://records.example.gov/minutes/2026-03-10.pdf",
                source_url="https://records.example.gov/meetings/2026-03-10",
                quorum_requirement="Bylaws Art. IV s.2",
            )
        ]
    )
    assert finding.body == "Town Council"
    assert finding.minutes_url == "https://records.example.gov/minutes/2026-03-10.pdf"
    assert finding.source_url == "https://records.example.gov/meetings/2026-03-10"
    assert finding.quorum_requirement == "Bylaws Art. IV s.2"


def test_meeting_date_accepts_date_and_datetime_and_normalizes():
    (from_date,) = auditBoardMinutesQuorum(
        [meeting(meeting_date=date(2026, 3, 10))]
    )
    (from_datetime,) = auditBoardMinutesQuorum(
        [meeting(meeting_date=datetime(2026, 3, 10, 19, 30))]
    )
    (from_text,) = auditBoardMinutesQuorum(
        [meeting(meeting_date=" 2026-03-10 ")]
    )
    assert from_date.meeting_date == "2026-03-10"
    assert from_datetime.meeting_date == "2026-03-10"
    assert from_text.meeting_date == "2026-03-10"


def test_meeting_id_is_passed_through_unchanged():
    for value in ["m-1", "  spaced  ", 42, None]:
        (finding,) = auditBoardMinutesQuorum([meeting(meeting_id=value)])
        assert finding.meeting_id == value


def test_optional_fields_default_to_none():
    (finding,) = auditBoardMinutesQuorum([{"attendance": ["A"]}])
    assert finding.meeting_id is None
    assert finding.body is None
    assert finding.meeting_date is None
    assert finding.minutes_url is None
    assert finding.source_url is None
    assert finding.seats is None
    assert finding.declared_threshold is None
    assert finding.quorum_requirement is None


def test_finding_dict_has_exactly_the_documented_keys():
    (finding,) = auditBoardMinutesQuorum([meeting()])
    payload = finding.to_dict()
    assert set(payload) == FINDING_DICT_KEYS
    assert payload["flagged"] is False
    assert payload["quorum_met"] is True
    for field_name in FINDING_FIELDS:
        assert payload[field_name] == getattr(finding, field_name)


def test_findings_to_dicts_and_audit_to_dict():
    meetings = [
        meeting(meeting_id="ok", attendance=roster(present=5, absent=2)),
        meeting(meeting_id="fail", attendance=roster(present=1, absent=6)),
        {"meeting_id": "skip", "status": "cancelled"},
    ]
    findings = auditBoardMinutesQuorum(meetings)

    dicts = findings_to_dicts(findings)
    assert [entry["meeting_id"] for entry in dicts] == ["ok", "fail", "skip"]
    assert all(set(entry) == FINDING_DICT_KEYS for entry in dicts)

    report = audit_to_dict(findings)
    assert set(report) == {"findings", "flagged", "counts", "flag_rate"}
    assert [entry["meeting_id"] for entry in report["findings"]] == ["ok", "fail", "skip"]
    assert report["counts"] == {
        "total": 3,
        "held": 2,
        "skipped": 1,
        "quorum_met": 1,
        "quorum_not_met": 1,
    }
    assert report["flag_rate"] == 0.5
    assert [entry["meeting_id"] for entry in report["flagged"]] == ["fail"]
    assert report["flagged"][0] == {
        "meeting_id": "fail",
        "body": "Planning Board",
        "meeting_date": "2026-03-10",
        "attendance_count": 1,
        "quorum_threshold": 4,
        "shortfall": 3,
    }


def test_audit_to_dict_with_no_findings():
    report = audit_to_dict([])
    assert report == {
        "findings": [],
        "flagged": [],
        "counts": {
            "total": 0,
            "held": 0,
            "skipped": 0,
            "quorum_met": 0,
            "quorum_not_met": 0,
        },
        "flag_rate": None,
    }


def test_audit_to_dict_with_only_skipped_meetings_has_no_flag_rate():
    findings = auditBoardMinutesQuorum([{"meeting_id": "c", "status": "cancelled"}])
    report = audit_to_dict(findings)
    assert report["counts"]["held"] == 0
    assert report["counts"]["skipped"] == 1
    assert report["flag_rate"] is None
    assert report["flagged"] == []


def test_findings_never_name_individual_members():
    secret_names = ["Alvarez", "Brooks", "Saint-Clair"]
    attendance = [
        {"name": name, "present": index == 0} for index, name in enumerate(secret_names)
    ]
    findings = auditBoardMinutesQuorum(
        [meeting(attendance=attendance, quorum_threshold=3)]
    )
    serialized = json.dumps(
        {"findings": findings_to_dicts(findings), "report": audit_to_dict(findings)}
    )
    for name in secret_names:
        assert name not in serialized


# --- ordering, input handling and determinism ------------------------------


def test_findings_are_returned_in_input_order():
    meetings = [
        meeting(meeting_id="c"),
        meeting(meeting_id="a"),
        meeting(meeting_id="b"),
    ]
    findings = auditBoardMinutesQuorum(meetings)
    assert [finding.meeting_id for finding in findings] == ["c", "a", "b"]


def test_accepts_generator_and_does_not_mutate_input():
    meetings = [
        meeting(meeting_id="1"),
        meeting(meeting_id="2", attendance=roster(present=1, absent=4)),
    ]
    snapshot = copy.deepcopy(meetings)
    findings = auditBoardMinutesQuorum(item for item in meetings)
    assert len(findings) == 2
    assert meetings == snapshot


def test_repeated_audits_are_equal_and_deterministic():
    meetings = [
        meeting(meeting_id="1", quorum_threshold="two thirds"),
        meeting(meeting_id="2", attendance={"present": 2, "absent": 3}),
        {"meeting_id": "3", "status": "cancelled"},
    ]
    first = auditBoardMinutesQuorum(meetings)
    second = auditBoardMinutesQuorum(copy.deepcopy(meetings))
    assert first == second
    assert [finding.to_dict() for finding in first] == [
        finding.to_dict() for finding in second
    ]


def test_empty_input_returns_empty_list():
    assert auditBoardMinutesQuorum([]) == []
    assert auditBoardMinutesQuorum(iter(())) == []


# --- validation ------------------------------------------------------------


@pytest.mark.parametrize("meetings", [{"attendance": ["a"]}, "meetings", b"meetings"])
def test_rejects_non_iterable_or_text_input(meetings):
    with pytest.raises(TypeError):
        auditBoardMinutesQuorum(meetings)


def test_rejects_non_mapping_meeting():
    with pytest.raises(TypeError, match="meeting 0 must be a mapping"):
        auditBoardMinutesQuorum([["attendance"]])


def test_error_reports_meeting_index():
    with pytest.raises(ValueError, match="meeting 1"):
        auditBoardMinutesQuorum([meeting(), meeting(attendance=None)])


@pytest.mark.parametrize("value", [None, -1, "5", 5.0, True])
def test_rejects_invalid_attendance_values(value):
    with pytest.raises(Exception):
        auditBoardMinutesQuorum([meeting(attendance=value)])


@pytest.mark.parametrize("attendance", ["members", b"members"])
def test_rejects_string_roster(attendance):
    with pytest.raises(TypeError):
        auditBoardMinutesQuorum([meeting(attendance=attendance)])


def test_rejects_empty_roster():
    with pytest.raises(ValueError, match="at least one member"):
        auditBoardMinutesQuorum([meeting(attendance=[])])


def test_rejects_blank_member_name():
    with pytest.raises(ValueError, match="non-empty member name"):
        auditBoardMinutesQuorum([meeting(attendance=["Alvarez", "   "])])


@pytest.mark.parametrize("entry", [1, 2.5, None, ["A"]])
def test_rejects_malformed_roster_entry(entry):
    with pytest.raises(TypeError):
        auditBoardMinutesQuorum([meeting(attendance=[entry])])


def test_rejects_unrecognized_presence_flag():
    with pytest.raises(ValueError, match="recognized attendance value"):
        auditBoardMinutesQuorum(
            [meeting(attendance=[{"name": "A", "present": "maybe"}])]
        )


def test_rejects_non_boolean_non_string_presence_flag():
    with pytest.raises(ValueError, match="must be a boolean"):
        auditBoardMinutesQuorum(
            [meeting(attendance=[{"name": "A", "present": 2}])]
        )


def test_rejects_blank_mapping_name():
    with pytest.raises(ValueError, match="non-empty member name"):
        auditBoardMinutesQuorum([meeting(attendance=[{"name": "  "}])])


def test_rejects_attendance_mapping_without_present_count():
    with pytest.raises(ValueError, match="present count"):
        auditBoardMinutesQuorum([meeting(attendance={"absent": 2})])


def test_rejects_attendance_mapping_with_unknown_keys():
    with pytest.raises(ValueError, match="unrecognized keys"):
        auditBoardMinutesQuorum([meeting(attendance={"present": 2, "bogus": 1})])


def test_rejects_members_present_disagreeing_with_roster():
    with pytest.raises(ValueError, match="members_present"):
        auditBoardMinutesQuorum(
            [meeting(attendance=roster(present=5, absent=2), members_present=6)]
        )


def test_rejects_members_absent_disagreeing_with_roster():
    with pytest.raises(ValueError, match="members_absent"):
        auditBoardMinutesQuorum(
            [meeting(attendance=roster(present=5, absent=2), members_absent=1)]
        )


def test_rejects_members_present_disagreeing_with_head_count():
    with pytest.raises(ValueError, match="members_present"):
        auditBoardMinutesQuorum([meeting(attendance=3, members_present=2)])


@pytest.mark.parametrize("value", [0, -1, "9", 9.0, True])
def test_rejects_invalid_seats(value):
    with pytest.raises(Exception):
        auditBoardMinutesQuorum([meeting(seats=value)])


def test_rejects_roster_larger_than_seats():
    with pytest.raises(ValueError, match="smaller than"):
        auditBoardMinutesQuorum([meeting(attendance=roster(present=5, absent=0), seats=3)])


def test_rejects_present_count_larger_than_seats():
    with pytest.raises(ValueError, match="smaller than"):
        auditBoardMinutesQuorum([meeting(attendance=5, seats=3)])


def test_rejects_membership_total_smaller_than_roster():
    with pytest.raises(ValueError, match="smaller than"):
        auditBoardMinutesQuorum(
            [meeting(attendance=roster(present=5, absent=2), members_total=3)]
        )


@pytest.mark.parametrize("value", [0, -3, True, 4.0])
def test_rejects_invalid_fixed_threshold(value):
    with pytest.raises(Exception):
        auditBoardMinutesQuorum([meeting(quorum_threshold=value)])


def test_rejects_bool_threshold():
    with pytest.raises(TypeError, match="must be an int"):
        auditBoardMinutesQuorum([meeting(quorum_threshold=True)])


@pytest.mark.parametrize("value", [0.0, 1.0, 1.5, -0.5])
def test_rejects_invalid_float_share(value):
    with pytest.raises(ValueError):
        auditBoardMinutesQuorum([meeting(quorum_threshold=value)])


@pytest.mark.parametrize("value", ["lots of people", "zero", "3/2", "five thirds", ""])
def test_rejects_unrecognized_written_threshold(value):
    with pytest.raises(ValueError):
        auditBoardMinutesQuorum([meeting(quorum_threshold=value)])


@pytest.mark.parametrize("value", ["0/3", "0 of 5", "0 thirds", "0/0"])
def test_rejects_zero_numerator_fraction(value):
    with pytest.raises(ValueError, match="positive fraction"):
        auditBoardMinutesQuorum([meeting(quorum_threshold=value)])


def test_rejects_fraction_greater_than_one():
    with pytest.raises(ValueError, match="greater than one"):
        auditBoardMinutesQuorum([meeting(quorum_threshold="4/3")])


def test_mapping_threshold_requires_positive_denominator():
    with pytest.raises(ValueError, match="at least 1"):
        auditBoardMinutesQuorum(
            [meeting(quorum_threshold={"numerator": 1, "denominator": 0})]
        )


def test_rejects_malformed_threshold_mapping():
    with pytest.raises(ValueError, match="count"):
        auditBoardMinutesQuorum([meeting(quorum_threshold={"numerator": 1})])
    with pytest.raises(ValueError, match="at least 1"):
        auditBoardMinutesQuorum([meeting(quorum_threshold={"count": 0})])
    with pytest.raises(ValueError, match="greater than one"):
        auditBoardMinutesQuorum(
            [meeting(quorum_threshold={"numerator": 3, "denominator": 2})]
        )


@pytest.mark.parametrize("value", ["", "   "])
def test_rejects_blank_written_threshold(value):
    with pytest.raises(ValueError, match="must not be blank"):
        auditBoardMinutesQuorum([meeting(quorum_threshold=value)])


@pytest.mark.parametrize("value", ["0", "00"])
def test_rejects_zero_written_threshold(value):
    with pytest.raises(ValueError, match="at least 1"):
        auditBoardMinutesQuorum([meeting(quorum_threshold=value)])


def test_threshold_field_reference_must_be_positive_integer():
    with pytest.raises(ValueError, match="at least 1"):
        auditBoardMinutesQuorum(
            [meeting(quorum_basis=0, quorum_threshold="quorum_basis")]
        )
    # A field reference to a non-integer value is parsed as text instead.
    with pytest.raises(ValueError, match="recognized quorum threshold"):
        auditBoardMinutesQuorum([meeting(note="hello", quorum_threshold="note")])
    # A positive integer field is read as the threshold.
    (finding,) = auditBoardMinutesQuorum(
        [meeting(quorum_basis=2, quorum_threshold="quorum_basis")]
    )
    assert finding.quorum_threshold == 2
    assert finding.quorum_policy == "fixed"
    assert finding.declared_threshold == "quorum_basis"


def test_threshold_field_reference_ignores_threshold_aliases():
    # "quorum_required" naming itself is not a reference to another field.
    with pytest.raises(ValueError, match="recognized quorum threshold"):
        auditBoardMinutesQuorum([meeting(quorum_threshold="quorum_required")])


def test_threshold_field_reference_to_non_integer_field_falls_back_to_text():
    # "note" is a field of the meeting, but its value is text, so the
    # threshold is parsed as written instead of as a reference.
    with pytest.raises(ValueError, match="recognized quorum threshold"):
        auditBoardMinutesQuorum([meeting(note="three", quorum_threshold="note")])


def test_rejects_threshold_string_that_is_a_non_numeric_word():
    with pytest.raises(ValueError, match="recognized quorum threshold"):
        auditBoardMinutesQuorum([meeting(quorum_threshold="dozen")])


def test_rejects_bool_threshold_mapping_entries():
    with pytest.raises(TypeError):
        auditBoardMinutesQuorum([meeting(quorum_threshold={"count": True})])


def test_rejects_unsupported_threshold_type():
    with pytest.raises(TypeError, match="must be an int, a float, a string or a mapping"):
        auditBoardMinutesQuorum([meeting(quorum_threshold=[4])])


@pytest.mark.parametrize("value", ["", "  ", 3])
def test_rejects_invalid_body(value):
    with pytest.raises(Exception):
        auditBoardMinutesQuorum([meeting(body=value)])


@pytest.mark.parametrize("value", ["2026-13-40", "03/10/2026", "not-a-date", 20260310])
def test_rejects_invalid_meeting_date(value):
    with pytest.raises((TypeError, ValueError)):
        auditBoardMinutesQuorum([meeting(meeting_date=value)])


@pytest.mark.parametrize("value", ["postponed-by-other", "HELD?", 7])
def test_rejects_unknown_status(value):
    with pytest.raises((TypeError, ValueError)):
        auditBoardMinutesQuorum([{"meeting_id": "x", "status": value}])


def test_rejects_blank_status():
    with pytest.raises(ValueError, match="non-empty string"):
        auditBoardMinutesQuorum([{"meeting_id": "x", "status": "   "}])


@pytest.mark.parametrize("value", [True, 1.5, [], {}])
def test_rejects_invalid_meeting_id_type(value):
    with pytest.raises(TypeError, match="meeting_id"):
        auditBoardMinutesQuorum([meeting(meeting_id=value)])


def test_rejects_blank_meeting_id():
    with pytest.raises(ValueError, match="meeting_id"):
        auditBoardMinutesQuorum([meeting(meeting_id="   ")])


@pytest.mark.parametrize("field_name", ["minutes_url", "source_url"])
def test_rejects_non_string_url(field_name):
    with pytest.raises(TypeError):
        auditBoardMinutesQuorum([meeting(**{field_name: 123})])


def test_held_meeting_requires_attendance():
    with pytest.raises(ValueError, match="attendance"):
        auditBoardMinutesQuorum([{"meeting_id": "x"}])


def test_validation_happens_before_any_finding_is_returned():
    # A bad meeting anywhere in the input raises rather than yielding partial
    # results.
    meetings = [meeting(), meeting(quorum_threshold="not a threshold")]
    with pytest.raises(ValueError):
        auditBoardMinutesQuorum(meetings)
