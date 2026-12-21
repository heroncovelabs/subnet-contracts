"""Deterministic tests for the Sunlight historical matters archive index."""
import copy
import datetime as dt
import json

import pytest

from subnet_contracts.sunlight.historical_archive_index import (
    STATUSES,
    build_archive_index,
    search_archive,
)

MATTERS = [
    {
        "matter_id": "2024-017",
        "jurisdiction": "Tuxedo, NY",
        "title": "Stormwater drainage easement",
        "status": "passed",
        "date": "2024-03-10",
        "summary": "Grants a drainage easement on Route 17.",
    },
    {
        "matter_id": "2023-101",
        "jurisdiction": "Bluffton, SC",
        "title": "Parking ordinance amendment",
        "status": "Tabled",
        "date": dt.date(2023, 11, 2),
    },
    {
        "matter_id": "2025-004",
        "jurisdiction": "tuxedo,  ny",
        "title": "Short-term rental   licensing",
        "status": "open",
        "date": "2025-01-15",
        "summary": "Creates a rental license and annual inspection.",
        "sponsor": "Ignored Field",
    },
    {
        "matter_id": "2024-050",
        "jurisdiction": "Bluffton, SC",
        "title": "Stormwater utility fee increase",
        "status": "withdrawn",
        "date": "2024-06-30",
    },
    {
        "matter_id": "2022-009",
        "jurisdiction": "Jackson, WY",
        "title": "Parks budget transfer",
        "status": "closed",
        "date": "2022-05-01",
        "summary": "  ",
    },
]


@pytest.fixture
def index():
    return build_archive_index(MATTERS)


def ids(results):
    return [matter["matter_id"] for matter in results]


def test_matters_are_normalized_and_ordered_by_date(index):
    assert ids(index["matters"]) == [
        "2022-009",
        "2023-101",
        "2024-017",
        "2024-050",
        "2025-004",
    ]
    rental = index["matters"][-1]
    assert rental == {
        "matter_id": "2025-004",
        "jurisdiction": "tuxedo, ny",
        "title": "Short-term rental licensing",
        "status": "open",
        "date": "2025-01-15",
        "summary": "Creates a rental license and annual inspection.",
    }
    assert index["matters"][1]["status"] == "tabled"
    assert index["matters"][1]["date"] == "2023-11-02"
    assert index["matters"][0]["summary"] is None


def test_lookup_tables(index):
    assert index["by_jurisdiction"] == {
        "bluffton, sc": [1, 3],
        "jackson, wy": [0],
        "tuxedo, ny": [2, 4],
    }
    assert list(index["by_status"]) == list(STATUSES)
    assert index["by_status"] == {
        "open": [4],
        "passed": [2],
        "tabled": [1],
        "withdrawn": [3],
        "closed": [0],
    }
    assert index["by_keyword"]["stormwater"] == [2, 3]
    assert list(index["by_keyword"]) == sorted(index["by_keyword"])


def test_index_is_deterministic_and_json_compatible():
    first = build_archive_index(MATTERS)
    second = build_archive_index(list(reversed(MATTERS)))
    assert first == second
    assert json.loads(json.dumps(first)) == first


def test_input_is_not_mutated():
    original = copy.deepcopy(MATTERS)
    build_archive_index(MATTERS)
    assert MATTERS == original


def test_empty_archive():
    index = build_archive_index([])
    assert index["matters"] == []
    assert index["by_status"] == {status: [] for status in STATUSES}
    assert search_archive(index) == []


def test_no_filters_returns_everything(index):
    assert search_archive(index) == index["matters"]


def test_filter_by_jurisdiction_is_case_insensitive(index):
    assert ids(search_archive(index, jurisdiction="TUXEDO,   NY")) == [
        "2024-017",
        "2025-004",
    ]
    assert search_archive(index, jurisdiction="Nowhere, ZZ") == []


