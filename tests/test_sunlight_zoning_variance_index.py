import dataclasses
import json

import pytest

from subnet_contracts.sunlight.zoning_variance_index import (
    APPLICATION_TYPES,
    LINK_BASES,
    ZoningDocketEntry,
    filter_open_dockets,
    index_zoning_dockets,
    normalize_parcel,
)


def entry(docket_id, **overrides):
    fields = {
        "docket_id": docket_id,
        "board": "zba",
        "application_type": "area_variance",
        "parcel": "12.-3-45",
        "parcel_link": "official_id",
        "status": "pending",
    }
    fields.update(overrides)
    return ZoningDocketEntry(**fields)


DOCKETS = [
    entry("ZBA-2024-07", hearings=("2024-05-02", "2024-04-04"), status="adjourned"),
    entry("PB-2024-03", board="planning_board", application_type="site_plan",
          parcel="123.04-1-7.1", status="approved_with_conditions", hearings=("2024-02-12",)),
    entry("ZBA-2024-02", application_type="use_variance", parcel="012.-03-045",
          parcel_link="inferred_match", status="denied", hearings=("2024-01-10",)),
    entry("PB-2024-09", board="planning_board", application_type="special_permit",
          parcel="200-1-1", parcel_link="inferred_match", status="scheduled"),
]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("12.-3-45", "12.-3-45"),
        ("012.-03-045", "12.-3-45"),
        (" 123.04 - 1 - 7.1 ", "123.4-1-7.1"),
        ("5-a-12b", "5-A-12B"),
    ],
)
def test_normalize_parcel(raw, expected):
    assert normalize_parcel(raw) == expected


@pytest.mark.parametrize("raw", ["12-3", "1-2-3-4", "", "12--45", "12-3-4/5"])
def test_normalize_parcel_rejects_malformed(raw):
    with pytest.raises(ValueError):
        normalize_parcel(raw)


def test_normalize_parcel_rejects_non_string():
    with pytest.raises(TypeError):
        normalize_parcel(12345)


def test_entry_normalizes_fields():
    item = entry(" ZBA-1 ", parcel="01-02-03", hearings=["2024-03-01", "2024-01-05", "2024-03-01"])
    assert item.docket_id == "ZBA-1"
    assert item.parcel == "1-2-3"
    assert item.hearings == ("2024-01-05", "2024-03-01")
    assert item.is_open


def test_entry_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry("ZBA-1").status = "approved"


@pytest.mark.parametrize(
    "overrides",
    [
        {"board": "town_board"},
        {"application_type": "rezoning"},
        {"parcel_link": "guess"},
        {"status": "tabled"},
        {"hearings": ("2024-13-01",)},
        {"hearings": (20240101,)},
    ],
)
def test_entry_rejects_invalid_values(overrides):
    with pytest.raises(ValueError):
        entry("ZBA-1", **overrides)


def test_entry_rejects_blank_docket_id():
    with pytest.raises(ValueError):
        entry("  ")


def test_entry_rejects_string_hearings_and_bad_applicant():
    with pytest.raises(TypeError):
        entry("ZBA-1", hearings="2024-01-01")
    with pytest.raises(TypeError):
        entry("ZBA-1", applicant=42)


def test_index_groups_by_parcel_type_board_and_status():
    index = index_zoning_dockets(DOCKETS)
    assert [e["docket_id"] for e in index["entries"]] == [
        "PB-2024-03", "PB-2024-09", "ZBA-2024-02", "ZBA-2024-07",
    ]
    assert index["by_parcel"] == {
        "12.-3-45": ["ZBA-2024-02", "ZBA-2024-07"],
        "123.4-1-7.1": ["PB-2024-03"],
        "200-1-1": ["PB-2024-09"],
    }
    assert index["by_application_type"] == {
        "area_variance": ["ZBA-2024-07"],
        "site_plan": ["PB-2024-03"],
        "special_permit": ["PB-2024-09"],
        "use_variance": ["ZBA-2024-02"],
    }
    assert set(index["by_application_type"]) <= set(APPLICATION_TYPES)
    assert index["by_board"] == {
        "planning_board": ["PB-2024-03", "PB-2024-09"],
        "zba": ["ZBA-2024-02", "ZBA-2024-07"],
    }
    assert index["by_status"] == {
        "adjourned": ["ZBA-2024-07"],
        "approved_with_conditions": ["PB-2024-03"],
        "denied": ["ZBA-2024-02"],
        "scheduled": ["PB-2024-09"],
    }


