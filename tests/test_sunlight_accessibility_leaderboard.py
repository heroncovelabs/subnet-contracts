import dataclasses
import json

import pytest

from subnet_contracts.accessibility_index import DIMENSIONS, compute_accessibility_profile
from subnet_contracts.sunlight.accessibility_leaderboard import (
    METHODOLOGY_VERSION,
    TIER_LABELS,
    build_accessibility_table,
    render_accessibility_json,
    render_accessibility_markdown,
)


def _obs(**overrides):
    base = {
        "verified": True,
        "observed_at": "2026-03-01T00:00:00Z",
        "evidence_url": "https://records.example.gov/r1",
        "machine_readable": True,
        "publication_lag_days": 3,
        "change_history": "source_provided",
        "structured_export": True,
        "complete": True,
    }
    base.update(overrides)
    return base


_WEAK = {
    "machine_readable": False,
    "publication_lag_days": 90,
    "change_history": "none",
    "structured_export": False,
    "complete": False,
}


def _profile(jurisdiction_id, kind="municipality", observations=None):
    return compute_accessibility_profile(
        jurisdiction_id, kind, [_obs()] if observations is None else observations
    )


def _row(table, jurisdiction_id):
    return next(row for row in table["rows"] if row["jurisdiction_id"] == jurisdiction_id)


def _sample_table():
    return build_accessibility_table(
        {
            "federal": [_profile("fed-ruleclock", "agency", [_obs(), _obs(**_WEAK)])],
            "local": [
                _profile("ny-town-tuxedo"),
                _profile("wy-county-teton", "county", [_obs(**_WEAK)]),
            ],
            "state": [_profile("state-ny", "state", [_obs(), _obs(), _obs(**_WEAK)])],
        }
    )


def test_tiers_always_listed_in_canonical_order_with_labels():
    table = build_accessibility_table({"federal": [_profile("fed-ruleclock", "agency")]})
    assert [t["tier"] for t in table["tiers"]] == ["local", "state", "federal"]
    assert [t["label"] for t in table["tiers"]] == ["Local/County", "State", "Federal"]
    assert [t["jurisdictions"] for t in table["tiers"]] == [0, 0, 1]
    assert table["methodology_version"] == METHODOLOGY_VERSION
    assert table["dimensions"] == list(DIMENSIONS)


def test_tier_dimensions_pool_numerators_and_denominators():
    table = build_accessibility_table(
        {
            "local": [
                _profile("a", observations=[_obs()]),
                _profile("b", observations=[_obs(**_WEAK), _obs(**_WEAK), _obs()]),
            ]
        }
    )
    local = table["tiers"][0]
    readability = local["dimensions"]["machine_readability"]
    assert (readability["numerator"], readability["denominator"]) == (2, 4)
    assert readability["ratio"] == 0.5
    assert readability["status"] == "measured"
    assert local["overall"] == 0.5


def test_empty_tier_is_unknown_not_zero():
    state = build_accessibility_table({})["tiers"][1]
    assert state["overall"] is None
    for entry in state["dimensions"].values():
        assert entry == {"numerator": 0, "denominator": 0, "ratio": None, "status": "unknown"}


def test_rows_ranked_within_tier_highest_first():
    table = _sample_table()
    assert [(r["tier"], r["jurisdiction_id"], r["rank"]) for r in table["rows"]] == [
        ("local", "ny-town-tuxedo", 1),
        ("local", "wy-county-teton", 2),
        ("state", "state-ny", 1),
        ("federal", "fed-ruleclock", 1),
    ]
    assert _row(table, "ny-town-tuxedo")["overall"] == 1.0
    assert _row(table, "wy-county-teton")["overall"] == 0.0
    assert _row(table, "state-ny")["overall"] == 0.6667


def test_ties_share_rank_and_order_by_id():
    table = build_accessibility_table(
        {"local": [_profile("c"), _profile("b"), _profile("a", observations=[_obs(**_WEAK)])]}
    )
    assert [(r["jurisdiction_id"], r["rank"]) for r in table["rows"]] == [
        ("b", 1),
        ("c", 1),
        ("a", 3),
    ]


def test_unmeasured_jurisdiction_is_unranked_and_last():
    table = build_accessibility_table(
        {"state": [_profile("state-aa", "state", []), _profile("state-zz", "state")]}
    )
    assert [(r["jurisdiction_id"], r["rank"]) for r in table["rows"]] == [
        ("state-zz", 1),
        ("state-aa", 0),
    ]
    unmeasured = _row(table, "state-aa")
    assert unmeasured["overall"] is None
    assert set(unmeasured["dimensions"].values()) == {None}


