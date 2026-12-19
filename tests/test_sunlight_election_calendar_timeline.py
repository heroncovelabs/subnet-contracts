import dataclasses

import pytest

from subnet_contracts.sunlight.election_calendar_timeline import (
    MILESTONE_KINDS,
    ElectionMilestone,
    build_election_timeline,
)

NYS_BOE = "https://elections.ny.gov/2026-political-calendar"
ORANGE_BOE = "https://www.orangecountygov.com/elections"


def _milestones():
    return [
        ElectionMilestone("general_election", "New York State", "2026-11-03", NYS_BOE),
        ElectionMilestone(
            "early_voting", "Orange County, NY", "2026-10-24", ORANGE_BOE, end_date_iso="2026-11-01"
        ),
        ElectionMilestone("voter_registration_deadline", "New York State", "2026-10-24", NYS_BOE),
        ElectionMilestone("absentee_ballot_request_deadline", "New York State", "2026-10-24", NYS_BOE),
        ElectionMilestone("primary_election", "New York State", "2026-06-23", NYS_BOE),
    ]


def test_orders_by_date_then_kind_and_counts_down():
    timeline = build_election_timeline(_milestones(), today_iso="2026-10-14")
    assert timeline["today"] == "2026-10-14"
    assert timeline["milestone_count"] == 5
    entries = timeline["milestones"]
    assert [e["kind"] for e in entries] == [
        "primary_election",
        "voter_registration_deadline",
        "absentee_ballot_request_deadline",
        "early_voting",
        "general_election",
    ]
    primary, registration, absentee, early, general = entries
    assert primary["status"] == "past"
    assert primary["days_until"] == -113
    assert primary["countdown"] == "113 days ago"
    assert registration == {
        "kind": "voter_registration_deadline",
        "label": "Voter registration deadline",
        "jurisdiction": "New York State",
        "date": "2026-10-24",
        "end_date": None,
        "source_url": NYS_BOE,
        "days_until": 10,
        "days_until_end": 10,
        "status": "upcoming",
        "countdown": "in 10 days",
    }
    assert absentee["label"] == "Absentee/mail ballot request deadline"
    assert early["countdown"] == "starts in 10 days"
    assert early["days_until_end"] == 18
    assert early["source_url"] == ORANGE_BOE
    assert general["days_until"] == 20
    assert timeline["next"] == registration


def test_early_voting_window_in_progress_and_ended():
    early = ElectionMilestone(
        "early_voting", "Orange County, NY", "2026-10-24", ORANGE_BOE, end_date_iso="2026-11-01"
    )
    during = build_election_timeline([early], today_iso="2026-10-31")["milestones"][0]
    assert during["status"] == "in_progress"
    assert during["days_until"] == -7
    assert during["countdown"] == "ends tomorrow"

    first_day = build_election_timeline([early], today_iso="2026-10-24")["milestones"][0]
    assert first_day["status"] == "in_progress"
    assert first_day["countdown"] == "ends in 8 days"

    last_day = build_election_timeline([early], today_iso="2026-11-01")["milestones"][0]
    assert last_day["status"] == "in_progress"
    assert last_day["countdown"] == "ends today"

    after = build_election_timeline([early], today_iso="2026-11-05")
    assert after["milestones"][0]["status"] == "past"
    assert after["milestones"][0]["countdown"] == "ended 4 days ago"
    assert after["next"] is None


def test_single_day_early_voting_window_is_today():
    early = ElectionMilestone(
        "early_voting", "Village of Tuxedo Park, NY", "2027-03-13", ORANGE_BOE, end_date_iso="2027-03-13"
    )
    entry = build_election_timeline([early], today_iso="2027-03-13")["milestones"][0]
    assert entry["status"] == "today"
    assert entry["countdown"] == "ends today"


@pytest.mark.parametrize(
    ("today", "status", "countdown"),
    [
        ("2027-03-16", "today", "today"),
        ("2027-03-15", "upcoming", "tomorrow"),
        ("2027-03-17", "past", "yesterday"),
        ("2026-03-16", "upcoming", "in 365 days"),
    ],
)
def test_single_day_countdowns(today, status, countdown):
    village = ElectionMilestone("village_election", "Village of Tuxedo Park, NY", "2027-03-16", ORANGE_BOE)
    entry = build_election_timeline([village], today_iso=today)["milestones"][0]
    assert entry["label"] == "Village election day"
    assert entry["status"] == status
    assert entry["countdown"] == countdown


def test_countdown_spans_leap_day():
    milestone = ElectionMilestone("primary_election", "New York State", "2028-03-01", NYS_BOE)
    entry = build_election_timeline([milestone], today_iso="2028-02-28")["milestones"][0]
    assert entry["days_until"] == 2


