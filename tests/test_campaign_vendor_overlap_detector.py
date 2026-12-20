import dataclasses

import pytest

from subnet_contracts.sunlight.campaign_vendor_overlap_detector import (
    VendorOverlapMatch,
    detectCampaignVendorOverlap,
)


def test_exact_name_overlap_reports_both_sides():
    matches = detectCampaignVendorOverlap(
        [{"name": "Acme Paving", "record_id": "C-1"}],
        [{"vendor": "Acme Paving", "award_id": "A-1"}],
    )
    assert matches == (
        VendorOverlapMatch(
            normalized_name="acme paving",
            campaign_indices=(0,),
            campaign_ids=("C-1",),
            campaign_names=("Acme Paving",),
            award_indices=(0,),
            award_ids=("A-1",),
            award_names=("Acme Paving",),
        ),
    )


def test_normalization_folds_case_punctuation_suffixes_and_ampersand():
    matches = detectCampaignVendorOverlap(
        [
            {"contributor": "THE Smith & Jones, L.L.C."},
            {"contributor_name": "smith and jones inc"},
        ],
        [{"vendor_name": "Smith and Jones Corp."}],
    )
    assert len(matches) == 1
    match = matches[0]
    assert match.normalized_name == "smith and jones"
    assert match.campaign_indices == (0, 1)
    assert match.campaign_names == ("THE Smith & Jones, L.L.C.", "smith and jones inc")
    assert match.award_names == ("Smith and Jones Corp.",)


def test_unicode_nfkc_and_whitespace_are_normalized():
    matches = detectCampaignVendorOverlap(
        [{"payee": "ＡＣＭＥ   Builders"}],
        [{"name": "  acme\tbuilders  "}],
    )
    assert [m.normalized_name for m in matches] == ["acme builders"]
    assert matches[0].award_names == ("acme builders",)


def test_no_overlap_returns_empty_tuple():
    assert detectCampaignVendorOverlap([{"name": "Alpha"}], [{"vendor": "Beta"}]) == ()


def test_empty_inputs_return_empty_tuple():
    assert detectCampaignVendorOverlap([], []) == ()
    assert detectCampaignVendorOverlap([{"name": "Alpha"}], []) == ()
    assert detectCampaignVendorOverlap([], [{"vendor": "Alpha"}]) == ()


def test_matches_are_sorted_by_normalized_name_and_group_all_records():
    campaign = [
        {"name": "Zeta Supply", "id": "c1"},
        {"name": "Alpha Works"},
        {"name": "Zeta Supply LLC", "id": "c3"},
        {"name": "Unrelated"},
    ]
    awards = [
        {"vendor": "Zeta Supply", "id": 10},
        {"vendor": "Alpha Works Inc"},
        {"vendor": "alpha works", "contract_id": "K-9"},
    ]
    matches = detectCampaignVendorOverlap(campaign, awards)
    assert [m.normalized_name for m in matches] == ["alpha works", "zeta supply"]
    alpha, zeta = matches
    assert alpha.campaign_indices == (1,)
    assert alpha.campaign_ids == ()
    assert alpha.award_indices == (1, 2)
    assert alpha.award_ids == ("K-9",)
    assert zeta.campaign_indices == (0, 2)
    assert zeta.campaign_ids == ("c1", "c3")
    assert zeta.award_ids == ("10",)


def test_result_is_deterministic_and_inputs_not_mutated():
    campaign = [{"name": "Beta Co"}, {"name": "Alpha"}]
    awards = [{"vendor": "Alpha"}, {"vendor": "Beta"}]
    snapshot = ([dict(r) for r in campaign], [dict(a) for a in awards])
    first = detectCampaignVendorOverlap(campaign, awards)
    second = detectCampaignVendorOverlap(iter(campaign), tuple(awards))
    assert first == second
    assert (campaign, awards) == snapshot


