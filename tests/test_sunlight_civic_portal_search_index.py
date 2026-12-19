"""Deterministic tests for the Sunlight civic portal search index.

Fixtures describe public meetings, matter dossiers, ordinances and roll-call
votes only.
"""
import copy
import json

import pytest

from subnet_contracts.sunlight.civic_portal_search_index import (
    BADGE_INFERRED_MATCH,
    BADGE_OFFICIAL_ID,
    INDEX_VERSION,
    TITLE_WEIGHT,
    build_civic_search_index,
    query_civic_index,
)

RECORDS = [
    {
        "kind": "vote",
        "id": "V-2026-031",
        "jurisdiction": "Bluffton, SC",
        "title": "Roll call: parking ordinance second reading",
        "body": "Town Council",
        "date": "2026-03-10",
        "matter_id": "26-0113",
        "summary": "Passed 4-1.",
    },
    {
        "kind": "matter",
        "id": "26-0113",
        "jurisdiction": "Bluffton, SC",
        "title": "Downtown parking meter program",
        "body": "Town Council",
        "date": "2026-02-01",
        "status": "open",
        "official_id": "26-0113",
        "summary": "Dossier for paid parking on Calhoun Street.",
        "url": "https://records.example.gov/matters/26-0113",
    },
    {
        "kind": "ordinance",
        "id": "ORD-2026-14",
        "jurisdiction": "Bluffton, SC",
        "title": "Ordinance establishing downtown parking meters",
        "body": "Town Council",
        "date": "2026-03-10",
        "official_id": "ORD-2026-14",
        "matter_id": "26-0113",
    },
    {
        "kind": "meeting",
        "id": "2026-03-10",
        "jurisdiction": "Bluffton, SC",
        "title": "Town Council regular meeting",
        "body": "Town Council",
        "date": "2026-03-10",
        "summary": "Agenda includes parking and stormwater items.",
    },
    {
        "kind": "matter",
        "id": "19-0042",
        "jurisdiction": "Bluffton, SC",
        "title": "Stormwater utility fee study",
        "body": "Planning Commission",
        "date": "2019-06-04",
        "status": "historical",
        "official_id": "19-0042",
    },
    {
        "kind": "meeting",
        "id": "2026-01-20",
        "jurisdiction": "Jackson, WY",
        "title": "Board of County Commissioners meeting",
        "body": "Board of County Commissioners",
        "date": "2026-01-20",
        "summary": "Parking at Teton Village trailheads.",
        "agenda_packet": "ignored field",
    },
    {
        "kind": "ordinance",
        "id": "draft-7",
        "jurisdiction": "Jackson, WY",
        "title": "Short-term rental parking rules",
    },
]


@pytest.fixture()
def index():
    return build_civic_search_index(RECORDS)


def refs(results):
    return [result["ref"] for result in results]


def test_documents_are_normalized_and_ordered(index):
    assert index["version"] == INDEX_VERSION
    assert [doc["ref"] for doc in index["documents"]] == [
        "meeting:blufftonsc:2026-03-10",
        "meeting:jacksonwy:2026-01-20",
        "matter:blufftonsc:19-0042",
        "matter:blufftonsc:26-0113",
        "ordinance:blufftonsc:ORD-2026-14",
        "ordinance:jacksonwy:draft-7",
        "vote:blufftonsc:V-2026-031",
    ]
    matter = index["documents"][3]
    assert matter == {
        "ref": "matter:blufftonsc:26-0113",
        "kind": "matter",
        "id": "26-0113",
        "jurisdiction": "Bluffton, SC",
        "body": "Town Council",
        "title": "Downtown parking meter program",
        "date": "2026-02-01",
        "status": "open",
        "official_id": "26-0113",
        "matter_id": None,
        "url": "https://records.example.gov/matters/26-0113",
    }
    assert "agenda_packet" not in index["documents"][1]
    assert "_summary" not in matter


def test_official_ids_link_matter_ordinance_and_vote(index):
    assert index["official_ids"] == {
        "190042": [2],
        "260113": [3, 4, 6],
        "ord202614": [4],
    }


