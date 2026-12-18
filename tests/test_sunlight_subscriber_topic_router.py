"""Deterministic tests for the Sunlight subscriber topic router."""

import copy
import itertools
from datetime import date, datetime, timezone

import pytest

from subnet_contracts.sunlight.subscriber_topic_router import route_digests

DAY = "2026-05-20"


def diff(diff_id, **extra):
    record = {
        "diff_id": diff_id,
        "record_id": f"rec-{diff_id}",
        "jurisdiction_id": "us-ca-sf",
        "change_type": "amended",
        "published_on": DAY,
        "topics": ["Zoning", "housing"],
        "title": "Zoning ordinance amended",
        "url": f"https://example.org/{diff_id}",
        "verified": True,
    }
    record.update(extra)
    return record


def subscriber(subscriber_id, **extra):
    record = {
        "subscriber_id": subscriber_id,
        "channel": "email",
        "jurisdiction_ids": ["us-ca-sf"],
        "topics": ["zoning"],
    }
    record.update(extra)
    return record


def item_ids(digest):
    return [item["diff_id"] for item in digest["items"]]


def test_happy_path_builds_one_digest_with_matched_topics():
    digests = route_digests([diff("d1")], [subscriber("alice")], digest_date=DAY)

    assert len(digests) == 1
    digest = digests[0]
    assert digest["subscriber_id"] == "alice"
    assert digest["channel"] == "email"
    assert digest["digest_date"] == DAY
    assert len(digest["digest_id"]) == 64
    assert digest["items"] == [
        {
            "diff_id": "d1",
            "record_id": "rec-d1",
            "jurisdiction_id": "us-ca-sf",
            "change_type": "amended",
            "title": "Zoning ordinance amended",
            "url": "https://example.org/d1",
            "matched_topics": ["zoning"],
        }
    ]


def test_rss_channel_and_empty_topics_receive_every_topic():
    digests = route_digests(
        [diff("d1")], [subscriber("feed", channel="RSS", topics=[])], digest_date=DAY
    )

    assert digests[0]["channel"] == "rss"
    assert digests[0]["items"][0]["matched_topics"] == ["housing", "zoning"]


def test_topics_are_normalized_for_case_and_whitespace():
    diffs = [diff("d1", topics=["  Public   Safety "])]
    subs = [subscriber("alice", topics=["public safety"])]

    digests = route_digests(diffs, subs, digest_date=DAY)

    assert digests[0]["items"][0]["matched_topics"] == ["public safety"]


def test_other_jurisdiction_is_noise():
    diffs = [diff("d1", jurisdiction_id="us-ca-oak")]

    assert route_digests(diffs, [subscriber("alice")], digest_date=DAY) == []


def test_resident_with_multiple_jurisdictions_gets_both():
    diffs = [diff("d1"), diff("d2", jurisdiction_id="us-ca")]
    subs = [subscriber("alice", jurisdiction_ids=["us-ca-sf", "us-ca"])]

    digests = route_digests(diffs, subs, digest_date=DAY)

    assert item_ids(digests[0]) == ["d2", "d1"]


def test_unrelated_topic_is_noise():
    diffs = [diff("d1", topics=["budget"])]

    assert route_digests(diffs, [subscriber("alice")], digest_date=DAY) == []


def test_muted_topic_suppresses_diff_even_if_other_topic_matches():
    subs = [subscriber("alice", muted_topics=["HOUSING"])]

    assert route_digests([diff("d1")], subs, digest_date=DAY) == []


def test_unverified_diffs_are_ignored():
    diffs = [diff("d1", verified=False), diff("d2", verified="true"), diff("d3", verified=None)]

    assert route_digests(diffs, [subscriber("alice")], digest_date=DAY) == []


def test_diffs_from_other_days_or_bad_dates_are_ignored():
    diffs = [
        diff("d1", published_on="2026-05-19"),
        diff("d2", published_on="not-a-date"),
        diff("d3", published_on=None),
        diff("d4"),
    ]

    digests = route_digests(diffs, [subscriber("alice")], digest_date=DAY)

    assert item_ids(digests[0]) == ["d4"]


def test_digest_date_accepts_date_and_datetime_objects():
    diffs = [diff("d1", published_on=date(2026, 5, 20))]
    subs = [subscriber("alice")]

    by_date = route_digests(diffs, subs, digest_date=date(2026, 5, 20))
    by_datetime = route_digests(
        diffs, subs, digest_date=datetime(2026, 5, 20, 8, tzinfo=timezone.utc)
    )

    assert by_date == by_datetime == route_digests(diffs, subs, digest_date=DAY)


def test_already_sent_pairs_are_skipped_per_subscriber():
    diffs = [diff("d1"), diff("d2")]
    subs = [subscriber("alice"), subscriber("bob")]

    digests = route_digests(diffs, subs, digest_date=DAY, already_sent=[("alice", "d1")])

    assert [(d["subscriber_id"], item_ids(d)) for d in digests] == [
        ("alice", ["d2"]),
        ("bob", ["d1", "d2"]),
    ]


