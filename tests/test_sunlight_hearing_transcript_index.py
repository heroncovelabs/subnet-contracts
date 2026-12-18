"""Deterministic tests for the Sunlight hearing transcript index.

Fixtures describe public hearing records only.  Speaker labels supplied with a
segment must never appear in the index.
"""
import copy
import json

import pytest

from subnet_contracts.sunlight.hearing_transcript_index import (
    index_transcript_segments,
    search_transcript,
)

SOURCE = "https://records.example.gov/hearings/2026-03-10"

SEGMENTS = [
    {
        "start": "00:12:34",
        "end": "00:14:00",
        "agenda_item": "7.1",
        "text": "Staff report on the stormwater drainage easement.",
    },
    {
        "start": 60,
        "end": 120,
        "agenda_item": 1,
        "text": "Call to order and roll call.",
    },
    {
        "start": "15:10",
        "agenda_item": "Item 7.2",
        "text": "Public comment on the parking  ordinance amendment.",
    },
    {
        "start": 1000.9,
        "agenda_item": "10",
        "text": "Stormwater budget transfer request.",
        "speaker": "Council Member Placeholder",
    },
]


@pytest.fixture
def index():
    return index_transcript_segments(SEGMENTS, source_url=SOURCE)


def test_segments_ordered_by_start_with_sequential_ids(index):
    assert [s["segment_id"] for s in index["segments"]] == [
        "seg-0001",
        "seg-0002",
        "seg-0003",
        "seg-0004",
    ]
    assert [s["start_seconds"] for s in index["segments"]] == [60, 754, 910, 1000]
    assert index["source_url"] == SOURCE


def test_segment_normalization(index):
    first, second, third, fourth = index["segments"]
    assert first == {
        "segment_id": "seg-0001",
        "start_seconds": 60,
        "end_seconds": 120,
        "timestamp": "00:01:00",
        "agenda_item": "1",
        "text": "Call to order and roll call.",
        "link": SOURCE + "#t=60",
    }
    assert second["timestamp"] == "00:12:34"
    assert second["end_seconds"] == 840
    assert third["agenda_item"] == "7.2"
    assert third["end_seconds"] is None
    assert third["text"] == "Public comment on the parking ordinance amendment."
    assert fourth["start_seconds"] == 1000
    assert fourth["link"] == SOURCE + "#t=1000"


def test_speaker_names_never_indexed(index):
    serialized = json.dumps(index)
    assert "Placeholder" not in serialized
    assert "speaker" not in serialized
    assert set(index["segments"][3]) == {
        "segment_id",
        "start_seconds",
        "end_seconds",
        "timestamp",
        "agenda_item",
        "text",
        "link",
    }


def test_agenda_items_in_natural_order(index):
    assert list(index["by_agenda_item"]) == ["1", "7.1", "7.2", "10"]
    assert index["by_agenda_item"]["7.1"] == ["seg-0002"]


def test_keyword_index_sorted_and_filters_stopwords(index):
    keywords = list(index["by_keyword"])
    assert keywords == sorted(keywords)
    assert index["by_keyword"]["stormwater"] == ["seg-0002", "seg-0004"]
    assert "the" not in index["by_keyword"]
    assert "on" not in index["by_keyword"]


def test_repeated_keyword_listed_once_per_segment():
    result = index_transcript_segments(
        [{"start": 0, "text": "Budget budget BUDGET review."}]
    )
    assert result["by_keyword"]["budget"] == ["seg-0001"]


def test_search_by_agenda_item(index):
    citations = search_transcript(index, agenda_item="7.1")
    assert citations == [
        {
            "segment_id": "seg-0002",
            "agenda_item": "7.1",
            "timestamp": "00:12:34",
            "start_seconds": 754,
            "link": SOURCE + "#t=754",
            "text": "Staff report on the stormwater drainage easement.",
        }
    ]
    assert search_transcript(index, agenda_item=10)[0]["segment_id"] == "seg-0004"
    assert search_transcript(index, agenda_item="Item #7.2")[0]["segment_id"] == "seg-0003"


def test_search_by_keyword_case_insensitive(index):
    ids = [c["segment_id"] for c in search_transcript(index, keyword="STORMWATER")]
    assert ids == ["seg-0002", "seg-0004"]


def test_search_multi_word_keyword_requires_all_words(index):
    ids = [c["segment_id"] for c in search_transcript(index, keyword="stormwater budget")]
    assert ids == ["seg-0004"]


def test_search_combined_filters(index):
    assert search_transcript(index, agenda_item="7.1", keyword="stormwater")[0][
        "segment_id"
    ] == "seg-0002"
    assert search_transcript(index, agenda_item="7.1", keyword="budget") == []


def test_search_no_matches(index):
    assert search_transcript(index, agenda_item="99") == []
    assert search_transcript(index, keyword="zoning") == []
    assert search_transcript(index, keyword="the and") == []


def test_search_requires_a_filter(index):
    with pytest.raises(ValueError):
        search_transcript(index)


def test_search_rejects_invalid_index_and_keyword(index):
    with pytest.raises(TypeError):
        search_transcript({}, keyword="budget")
    with pytest.raises(TypeError):
        search_transcript(index, keyword=5)


def test_links_without_source_url():
    result = index_transcript_segments([{"start": "1:02:03", "text": "Recess."}])
    segment = result["segments"][0]
    assert result["source_url"] is None
    assert segment["start_seconds"] == 3723
    assert segment["timestamp"] == "01:02:03"
    assert segment["link"] == "#t=3723"
    assert segment["agenda_item"] is None
    assert result["by_agenda_item"] == {}


def test_equal_start_times_keep_input_order():
    result = index_transcript_segments(
        [
            {"start": 30, "text": "Second record."},
            {"start": 30, "text": "Another record."},
        ]
    )
    assert [s["text"] for s in result["segments"]] == ["Second record.", "Another record."]


def test_empty_input():
    assert index_transcript_segments([]) == {
        "source_url": None,
        "segments": [],
        "by_agenda_item": {},
        "by_keyword": {},
    }


def test_deterministic_and_input_not_mutated():
    original = copy.deepcopy(SEGMENTS)
    first = index_transcript_segments(SEGMENTS, source_url=SOURCE)
    second = index_transcript_segments(list(reversed(SEGMENTS)), source_url=SOURCE)
    assert json.dumps(first) == json.dumps(second)
    assert SEGMENTS == original


@pytest.mark.parametrize(
    "segment, error",
    [
        ({"text": "Missing start."}, ValueError),
        ({"start": -1, "text": "Negative."}, ValueError),
        ({"start": float("nan"), "text": "Not finite."}, ValueError),
        ({"start": "1:75:00", "text": "Bad clock."}, ValueError),
        ({"start": True, "text": "Boolean."}, TypeError),
        ({"start": [1], "text": "List."}, TypeError),
        ({"start": 10, "end": 5, "text": "End before start."}, ValueError),
        ({"start": 10, "text": "   "}, ValueError),
        ({"start": 10}, ValueError),
        ({"start": 10, "text": "Bad item.", "agenda_item": 1.5}, TypeError),
    ],
)
def test_invalid_segments_rejected(segment, error):
    with pytest.raises(error):
        index_transcript_segments([segment])


@pytest.mark.parametrize("segments", ["text", {"start": 0, "text": "x"}, [42]])
def test_invalid_containers_rejected(segments):
    with pytest.raises(TypeError):
        index_transcript_segments(segments)


def test_invalid_source_url_rejected():
    with pytest.raises(TypeError):
        index_transcript_segments([], source_url=123)