def test_postings_weights(index):
    assert [3, TITLE_WEIGHT] in index["postings"]["downtown"]
    assert [6, 1] in index["postings"]["passed"]
    assert list(index["postings"]) == sorted(index["postings"])


def test_build_is_deterministic_and_order_independent():
    first = build_civic_search_index(RECORDS)
    second = build_civic_search_index(list(reversed(copy.deepcopy(RECORDS))))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_build_does_not_mutate_input():
    records = copy.deepcopy(RECORDS)
    build_civic_search_index(records)
    assert records == RECORDS


def test_empty_records():
    assert build_civic_search_index([]) == {
        "version": INDEX_VERSION,
        "documents": [],
        "postings": {},
        "official_ids": {},
    }


def test_official_id_query_returns_dossier_with_linked_records_first(index):
    results = query_civic_index(index, "26-0113")
    assert refs(results) == [
        "matter:blufftonsc:26-0113",
        "ordinance:blufftonsc:ORD-2026-14",
        "vote:blufftonsc:V-2026-031",
    ]
    assert {result["badge"] for result in results} == {BADGE_OFFICIAL_ID}


def test_official_id_lookup_ignores_case_and_punctuation(index):
    results = query_civic_index(index, "ord 2026 14")
    assert results[0]["ref"] == "ordinance:blufftonsc:ORD-2026-14"
    assert query_civic_index(index, "ord202614")[0]["badge"] == BADGE_OFFICIAL_ID


def test_text_query_returns_inferred_matches_ranked(index):
    results = query_civic_index(index, "parking")
    assert all(result["badge"] == BADGE_INFERRED_MATCH for result in results)
    assert refs(results) == [
        "matter:blufftonsc:26-0113",
        "ordinance:blufftonsc:ORD-2026-14",
        "vote:blufftonsc:V-2026-031",
        "ordinance:jacksonwy:draft-7",
        "meeting:blufftonsc:2026-03-10",
        "meeting:jacksonwy:2026-01-20",
    ]
    assert results[0]["score"] == TITLE_WEIGHT + 1
    assert results[1]["score"] == TITLE_WEIGHT


def test_official_hits_rank_ahead_of_text_matches(index):
    results = query_civic_index(index, "19-0042 parking")
    assert results[0]["ref"] == "matter:blufftonsc:19-0042"
    assert results[0]["badge"] == BADGE_OFFICIAL_ID
    assert len(results) == 1


def test_all_words_must_match(index):
    assert refs(query_civic_index(index, "parking calhoun")) == ["matter:blufftonsc:26-0113"]
    assert query_civic_index(index, "parking nonexistent") == []


def test_jurisdiction_filter(index):
    results = query_civic_index(index, "parking", jurisdiction="jackson wy")
    assert refs(results) == [
        "ordinance:jacksonwy:draft-7",
        "meeting:jacksonwy:2026-01-20",
    ]
    assert query_civic_index(index, "26-0113", jurisdiction="Jackson, WY") == []


def test_body_filter(index):
    results = query_civic_index(index, "stormwater body:planning-commission")
    assert refs(results) == ["matter:blufftonsc:19-0042"]
    results = query_civic_index(index, "stormwater body:Town_Council")
    assert refs(results) == ["meeting:blufftonsc:2026-03-10"]


def test_kind_and_status_filters(index):
    assert refs(query_civic_index(index, "parking kind:vote")) == ["vote:blufftonsc:V-2026-031"]
    assert refs(query_civic_index(index, "stormwater status:historical")) == [
        "matter:blufftonsc:19-0042"
    ]
    assert refs(query_civic_index(index, "parking status:open")) == ["matter:blufftonsc:26-0113"]


def test_date_range_filter_is_inclusive_and_skips_undated(index):
    results = query_civic_index(index, "parking from:2026-01-20 to:2026-02-01")
    assert refs(results) == [
        "matter:blufftonsc:26-0113",
        "meeting:jacksonwy:2026-01-20",
    ]
    results = query_civic_index(index, "parking from:2026-03-10")
    assert "ordinance:jacksonwy:draft-7" not in refs(results)
    assert len(results) == 3