def test_subscriber_with_everything_already_sent_gets_no_digest():
    digests = route_digests(
        [diff("d1")], [subscriber("alice")], digest_date=DAY, already_sent=[("alice", "d1")]
    )

    assert digests == []


def test_inactive_subscriber_gets_nothing():
    subs = [subscriber("alice", active=False)]

    assert route_digests([diff("d1")], subs, digest_date=DAY) == []


def test_duplicate_diff_ids_collapse_to_one_item():
    diffs = [diff("d1", title="B"), diff("d1", title="A")]

    digests = route_digests(diffs, [subscriber("alice")], digest_date=DAY)

    assert item_ids(digests[0]) == ["d1"]
    assert digests[0]["items"][0]["title"] == "A"


def test_items_and_digests_are_sorted():
    diffs = [
        diff("d3", record_id="r2"),
        diff("d1", record_id="r2"),
        diff("d2", record_id="r1"),
        diff("d0", jurisdiction_id="us-ca", record_id="r9"),
    ]
    subs = [
        subscriber("zed", jurisdiction_ids=["us-ca-sf", "us-ca"]),
        subscriber("amy", jurisdiction_ids=["us-ca-sf", "us-ca"]),
    ]

    digests = route_digests(diffs, subs, digest_date=DAY)

    assert [d["subscriber_id"] for d in digests] == ["amy", "zed"]
    assert item_ids(digests[0]) == ["d0", "d2", "d1", "d3"]


def test_output_is_independent_of_input_order():
    diffs = [diff("d1"), diff("d2", title="Other"), diff("d1", title="Alt"), diff("d3")]
    subs = [subscriber("alice"), subscriber("bob", channel="rss")]
    expected = route_digests(diffs, subs, digest_date=DAY)

    for diff_order in itertools.permutations(diffs):
        for sub_order in itertools.permutations(subs):
            assert route_digests(list(diff_order), list(sub_order), digest_date=DAY) == expected


def test_digest_id_depends_on_subscriber_date_and_items():
    subs = [subscriber("alice"), subscriber("bob")]
    first = route_digests([diff("d1")], subs, digest_date=DAY)
    second = route_digests([diff("d1"), diff("d2")], subs, digest_date=DAY)
    next_day = route_digests(
        [diff("d1", published_on="2026-05-21")], subs, digest_date="2026-05-21"
    )

    ids = {d["digest_id"] for d in first + second + next_day}
    assert len(ids) == 6
    assert first == route_digests([diff("d1")], subs, digest_date=DAY)


def test_inputs_are_not_mutated():
    diffs = [diff("d1"), diff("d1", title="dup")]
    subs = [subscriber("alice")]
    before = copy.deepcopy((diffs, subs))

    route_digests(diffs, subs, digest_date=DAY)

    assert (diffs, subs) == before


def test_empty_inputs_return_no_digests():
    assert route_digests([], [], digest_date=DAY) == []
    assert route_digests([diff("d1")], [], digest_date=DAY) == []
    assert route_digests([], [subscriber("alice")], digest_date=DAY) == []


@pytest.mark.parametrize("bad", ["", "2026-13-01", None, 20260520])
def test_invalid_digest_date_raises(bad):
    with pytest.raises(ValueError, match="digest_date"):
        route_digests([], [], digest_date=bad)


@pytest.mark.parametrize("record", [{"record_id": "r"}, {"diff_id": ""}, "d1"])
def test_diff_without_id_raises(record):
    with pytest.raises(ValueError, match="diff_id"):
        route_digests([record], [], digest_date=DAY)


def test_unknown_change_type_raises():
    with pytest.raises(ValueError, match="change_type"):
        route_digests([diff("d1", change_type="renamed")], [], digest_date=DAY)


def test_change_type_is_normalized():
    digests = route_digests([diff("d1", change_type=" Added ")], [subscriber("a")], digest_date=DAY)

    assert digests[0]["items"][0]["change_type"] == "added"


@pytest.mark.parametrize(
    "sub, message",
    [
        ({"channel": "email", "jurisdiction_ids": ["x"]}, "subscriber_id"),
        (subscriber("a", channel="sms"), "channel"),
        (subscriber("a", jurisdiction_ids=[]), "jurisdiction_id"),
        (subscriber("a", jurisdiction_ids=None), "jurisdiction_id"),
        (subscriber("a", active="yes"), "active"),
        (["not", "a", "mapping"], "mapping"),
    ],
)
def test_malformed_subscriber_raises(sub, message):
    with pytest.raises(ValueError, match=message):
        route_digests([], [sub], digest_date=DAY)


def test_duplicate_subscriber_raises():
    with pytest.raises(ValueError, match="duplicate subscriber_id"):
        route_digests([], [subscriber("a"), subscriber("a")], digest_date=DAY)