def test_overall_averages_only_measured_dimensions():
    profile = _profile("a", observations=[{"verified": True, "machine_readable": True, "complete": False}])
    row = build_accessibility_table({"local": [profile]})["rows"][0]
    assert row["dimensions"]["machine_readability"] == 1.0
    assert row["dimensions"]["completeness"] == 0.0
    assert row["dimensions"]["timeliness"] is None
    assert row["overall"] == 0.5


def test_ratios_are_rounded():
    profile = _profile("a", observations=[_obs(), _obs(**_WEAK), _obs(**_WEAK)])
    row = build_accessibility_table({"local": [profile]})["rows"][0]
    assert row["dimensions"]["machine_readability"] == 0.3333


def test_json_is_canonical_and_deterministic():
    first = render_accessibility_json(_sample_table())
    second = render_accessibility_json(_sample_table())
    assert first == second
    assert json.loads(first) == _sample_table()
    assert ": " not in first and ", " not in first
    assert first.index('"dimensions"') < first.index('"index_methodology_version"')


def test_input_order_does_not_change_output():
    profiles = [_profile("b"), _profile("a", observations=[_obs(**_WEAK)]), _profile("c")]
    forward = build_accessibility_table({"local": profiles, "state": []})
    backward = build_accessibility_table({"state": [], "local": list(reversed(profiles))})
    assert render_accessibility_json(forward) == render_accessibility_json(backward)


def test_markdown_tables():
    markdown = render_accessibility_markdown(_sample_table())
    assert markdown.endswith("\n")
    assert "## Tier comparison" in markdown
    assert "## Jurisdictions" in markdown
    assert "| Local/County | 2 | 50.00% | 50.00% | 50.00% | 50.00% | 50.00% | 50.00% |" in markdown
    assert "| Federal | 1 | 50.00% |" in markdown
    assert (
        "| State | 1 | state-ny | state | 66.67% | 66.67% | 66.67% | 66.67% | 66.67% | 66.67% |"
        in markdown
    )
    assert render_accessibility_markdown(_sample_table()) == markdown


def test_markdown_reports_unknown_and_unranked():
    table = build_accessibility_table({"federal": [_profile("fed-contracttrail", "agency", [])]})
    markdown = render_accessibility_markdown(table)
    assert "| State | 0 | unknown | unknown | unknown | unknown | unknown | unknown |" in markdown
    assert "| Federal | unranked | fed-contracttrail | agency |" in markdown


def test_markdown_with_no_rows():
    markdown = render_accessibility_markdown(build_accessibility_table({}))
    assert markdown.endswith("No jurisdictions measured.\n")
    assert "| Tier | Rank |" not in markdown


def test_markdown_escapes_untrusted_ids():
    table = build_accessibility_table({"local": [_profile("x|y*<b>\n#z")]})
    markdown = render_accessibility_markdown(table)
    assert r"x\|y\*\<b\> \#z" in markdown
    assert "<b>" not in markdown
    assert r"machine\_readability" in markdown


@pytest.mark.parametrize("bad", [None, [], "local"])
def test_rejects_non_mapping(bad):
    with pytest.raises(TypeError):
        build_accessibility_table(bad)


def test_rejects_unknown_tier():
    with pytest.raises(ValueError, match="tier"):
        build_accessibility_table({"county": [_profile("a")]})


@pytest.mark.parametrize("bad", [None, "abc", {"a": 1}])
def test_rejects_non_iterable_profiles(bad):
    with pytest.raises(TypeError):
        build_accessibility_table({"local": bad})


def test_rejects_non_profile_entries():
    with pytest.raises(TypeError):
        build_accessibility_table({"local": [{"jurisdiction_id": "a"}]})


def test_rejects_duplicate_ids_across_tiers():
    with pytest.raises(ValueError, match="duplicate"):
        build_accessibility_table({"local": [_profile("a")], "state": [_profile("a", "state")]})


def test_rejects_foreign_methodology():
    profile = dataclasses.replace(_profile("a"), methodology_version="other.v9")
    with pytest.raises(ValueError, match="methodology"):
        build_accessibility_table({"local": [profile]})


def test_does_not_mutate_input():
    profiles = [_profile("b"), _profile("a")]
    build_accessibility_table({"local": profiles})
    assert [p.jurisdiction_id for p in profiles] == ["b", "a"]


def test_tier_labels_cover_roster_tiers():
    assert set(TIER_LABELS) == {"local", "state", "federal"}
