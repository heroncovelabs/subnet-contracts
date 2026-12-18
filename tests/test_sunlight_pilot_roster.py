import dataclasses
import re

import pytest

from subnet_contracts.sunlight.pilot_roster import (
    PILOT_JURISDICTIONS,
    TIERS,
    Jurisdiction,
    get_jurisdiction,
    list_by_tier,
)

EXPECTED_LOCAL = [
    "ny-village-tuxedo-park",
    "ny-town-tuxedo",
    "ny-town-east-hampton-montauk",
    "ny-county-suffolk",
    "ny-nyc-cb7-upper-west-side",
    "ny-nyc-city-council",
    "sc-town-bluffton",
    "wy-town-jackson",
    "wy-county-teton",
]
EXPECTED_STATE = ["state-ny", "state-sc", "state-fl", "state-wy"]
EXPECTED_FEDERAL = [
    "cd-ny-18",
    "cd-ny-01",
    "cd-ny-12",
    "cd-sc-01",
    "cd-wy-al",
    "fed-ruleclock",
    "fed-contracttrail",
]


def _ids(entries):
    return [j.jurisdiction_id for j in entries]


def test_roster_is_complete_and_canonically_ordered():
    assert _ids(PILOT_JURISDICTIONS) == EXPECTED_LOCAL + EXPECTED_STATE + EXPECTED_FEDERAL
    assert len(PILOT_JURISDICTIONS) == 20


def test_ids_are_unique_slugs():
    ids = _ids(PILOT_JURISDICTIONS)
    assert len(set(ids)) == len(ids)
    for jid in ids:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", jid)


def test_every_entry_has_valid_fields():
    for j in PILOT_JURISDICTIONS:
        assert isinstance(j, Jurisdiction)
        assert j.tier in TIERS
        assert j.name and j.name == j.name.strip()
        assert j.kind
        assert j.state is None or j.state in {"NY", "SC", "FL", "WY"}


@pytest.mark.parametrize(
    ("tier", "expected"),
    [("local", EXPECTED_LOCAL), ("state", EXPECTED_STATE), ("federal", EXPECTED_FEDERAL)],
)
def test_list_by_tier(tier, expected):
    entries = list_by_tier(tier)
    assert isinstance(entries, tuple)
    assert _ids(entries) == expected
    assert all(j.tier == tier for j in entries)


def test_tiers_partition_roster():
    combined = [j for tier in TIERS for j in list_by_tier(tier)]
    assert combined == list(PILOT_JURISDICTIONS)


def test_list_by_tier_is_deterministic():
    assert list_by_tier("federal") == list_by_tier("federal")


@pytest.mark.parametrize("tier", ["Local", " state", "county", ""])
def test_list_by_tier_rejects_unknown_tier(tier):
    with pytest.raises(ValueError):
        list_by_tier(tier)


@pytest.mark.parametrize("tier", [None, 1, b"local", ["local"]])
def test_list_by_tier_rejects_non_string(tier):
    with pytest.raises(TypeError):
        list_by_tier(tier)


def test_get_jurisdiction_local_entries():
    tp = get_jurisdiction("ny-village-tuxedo-park")
    assert (tp.name, tp.tier, tp.kind, tp.state) == (
        "Village of Tuxedo Park",
        "local",
        "village",
        "NY",
    )
    assert get_jurisdiction("ny-town-east-hampton-montauk").name == "Montauk / Town of East Hampton"
    assert get_jurisdiction("ny-nyc-cb7-upper-west-side").kind == "community_board"
    assert get_jurisdiction("sc-town-bluffton").state == "SC"
    assert get_jurisdiction("wy-county-teton").kind == "county"


def test_get_jurisdiction_state_entries():
    assert {get_jurisdiction(jid).state for jid in EXPECTED_STATE} == {"NY", "SC", "FL", "WY"}
    assert get_jurisdiction("state-fl").name == "State of Florida"


def test_congressional_districts():
    districts = [j for j in list_by_tier("federal") if j.kind == "congressional_district"]
    assert [j.name.rsplit(" ", 1)[-1] for j in districts[:4]] == [
        "NY-18",
        "NY-01",
        "NY-12",
        "SC-01",
    ]
    assert "WY-AL" in districts[4].name
    assert [j.state for j in districts] == ["NY", "NY", "NY", "SC", "WY"]


def test_federal_record_feeds_are_nationwide():
    ruleclock = get_jurisdiction("fed-ruleclock")
    contracttrail = get_jurisdiction("fed-contracttrail")
    assert ruleclock.kind == contracttrail.kind == "record_feed"
    assert ruleclock.state is None and contracttrail.state is None
    assert "Federal Register" in ruleclock.name and "Regulations.gov" in ruleclock.name
    assert "USASpending" in contracttrail.name


def test_get_jurisdiction_returns_roster_instance():
    for j in PILOT_JURISDICTIONS:
        assert get_jurisdiction(j.jurisdiction_id) is j


@pytest.mark.parametrize("jid", ["", "NY-TOWN-TUXEDO", " ny-town-tuxedo", "cd-ny-02", "state-ca"])
def test_get_jurisdiction_unknown_id(jid):
    with pytest.raises(KeyError):
        get_jurisdiction(jid)


@pytest.mark.parametrize("jid", [None, 18, b"state-ny"])
def test_get_jurisdiction_rejects_non_string(jid):
    with pytest.raises(TypeError):
        get_jurisdiction(jid)


def test_roster_is_locked():
    assert isinstance(PILOT_JURISDICTIONS, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        PILOT_JURISDICTIONS[0].name = "changed"


def test_names_carry_no_partisan_labels():
    banned = re.compile(r"\b(democrat\w*|republican\w*|gop|liberal|conservative|partisan)\b", re.I)
    for j in PILOT_JURISDICTIONS:
        assert not banned.search(j.name)
