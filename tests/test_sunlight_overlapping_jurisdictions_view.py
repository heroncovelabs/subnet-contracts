import json

import pytest

from subnet_contracts.canonical_json import canonical_dumps
from subnet_contracts.sunlight.overlapping_jurisdictions_view import (
    LEVELS,
    METHODOLOGY_VERSION,
    NATIONWIDE_FEED_IDS,
    build_overlapping_jurisdictions_view,
    render_overlapping_jurisdictions_markdown,
    view_json,
)
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

ROSTER_ORDER = {j.jurisdiction_id: i for i, j in enumerate(PILOT_JURISDICTIONS)}


def _ids(view):
    return [item["jurisdiction_id"] for item in view["jurisdictions"]]


def _levels(view):
    return [item["level"] for item in view["jurisdictions"]]


def test_tuxedo_park_covers_village_town_state_district_and_feeds():
    view = build_overlapping_jurisdictions_view("Tuxedo Park")
    assert view["methodology_version"] == METHODOLOGY_VERSION
    assert view["location"] == "tuxedo park"
    assert view["state"] == "NY"
    assert view["places"] == ["tuxedo-park"]
    assert _ids(view) == [
        "ny-village-tuxedo-park",
        "ny-town-tuxedo",
        "state-ny",
        "cd-ny-18",
        "fed-ruleclock",
        "fed-contracttrail",
    ]
    assert _levels(view) == ["local", "local", "state", "federal", "federal", "federal"]


def test_montauk_includes_suffolk_county_level():
    view = build_overlapping_jurisdictions_view("Montauk")
    assert view["state"] == "NY"
    assert _ids(view) == [
        "ny-town-east-hampton-montauk",
        "ny-county-suffolk",
        "state-ny",
        "cd-ny-01",
        "fed-ruleclock",
        "fed-contracttrail",
    ]
    assert _levels(view) == ["local", "county", "state", "federal", "federal", "federal"]
    county = view["levels"][1]
    assert county["level"] == "county"
    assert county["label"] == "County"
    assert [item["jurisdiction_id"] for item in county["jurisdictions"]] == ["ny-county-suffolk"]


def test_upper_west_side_includes_community_board_and_city_council():
    view = build_overlapping_jurisdictions_view("Upper West Side")
    assert _ids(view) == [
        "ny-nyc-cb7-upper-west-side",
        "ny-nyc-city-council",
        "state-ny",
        "cd-ny-12",
        "fed-ruleclock",
        "fed-contracttrail",
    ]
    assert view["places"] == ["upper-west-side"]


def test_uws_alias_matches_upper_west_side():
    assert _ids(build_overlapping_jurisdictions_view("UWS")) == _ids(
        build_overlapping_jurisdictions_view("upper west side")
    )


def test_bluffton_sc_qualified_and_unqualified_agree():
    qualified = build_overlapping_jurisdictions_view("Bluffton, SC")
    unqualified = build_overlapping_jurisdictions_view("Bluffton")
    assert qualified["state"] == "SC"
    assert _ids(qualified) == [
        "sc-town-bluffton",
        "state-sc",
        "cd-sc-01",
        "fed-ruleclock",
        "fed-contracttrail",
    ]
    assert _ids(qualified) == _ids(unqualified)


def test_jackson_hole_wy_covers_town_county_state_and_at_large_district():
    view = build_overlapping_jurisdictions_view("Jackson Hole, WY")
    assert view["state"] == "WY"
    assert _ids(view) == [
        "wy-town-jackson",
        "wy-county-teton",
        "state-wy",
        "cd-wy-al",
        "fed-ruleclock",
        "fed-contracttrail",
    ]
    assert _levels(view) == ["local", "county", "state", "federal", "federal", "federal"]


def test_teton_county_outside_jackson_has_no_town():
    view = build_overlapping_jurisdictions_view("Wilson, WY")
    assert _ids(view) == [
        "wy-county-teton",
        "state-wy",
        "cd-wy-al",
        "fed-ruleclock",
        "fed-contracttrail",
    ]
    assert "wy-town-jackson" not in _ids(view)


def test_state_only_location_yields_state_and_federal_bodies():
    view = build_overlapping_jurisdictions_view("Florida")
    assert view["state"] == "FL"
    assert _ids(view) == ["state-fl", "fed-ruleclock", "fed-contracttrail"]


def test_nationwide_feeds_are_always_present_and_last():
    for location in ("Tuxedo Park", "Montauk", "UWS", "Bluffton, SC", "Jackson Hole, WY"):
        ids = _ids(build_overlapping_jurisdictions_view(location))
        assert ids[-2:] == list(NATIONWIDE_FEED_IDS)


def test_levels_cover_every_level_in_order_and_partition_jurisdictions():
    view = build_overlapping_jurisdictions_view("Montauk")
    assert [entry["level"] for entry in view["levels"]] == list(LEVELS)
    flat = [item for entry in view["levels"] for item in entry["jurisdictions"]]
    assert flat == view["jurisdictions"]
    for entry in view["levels"]:
        for item in entry["jurisdictions"]:
            assert item["level"] == entry["level"]