def test_filter_by_single_and_multiple_statuses(index):
    assert ids(search_archive(index, status="OPEN")) == ["2025-004"]
    assert ids(search_archive(index, status=["passed", "closed"])) == [
        "2022-009",
        "2024-017",
    ]


def test_filter_by_date_range_is_inclusive(index):
    assert ids(search_archive(index, start="2023-11-02", end="2024-06-30")) == [
        "2023-101",
        "2024-017",
        "2024-050",
    ]
    assert ids(search_archive(index, start=dt.date(2024, 7, 1))) == ["2025-004"]
    assert ids(search_archive(index, end="2022-05-01")) == ["2022-009"]


def test_filter_by_keyword_matches_title_and_summary(index):
    assert ids(search_archive(index, keyword="Stormwater")) == ["2024-017", "2024-050"]
    assert ids(search_archive(index, keyword="route 17")) == ["2024-017"]
    assert ids(search_archive(index, keyword="rental inspection")) == ["2025-004"]
    assert search_archive(index, keyword="stormwater rental") == []
    assert search_archive(index, keyword="!!!") == []


def test_filters_combine(index):
    results = search_archive(
        index,
        jurisdiction="bluffton, sc",
        status=("withdrawn", "tabled"),
        start="2024-01-01",
        keyword="stormwater",
    )
    assert ids(results) == ["2024-050"]


def test_results_are_copies(index):
    results = search_archive(index, status="open")
    results[0]["title"] = "changed"
    assert index["matters"][-1]["title"] == "Short-term rental licensing"


def test_same_matter_id_allowed_across_jurisdictions():
    matters = [
        {"matter_id": "1", "jurisdiction": "A", "title": "x", "status": "open", "date": "2024-01-01"},
        {"matter_id": "1", "jurisdiction": "B", "title": "y", "status": "open", "date": "2024-01-01"},
    ]
    assert ids(build_archive_index(matters)["matters"]) == ["1", "1"]


def test_duplicate_matter_id_in_jurisdiction_rejected():
    duplicate = dict(MATTERS[0], jurisdiction="TUXEDO, NY")
    with pytest.raises(ValueError, match="repeats"):
        build_archive_index([MATTERS[0], duplicate])


@pytest.mark.parametrize(
    "field, value, error",
    [
        ("matter_id", "", ValueError),
        ("matter_id", None, ValueError),
        ("jurisdiction", "   ", ValueError),
        ("title", 7, ValueError),
        ("status", "pending", ValueError),
        ("status", 1, TypeError),
        ("date", "2024-02-30", ValueError),
        ("date", "03/10/2024", ValueError),
        ("date", None, TypeError),
        ("date", dt.datetime(2024, 3, 10, 12, 0), TypeError),
        ("summary", 5, TypeError),
    ],
)
def test_malformed_matter_rejected(field, value, error):
    matter = dict(MATTERS[0], **{field: value})
    with pytest.raises(error, match=field):
        build_archive_index([matter])


@pytest.mark.parametrize("matters", ["text", b"bytes", {"matter_id": "1"}, ["not a mapping"]])
def test_non_iterable_of_mappings_rejected(matters):
    with pytest.raises(TypeError):
        build_archive_index(matters)


def test_search_rejects_bad_arguments(index):
    with pytest.raises(TypeError):
        search_archive({"matters": None})
    with pytest.raises(ValueError, match="start must not be after end"):
        search_archive(index, start="2025-01-01", end="2024-01-01")
    with pytest.raises(ValueError, match="status"):
        search_archive(index, status="pending")
    with pytest.raises(ValueError, match="status"):
        search_archive(index, status=[])
    with pytest.raises(TypeError, match="keyword"):
        search_archive(index, keyword=42)
    with pytest.raises(ValueError, match="end"):
        search_archive(index, end="not-a-date")
    with pytest.raises(ValueError, match="jurisdiction"):
        search_archive(index, jurisdiction=" ")
