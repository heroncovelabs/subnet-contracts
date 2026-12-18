import json
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.federal_agency_index import (
    build_agency_index,
    query_agency_rules,
)

AS_OF = "2026-12-18"


def _doc(number, **overrides):
    base = {
        "document_number": number,
        "title": f"Document {number}",
        "type": "Proposed Rule",
        "agencies": [
            {"name": "Environmental Protection Agency", "slug": "environmental-protection-agency"},
        ],
        "cfr_references": [{"title": 40, "part": 52}],
        "docket_ids": ["EPA-HQ-OAR-2026-0101"],
        "publication_date": "2026-11-02",
        "comments_close_on": "2026-12-31",
    }
    base.update(overrides)
    return base


def _corpus():
    return [
        _doc("2026-24512"),
        _doc(
            "2026-23001",
            type="Rule",
            publication_date="2026-10-15",
            comments_close_on=None,
            cfr_references=[{"title": 40, "part": 60}, {"title": 40, "part": 52}],
            docket_ids=["EPA-HQ-OAR-2025-0900"],
        ),
        _doc(
            "2026-25100",
            type="Notice",
            agencies=[
                {"name": "Transportation Department", "slug": "transportation-department"},
                {"name": "Federal Aviation Administration", "slug": "federal-aviation-administration"},
            ],
            cfr_references=[{"title": 14, "part": 39}],
            docket_ids=["FAA-2026-1234"],
            publication_date="2026-11-20",
            comments_close_on="2026-12-17",
        ),
        _doc(
            "2026-25200",
            agencies=[{"name": "Food and Drug Administration", "slug": "food-and-drug-administration"}],
            cfr_references=[{"title": 21, "part": None}],
            docket_ids=["FDA-2026-N-0042"],
            publication_date="2026-11-20",
            comments_close_on="2026-12-18",
        ),
    ]


def _numbers(records):
    return [record["document_number"] for record in records]


def test_build_index_normalises_documents_and_tables():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    assert index["as_of"] == AS_OF
    assert index["document_count"] == 4
    assert list(index["documents"]) == ["2026-23001", "2026-24512", "2026-25100", "2026-25200"]
    assert index["documents"]["2026-23001"] == {
        "document_number": "2026-23001",
        "title": "Document 2026-23001",
        "document_type": "rule",
        "agency_slugs": ["environmental-protection-agency"],
        "cfr_references": [{"title": 40, "part": 52}, {"title": 40, "part": 60}],
        "docket_ids": ["EPA-HQ-OAR-2025-0900"],
        "publication_date": "2026-10-15",
        "comments_close_on": None,
        "comment_status": "no_deadline",
    }
    assert index["by_agency"] == {
        "environmental-protection-agency": ["2026-23001", "2026-24512"],
        "federal-aviation-administration": ["2026-25100"],
        "food-and-drug-administration": ["2026-25200"],
        "transportation-department": ["2026-25100"],
    }
    assert index["by_cfr_title"] == {
        "14": ["2026-25100"],
        "21": ["2026-25200"],
        "40": ["2026-23001", "2026-24512"],
    }
    assert index["by_cfr_part"] == {
        "14 CFR 39": ["2026-25100"],
        "40 CFR 52": ["2026-23001", "2026-24512"],
        "40 CFR 60": ["2026-23001"],
    }
    assert index["by_docket"]["FDA-2026-N-0042"] == ["2026-25200"]
    assert index["by_document_type"] == {
        "notice": ["2026-25100"],
        "proposed_rule": ["2026-24512", "2026-25200"],
        "rule": ["2026-23001"],
    }
    assert index["by_comment_status"] == {
        "closed": ["2026-25100"],
        "no_deadline": ["2026-23001"],
        "open": ["2026-24512", "2026-25200"],
    }
    json.dumps(index)


def test_index_is_independent_of_input_order():
    corpus = _corpus()
    forward = build_agency_index(corpus, as_of=AS_OF)
    backward = build_agency_index(list(reversed(corpus)), as_of=AS_OF)
    assert json.dumps(forward) == json.dumps(backward)


def test_comment_status_boundaries():
    index = build_agency_index([_doc("A", comments_close_on="2026-12-18")], as_of="2026-12-18")
    assert index["documents"]["A"]["comment_status"] == "open"
    index = build_agency_index([_doc("A", comments_close_on="2026-12-18")], as_of="2026-12-19")
    assert index["documents"]["A"]["comment_status"] == "closed"


def test_as_of_accepts_date_and_datetime():
    by_date = build_agency_index(_corpus(), as_of=date(2026, 12, 18))
    by_datetime = build_agency_index(_corpus(), as_of=datetime(2026, 12, 18, 23, 0))
    assert by_date == by_datetime == build_agency_index(_corpus(), as_of=AS_OF)


def test_query_without_filters_returns_everything_in_order():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    assert _numbers(query_agency_rules(index)) == [
        "2026-23001",
        "2026-24512",
        "2026-25100",
        "2026-25200",
    ]


def test_query_by_each_filter():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    assert _numbers(query_agency_rules(index, agency="federal-aviation-administration")) == [
        "2026-25100"
    ]
    assert _numbers(query_agency_rules(index, cfr_title=40)) == ["2026-23001", "2026-24512"]
    assert _numbers(query_agency_rules(index, cfr_title="40", cfr_part="60")) == ["2026-23001"]
    assert _numbers(query_agency_rules(index, cfr_title=21)) == ["2026-25200"]
    assert _numbers(query_agency_rules(index, docket_id="faa-2026-1234")) == ["2026-25100"]
    assert _numbers(query_agency_rules(index, document_type="proposed_rule")) == [
        "2026-24512",
        "2026-25200",
    ]
    assert _numbers(query_agency_rules(index, comment_status="closed")) == ["2026-25100"]
    assert _numbers(query_agency_rules(index, comment_status="no_deadline")) == ["2026-23001"]


