"""Deterministic tests for Sunlight meeting change badges.

Fixtures describe public meeting postings only; no individual-level metrics
are produced.
"""
import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.meeting_change_badges import (
    badges_for_postings,
    compare_postings,
)


def _posting(posted_at, meeting_start="2026-03-10T18:00:00Z", location="City Hall", items=()):
    return {
        "posted_at": posted_at,
        "meeting_start": meeting_start,
        "location": location,
        "items": [{"item_id": item_id, "title": title} for item_id, title in items],
    }


BASE_ITEMS = (("1", "Call to order"), ("2", "Approve minutes"), ("3", "Budget hearing"))


def _kinds(badges):
    return [badge["kind"] for badge in badges]


def test_identical_postings_have_no_badges():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting("2026-03-02T12:00:00Z", items=BASE_ITEMS)
    assert compare_postings(previous, current) == []


def test_rescheduled_time_badge():
    previous = _posting("2026-03-01T12:00:00Z")
    current = _posting("2026-03-02T12:00:00Z", meeting_start="2026-03-11T19:30:00-05:00")
    assert compare_postings(previous, current) == [
        {
            "kind": "rescheduled_time",
            "previous": "2026-03-10T18:00:00Z",
            "current": "2026-03-12T00:30:00Z",
            "label": "Time changed: 2026-03-10T18:00:00Z -> 2026-03-12T00:30:00Z",
        }
    ]


def test_same_instant_in_different_offset_is_not_rescheduled():
    previous = _posting("2026-03-01T12:00:00Z")
    current = _posting("2026-03-02T12:00:00Z", meeting_start="2026-03-10T13:00:00-05:00")
    assert compare_postings(previous, current) == []


def test_rescheduled_location_badge():
    previous = _posting("2026-03-01T12:00:00Z")
    current = _posting("2026-03-02T12:00:00Z", location="Public Library, Room B")
    assert compare_postings(previous, current) == [
        {
            "kind": "rescheduled_location",
            "previous": "City Hall",
            "current": "Public Library, Room B",
            "label": "Location changed: City Hall -> Public Library, Room B",
        }
    ]


def test_location_whitespace_is_ignored_but_case_is_not():
    previous = _posting("2026-03-01T12:00:00Z", location="City  Hall ")
    assert compare_postings(previous, _posting("2026-03-02T12:00:00Z", location=" City Hall")) == []
    badges = compare_postings(previous, _posting("2026-03-02T12:00:00Z", location="CITY HALL"))
    assert _kinds(badges) == ["rescheduled_location"]


def test_location_added_or_removed_uses_not_stated():
    previous = _posting("2026-03-01T12:00:00Z", location=None)
    current = _posting("2026-03-02T12:00:00Z", location="City Hall")
    [badge] = compare_postings(previous, current)
    assert badge["previous"] is None
    assert badge["label"] == "Location changed: (not stated) -> City Hall"

    [badge] = compare_postings(current, _posting("2026-03-03T12:00:00Z", location="   "))
    assert badge["current"] is None
    assert badge["label"] == "Location changed: City Hall -> (not stated)"


def test_missing_location_key_matches_none():
    previous = _posting("2026-03-01T12:00:00Z", location=None)
    current = {"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z"}
    assert compare_postings(previous, current) == []


def test_late_added_item_reports_hours_before_meeting():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting(
        "2026-03-09T22:30:00Z", items=BASE_ITEMS + (("4", "Emergency  contract award"),)
    )
    assert compare_postings(previous, current) == [
        {
            "kind": "item_added",
            "item_id": "4",
            "title": "Emergency contract award",
            "posted_at": "2026-03-09T22:30:00Z",
            "hours_before_meeting": 19.5,
            "label": "Item added 19.50 hours before meeting: 4 Emergency contract award",
        }
    ]


def test_hours_before_meeting_is_rounded_and_negative_after_start():
    previous = _posting("2026-03-01T12:00:00Z")
    current = _posting("2026-03-10T17:39:59Z", items=(("A", None),))
    [badge] = compare_postings(previous, current)
    assert badge["hours_before_meeting"] == 0.33
    assert badge["label"] == "Item added 0.33 hours before meeting: A"

    after = _posting("2026-03-10T20:15:00Z", items=(("A", None), ("B", "Late")))
    [badge] = compare_postings(current, after)
    assert badge["hours_before_meeting"] == -2.25
    assert badge["label"] == "Item added -2.25 hours before meeting: B Late"


def test_hours_use_current_meeting_start_when_also_rescheduled():
    previous = _posting("2026-03-01T12:00:00Z")
    current = _posting(
        "2026-03-09T12:00:00Z", meeting_start="2026-03-12T12:00:00Z", items=(("1", "New"),)
    )
    badges = compare_postings(previous, current)
    assert _kinds(badges) == ["rescheduled_time", "item_added"]
    assert badges[1]["hours_before_meeting"] == 72.0


def test_removed_item_badge():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting("2026-03-02T12:00:00Z", items=BASE_ITEMS[:1] + BASE_ITEMS[2:])
    assert compare_postings(previous, current) == [
        {
            "kind": "item_removed",
            "item_id": "2",
            "title": "Approve minutes",
            "label": "Item removed: 2 Approve minutes",
        }
    ]


def test_retitled_or_reordered_items_are_not_badged():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting(
        "2026-03-02T12:00:00Z", items=(("3", "Budget public hearing"), ("1", "Call to order"), ("2", "x"))
    )
    assert compare_postings(previous, current) == []