def test_items_are_ordered_by_level_then_roster_order():
    view = build_overlapping_jurisdictions_view("Jackson Hole, WY")
    keys = [(LEVELS.index(item["level"]), ROSTER_ORDER[item["jurisdiction_id"]]) for item in view["jurisdictions"]]
    assert keys == sorted(keys)


def test_item_shape_matches_roster_metadata():
    view = build_overlapping_jurisdictions_view("Tuxedo Park")
    by_id = {j.jurisdiction_id: j for j in PILOT_JURISDICTIONS}
    for item in view["jurisdictions"]:
        roster = by_id[item["jurisdiction_id"]]
        assert set(item) == {"jurisdiction_id", "name", "level", "tier", "kind", "state"}
        assert item["name"] == roster.name
        assert item["tier"] == roster.tier
        assert item["kind"] == roster.kind
        assert item["state"] == roster.state
        assert item["level"] in LEVELS


def test_county_kind_maps_to_county_level():
    view = build_overlapping_jurisdictions_view("Montauk")
    county = [i for i in view["jurisdictions"] if i["kind"] == "county"]
    assert [i["level"] for i in county] == ["county"]


def test_normalisation_is_case_and_punctuation_insensitive():
    base = _ids(build_overlapping_jurisdictions_view("Tuxedo Park"))
    for variant in ("  tuxedo   park ", "TUXEDO-PARK", "Tuxedo Park, NY", "tuxedo park, new york"):
        assert _ids(build_overlapping_jurisdictions_view(variant)) == base


def test_roster_name_queries_resolve():
    assert "ny-village-tuxedo-park" in _ids(
        build_overlapping_jurisdictions_view("Village of Tuxedo Park")
    )
    assert "ny-county-suffolk" in _ids(build_overlapping_jurisdictions_view("Suffolk County"))
    assert "ny-nyc-cb7-upper-west-side" in _ids(
        build_overlapping_jurisdictions_view("Upper West Side, Manhattan Community Board 7")
    )


def test_unknown_location_raises_value_error():
    with pytest.raises(ValueError):
        build_overlapping_jurisdictions_view("Atlantis")


def test_blank_location_raises_value_error():
    for blank in ("", "   ", "\t\n", "---"):
        with pytest.raises(ValueError):
            build_overlapping_jurisdictions_view(blank)


def test_non_string_location_raises_type_error():
    for bad in (None, 10987, b"Tuxedo Park", ["Tuxedo Park"]):
        with pytest.raises(TypeError):
            build_overlapping_jurisdictions_view(bad)


def test_ambiguous_location_raises_value_error():
    # "Jackson" is a WY place alias; qualifying with a non-matching state fails.
    with pytest.raises(ValueError):
        build_overlapping_jurisdictions_view("Bluffton, NY")


def test_ambiguous_multi_state_name_is_reported(monkeypatch):
    import subnet_contracts.sunlight.overlapping_jurisdictions_view as module

    places = module._PLACES + (
        module._Place("bluffton-ny", "NY", ("bluffton",), ("state-ny",)),
    )
    monkeypatch.setattr(module, "_PLACES", places)
    monkeypatch.setattr(module, "_NAME_INDEX", module._build_name_index())
    with pytest.raises(ValueError) as excinfo:
        module.build_overlapping_jurisdictions_view("Bluffton")
    assert "ambiguous" in str(excinfo.value)
    # Qualifying by state still resolves deterministically.
    assert module.build_overlapping_jurisdictions_view("Bluffton, SC")["state"] == "SC"
    assert module.build_overlapping_jurisdictions_view("Bluffton, NY")["state"] == "NY"


def test_view_is_deterministic_and_canonical_json_roundtrips():
    first = build_overlapping_jurisdictions_view("Montauk")
    second = build_overlapping_jurisdictions_view("Montauk")
    assert first == second
    text = view_json(first)
    assert text == canonical_dumps(second)
    assert json.loads(text) == first


def test_markdown_renders_every_body_and_escapes_text():
    view = build_overlapping_jurisdictions_view("Tuxedo Park")
    markdown = render_overlapping_jurisdictions_markdown(view)
    assert markdown.startswith("# Overlapping Jurisdictions: tuxedo park\n")
    assert "| Level | Jurisdiction | Kind | State |" in markdown
    for item in view["jurisdictions"]:
        assert item["name"] in markdown
    assert "Total bodies: 6" in markdown
    assert markdown.endswith("\n")


def test_markdown_escapes_markdown_special_characters():
    view = build_overlapping_jurisdictions_view("Tuxedo Park")
    tampered = dict(view)
    tampered["jurisdictions"] = [
        dict(view["jurisdictions"][0], name="Village | of *Tuxedo* Park")
    ]
    markdown = render_overlapping_jurisdictions_markdown(tampered)
    assert "Village \\| of \\*Tuxedo\\* Park" in markdown


def test_markdown_rejects_non_view_input():
    with pytest.raises(TypeError):
        render_overlapping_jurisdictions_markdown(["not", "a", "mapping"])
    with pytest.raises(ValueError):
        render_overlapping_jurisdictions_markdown({"methodology_version": "other"})