def test_index_keeps_hearing_history():
    entries = {e["docket_id"]: e for e in index_zoning_dockets(DOCKETS)["entries"]}
    assert entries["ZBA-2024-07"]["hearings"] == ["2024-04-04", "2024-05-02"]
    assert entries["ZBA-2024-07"]["last_hearing"] == "2024-05-02"
    assert entries["PB-2024-09"]["hearings"] == []
    assert entries["PB-2024-09"]["last_hearing"] is None


def test_index_separates_official_and_inferred_links():
    links = index_zoning_dockets(DOCKETS)["parcel_links"]
    assert tuple(links) == LINK_BASES
    assert links["official_id"] == [
        {"docket_id": "PB-2024-03", "parcel": "123.4-1-7.1"},
        {"docket_id": "ZBA-2024-07", "parcel": "12.-3-45"},
    ]
    assert links["inferred_match"] == [
        {"docket_id": "PB-2024-09", "parcel": "200-1-1"},
        {"docket_id": "ZBA-2024-02", "parcel": "12.-3-45"},
    ]
    entries = {e["docket_id"]: e for e in index_zoning_dockets(DOCKETS)["entries"]}
    assert entries["ZBA-2024-02"]["parcel_link"] == "inferred_match"


def test_index_is_deterministic_and_json_compatible():
    forward = index_zoning_dockets(DOCKETS)
    backward = index_zoning_dockets(list(reversed(DOCKETS)))
    assert forward == backward
    assert json.loads(json.dumps(forward)) == forward


def test_index_accepts_mappings():
    index = index_zoning_dockets([
        {
            "docket_id": "ZBA-9",
            "board": "zba",
            "application_type": "area_variance",
            "parcel": "1-2-3",
            "parcel_link": "official_id",
            "status": "pending",
            "hearings": ["2024-06-01"],
            "applicant": "Jane Doe",
        }
    ])
    assert index["entries"][0]["hearings"] == ["2024-06-01"]
    assert index["entries"][0]["applicant"] == "Jane Doe"


def test_index_empty():
    index = index_zoning_dockets([])
    assert index["entries"] == []
    assert index["by_parcel"] == {}
    assert index["parcel_links"] == {"official_id": [], "inferred_match": []}


def test_index_rejects_duplicates_and_bad_input():
    with pytest.raises(ValueError, match="duplicate"):
        index_zoning_dockets([entry("ZBA-1"), entry("ZBA-1", status="denied")])
    with pytest.raises(TypeError):
        index_zoning_dockets([42])
    with pytest.raises(TypeError):
        index_zoning_dockets({"docket_id": "ZBA-1"})


def test_filter_open_dockets_all_boards():
    index = index_zoning_dockets(DOCKETS)
    open_ids = [e["docket_id"] for e in filter_open_dockets(index)]
    assert open_ids == ["PB-2024-09", "ZBA-2024-07"]


def test_filter_open_dockets_by_board():
    index = index_zoning_dockets(DOCKETS)
    assert [e["docket_id"] for e in filter_open_dockets(index, board="zba")] == ["ZBA-2024-07"]
    assert [e["docket_id"] for e in filter_open_dockets(index, board="planning_board")] == [
        "PB-2024-09"
    ]


def test_filter_open_dockets_returns_copies():
    index = index_zoning_dockets(DOCKETS)
    open_entries = filter_open_dockets(index)
    open_entries[0]["status"] = "approved"
    open_entries[1]["hearings"].append("2024-06-06")
    assert [e["docket_id"] for e in filter_open_dockets(index)] == ["PB-2024-09", "ZBA-2024-07"]
    assert filter_open_dockets(index)[1]["hearings"] == ["2024-04-04", "2024-05-02"]


def test_filter_open_dockets_none_open():
    index = index_zoning_dockets([entry("ZBA-1", status="withdrawn")])
    assert filter_open_dockets(index) == []


def test_filter_open_dockets_rejects_bad_arguments():
    index = index_zoning_dockets(DOCKETS)
    with pytest.raises(ValueError):
        filter_open_dockets(index, board="city_council")
    with pytest.raises(TypeError):
        filter_open_dockets({"by_board": {}})
