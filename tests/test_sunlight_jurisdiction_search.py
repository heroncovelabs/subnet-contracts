import json

import pytest

from subnet_contracts.sunlight.jurisdiction_search import (
    LEVELS,
    lookup_jurisdictions_by_zip_or_name,
)
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

FEDERAL_FEEDS = ["fed-ruleclock", "fed-contracttrail"]


def ids(query):
    return [item["jurisdiction_id"] for item in lookup_jurisdictions_by_zip_or_name(query)]


def test_tuxedo_park_covers_village_town_state_and_district():
    assert ids("Tuxedo Park") == [
        "ny-village-tuxedo-park",
        "ny-town-tuxedo",
        "state-ny",
        "cd-ny-18",
        *FEDERAL_FEEDS,
    ]


def test_town_of_tuxedo_outside_village():
    assert ids("Southfields") == ["ny-town-tuxedo", "state-ny", "cd-ny-18", *FEDERAL_FEEDS]


def test_montauk_includes_county():
    assert ids("Montauk") == [
        "ny-town-east-hampton-montauk",
        "ny-county-suffolk",
        "state-ny",
        "cd-ny-01",
        *FEDERAL_FEEDS,
    ]


def test_zip_10024_maps_to_upper_west_side():
    assert ids("10024") == [
        "ny-nyc-cb7-upper-west-side",
        "ny-nyc-city-council",
        "state-ny",
        "cd-ny-12",
        *FEDERAL_FEEDS,
    ]


def test_zip_plus_four_and_surrounding_whitespace():
    assert ids("  10024-1234 ") == ids("10024")


def test_shared_zip_unions_all_places():
    assert ids("10987") == ids("Tuxedo Park")


def test_bluffton():
    assert ids("Bluffton") == ["sc-town-bluffton", "state-sc", "cd-sc-01", *FEDERAL_FEEDS]
    assert ids("29910") == ids("Bluffton")


def test_jackson_hole_covers_town_and_county():
    assert ids("Jackson Hole") == [
        "wy-town-jackson",
        "wy-county-teton",
        "state-wy",
        "cd-wy-al",
        *FEDERAL_FEEDS,
    ]


def test_teton_village_is_county_only():
    assert ids("Teton Village") == ["wy-county-teton", "state-wy", "cd-wy-al", *FEDERAL_FEEDS]
    assert ids("83025") == ids("Teton Village")


def test_congressional_district_ny18():
    assert ids("NY-18") == [
        "ny-village-tuxedo-park",
        "ny-town-tuxedo",
        "state-ny",
        "cd-ny-18",
        *FEDERAL_FEEDS,
    ]


@pytest.mark.parametrize("query", ["ny-1", "NY 01", "ny01", "NY-01"])
def test_district_spellings(query):
    assert ids(query) == ids("Montauk")


def test_at_large_district():
    assert ids("WY-AL") == ids("WY")


def test_state_code_returns_all_state_places():
    assert ids("WY") == [
        "wy-town-jackson",
        "wy-county-teton",
        "state-wy",
        "cd-wy-al",
        *FEDERAL_FEEDS,
    ]


def test_state_name_matches_state_code():
    assert ids("Wyoming") == ids("wy")
    assert ids("south carolina") == ids("SC")


def test_new_york_state_covers_every_ny_feed():
    assert ids("NY") == [
        "ny-village-tuxedo-park",
        "ny-town-tuxedo",
        "ny-town-east-hampton-montauk",
        "ny-nyc-cb7-upper-west-side",
        "ny-nyc-city-council",
        "ny-county-suffolk",
        "state-ny",
        "cd-ny-18",
        "cd-ny-01",
        "cd-ny-12",
        *FEDERAL_FEEDS,
    ]


def test_florida_has_state_and_federal_feeds_only():
    assert ids("FL") == ["state-fl", *FEDERAL_FEEDS]


def test_roster_name_matches():
    assert ids("Suffolk County") == ids("Montauk")
    assert ids("Village of Tuxedo Park") == ids("Tuxedo Park")
    assert ids("New York City Council") == ids("10024")


def test_case_and_punctuation_insensitive():
    assert ids("  tUxEdO   pArK!") == ids("Tuxedo Park")
    assert ids("upper-west-side") == ids("10024")


def test_state_qualifier():
    assert ids("Bluffton, SC") == ids("Bluffton")
    assert ids("Jackson, Wyoming") == ids("Jackson")
    assert ids("Bluffton, WY") == []
    assert ids("Jackson, MS") == []


@pytest.mark.parametrize(
    "query", ["", "   ", "Springfield", "90210", "1002", "NY-02", "CA-12", "TX", "123456"]
)
def test_unknown_queries_return_empty(query):
    assert lookup_jurisdictions_by_zip_or_name(query) == []


@pytest.mark.parametrize("query", [None, 10024, ["NY"], b"WY"])
def test_non_string_rejected(query):
    with pytest.raises(TypeError):
        lookup_jurisdictions_by_zip_or_name(query)


def test_result_shape_matches_roster():
    roster = {j.jurisdiction_id: j for j in PILOT_JURISDICTIONS}
    for item in lookup_jurisdictions_by_zip_or_name("Montauk"):
        assert set(item) == {"jurisdiction_id", "name", "level", "tier", "kind", "state"}
        entry = roster[item["jurisdiction_id"]]
        assert (item["name"], item["tier"], item["kind"], item["state"]) == (
            entry.name,
            entry.tier,
            entry.kind,
            entry.state,
        )
        assert item["level"] in LEVELS


def test_levels_cover_local_county_state_federal_in_order():
    levels = [item["level"] for item in lookup_jurisdictions_by_zip_or_name("Montauk")]
    assert levels == ["local", "county", "state", "federal", "federal", "federal"]


def test_deterministic_and_independent_results():
    first = lookup_jurisdictions_by_zip_or_name("Jackson Hole")
    first[0]["name"] = "mutated"
    second = lookup_jurisdictions_by_zip_or_name("Jackson Hole")
    assert second[0]["name"] == "Town of Jackson"
    assert json.dumps(second) == json.dumps(lookup_jurisdictions_by_zip_or_name("Jackson Hole"))


def test_every_roster_entry_reachable_by_state():
    reachable = set()
    for state in ("NY", "SC", "FL", "WY"):
        reachable.update(ids(state))
    assert reachable == {j.jurisdiction_id for j in PILOT_JURISDICTIONS}
