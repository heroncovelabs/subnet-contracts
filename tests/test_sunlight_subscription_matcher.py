"""Deterministic tests for the Sunlight subscription matcher."""

import copy
import itertools
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.subscription_matcher import match_subscriptions

NOW = datetime(2026, 5, 20, 12, 0, 0, tzinfo=timezone.utc)
EMPTY = {"deliver": [], "deferred": []}


def event(event_id, **extra):
    record = {
        "event_id": event_id,
        "jurisdiction_id": "us-ca-sf",
        "tier": "municipal",
        "title": "Zoning ordinance amendment published",
        "summary": "Section 4 setback rules revised",
        "topics": ["zoning", "housing"],
        "verified": True,
    }
    record.update(extra)
    return record


def deadline(deadline_id, hours_ahead, **extra):
    record = {
        "deadline_id": deadline_id,
        "jurisdiction_id": "us-ca-sf",
        "tier": "municipal",
        "title": "Public comment period closes",
        "topics": ["budget"],
        "due_at": (NOW + timedelta(hours=hours_ahead)).isoformat(),
    }
    record.update(extra)
    return record


def sub(subscription_id="s1", **extra):
    record = {"subscription_id": subscription_id}
    record.update(extra)
    return record


def match(events=(), deadlines=(), subscriptions=(), now_utc=NOW):
    return match_subscriptions(events, deadlines, subscriptions, now_utc=now_utc)


def ids(alerts):
    return [(a["subscription_id"], a["kind"], a["source_id"]) for a in alerts]


# --- basic matching ---------------------------------------------------------


def test_empty_inputs():
    assert match() == EMPTY
    assert match([event("e1")], [deadline("d1", 1)], []) == EMPTY


def test_unfiltered_subscription_matches_verified_event_and_deadline():
    result = match([event("e1")], [deadline("d1", 5)], [sub()])
    assert result["deferred"] == []
    assert ids(result["deliver"]) == [("s1", "deadline", "d1"), ("s1", "event", "e1")]
    alert = result["deliver"][1]
    assert alert["jurisdiction_id"] == "us-ca-sf"
    assert alert["tier"] == "municipal"
    assert alert["matched_keywords"] == []
    assert alert["deliver_at"] == "2026-05-20T12:00:00Z"
    assert len(alert["dedup_key"]) == 64


def test_unverified_events_are_ignored():
    events = [event("e1", verified=False), event("e2", verified="true"), event("e3")]
    del events[2]["verified"]
    assert match(events, [], [sub()]) == EMPTY


def test_jurisdiction_filter():
    events = [event("e1"), event("e2", jurisdiction_id="us-ny-nyc")]
    result = match(events, [], [sub(jurisdiction_ids=["us-ny-nyc"])])
    assert ids(result["deliver"]) == [("s1", "event", "e2")]


def test_jurisdiction_filter_accepts_single_string():
    events = [event("e1"), event("e2", jurisdiction_id="us-ny-nyc")]
    result = match(events, [], [sub(jurisdiction_ids="us-ca-sf")])
    assert ids(result["deliver"]) == [("s1", "event", "e1")]


def test_tier_filter_is_case_insensitive():
    events = [event("e1", tier="State"), event("e2", tier="county")]
    result = match(events, [], [sub(tiers=["STATE "])])
    assert ids(result["deliver"]) == [("s1", "event", "e1")]
    assert result["deliver"][0]["tier"] == "state"


def test_keyword_matches_whole_words_across_fields():
    events = [
        event("title", title="Transit fare schedule", summary="", topics=[]),
        event("summary", title="Notice", summary="New TRANSIT routes", topics=[]),
        event("topic", title="Notice", summary="", topics=["transit"]),
        event("partial", title="Transitional housing rules", summary="", topics=[]),
    ]
    result = match(events, [], [sub(keywords=["transit"])])
    assert ids(result["deliver"]) == [
        ("s1", "event", "summary"),
        ("s1", "event", "title"),
        ("s1", "event", "topic"),
    ]


def test_keyword_phrases_and_sorted_matched_keywords():
    record = event("e1", title="Water rate increase", summary="Zoning variance", topics=[])
    result = match([record], [], [sub(keywords=["zoning", "Water-Rate", "parks"])])
    assert result["deliver"][0]["matched_keywords"] == ["water rate", "zoning"]


def test_keyword_phrase_does_not_span_fields():
    record = event("e1", title="Annual water", summary="rate review", topics=[])
    assert match([record], [], [sub(keywords=["water rate"])]) == EMPTY


def test_no_keyword_match_excludes_record():
    assert match([event("e1")], [], [sub(keywords=["election"])]) == EMPTY


def test_blank_keywords_mean_any():
    result = match([event("e1")], [], [sub(keywords=["", "  --  "])])
    assert ids(result["deliver"]) == [("s1", "event", "e1")]