def test_limit(index):
    assert len(query_civic_index(index, "parking", limit=2)) == 2
    assert len(query_civic_index(index, "parking")) == 6


def test_filters_without_words_return_nothing(index):
    assert query_civic_index(index, "") == []
    assert query_civic_index(index, "   kind:meeting") == []
    assert query_civic_index(index, "the of") == []


def test_query_works_on_json_round_trip(index):
    loaded = json.loads(json.dumps(index))
    assert query_civic_index(loaded, "26-0113 kind:vote") == query_civic_index(
        index, "26-0113 kind:vote"
    )


def test_query_is_accent_insensitive():
    index = build_civic_search_index(
        [
            {
                "kind": "meeting",
                "id": "1",
                "jurisdiction": "Española, NM",
                "title": "Café zoning hearing",
            }
        ]
    )
    assert refs(query_civic_index(index, "cafe", jurisdiction="espanola nm")) == [
        "meeting:espanolanm:1"
    ]


@pytest.mark.parametrize(
    "record, error",
    [
        ({"kind": "minutes"}, ValueError),
        ({"kind": "meeting", "jurisdiction": "X", "title": "T"}, ValueError),
        ({"kind": "meeting", "id": "1", "title": "T"}, ValueError),
        ({"kind": "meeting", "id": "1", "jurisdiction": "X", "title": " "}, ValueError),
        ({"kind": "meeting", "id": "1", "jurisdiction": "X", "title": "T", "date": "03/10/2026"}, ValueError),
        ({"kind": "meeting", "id": "1", "jurisdiction": "X", "title": "T", "url": 5}, TypeError),
        ({"kind": "meeting", "id": "1", "jurisdiction": "X", "title": "T", "status": "open"}, ValueError),
        ({"kind": "matter", "id": "1", "jurisdiction": "X", "title": "T"}, ValueError),
        ({"kind": "matter", "id": "1", "jurisdiction": "X", "title": "T", "status": "closed"}, ValueError),
        ("not a mapping", TypeError),
    ],
)
def test_build_rejects_malformed_records(record, error):
    with pytest.raises(error):
        build_civic_search_index([record])


def test_build_rejects_duplicates_and_bad_container():
    record = {"kind": "meeting", "id": "1", "jurisdiction": "Bluffton, SC", "title": "T"}
    with pytest.raises(ValueError, match="duplicates"):
        build_civic_search_index([record, {**record, "jurisdiction": "bluffton sc"}])
    with pytest.raises(TypeError):
        build_civic_search_index(record)
    with pytest.raises(TypeError):
        build_civic_search_index("records")


def test_same_id_in_different_jurisdictions_is_allowed():
    record = {"kind": "meeting", "id": "1", "title": "T"}
    index = build_civic_search_index(
        [{**record, "jurisdiction": "A"}, {**record, "jurisdiction": "B"}]
    )
    assert [doc["ref"] for doc in index["documents"]] == ["meeting:a:1", "meeting:b:1"]


@pytest.mark.parametrize(
    "query",
    [
        "parking kind:minutes",
        "parking status:closed",
        "parking from:2026-13-01",
        "parking body:",
        "parking kind:vote kind:matter",
        "parking from:2026-05-01 to:2026-04-01",
    ],
)
def test_query_rejects_bad_filters(index, query):
    with pytest.raises(ValueError):
        query_civic_index(index, query)


def test_query_rejects_bad_arguments(index):
    with pytest.raises(TypeError):
        query_civic_index({"version": 99}, "parking")
    with pytest.raises(TypeError):
        query_civic_index(index, None)
    with pytest.raises(ValueError):
        query_civic_index(index, "parking", jurisdiction="  ")
    for limit in (0, -1, True, 2.5):
        with pytest.raises(ValueError):
            query_civic_index(index, "parking", limit=limit)
