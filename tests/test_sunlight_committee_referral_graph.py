"""Deterministic tests for the Sunlight committee referral graph.

Fixtures are synthetic public committee actions; no individuals are named or scored.
"""
import json
from datetime import date

import pytest

from subnet_contracts.sunlight.committee_referral_graph import (
    DEFAULT_STALL_THRESHOLD_DAYS,
    BillReferralTimeline,
    ReferralEvent,
    build_referral_timeline,
)

AS_OF = "2026-06-30"


def event(bill_id, committee, action, when):
    return {"bill_id": bill_id, "committee": committee, "action": action, "date": when}


def single(events, **kwargs):
    (timeline,) = build_referral_timeline(events, as_of=kwargs.pop("as_of", AS_OF), **kwargs)
    return timeline


def test_sequential_path_measures_days_per_committee():
    timeline = single(
        [
            event("NY-S100", "NY Senate Health", "referred", "2026-01-05"),
            event("NY-S100", "NY Senate Health", "reported", "2026-01-25"),
            event("NY-S100", "NY Senate Finance", "referred", "2026-01-25"),
            event("NY-S100", "NY Senate Finance", "reported", "2026-02-24"),
        ]
    )
    assert isinstance(timeline, BillReferralTimeline)
    assert timeline.path == ("NY Senate Health", "NY Senate Finance")
    assert timeline.transitions == (("NY Senate Health", "NY Senate Finance"),)
    assert timeline.days_by_committee == {"NY Senate Health": 20, "NY Senate Finance": 30}
    assert [stay.exit_action for stay in timeline.stays] == ["reported", "reported"]
    assert timeline.open_committees == ()
    assert timeline.stalled is False
    assert timeline.re_referral_count == 1
    assert [stay.re_referral for stay in timeline.stays] == [False, True]


def test_single_reported_referral_is_not_flagged():
    timeline = single(
        [
            event("US-HR-1200", "US House Ways and Means", "referred", "2026-03-01"),
            event("US-HR-1200", "US House Ways and Means", "reported", "2026-03-11"),
        ]
    )
    assert timeline.days_by_committee == {"US House Ways and Means": 10}
    assert timeline.re_referred is False
    assert timeline.stalled is False
    assert timeline.transitions == ()


def test_open_stay_measured_to_as_of_and_flagged_stalled():
    timeline = single(
        [event("FL-H55", "FL House Judiciary", "referred", "2026-03-01")],
        as_of="2026-05-15",
    )
    (stay,) = timeline.stays
    assert stay.is_open and stay.end is None and stay.exit_action is None
    assert stay.days == 75
    assert timeline.open_committees == ("FL House Judiciary",)
    assert timeline.stalled_committees == ("FL House Judiciary",)
    assert timeline.stalled is True


def test_stall_threshold_is_inclusive_and_configurable():
    events = [event("WY-SF7", "WY Senate Revenue", "referred", "2026-06-20")]
    assert single(events, stall_threshold_days=10).stalled is True
    assert single(events, stall_threshold_days=11).stalled is False
    assert DEFAULT_STALL_THRESHOLD_DAYS == 60
    assert single(events).stalled is False


def test_closed_long_stay_is_not_stalled():
    timeline = single(
        [
            event("SC-H3000", "SC House Ways and Means", "referred", "2026-01-01"),
            event("SC-H3000", "SC House Ways and Means", "discharged", "2026-05-01"),
        ]
    )
    assert timeline.stays[0].days == 120
    assert timeline.stalled is False


def test_rereferred_closes_open_stays_and_counts():
    timeline = single(
        [
            event("US-S50", "US Senate Commerce", "referred", "2026-02-01"),
            event("US-S50", "US Senate Judiciary", "rereferred", "2026-02-15"),
        ]
    )
    first, second = timeline.stays
    assert (first.exit_action, first.end, first.days) == ("rereferred", date(2026, 2, 15), 14)
    assert second.is_open and second.re_referral is True
    assert timeline.re_referred is True
    assert timeline.path == ("US Senate Commerce", "US Senate Judiciary")


def test_return_to_released_committee_is_re_referral_and_days_summed():
    timeline = single(
        [
            event("NY-A200", "NY Assembly Codes", "referred", "2026-01-10"),
            event("NY-A200", "NY Assembly Codes", "reported", "2026-01-20"),
            event("NY-A200", "NY Assembly Codes", "rereferred", "2026-02-01"),
            event("NY-A200", "NY Assembly Codes", "reported", "2026-02-06"),
        ]
    )
    assert timeline.path == ("NY Assembly Codes", "NY Assembly Codes")
    assert timeline.days_by_committee == {"NY Assembly Codes": 15}
    assert timeline.re_referral_count == 1


