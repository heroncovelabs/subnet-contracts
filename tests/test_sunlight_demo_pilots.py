import json
import re
from datetime import date, datetime
from urllib.parse import urlsplit

import pytest

from subnet_contracts.sunlight.demo_pilots import (
    DEMO_SCHEMA_VERSION,
    build_pilot_demo_snapshots,
)
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

DISTRICTS = ("cd-ny-18", "cd-ny-01", "cd-ny-12", "cd-sc-01", "cd-wy-al")
FEEDS = ("fed-ruleclock", "fed-contracttrail")


def _all_items(snapshots):
    return [
        item
        for entry in snapshots["jurisdictions"].values()
        for item in entry["items"]
    ]


@pytest.fixture
def snapshots():
    return build_pilot_demo_snapshots()


def test_top_level_shape(snapshots):
    assert isinstance(snapshots, dict)
    assert snapshots["schema_version"] == DEMO_SCHEMA_VERSION
    assert snapshots["illustrative"] is True
    assert "official source" in snapshots["notice"]


def test_jurisdictions_follow_roster_order_and_metadata(snapshots):
    jurisdictions = snapshots["jurisdictions"]
    assert list(jurisdictions) == [j.jurisdiction_id for j in PILOT_JURISDICTIONS]
    for roster_entry in PILOT_JURISDICTIONS:
        entry = jurisdictions[roster_entry.jurisdiction_id]
        assert entry["name"] == roster_entry.name
        assert entry["tier"] == roster_entry.tier
        assert entry["state"] == roster_entry.state


def test_every_non_feed_jurisdiction_has_items(snapshots):
    for jurisdiction_id, entry in snapshots["jurisdictions"].items():
        if jurisdiction_id in FEEDS:
            assert entry["items"] == []
        else:
            assert entry["items"], jurisdiction_id


@pytest.mark.parametrize(
    "jurisdiction_id",
    [
        "ny-village-tuxedo-park",
        "ny-town-tuxedo",
        "ny-town-east-hampton-montauk",
        "ny-nyc-cb7-upper-west-side",
        "ny-nyc-city-council",
        "sc-town-bluffton",
        "wy-town-jackson",
        "wy-county-teton",
    ],
)
def test_named_local_pilots_are_covered(snapshots, jurisdiction_id):
    items = snapshots["jurisdictions"][jurisdiction_id]["items"]
    assert items
    assert all(item["jurisdiction_id"] == jurisdiction_id for item in items)


@pytest.mark.parametrize("state", ["NY", "SC", "FL", "WY"])
def test_state_bills_present(snapshots, state):
    items = snapshots["jurisdictions"][f"state-{state.lower()}"]["items"]
    assert [item["record_type"] for item in items] == ["state_bill"]
    assert items[0]["before"]["record"]["bill_no"] == items[0]["after"]["record"]["bill_no"]


@pytest.mark.parametrize("district", DISTRICTS)
def test_each_district_has_ruleclock_and_contracttrail(snapshots, district):
    items = snapshots["jurisdictions"][district]["items"]
    assert sorted(item["feed_id"] for item in items) == sorted(FEEDS)
    for item in items:
        host = urlsplit(item["source_url"]).hostname
        if item["feed_id"] == "fed-ruleclock":
            assert item["record_type"] == "federal_rulemaking"
            assert host == "www.regulations.gov"
            assert "comment_close" in item["after"]["record"]
        else:
            assert item["record_type"] == "federal_award"
            assert host == "www.usaspending.gov"
            assert item["after"]["record"]["obligated_usd"] > 0


def test_feed_id_only_on_federal_district_items(snapshots):
    for item in _all_items(snapshots):
        assert ("feed_id" in item) == (item["jurisdiction_id"] in DISTRICTS)


def test_item_fields_and_types(snapshots):
    required = {
        "item_id",
        "jurisdiction_id",
        "record_type",
        "title",
        "source_url",
        "before",
        "after",
        "changed_fields",
    }
    for item in _all_items(snapshots):
        assert required <= set(item)
        for key in ("item_id", "record_type", "title", "source_url"):
            assert isinstance(item[key], str) and item[key].strip()
        assert re.fullmatch(r"[a-z0-9-]+", item["item_id"])
        for side in ("before", "after"):
            assert set(item[side]) == {"retrieved_at", "record"}
            assert isinstance(item[side]["record"], dict) and item[side]["record"]


def test_item_ids_unique(snapshots):
    ids = [item["item_id"] for item in _all_items(snapshots)]
    assert len(ids) == len(set(ids))


def test_source_urls_are_https(snapshots):
    for item in _all_items(snapshots):
        parts = urlsplit(item["source_url"])
        assert parts.scheme == "https"
        assert parts.hostname


def test_retrieved_at_is_utc_and_after_follows_before(snapshots):
    for item in _all_items(snapshots):
        stamps = []
        for side in ("before", "after"):
            text = item[side]["retrieved_at"]
            assert text.endswith("Z")
            stamps.append(datetime.fromisoformat(text[:-1] + "+00:00"))
        assert stamps[0] < stamps[1], item["item_id"]


def test_date_fields_are_iso_dates(snapshots):
    for item in _all_items(snapshots):
        for side in ("before", "after"):
            for key, value in item[side]["record"].items():
                if key.endswith(("_date", "_deadline", "_close")):
                    date.fromisoformat(value)


def test_changed_fields_match_record_diff(snapshots):
    for item in _all_items(snapshots):
        before = item["before"]["record"]
        after = item["after"]["record"]
        expected = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        assert item["changed_fields"] == expected
        assert item["changed_fields"], f"{item['item_id']} shows no change"


def test_specific_changes(snapshots):
    by_id = {item["item_id"]: item for item in _all_items(snapshots)}
    tuxedo_park = by_id["tuxedo-park-bot-agenda-2026-11"]
    assert tuxedo_park["changed_fields"] == ["agenda_items", "attachments", "status"]
    town_budget = by_id["town-tuxedo-budget-2027"]
    assert "public_hearing_date" not in town_budget["changed_fields"]
    assert town_budget["after"]["record"]["stage"] == "adopted"
    shoreline = by_id["ny01-contracttrail-shoreline-protection"]
    assert "obligated_usd" not in shoreline["changed_fields"]


def test_no_personal_or_partisan_content(snapshots):
    text = json.dumps(snapshots).lower()
    for word in ("democrat", "republican", "gop", "liberal", "conservative", "sponsor_name"):
        assert word not in text


def test_json_serialisable_roundtrip(snapshots):
    assert json.loads(json.dumps(snapshots)) == snapshots


def test_deterministic_across_calls():
    first = json.dumps(build_pilot_demo_snapshots(), sort_keys=True)
    second = json.dumps(build_pilot_demo_snapshots(), sort_keys=True)
    assert first == second


def test_mutating_result_does_not_leak_into_later_calls():
    first = build_pilot_demo_snapshots()
    item = first["jurisdictions"]["state-ny"]["items"][0]
    item["before"]["record"]["status"] = "tampered"
    item["changed_fields"].append("tampered")
    first["jurisdictions"]["sc-town-bluffton"]["items"].clear()

    second = build_pilot_demo_snapshots()
    fresh = second["jurisdictions"]["state-ny"]["items"][0]
    assert fresh["before"]["record"]["status"] == "in_committee"
    assert "tampered" not in fresh["changed_fields"]
    assert second["jurisdictions"]["sc-town-bluffton"]["items"]