def test_leading_the_and_suffix_only_names_are_kept_sensibly():
    matches = detectCampaignVendorOverlap(
        [{"name": "The"}, {"name": "Company"}],
        [{"vendor": "the"}, {"vendor": "COMPANY"}],
    )
    assert [m.normalized_name for m in matches] == ["company", "the"]


def test_distinct_spellings_are_deduplicated_in_order():
    matches = detectCampaignVendorOverlap(
        [{"name": "Acme"}, {"name": "Acme"}, {"name": "ACME Inc"}],
        [{"vendor": "acme"}],
    )
    assert matches[0].campaign_names == ("Acme", "ACME Inc")
    assert matches[0].campaign_indices == (0, 1, 2)


def test_to_dict_and_frozen():
    (match,) = detectCampaignVendorOverlap([{"name": "Acme"}], [{"vendor": "Acme"}])
    assert match.to_dict() == {
        "normalized_name": "acme",
        "campaign_indices": [0],
        "campaign_ids": [],
        "campaign_names": ["Acme"],
        "award_indices": [0],
        "award_ids": [],
        "award_names": ["Acme"],
    }
    with pytest.raises(dataclasses.FrozenInstanceError):
        match.normalized_name = "other"  # type: ignore[misc]


@pytest.mark.parametrize("bad", [None, "Acme", {"name": "Acme"}, b"x", 5])
def test_non_iterable_inputs_raise_type_error(bad):
    with pytest.raises(TypeError):
        detectCampaignVendorOverlap(bad, [])
    with pytest.raises(TypeError):
        detectCampaignVendorOverlap([], bad)


def test_non_mapping_record_raises_type_error():
    with pytest.raises(TypeError, match=r"campaignRecords\[0\]"):
        detectCampaignVendorOverlap(["Acme"], [])


def test_non_string_key_raises_type_error():
    with pytest.raises(TypeError, match="keys must be strings"):
        detectCampaignVendorOverlap([], [{1: "x", "vendor": "Acme"}])


def test_missing_name_raises_value_error():
    with pytest.raises(ValueError, match="must include a name field"):
        detectCampaignVendorOverlap([{"record_id": "C-1"}], [])
    with pytest.raises(ValueError, match="must include a name field"):
        detectCampaignVendorOverlap([], [{"vendor": None}])


@pytest.mark.parametrize("name", ["", "   ", "!!!"])
def test_blank_or_symbol_only_name_raises_value_error(name):
    with pytest.raises(ValueError):
        detectCampaignVendorOverlap([{"name": name}], [])


def test_non_string_name_raises_type_error():
    with pytest.raises(TypeError, match="must be a string"):
        detectCampaignVendorOverlap([], [{"vendor": 42}])


def test_duplicate_identifiers_raise_value_error():
    with pytest.raises(ValueError, match="duplicate"):
        detectCampaignVendorOverlap(
            [{"name": "A", "record_id": "X"}, {"name": "B", "transaction_id": "X"}], []
        )
    with pytest.raises(ValueError, match="duplicate"):
        detectCampaignVendorOverlap([], [{"vendor": "A", "id": 1}, {"vendor": "B", "id": "1"}])


def test_same_identifier_across_sides_is_allowed():
    matches = detectCampaignVendorOverlap(
        [{"name": "Acme", "id": "1"}], [{"vendor": "Acme", "id": "1"}]
    )
    assert matches[0].campaign_ids == ("1",)
    assert matches[0].award_ids == ("1",)


@pytest.mark.parametrize("bad_id", [True, 1.5, ["x"]])
def test_invalid_identifier_type_raises_type_error(bad_id):
    with pytest.raises(TypeError):
        detectCampaignVendorOverlap([{"name": "Acme", "id": bad_id}], [])


@pytest.mark.parametrize("bad_id", ["", "  ", "a\nb"])
def test_invalid_identifier_value_raises_value_error(bad_id):
    with pytest.raises(ValueError):
        detectCampaignVendorOverlap([], [{"vendor": "Acme", "award_id": bad_id}])
