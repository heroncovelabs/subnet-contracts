"""Deterministic tests for the Sunlight citizen search index.

Fixtures describe public agenda items, resolutions and federal rules only.
"""
import copy
import json

import pytest

from subnet_contracts.sunlight.citizen_search_index import (
    INDEX_VERSION,
    TITLE_WEIGHT,
    build_search_index,
    index_to_json,
    search_index,
)

DOCUMENTS = [
    {
        "kind": "resolution",
        "id": "R-2026-14",
        "title": "Resolution adopting the stormwater management plan",
        "body": "The council adopts the stormwater plan and budget.",
        "date": "2026-03-10",
        "url": "https://records.example.gov/resolutions/R-2026-14",
    },
    {
        "kind": "agenda_item",
        "id": "7.1",
        "title": "Stormwater drainage easement",
        "body": "Staff report on the drainage easement near Elm Street.",
        "date": "2026-02-01",
        "url": "https://records.example.gov/agendas/2026-02-01#7.1",
    },
    {
        "kind": "federal_rule",
        "id": "2026-01234",
        "title": "Clean Water Act permit fees",
        "body": "EPA proposes updated permit fees for stormwater discharges.",
        "date": "2026-01-15",
        "url": "https://www.federalregister.gov/d/2026-01234",
        "agency_contact": "ignored field",
    },
    {
        "kind": "agenda_item",
        "id": "2",
        "title": "Parking ordinance amendment",
        "body": "Public comment on downtown parking meters.",
    },
]


@pytest.fixture()
def index():
    return build_search_index(DOCUMENTS)


def refs(results):
    return [result["ref"] for result in results]


def test_documents_are_normalized_and_ordered_by_kind_then_id(index):
    assert index["version"] == INDEX_VERSION
    assert [doc["ref"] for doc in index["documents"]] == [
        "agenda_item:2",
        "agenda_item:7.1",
        "resolution:R-2026-14",
        "federal_rule:2026-01234",
    ]
    rule = index["documents"][3]
    assert rule == {
        "ref": "federal_rule:2026-01234",
        "kind": "federal_rule",
        "id": "2026-01234",
        "title": "Clean Water Act permit fees",
        "date": "2026-01-15",
        "url": "https://www.federalregister.gov/d/2026-01234",
    }
    assert index["documents"][0]["date"] is None
    assert index["documents"][0]["url"] is None


def test_postings_are_sorted_and_weight_title_terms(index):
    postings = index["postings"]
    assert list(postings) == sorted(postings)
    # agenda 7.1: title once + body once; resolution: title + body once each;
    # rule: body once.
    assert postings["stormwater"] == [
        [1, TITLE_WEIGHT + 0],
        [2, TITLE_WEIGHT + 1],
        [3, 1],
    ]
    assert postings["drainage"] == [[1, TITLE_WEIGHT + 1]]
    assert "the" not in postings
    assert "ignored" not in postings


def test_build_is_deterministic_and_order_independent():
    first = index_to_json(build_search_index(DOCUMENTS))
    second = index_to_json(build_search_index(list(reversed(DOCUMENTS))))
    assert first == second
    assert json.loads(first) == build_search_index(DOCUMENTS)


def test_build_does_not_mutate_input():
    documents = copy.deepcopy(DOCUMENTS)
    build_search_index(documents)
    assert documents == DOCUMENTS


def test_index_to_json_is_compact_and_sorted(index):
    text = index_to_json(index)
    assert text == json.dumps(index, sort_keys=True, separators=(",", ":"))
    assert text.startswith('{"documents":')


def test_single_term_search_ranks_by_score(index):
    results = search_index(index, "stormwater")
    assert refs(results) == [
        "resolution:R-2026-14",
        "agenda_item:7.1",
        "federal_rule:2026-01234",
    ]
    assert [result["score"] for result in results] == [4, 3, 1]
    assert results[0]["title"] == "Resolution adopting the stormwater management plan"


def test_terms_are_combined_with_and(index):
    assert refs(search_index(index, "stormwater permit")) == ["federal_rule:2026-01234"]
    assert search_index(index, "stormwater parking") == []


def test_search_is_case_and_accent_insensitive(index):
    assert refs(search_index(index, "STORMWATER Drainage")) == ["agenda_item:7.1"]
    assert refs(search_index(index, "pärking")) == ["agenda_item:2"]


def test_exclusion_terms(index):
    assert refs(search_index(index, "stormwater -drainage -fees")) == [
        "resolution:R-2026-14"
    ]
    assert search_index(index, "-stormwater") == []