def test_empty_input_and_generator_input():
    assert build_election_timeline([], today_iso="2026-01-01") == {
        "today": "2026-01-01",
        "milestone_count": 0,
        "next": None,
        "milestones": [],
    }
    timeline = build_election_timeline((m for m in _milestones()), today_iso="2026-01-01")
    assert timeline["milestone_count"] == 5


def test_same_date_and_kind_sorts_by_jurisdiction():
    milestones = [
        ElectionMilestone("general_election", "Teton County, WY", "2026-11-03", "https://www.tetoncountywy.gov/elections"),
        ElectionMilestone("general_election", "Beaufort County, SC", "2026-11-03", "https://scvotes.gov"),
    ]
    entries = build_election_timeline(milestones, today_iso="2026-11-01")["milestones"]
    assert [e["jurisdiction"] for e in entries] == ["Beaufort County, SC", "Teton County, WY"]


def test_duplicates_collapse_and_conflicts_raise():
    general = ElectionMilestone("general_election", "New York State", "2026-11-03", NYS_BOE)
    twin = ElectionMilestone("general_election", "New York State", "2026-11-03", NYS_BOE)
    assert build_election_timeline([general, twin], today_iso="2026-11-01")["milestone_count"] == 1

    other_source = ElectionMilestone("general_election", "New York State", "2026-11-03", ORANGE_BOE)
    with pytest.raises(ValueError, match="conflicting"):
        build_election_timeline([general, other_source], today_iso="2026-11-01")


def test_output_is_deterministic_regardless_of_input_order():
    forward = build_election_timeline(_milestones(), today_iso="2026-10-14")
    backward = build_election_timeline(list(reversed(_milestones())), today_iso="2026-10-14")
    assert forward == backward


def test_milestone_normalizes_whitespace_and_is_frozen():
    milestone = ElectionMilestone("primary_election", "  New   York State ", " 2026-06-23 ", f" {NYS_BOE} ")
    assert milestone.jurisdiction == "New York State"
    assert milestone.date_iso == "2026-06-23"
    assert milestone.source_url == NYS_BOE
    with pytest.raises(dataclasses.FrozenInstanceError):
        milestone.kind = "general_election"


def test_every_kind_has_a_label():
    assert set(MILESTONE_KINDS) == {
        "voter_registration_deadline",
        "absentee_ballot_request_deadline",
        "early_voting",
        "primary_election",
        "general_election",
        "village_election",
    }


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"kind": "runoff"}, "kind"),
        ({"jurisdiction": "  "}, "jurisdiction"),
        ({"jurisdiction": None}, "jurisdiction"),
        ({"date_iso": "11/03/2026"}, "date_iso"),
        ({"date_iso": "2026-02-30"}, "date_iso"),
        ({"date_iso": "20261103"}, "date_iso"),
        ({"source_url": "http://elections.ny.gov"}, "source_url"),
        ({"source_url": "https://"}, "source_url"),
        ({"source_url": "elections.ny.gov"}, "source_url"),
        ({"end_date_iso": "2026-11-04"}, "end_date_iso"),
    ],
)
def test_invalid_milestones_raise(kwargs, message):
    fields = {
        "kind": "general_election",
        "jurisdiction": "New York State",
        "date_iso": "2026-11-03",
        "source_url": NYS_BOE,
    }
    fields.update(kwargs)
    with pytest.raises(ValueError, match=message):
        ElectionMilestone(**fields)


def test_early_voting_requires_ordered_end_date():
    with pytest.raises(ValueError, match="required"):
        ElectionMilestone("early_voting", "Orange County, NY", "2026-10-24", ORANGE_BOE)
    with pytest.raises(ValueError, match="before"):
        ElectionMilestone("early_voting", "Orange County, NY", "2026-10-24", ORANGE_BOE, end_date_iso="2026-10-23")


@pytest.mark.parametrize("today", ["", "2026-13-01", "2026-10-14T00:00:00", None])
def test_invalid_today_raises(today):
    with pytest.raises(ValueError, match="today_iso"):
        build_election_timeline(_milestones(), today_iso=today)


def test_rejects_non_milestone_items():
    with pytest.raises(ValueError, match="ElectionMilestone"):
        build_election_timeline([{"kind": "general_election"}], today_iso="2026-11-01")
    with pytest.raises(ValueError, match="milestones"):
        build_election_timeline("general_election", today_iso="2026-11-01")


def test_today_iso_is_keyword_only():
    with pytest.raises(TypeError):
        build_election_timeline([], "2026-11-01")
