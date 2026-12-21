"""Deterministic tests for the Sunlight matter timeline builder.

Fixtures are synthetic public records; no individuals are named or scored.
"""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.matter_timeline_builder import (
    EVENT_KINDS,
    MatterTimeline,
    SourceCitation,
    VoteTally,
    build_matter_timelines,
)

EST = timezone(timedelta(hours=-5), "EST")
BASE_URL = "https://city.example.gov/records"


def source(name, page=None):
    return {"title": f"Record {name}", "url": f"{BASE_URL}/{name}.pdf", "page": page}


def record(matter_id, kind, occurred_at, description, sources=None, vote=None):
    entry = {
        "matter_id": matter_id,
        "kind": kind,
        "occurred_at": occurred_at,
        "description": description,
        "sources": sources if sources is not None else [source(description[:8])],
    }
    if vote is not None:
        entry["vote"] = vote
    return entry


def fixture_records():
    return [
        record(
            "ORD-2026-014",
            "vote",
            "2026-03-03T19:30:00-05:00",
            "Adopted on second reading",
            [source("minutes-0303", 4)],
            {"yes": 5, "no": 2, "result": "passed"},
        ),
        record(
            "ORD-2026-014",
            "action",
            "2026-02-10T14:00:00Z",
            "Introduced and referred to committee",
            [source("agenda-0210")],
        ),
        record(
            "RES-2026-002",
            "hearing",
            "2026-02-20",
            "Public hearing on fee schedule",
            [source("notice-0220")],
        ),
        record(
            "ORD-2026-014",
            "amendment",
            "2026-02-24T18:00:00",
            "Amendment 1 adopted in committee",
            [source("committee-0224", 2)],
        ),
        record(
            "ORD-2026-014",
            "hearing",
            "2026-02-24T18:00:00",
            "Committee hearing",
            [source("committee-0224", 1)],
        ),
    ]


def test_groups_by_matter_and_sorts_chronologically():
    timelines = build_matter_timelines(fixture_records(), EST)
    assert [t.matter_id for t in timelines] == ["ORD-2026-014", "RES-2026-002"]
    ordinance = timelines[0]
    assert isinstance(ordinance, MatterTimeline)
    assert [e.kind for e in ordinance.events] == [
        "action",
        "amendment",
        "hearing",
        "vote",
    ]
    assert ordinance.counts == {"action": 1, "amendment": 1, "hearing": 1, "vote": 1}
    assert ordinance.local_timezone == "EST"


def test_same_instant_orders_by_kind_then_input_order():
    records = [
        record("M-1", "vote", "2026-01-05T12:00:00Z", "Vote B", vote={"yes": 1, "no": 0}),
        record("M-1", "action", "2026-01-05T12:00:00Z", "Action 2"),
        record("M-1", "action", "2026-01-05T12:00:00Z", "Action 1"),
        record("M-1", "vote", "2026-01-05T12:00:00Z", "Vote A", vote={"yes": 0, "no": 1}),
    ]
    (timeline,) = build_matter_timelines(records)
    assert [e.description for e in timeline.events] == [
        "Action 2",
        "Action 1",
        "Vote B",
        "Vote A",
    ]


def test_utc_and_local_dates_differ_across_midnight():
    records = [record("M-1", "vote", "2026-03-03T21:30:00-05:00", "Late vote",
                      vote={"yes": 3, "no": 2})]
    (timeline,) = build_matter_timelines(records, EST)
    event = timeline.events[0]
    assert event.occurred_at_utc == datetime(2026, 3, 4, 2, 30, tzinfo=timezone.utc)
    assert event.utc_date == date(2026, 3, 4)
    assert event.local_date == date(2026, 3, 3)
    data = event.to_dict()
    assert data["occurred_at_utc"] == "2026-03-04T02:30:00Z"
    assert data["occurred_at_local"] == "2026-03-03T21:30:00-05:00"
    assert data["utc_date"] == "2026-03-04"
    assert data["local_date"] == "2026-03-03"