def test_all_filters_combined():
    events = [
        event("hit"),
        event("wrong-tier", tier="state"),
        event("wrong-place", jurisdiction_id="us-tx-aus"),
        event("wrong-topic", title="Library hours", summary="", topics=[]),
    ]
    subscription = sub(jurisdiction_ids=["us-ca-sf"], tiers=["municipal"], keywords=["zoning"])
    assert ids(match(events, [], [subscription])["deliver"]) == [("s1", "event", "hit")]


# --- deadline windows -------------------------------------------------------


def test_deadline_window_default_is_72_hours():
    deadlines = [deadline("in", 72), deadline("out", 72.5)]
    assert ids(match([], deadlines, [sub()])["deliver"]) == [("s1", "deadline", "in")]


def test_custom_deadline_window_and_past_deadlines():
    deadlines = [deadline("past", -1), deadline("now", 0), deadline("soon", 6), deadline("later", 7)]
    result = match([], deadlines, [sub(deadline_window_hours=6)])
    assert ids(result["deliver"]) == [("s1", "deadline", "now"), ("s1", "deadline", "soon")]


def test_zero_window_only_matches_deadline_due_now():
    deadlines = [deadline("now", 0), deadline("soon", 0.01)]
    result = match([], deadlines, [sub(deadline_window_hours=0)])
    assert ids(result["deliver"]) == [("s1", "deadline", "now")]


def test_deadline_due_at_formats():
    deadlines = [
        deadline("z", 0, due_at="2026-05-20T13:00:00Z"),
        deadline("naive", 0, due_at="2026-05-20T14:00:00"),
        deadline("offset", 0, due_at="2026-05-20T08:00:00-07:00"),
        deadline("dt", 0, due_at=NOW + timedelta(hours=2)),
        deadline("bad", 0, due_at="next tuesday"),
        deadline("missing", 0, due_at=None),
    ]
    result = match([], deadlines, [sub()])
    assert ids(result["deliver"]) == [
        ("s1", "deadline", "dt"),
        ("s1", "deadline", "naive"),
        ("s1", "deadline", "offset"),
        ("s1", "deadline", "z"),
    ]


def test_deadline_window_does_not_apply_to_events():
    result = match([event("e1")], [], [sub(deadline_window_hours=0)])
    assert ids(result["deliver"]) == [("s1", "event", "e1")]


# --- deduplication ----------------------------------------------------------


def test_duplicate_event_ids_collapse_deterministically():
    first = event("e1", summary="Revision A")
    second = event("e1", summary="Revision B")
    a = match([first, second], [], [sub()])
    b = match([second, first], [], [sub()])
    assert a == b
    assert ids(a["deliver"]) == [("s1", "event", "e1")]


def test_duplicate_deadline_ids_collapse():
    result = match([], [deadline("d1", 1), deadline("d1", 1)], [sub()])
    assert ids(result["deliver"]) == [("s1", "deadline", "d1")]


def test_dedup_key_is_stable_and_distinct():
    events = [event("e1"), event("e2")]
    subs = [sub("s1"), sub("s2")]
    first = match(events, [], subs)["deliver"]
    second = match(events, [], subs)["deliver"]
    assert [a["dedup_key"] for a in first] == [a["dedup_key"] for a in second]
    assert len({a["dedup_key"] for a in first}) == 4


def test_event_and_deadline_with_same_id_are_distinct_alerts():
    result = match([event("x")], [deadline("x", 1)], [sub()])
    keys = {a["dedup_key"] for a in result["deliver"]}
    assert len(keys) == 2


def test_duplicate_subscription_id_raises():
    with pytest.raises(ValueError, match="duplicate subscription_id"):
        match([event("e1")], [], [sub("s1"), sub("s1")])


# --- quiet hours ------------------------------------------------------------


def test_quiet_hours_defer_to_window_end():
    quiet = {"start_hour": 11, "end_hour": 14}
    result = match([event("e1")], [], [sub(quiet_hours=quiet)])
    assert result["deliver"] == []
    assert ids(result["deferred"]) == [("s1", "event", "e1")]
    assert result["deferred"][0]["deliver_at"] == "2026-05-20T14:00:00Z"


def test_quiet_hours_wrapping_midnight_defers_to_next_day():
    late = NOW.replace(hour=23, minute=30)
    quiet = {"start_hour": 22, "end_hour": 7}
    result = match([event("e1")], [], [sub(quiet_hours=quiet)], now_utc=late)
    assert result["deferred"][0]["deliver_at"] == "2026-05-21T07:00:00Z"


def test_quiet_hours_wrapping_early_morning():
    early = NOW.replace(hour=3)
    quiet = {"start_hour": 22, "end_hour": 7}
    result = match([event("e1")], [], [sub(quiet_hours=quiet)], now_utc=early)
    assert result["deferred"][0]["deliver_at"] == "2026-05-20T07:00:00Z"