def test_prefix_terms(index):
    assert refs(search_index(index, "storm*")) == refs(search_index(index, "stormwater"))
    assert refs(search_index(index, "park*")) == ["agenda_item:2"]
    assert refs(search_index(index, "storm* -drain*")) == [
        "resolution:R-2026-14",
        "federal_rule:2026-01234",
    ]


def test_document_ids_are_searchable_and_punctuated_queries_match_all_parts(index):
    assert refs(search_index(index, "2026-01234")) == ["federal_rule:2026-01234"]
    assert refs(search_index(index, "R-2026-14")) == ["resolution:R-2026-14"]
    assert refs(search_index(index, "2026")) == [
        "resolution:R-2026-14",
        "federal_rule:2026-01234",
    ]
    assert search_index(index, "2026-99999") == []


def test_ties_break_by_newest_date_then_index_order():
    documents = [
        {"kind": "resolution", "id": "B", "title": "Budget"},
        {"kind": "resolution", "id": "A", "title": "Budget"},
        {"kind": "agenda_item", "id": "1", "title": "Budget", "date": "2025-12-01"},
        {"kind": "federal_rule", "id": "F", "title": "Budget", "date": "2026-01-01"},
    ]
    assert refs(search_index(build_search_index(documents), "budget")) == [
        "federal_rule:F",
        "agenda_item:1",
        "resolution:A",
        "resolution:B",
    ]


def test_kinds_filter_and_limit(index):
    assert refs(search_index(index, "stormwater", kinds=["agenda_item"])) == [
        "agenda_item:7.1"
    ]
    assert refs(search_index(index, "stormwater", limit=2)) == [
        "resolution:R-2026-14",
        "agenda_item:7.1",
    ]
    assert search_index(index, "stormwater", limit=0) == []


def test_search_works_on_index_loaded_from_json(index):
    loaded = json.loads(index_to_json(index))
    assert search_index(loaded, "storm* -fees") == search_index(index, "storm* -fees")


def test_empty_and_stopword_queries_return_nothing(index):
    assert search_index(index, "") == []
    assert search_index(index, "   ") == []
    assert search_index(index, "the and of") == []
    assert search_index(index, "*") == []
    assert search_index(index, "nonexistent") == []


def test_empty_document_list_builds_empty_index():
    empty = build_search_index([])
    assert empty == {"version": INDEX_VERSION, "documents": [], "postings": {}}
    assert search_index(empty, "anything") == []


def test_whitespace_in_text_fields_is_collapsed():
    built = build_search_index(
        [{"kind": "agenda_item", "id": " 3 ", "title": "  Tree \n removal  ", "url": " "}]
    )
    assert built["documents"][0]["id"] == "3"
    assert built["documents"][0]["title"] == "Tree removal"
    assert built["documents"][0]["url"] is None


@pytest.mark.parametrize(
    ("documents", "error"),
    [
        ("not a list", TypeError),
        ({"kind": "resolution"}, TypeError),
        (["not a mapping"], TypeError),
        ([{"kind": "ordinance", "id": "1", "title": "X"}], ValueError),
        ([{"kind": "resolution", "id": "", "title": "X"}], ValueError),
        ([{"kind": "resolution", "id": 5, "title": "X"}], ValueError),
        ([{"kind": "resolution", "id": "1", "title": "  "}], ValueError),
        ([{"kind": "resolution", "id": "1", "title": "X", "body": 3}], TypeError),
        ([{"kind": "resolution", "id": "1", "title": "X", "date": "03/10/2026"}], ValueError),
        (
            [
                {"kind": "resolution", "id": "1", "title": "X"},
                {"kind": "resolution", "id": "1", "title": "Y"},
            ],
            ValueError,
        ),
    ],
)
def test_build_rejects_malformed_documents(documents, error):
    with pytest.raises(error):
        build_search_index(documents)


def test_same_id_in_different_kinds_is_allowed():
    built = build_search_index(
        [
            {"kind": "resolution", "id": "1", "title": "X"},
            {"kind": "agenda_item", "id": "1", "title": "X"},
        ]
    )
    assert [doc["ref"] for doc in built["documents"]] == ["agenda_item:1", "resolution:1"]


def test_search_rejects_bad_arguments(index):
    with pytest.raises(TypeError):
        search_index({"documents": []}, "x")
    with pytest.raises(TypeError):
        search_index({**index, "version": INDEX_VERSION + 1}, "x")
    with pytest.raises(TypeError):
        search_index(index, None)
    with pytest.raises(TypeError):
        search_index(index, "x", kinds="resolution")
    with pytest.raises(ValueError):
        search_index(index, "x", kinds=["ordinance"])
    with pytest.raises(ValueError):
        search_index(index, "x", limit=-1)
    with pytest.raises(ValueError):
        search_index(index, "x", limit=True)
