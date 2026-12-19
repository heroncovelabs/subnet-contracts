import copy
import json

import pytest

from subnet_contracts.sunlight.matter_entity_linker import (
    LINK_BASES,
    link_matters,
    normalize_matter_id,
    normalize_title,
    title_similarity,
)


def rec(record_id, source, title, matter_id=None):
    entry = {"record_id": record_id, "source": source, "title": title}
    if matter_id is not None:
        entry["matter_id"] = matter_id
    return entry


def links_by_record(result):
    return {link["record_id"]: link for link in result["links"]}


WATER_RATES = [
    rec("agenda-1", "agenda", "7.a Consideration of Res. No. 2024-015 Water Rate Adjustment"),
    rec("minutes-1", "minutes", "Resolution 2024-15: Water rate adjustment", matter_id="RES 2024-015"),
    rec("attach-1", "attachment", "Exhibit A - Water Rate Adjustment.pdf"),
]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Res. No. 2024-015", "RES-2024-15"),
        ("RESOLUTION 2024/15", "RES-2024-15"),
        ("res #2024-15", "RES-2024-15"),
        ("Ordinance 12", "ORD-12"),
        ("Docket No. CU-2023-007", "DKT-CU-2023-7"),
        ("24-0153", "24-153"),
        ("Water rates", None),
        ("", None),
    ],
)
def test_normalize_matter_id(raw, expected):
    assert normalize_matter_id(raw) == expected


def test_normalize_matter_id_rejects_non_string():
    with pytest.raises(TypeError):
        normalize_matter_id(2024)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("7.a Consideration of Res. No. 2024-015 Water Rate Adjustment", "water rate adjustment"),
        ("Exhibit A - Water Rate Adjustment.pdf", "water rate adjustment"),
        ("Public Hearing on Approval of the Main St. Rezoning", "main st rezoning"),
        ("Item 3) Discussion and possible action on Park Budget", "park budget"),
        ("", ""),
    ],
)
def test_normalize_title(raw, expected):
    assert normalize_title(raw) == expected


def test_title_similarity():
    assert title_similarity("water rate adjustment", "water rate adjustment") == 1.0
    assert title_similarity("water rate adjustment", "water rate") == pytest.approx(0.6667)
    assert title_similarity("", "water") == 0.0


def test_links_agenda_minutes_and_attachment_into_one_matter():
    result = link_matters(WATER_RATES)
    assert result["matters"] == [{
        "matter": "RES-2024-15",
        "official_id": "RES-2024-15",
        "titles": ["water rate adjustment"],
        "record_ids": ["agenda-1", "attach-1", "minutes-1"],
        "sources": ["agenda", "attachment", "minutes"],
    }]
    links = links_by_record(result)
    assert links["agenda-1"]["basis"] == "official_id"
    assert links["agenda-1"]["id_origin"] == "title"
    assert links["minutes-1"]["basis"] == "official_id"
    assert links["minutes-1"]["id_origin"] == "matter_id"
    assert links["attach-1"] == {
        "record_id": "attach-1",
        "source": "attachment",
        "matter": "RES-2024-15",
        "basis": "inferred_match",
        "matched_on": "water rate adjustment",
        "id_origin": None,
        "score": 1.0,
    }
    assert result["counts"] == {
        "official_id": 2, "inferred_match": 1, "matters": 1, "ambiguous": 0, "unlinked": 0,
    }


def test_every_link_is_tagged_with_a_known_basis():
    result = link_matters(WATER_RATES + [
        rec("agenda-2", "agenda", "Library Hours Extension"),
        rec("minutes-2", "minutes", "Library hours extension"),
    ])
    assert {link["basis"] for link in result["links"]} == set(LINK_BASES)
    assert len(result["links"]) == 5