def test_badge_order_is_time_location_added_removed():
    previous = _posting("2026-03-01T12:00:00Z", items=(("1", "a"), ("2", "b"), ("3", "c")))
    current = _posting(
        "2026-03-05T12:00:00Z",
        meeting_start="2026-03-11T18:00:00Z",
        location="Annex",
        items=(("5", "e"), ("2", "b"), ("4", "d")),
    )
    badges = compare_postings(previous, current)
    assert _kinds(badges) == [
        "rescheduled_time",
        "rescheduled_location",
        "item_added",
        "item_added",
        "item_removed",
        "item_removed",
    ]
    assert [badge.get("item_id") for badge in badges[2:]] == ["5", "4", "1", "3"]


def test_labels_contain_no_commentary_words():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting(
        "2026-03-10T17:00:00Z",
        meeting_start="2026-03-10T19:00:00Z",
        location="Annex",
        items=(("9", "Added"),),
    )
    labels = " ".join(badge["label"] for badge in compare_postings(previous, current)).lower()
    for word in ("suspicious", "violation", "illegal", "should", "secret", "!"):
        assert word not in labels


def test_datetime_inputs_and_item_id_whitespace():
    tz = timezone(timedelta(hours=2))
    previous = {
        "posted_at": datetime(2026, 3, 1, 14, 0, tzinfo=tz),
        "meeting_start": datetime(2026, 3, 10, 20, 0, tzinfo=tz),
        "items": [{"item_id": " 1 "}],
    }
    current = {
        "posted_at": "2026-03-01T12:00:00Z",
        "meeting_start": "2026-03-10T18:00:00Z",
        "items": [{"item_id": "1"}],
    }
    assert compare_postings(previous, current) == []


def test_inputs_are_not_mutated():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting("2026-03-02T12:00:00Z", location="Annex", items=BASE_ITEMS[:2])
    snapshot = copy.deepcopy((previous, current))
    compare_postings(previous, current)
    assert (previous, current) == snapshot


def test_results_are_deterministic():
    previous = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    current = _posting("2026-03-09T12:00:00Z", location="Annex", items=(("7", "New"),))
    assert compare_postings(previous, current) == compare_postings(previous, current)


@pytest.mark.parametrize(
    "posting, error",
    [
        ("not a mapping", TypeError),
        ({"meeting_start": "2026-03-10T18:00:00Z"}, ValueError),
        ({"posted_at": "2026-03-02T12:00:00Z"}, ValueError),
        ({"posted_at": "2026-03-02T12:00:00", "meeting_start": "2026-03-10T18:00:00Z"}, ValueError),
        ({"posted_at": "yesterday", "meeting_start": "2026-03-10T18:00:00Z"}, ValueError),
        ({"posted_at": 12, "meeting_start": "2026-03-10T18:00:00Z"}, TypeError),
        ({"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "location": 5}, TypeError),
        ({"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "items": "1"}, TypeError),
        ({"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "items": ["1"]}, TypeError),
        ({"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "items": [{"item_id": ""}]}, ValueError),
        ({"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "items": [{"item_id": 1}]}, ValueError),
        (
            {"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "items": [{"item_id": "1", "title": 3}]},
            TypeError,
        ),
        (
            {"posted_at": "2026-03-02T12:00:00Z", "meeting_start": "2026-03-10T18:00:00Z", "items": [{"item_id": "1"}, {"item_id": " 1"}]},
            ValueError,
        ),
    ],
)
def test_invalid_postings_are_rejected(posting, error):
    with pytest.raises(error):
        compare_postings(_posting("2026-03-01T12:00:00Z"), posting)


def test_current_posted_before_previous_is_rejected():
    with pytest.raises(ValueError, match="posted before"):
        compare_postings(_posting("2026-03-02T12:00:00Z"), _posting("2026-03-01T12:00:00Z"))


def test_same_posted_at_is_allowed():
    posting = _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS)
    assert compare_postings(posting, posting) == []


def test_badges_for_postings_compares_consecutive_pairs():
    postings = [
        _posting("2026-03-01T12:00:00Z", items=BASE_ITEMS),
        _posting("2026-03-05T12:00:00Z", items=BASE_ITEMS),
        _posting("2026-03-09T18:00:00Z", location="Annex", items=BASE_ITEMS + (("4", "Late"),)),
        _posting("2026-03-10T06:00:00Z", location="Annex", items=BASE_ITEMS[1:] + (("4", "Late"),)),
    ]
    results = badges_for_postings(iter(postings))
    assert [(r["from_index"], r["to_index"], r["posted_at"]) for r in results] == [
        (0, 1, "2026-03-05T12:00:00Z"),
        (1, 2, "2026-03-09T18:00:00Z"),
        (2, 3, "2026-03-10T06:00:00Z"),
    ]
    assert results[0]["badges"] == []
    assert _kinds(results[1]["badges"]) == ["rescheduled_location", "item_added"]
    assert results[1]["badges"][1]["hours_before_meeting"] == 24.0
    assert _kinds(results[2]["badges"]) == ["item_removed"]
    assert results[2]["badges"][0]["item_id"] == "1"


@pytest.mark.parametrize("postings", [[], [_posting("2026-03-01T12:00:00Z")]])
def test_badges_for_postings_needs_two_postings(postings):
    assert badges_for_postings(postings) == []


def test_badges_for_postings_rejects_bad_input():
    with pytest.raises(TypeError):
        badges_for_postings({"posted_at": "2026-03-01T12:00:00Z"})
    with pytest.raises(TypeError, match=r"postings\[1\]"):
        badges_for_postings([_posting("2026-03-01T12:00:00Z"), None])
    with pytest.raises(ValueError, match="posted before"):
        badges_for_postings([_posting("2026-03-02T12:00:00Z"), _posting("2026-03-01T12:00:00Z")])