def test_outside_quiet_hours_delivers_now():
    for quiet in ({"start_hour": 22, "end_hour": 7}, {"start_hour": 13, "end_hour": 15}):
        result = match([event("e1")], [], [sub(quiet_hours=quiet)])
        assert ids(result["deliver"]) == [("s1", "event", "e1")]


def test_quiet_window_end_hour_is_exclusive():
    at_end = NOW.replace(hour=7)
    quiet = {"start_hour": 22, "end_hour": 7}
    result = match([event("e1")], [], [sub(quiet_hours=quiet)], now_utc=at_end)
    assert result["deferred"] == []


def test_equal_quiet_hours_disable_quiet_window():
    result = match([event("e1")], [], [sub(quiet_hours={"start_hour": 12, "end_hour": 12})])
    assert ids(result["deliver"]) == [("s1", "event", "e1")]


def test_deadline_due_before_quiet_end_is_delivered_now():
    quiet = {"start_hour": 11, "end_hour": 16}
    deadlines = [deadline("urgent", 2), deadline("at-end", 4), deadline("relaxed", 5)]
    result = match([], deadlines, [sub(quiet_hours=quiet)])
    assert ids(result["deliver"]) == [("s1", "deadline", "urgent")]
    assert ids(result["deferred"]) == [("s1", "deadline", "at-end"), ("s1", "deadline", "relaxed")]
    assert result["deferred"][0]["deliver_at"] == "2026-05-20T16:00:00Z"


def test_quiet_hours_are_per_subscription():
    subs = [sub("quiet", quiet_hours={"start_hour": 0, "end_hour": 23}), sub("open")]
    result = match([event("e1")], [], subs)
    assert ids(result["deliver"]) == [("open", "event", "e1")]
    assert ids(result["deferred"]) == [("quiet", "event", "e1")]


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("now_utc", [None, "not a time", 1747742400])
def test_invalid_now_raises(now_utc):
    with pytest.raises(ValueError, match="now_utc"):
        match([event("e1")], [], [sub()], now_utc=now_utc)


def test_now_accepts_iso_string_and_naive_datetime():
    expected = match([event("e1")], [], [sub()])
    assert match([event("e1")], [], [sub()], now_utc="2026-05-20T12:00:00Z") == expected
    assert match([event("e1")], [], [sub()], now_utc=NOW.replace(tzinfo=None)) == expected


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"subscription_id": ""},
        sub(deadline_window_hours=-1),
        sub(deadline_window_hours=True),
        sub(deadline_window_hours="24"),
        sub(deadline_window_hours=float("nan")),
        sub(quiet_hours="22-07"),
        sub(quiet_hours={"start_hour": 24, "end_hour": 7}),
        sub(quiet_hours={"start_hour": 22}),
        sub(quiet_hours={"start_hour": True, "end_hour": 7}),
        "s1",
    ],
)
def test_invalid_subscription_raises(bad):
    with pytest.raises(ValueError):
        match([], [], [bad])


@pytest.mark.parametrize("bad", [{"title": "No id"}, {"event_id": ""}, "e1"])
def test_event_without_id_raises(bad):
    with pytest.raises(ValueError, match="event_id"):
        match([bad], [], [sub()])


def test_deadline_without_id_raises():
    with pytest.raises(ValueError, match="deadline_id"):
        match([], [{"due_at": "2026-05-20T13:00:00Z"}], [sub()])


# --- determinism ------------------------------------------------------------


def test_inputs_are_not_mutated():
    events = [event("e1"), event("e1", summary="Other")]
    deadlines = [deadline("d1", 1)]
    subs = [sub(keywords=["zoning", "budget"], quiet_hours={"start_hour": 11, "end_hour": 13})]
    snapshot = copy.deepcopy((events, deadlines, subs))
    match(events, deadlines, subs)
    assert (events, deadlines, subs) == snapshot


def test_result_is_independent_of_input_order():
    events = [event("e1"), event("e2", tier="state"), event("e3", title="Budget hearing")]
    deadlines = [deadline("d1", 1), deadline("d2", 30, tier="state")]
    subs = [sub("a", tiers=["state"]), sub("b", keywords=["budget"]), sub("c")]
    expected = match(events, deadlines, subs)
    for perm_e, perm_d, perm_s in zip(
        itertools.permutations(events), itertools.cycle([deadlines, deadlines[::-1]]), itertools.permutations(subs)
    ):
        assert match(list(perm_e), list(perm_d), list(perm_s)) == expected


def test_accepts_generators():
    result = match((e for e in [event("e1")]), iter([]), (s for s in [sub()]))
    assert ids(result["deliver"]) == [("s1", "event", "e1")]