def test_naive_timestamps_and_bare_dates_use_local_zone():
    records = [
        record("M-1", "amendment", "2026-02-24T18:00:00", "Naive string"),
        record("M-1", "hearing", "2026-02-20", "Bare date"),
        record("M-1", "action", datetime(2026, 2, 1, 9, 0), "Naive datetime"),
        record("M-1", "action", date(2026, 1, 15), "Date object"),
    ]
    (timeline,) = build_matter_timelines(records, EST)
    utc = {e.description: e.occurred_at_utc for e in timeline.events}
    assert utc["Naive string"] == datetime(2026, 2, 24, 23, 0, tzinfo=timezone.utc)
    assert utc["Bare date"] == datetime(2026, 2, 20, 5, 0, tzinfo=timezone.utc)
    assert utc["Naive datetime"] == datetime(2026, 2, 1, 14, 0, tzinfo=timezone.utc)
    assert utc["Date object"] == datetime(2026, 1, 15, 5, 0, tzinfo=timezone.utc)
    assert [e.description for e in timeline.events] == [
        "Date object",
        "Naive datetime",
        "Bare date",
        "Naive string",
    ]


def test_default_zone_is_utc():
    (timeline,) = build_matter_timelines(
        [record("M-1", "action", "2026-02-24T18:00:00", "Filed")]
    )
    assert timeline.local_timezone == "UTC"
    assert timeline.events[0].to_dict()["occurred_at_local"] == "2026-02-24T18:00:00+00:00"


def test_iana_zone_name_handles_daylight_saving():
    zoneinfo = pytest.importorskip("zoneinfo")
    try:
        zoneinfo.ZoneInfo("America/New_York")
    except zoneinfo.ZoneInfoNotFoundError:
        pytest.skip("IANA time zone data unavailable")
    records = [
        record("M-1", "hearing", "2026-01-10T18:00:00", "Winter hearing"),
        record("M-1", "hearing", "2026-07-10T18:00:00", "Summer hearing"),
    ]
    (timeline,) = build_matter_timelines(records, "America/New_York")
    assert timeline.local_timezone == "America/New_York"
    assert [e.occurred_at_utc.hour for e in timeline.events] == [23, 22]


def test_citations_and_vote_tally_are_preserved():
    (ordinance, _) = build_matter_timelines(fixture_records(), EST)
    vote = ordinance.events_of("vote")[0]
    assert vote.citations == (
        SourceCitation("Record minutes-0303", f"{BASE_URL}/minutes-0303.pdf", 4),
    )
    assert vote.vote == VoteTally(yes=5, no=2, abstain=0, absent=0, result="passed")
    assert vote.vote.total == 7
    assert vote.to_dict()["vote"] == {
        "yes": 5,
        "no": 2,
        "abstain": 0,
        "absent": 0,
        "total": 7,
        "result": "passed",
    }
    assert ordinance.events_of("action")[0].vote is None


def test_duplicate_records_merge_citations():
    records = [
        record("M-1", "action", "2026-02-01T10:00:00Z", "Filed", [source("a", 1)]),
        record("M-1", "action", "2026-02-01T05:00:00-05:00", "Filed",
               [source("a", 1), source("b"), source("a", 2)]),
    ]
    (timeline,) = build_matter_timelines(records)
    assert len(timeline.events) == 1
    assert [(c.url, c.page) for c in timeline.events[0].citations] == [
        (f"{BASE_URL}/a.pdf", 1),
        (f"{BASE_URL}/b.pdf", None),
        (f"{BASE_URL}/a.pdf", 2),
    ]


def test_duplicate_votes_with_conflicting_tallies_rejected():
    records = [
        record("M-1", "vote", "2026-02-01T10:00:00Z", "Final", vote={"yes": 4, "no": 1}),
        record("M-1", "vote", "2026-02-01T10:00:00Z", "Final", vote={"yes": 3, "no": 2}),
    ]
    with pytest.raises(ValueError, match="conflicting vote tally"):
        build_matter_timelines(records)