def test_query_combines_filters_with_and():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    open_epa = query_agency_rules(
        index, agency="environmental-protection-agency", comment_status="open"
    )
    assert _numbers(open_epa) == ["2026-24512"]
    assert query_agency_rules(index, agency="environmental-protection-agency", cfr_title=14) == []


def test_query_normalises_agency_name_to_slug():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    assert _numbers(query_agency_rules(index, agency="Food and Drug Administration")) == [
        "2026-25200"
    ]


def test_query_unknown_keys_return_empty():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    assert query_agency_rules(index, agency="unknown-agency") == []
    assert query_agency_rules(index, docket_id="NONE-0000") == []
    assert query_agency_rules(index, cfr_title=50, cfr_part=17) == []


def test_query_results_are_copies():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    result = query_agency_rules(index, docket_id="FAA-2026-1234")
    result[0]["agency_slugs"].append("changed")
    assert index["documents"]["2026-25100"]["agency_slugs"] == [
        "federal-aviation-administration",
        "transportation-department",
    ]


def test_query_rejects_invalid_filters():
    index = build_agency_index(_corpus(), as_of=AS_OF)
    with pytest.raises(ValueError, match="cfr_part: requires cfr_title"):
        query_agency_rules(index, cfr_part=52)
    with pytest.raises(ValueError, match="comment_status"):
        query_agency_rules(index, comment_status="pending")
    with pytest.raises(ValueError, match="document_type"):
        query_agency_rules(index, document_type="Proposed Rule")
    with pytest.raises(ValueError, match="cfr_title"):
        query_agency_rules(index, cfr_title=0)


def test_agency_slug_falls_back_to_name_and_strings():
    index = build_agency_index(
        [
            _doc(
                "A",
                agencies=[
                    {"raw_name": "DEPARTMENT OF COMMERCE"},
                    {"name": "National Oceanic and Atmospheric Administration"},
                    "Bureau of Industry & Security",
                ],
            )
        ],
        as_of=AS_OF,
    )
    assert index["documents"]["A"]["agency_slugs"] == [
        "bureau-of-industry-security",
        "department-of-commerce",
        "national-oceanic-and-atmospheric-administration",
    ]


def test_optional_fields_may_be_missing():
    document = {"document_number": "B", "title": "Notice of Meeting", "type": "notice"}
    record = build_agency_index([document], as_of=AS_OF)["documents"]["B"]
    assert record == {
        "document_number": "B",
        "title": "Notice of Meeting",
        "document_type": "notice",
        "agency_slugs": [],
        "cfr_references": [],
        "docket_ids": [],
        "publication_date": None,
        "comments_close_on": None,
        "comment_status": "no_deadline",
    }


def test_cfr_and_docket_values_are_normalised_and_deduplicated():
    record = build_agency_index(
        [
            _doc(
                "C",
                cfr_references=[
                    {"title": "40", "part": "52"},
                    {"title": 40, "part": 52},
                    {"title": 40},
                ],
                docket_ids=[" epa-hq-oar-2026-0101 ", "EPA-HQ-OAR-2026-0101"],
            )
        ],
        as_of=AS_OF,
    )["documents"]["C"]
    assert record["cfr_references"] == [{"title": 40, "part": None}, {"title": 40, "part": 52}]
    assert record["docket_ids"] == ["EPA-HQ-OAR-2026-0101"]


def test_empty_corpus():
    index = build_agency_index([], as_of=AS_OF)
    assert index["document_count"] == 0
    assert index["by_comment_status"] == {"closed": [], "no_deadline": [], "open": []}
    assert query_agency_rules(index, comment_status="open") == []


def test_identical_duplicates_are_indexed_once():
    index = build_agency_index([_doc("D"), _doc("D")], as_of=AS_OF)
    assert index["document_count"] == 1
    assert index["by_agency"]["environmental-protection-agency"] == ["D"]


def test_conflicting_duplicates_are_rejected():
    with pytest.raises(ValueError, match="conflicting duplicate of D"):
        build_agency_index([_doc("D"), _doc("D", title="Revised")], as_of=AS_OF)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"type": "Presidential Document"}, "unsupported document type"),
        ({"type": None}, "type: must be a non-empty string"),
        ({"document_number": " "}, "document_number"),
        ({"title": None}, "title"),
        ({"comments_close_on": "12/31/2026"}, "comments_close_on: must be an ISO 8601 date"),
        ({"publication_date": "not-a-date"}, "publication_date"),
        ({"cfr_references": [{"title": -1, "part": 1}]}, "cfr_references\\[0\\].title"),
        ({"cfr_references": [{"title": 40, "part": True}]}, "cfr_references\\[0\\].part"),
        ({"cfr_references": ["40 CFR 52"]}, "cfr_references\\[0\\]: must be an object"),
        ({"docket_ids": "EPA-HQ-OAR-2026-0101"}, "docket_ids: must be a list"),
        ({"agencies": [{"slug": "---"}]}, "agencies\\[0\\]: must contain letters or digits"),
    ],
)
def test_invalid_documents_are_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        build_agency_index([_doc("E", **overrides)], as_of=AS_OF)


def test_invalid_inputs_are_rejected():
    with pytest.raises(ValueError, match="documents: must be a list"):
        build_agency_index("2026-24512", as_of=AS_OF)
    with pytest.raises(ValueError, match="documents\\[0\\]: must be an object"):
        build_agency_index(["2026-24512"], as_of=AS_OF)
    with pytest.raises(ValueError, match="as_of"):
        build_agency_index([], as_of="tomorrow")