def test_concurrent_referrals_on_first_day_are_not_re_referrals():
    timeline = single(
        [
            event("US-HR-9", "US House Energy and Commerce", "referred", "2026-04-01"),
            event("US-HR-9", "US House Judiciary", "referred", "2026-04-01"),
            event("US-HR-9", "US House Judiciary", "reported", "2026-04-21"),
        ],
        as_of="2026-04-30",
    )
    assert timeline.re_referral_count == 0
    assert timeline.open_committees == ("US House Energy and Commerce",)
    assert timeline.days_by_committee == {
        "US House Energy and Commerce": 29,
        "US House Judiciary": 20,
    }


def test_rereferred_releases_every_concurrent_committee():
    timeline = single(
        [
            event("US-HR-9", "US House Budget", "referred", "2026-04-01"),
            event("US-HR-9", "US House Rules", "referred", "2026-04-01"),
            event("US-HR-9", "US House Appropriations", "rereferred", "2026-04-11"),
        ],
        as_of="2026-04-11",
    )
    assert [stay.exit_action for stay in timeline.stays] == ["rereferred", "rereferred", None]
    assert timeline.stays[2].days == 0


def test_multiple_bills_sorted_and_events_ordered_by_date():
    timelines = build_referral_timeline(
        [
            event("B-2", "Senate Finance", "reported", "2026-03-10"),
            event("A-1", "House Rules", "referred", "2026-01-01"),
            event("B-2", "Senate Finance", "referred", "2026-03-01"),
        ],
        as_of=date(2026, 3, 31),
    )
    assert [timeline.bill_id for timeline in timelines] == ["A-1", "B-2"]
    assert timelines[1].days_by_committee == {"Senate Finance": 9}
    assert timelines[0].days_by_committee == {"House Rules": 89}


def test_same_day_events_keep_input_order():
    timeline = single(
        [
            event("X-1", "House Rules", "referred", "2026-02-02"),
            event("X-1", "House Rules", "reported", "2026-02-02"),
        ]
    )
    assert timeline.stays[0].days == 0
    assert timeline.open_committees == ()


def test_accepts_dataclass_events_and_empty_input():
    timeline = single(
        [ReferralEvent("X-2", "House Rules", "referred", date(2026, 6, 1))]
    )
    assert timeline.days_by_committee == {"House Rules": 29}
    assert build_referral_timeline([], as_of=AS_OF) == ()


def test_to_dict_is_json_compatible_and_deterministic():
    events = [
        event("NY-S100", "NY Senate Health", "referred", "2026-01-05"),
        event("NY-S100", "NY Senate Finance", "rereferred", "2026-01-25"),
    ]
    first = [timeline.to_dict() for timeline in build_referral_timeline(events, as_of=AS_OF)]
    second = [timeline.to_dict() for timeline in build_referral_timeline(events, as_of=AS_OF)]
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    payload = first[0]
    assert payload["stays"][0] == {
        "committee": "NY Senate Health",
        "start": "2026-01-05",
        "end": "2026-01-25",
        "exit_action": "rereferred",
        "days": 20,
        "open": False,
        "re_referral": False,
    }
    assert payload["transitions"] == [["NY Senate Health", "NY Senate Finance"]]
    assert payload["stalled"] is True
    assert payload["re_referred"] is True


@pytest.mark.parametrize(
    "events, message",
    [
        ([event("X", "C", "reported", "2026-01-01")], "first recorded action"),
        (
            [
                event("X", "C", "referred", "2026-01-01"),
                event("X", "D", "reported", "2026-01-02"),
            ],
            "without an open referral",
        ),
        (
            [
                event("X", "C", "referred", "2026-01-01"),
                event("X", "C", "referred", "2026-01-02"),
            ],
            "already held",
        ),
        ([event("X", "C", "vetoed", "2026-01-01")], "must be one of"),
        ([event("X", " ", "referred", "2026-01-01")], "must not be blank"),
        ([event("X", "C", "referred", "01/02/2026")], "YYYY-MM-DD"),
        ([event("X", "C", "referred", "2026-07-01")], "after as_of"),
        ([{"bill_id": "X", "committee": "C"}], "missing action, date"),
    ],
)
def test_invalid_events_raise_value_error(events, message):
    with pytest.raises(ValueError, match=message):
        build_referral_timeline(events, as_of=AS_OF)


def test_invalid_arguments_raise():
    with pytest.raises(TypeError):
        build_referral_timeline({"bill_id": "X"}, as_of=AS_OF)
    with pytest.raises(TypeError):
        build_referral_timeline(["not an event"], as_of=AS_OF)
    with pytest.raises(TypeError):
        build_referral_timeline([], as_of=20260101)
    with pytest.raises(TypeError):
        build_referral_timeline([], as_of=AS_OF, stall_threshold_days=True)
    with pytest.raises(ValueError):
        build_referral_timeline([], as_of=AS_OF, stall_threshold_days=0)