def test_citation_objects_and_kind_case_are_accepted():
    citation = SourceCitation("Journal", "https://state.example.gov/journal/12")
    records = [record("M-1", "Action", "2026-02-01", "Filed", [citation])]
    (timeline,) = build_matter_timelines(records)
    assert timeline.events[0].kind == "action"
    assert timeline.events[0].citations == (citation,)


def test_empty_input_yields_no_timelines():
    assert build_matter_timelines([]) == ()


def test_to_dict_is_json_compatible_and_deterministic():
    first = [t.to_dict() for t in build_matter_timelines(fixture_records(), EST)]
    second = [
        t.to_dict()
        for t in build_matter_timelines(list(reversed(fixture_records())), EST)
    ]
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    ordinance = first[0]
    assert ordinance["first_local_date"] == "2026-02-10"
    assert ordinance["last_local_date"] == "2026-03-03"
    assert ordinance["counts"] == {"action": 1, "amendment": 1, "hearing": 1, "vote": 1}
    assert ordinance["events"][0]["citations"] == [
        {"title": "Record agenda-0210", "url": f"{BASE_URL}/agenda-0210.pdf", "page": None}
    ]


def test_empty_timeline_to_dict():
    timeline = MatterTimeline("M-0", "UTC", ())
    assert timeline.to_dict()["first_local_date"] is None
    assert timeline.to_dict()["last_local_date"] is None
    assert timeline.counts == {kind: 0 for kind in EVENT_KINDS}


def test_events_of_rejects_unknown_kind():
    timeline = MatterTimeline("M-0", "UTC", ())
    with pytest.raises(ValueError, match="unknown event kind"):
        timeline.events_of("veto")


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"matter_id": ""}, "'matter_id'"),
        ({"matter_id": None}, "'matter_id'"),
        ({"kind": "veto"}, "unknown event kind"),
        ({"description": "  "}, "'description'"),
        ({"occurred_at": "not-a-date"}, "invalid occurred_at"),
        ({"occurred_at": 1700000000}, "occurred_at must be"),
        ({"occurred_at": None}, "occurred_at must be"),
        ({"sources": []}, "at least one source"),
        ({"sources": None}, "'sources' must be a list"),
        ({"sources": "https://city.example.gov/x"}, "'sources' must be a list"),
        ({"sources": ["https://city.example.gov/x"]}, "each source must be a mapping"),
        ({"sources": [{"title": "", "url": f"{BASE_URL}/x"}]}, "source title"),
        ({"sources": [{"title": "X", "url": "/relative/x.pdf"}]}, "absolute http"),
        ({"sources": [{"title": "X", "url": "ftp://city.example.gov/x"}]}, "absolute http"),
        ({"sources": [{"title": "X", "url": f"{BASE_URL}/x", "page": 0}]}, "page"),
        ({"sources": [{"title": "X", "url": f"{BASE_URL}/x", "page": "3"}]}, "page"),
        ({"vote": {"yes": 1, "no": 0}}, "only 'vote' events"),
    ],
)
def test_malformed_records_rejected(overrides, message):
    entry = record("M-1", "action", "2026-02-01", "Filed")
    entry.update(overrides)
    with pytest.raises(ValueError, match=message):
        build_matter_timelines([entry])


@pytest.mark.parametrize(
    "vote, message",
    [
        (None, "require a vote tally"),
        ({"yes": -1, "no": 0}, "'yes' must be a non-negative"),
        ({"yes": 1, "no": True}, "'no' must be a non-negative"),
        ({"yes": 1, "no": 0, "absent": 1.5}, "'absent' must be a non-negative"),
        ({"yes": 1, "no": 0, "result": ""}, "'result' must be"),
    ],
)
def test_malformed_vote_tallies_rejected(vote, message):
    entry = record("M-1", "vote", "2026-02-01", "Final vote", vote=vote)
    with pytest.raises(ValueError, match=message):
        build_matter_timelines([entry])


def test_error_reports_record_index():
    records = [record("M-1", "action", "2026-02-01", "Filed"),
               record("M-1", "action", "bad", "Broken")]
    with pytest.raises(ValueError, match="record 1"):
        build_matter_timelines(records)