def test_distinct_official_ids_never_merge_despite_identical_titles():
    result = link_matters([
        rec("a", "agenda", "Annual Budget Adoption", matter_id="Res 2023-1"),
        rec("b", "agenda", "Annual Budget Adoption", matter_id="Res 2024-1"),
    ])
    assert [m["matter"] for m in result["matters"]] == ["RES-2023-1", "RES-2024-1"]
    assert all(link["basis"] == "official_id" for link in result["links"])


def test_idless_record_matching_two_official_matters_equally_is_ambiguous():
    result = link_matters([
        rec("a", "agenda", "Annual Budget Adoption", matter_id="Res 2023-1"),
        rec("b", "agenda", "Annual Budget Adoption", matter_id="Res 2024-1"),
        rec("c", "attachment", "Staff Report - Annual Budget Adoption.pdf"),
    ])
    assert result["ambiguous"] == [
        {"record_id": "c", "candidates": ["RES-2023-1", "RES-2024-1"], "score": 1.0}
    ]
    assert "c" not in links_by_record(result)


def test_idless_records_with_similar_titles_form_inferred_matter():
    result = link_matters([
        rec("agenda-9", "agenda", "Approval of Sidewalk Repair Contract"),
        rec("minutes-9", "minutes", "Sidewalk repair contract"),
    ])
    assert result["matters"] == [{
        "matter": "inferred:sidewalk repair contract",
        "official_id": None,
        "titles": ["sidewalk repair contract"],
        "record_ids": ["agenda-9", "minutes-9"],
        "sources": ["agenda", "minutes"],
    }]
    assert {link["basis"] for link in result["links"]} == {"inferred_match"}


def test_fuzzy_match_respects_min_similarity():
    records = [
        rec("a", "agenda", "Water Rate Adjustment", matter_id="Res 2024-15"),
        rec("b", "attachment", "Water Rate Adjustment Study"),
    ]
    loose = link_matters(records, min_similarity=0.7)
    assert links_by_record(loose)["b"]["score"] == 0.75
    assert links_by_record(loose)["b"]["matter"] == "RES-2024-15"
    strict = link_matters(records)
    assert "b" not in links_by_record(strict)
    assert strict["unlinked"] == [{"record_id": "b", "reason": "no matching matter"}]


def test_record_without_id_or_meaningful_title_is_unlinked():
    result = link_matters([rec("x", "attachment", "Exhibit A.pdf")])
    assert result["unlinked"] == [{"record_id": "x", "reason": "no official id or title"}]
    assert result["matters"] == [] and result["links"] == []


def test_empty_input():
    result = link_matters([])
    assert result["matters"] == [] and result["links"] == []
    assert result["counts"]["matters"] == 0


def test_output_is_deterministic_and_input_order_independent():
    records = WATER_RATES + [rec("agenda-2", "agenda", "Library Hours"), rec("m-2", "minutes", "Library hours")]
    first = link_matters(records)
    assert json.dumps(first, sort_keys=True) == json.dumps(link_matters(list(records)), sort_keys=True)
    assert link_matters(list(reversed(records))) == first


def test_inputs_are_not_mutated():
    records = copy.deepcopy(WATER_RATES)
    link_matters(records)
    assert records == WATER_RATES


@pytest.mark.parametrize(
    "records, message",
    [
        ([{"source": "agenda", "title": "x"}], "record_id"),
        ([rec("a", "video", "x")], "source"),
        ([{"record_id": "a", "source": "agenda", "title": 5}], "title"),
        ([rec("a", "agenda", "x", matter_id="no id here")], "matter_id"),
        ([rec("a", "agenda", "x"), rec("a", "minutes", "y")], "duplicate"),
        (["not a record"], "object"),
    ],
)
def test_invalid_records_raise(records, message):
    with pytest.raises(ValueError, match=message):
        link_matters(records)


def test_invalid_arguments_raise():
    with pytest.raises(TypeError):
        link_matters("records")
    with pytest.raises(TypeError):
        link_matters([], min_similarity="high")
    with pytest.raises(ValueError):
        link_matters([], min_similarity=0)
