from __future__ import annotations

import dataclasses
import json
from decimal import ROUND_DOWN, Decimal, localcontext

import pytest

from subnet_contracts.sunlight.award_geographic_disparity_analyzer import (
    DEFAULT_DISPARITY_THRESHOLD,
    DEFAULT_DOMINANT_THRESHOLD,
    DEFAULT_OPTIONS,
    DisparityRecord,
    analyzeAwardGeographicDisparity,
)


def _award(region: str, amount, **overrides) -> dict:
    fields = {"region": region, "amount": amount}
    fields.update(overrides)
    return fields


def _by_region(result) -> dict[str, DisparityRecord]:
    return {record.region: record for record in result["regions"]}


def test_basic_disparity_metrics():
    result = analyzeAwardGeographicDisparity(
        [
            _award("North", "600.00"),
            _award("South", "300.00"),
            _award("East", "100.00"),
        ]
    )

    regions = result["regions"]
    assert all(isinstance(record, DisparityRecord) for record in regions)
    assert [record.region for record in regions] == ["North", "South", "East"]

    north, south, east = regions
    assert north.to_dict() == {
        "region": "North",
        "region_key": "north",
        "award_count": 1,
        "vendor_count": 0,
        "amount": "600.00",
        "share": "0.6000",
        "share_pct": "60.00",
        "relative_to_top": "1.0000",
        "is_outlier": True,
        "is_dominant": True,
        "is_flagged": True,
        "labels": ["above_average", "dominant_region", "outlier_region"],
    }
    assert north.labels == (
        "above_average",
        "dominant_region",
        "outlier_region",
    )
    assert north.is_flagged is True
    assert south.amount == "300.00"
    assert south.share == "0.3000"
    assert south.share_pct == "30.00"
    assert south.relative_to_top == "0.5000"
    assert south.labels == ("below_average",)
    assert south.is_outlier is False
    assert east.amount == "100.00"
    assert east.share == "0.1000"
    assert east.share_pct == "10.00"
    assert east.relative_to_top == "0.1667"

    concentration = result["concentration"]
    assert concentration == {
        "region_count": 3,
        "award_count": 3,
        "total_amount": "1000.00",
        "hhi": "4600.00",
        "top_region": "North",
        "top_region_key": "north",
        "top_region_share": "0.6000",
        "top_n_regions": [
            {
                "region": "North",
                "region_key": "north",
                "amount": "600.00",
                "share": "0.6000",
                "share_pct": "60.00",
            },
            {
                "region": "South",
                "region_key": "south",
                "amount": "300.00",
                "share": "0.3000",
                "share_pct": "30.00",
            },
            {
                "region": "East",
                "region_key": "east",
                "amount": "100.00",
                "share": "0.1000",
                "share_pct": "10.00",
            },
        ],
        "top_n_share": "1.0000",
        "labels": ["moderately_disparate"],
    }


def test_region_totals_aggregate_multiple_awards_and_vendors():
    awards = [
        _award("North", "100.00", vendor="Acme"),
        _award("South", "250.00", vendor="Beta"),
        _award("North", Decimal("50.50"), vendor="acme"),
        _award("North", 49, vendor="Gamma"),
        _award("North", "$0.50"),
    ]
    result = analyzeAwardGeographicDisparity(awards)

    regions = result["regions"]
    assert regions[0].region == "South"
    assert regions[0].amount == "250.00"
    assert regions[0].share == "0.5556"
    assert regions[0].share_pct == "55.56"
    assert regions[0].relative_to_top == "1.0000"
    assert regions[0].labels == ("above_average", "dominant_region", "outlier_region")
    assert regions[1].to_dict() == {
        "region": "North",
        "region_key": "north",
        "award_count": 4,
        "vendor_count": 2,
        "amount": "200.00",
        "share": "0.4444",
        "share_pct": "44.44",
        "relative_to_top": "0.8000",
        "is_outlier": True,
        "is_dominant": False,
        "is_flagged": True,
        "labels": ["below_average", "outlier_region"],
    }
    assert result["concentration"]["award_count"] == 5
    assert result["concentration"]["total_amount"] == "450.00"
    assert result["concentration"]["hhi"] == "5061.73"
    assert result["concentration"]["labels"] == ["highly_disparate"]


def test_equal_shares_tie_break_by_region_key():
    result = analyzeAwardGeographicDisparity(
        [
            _award("Zeta", "50.00"),
            _award("Alpha", "50.00"),
        ]
    )

    assert [record.region for record in result["regions"]] == ["Alpha", "Zeta"]
    concentration = result["concentration"]
    assert concentration["top_region"] == "Alpha"
    assert concentration["top_region_share"] == "0.5000"
    assert concentration["hhi"] == "5000.00"
    assert concentration["labels"] == ["highly_disparate"]
    # Exactly half is not dominant and both regions are at the average.
    alpha, zeta = result["regions"]
    assert alpha.is_dominant is False
    assert alpha.is_outlier is True
    assert alpha.labels == ("outlier_region",)
    assert zeta.labels == ("outlier_region",)


def test_region_names_group_case_insensitively_with_collapsed_whitespace():
    result = analyzeAwardGeographicDisparity(
        [
            _award("  North   County ", "10.00"),
            _award("north county", "6.00"),
            _award("NORTH COUNTY", "4.00"),
            _award("South County", "20.00"),
        ]
    )

    regions = _by_region(result)
    north = regions["NORTH COUNTY"]
    assert north.region_key == "north county"
    assert north.award_count == 3
    assert north.amount == "20.00"
    assert north.share == "0.5000"
    assert "South County" in regions  # untouched spelling is preserved


def test_mixed_numeric_amount_forms_are_totalled_exactly():
    awards = [
        _award("A", Decimal("10.10")),
        _award("A", "$1,000"),
        _award("A", " 25.25 "),
        _award("A", 100),
        _award("B", "(2.00)"),
        _award("B", "-3.00"),
    ]
    result = analyzeAwardGeographicDisparity(awards)

    regions = _by_region(result)
    assert regions["A"].amount == "1135.35"
    assert regions["B"].amount == "-5.00"
    assert result["concentration"]["total_amount"] == "1130.35"
    assert regions["B"].labels == ("below_average", "negative_amount")


def test_deobligations_reduce_region_totals():
    result = analyzeAwardGeographicDisparity(
        [
            _award("North", "100.00"),
            _award("North", "-20.00"),
            _award("South", "20.00"),
        ]
    )

    north, south = result["regions"]
    assert north.amount == "80.00"
    assert north.award_count == 2
    assert north.share == "0.8000"
    assert south.amount == "20.00"
    assert result["concentration"]["total_amount"] == "100.00"
    assert result["concentration"]["hhi"] == "6800.00"
    assert result["concentration"]["labels"] == ["highly_disparate"]


def test_zero_net_total_has_zero_measures_and_no_share_flags():
    result = analyzeAwardGeographicDisparity(
        [
            _award("North", "100.00"),
            _award("South", "-100.00"),
        ]
    )

    north, south = result["regions"]
    assert north.amount == "100.00"
    assert south.amount == "-100.00"
    assert north.share == "0.0000"
    assert north.share_pct == "0.00"
    assert north.relative_to_top == "0.0000"
    assert north.labels == ()
    assert north.is_outlier is False
    assert south.labels == ("negative_amount",)
    assert south.relative_to_top == "0.0000"
    concentration = result["concentration"]
    assert concentration["total_amount"] == "0.00"
    assert concentration["hhi"] == "0.00"
    assert concentration["top_region"] == "North"
    assert concentration["top_region_share"] is None
    assert concentration["top_n_share"] is None
    assert concentration["labels"] == ["no_total_amount"]


def test_negative_net_total_is_reported_honestly():
    result = analyzeAwardGeographicDisparity(
        [
            _award("Acme", "-100.00"),
            _award("Beta", "-300.00"),
        ]
    )

    beta, acme = result["regions"]
    assert beta.region == "Beta"
    assert beta.amount == "-300.00"
    assert beta.share == "0.7500"
    assert beta.share_pct == "75.00"
    assert beta.relative_to_top is None
    assert beta.labels == ("negative_amount",)
    assert beta.is_dominant is False
    assert acme.amount == "-100.00"
    assert acme.share == "0.2500"
    concentration = result["concentration"]
    assert concentration["total_amount"] == "-400.00"
    assert concentration["top_region"] == "Beta"
    assert concentration["top_region_share"] is None
    assert concentration["top_n_share"] is None
    assert concentration["hhi"] == "6250.00"
    assert concentration["labels"] == []


def test_empty_input():
    result = analyzeAwardGeographicDisparity([])

    assert result["regions"] == []
    assert result["concentration"] == {
        "region_count": 0,
        "award_count": 0,
        "total_amount": "0.00",
        "hhi": "0.00",
        "top_region": None,
        "top_region_key": None,
        "top_region_share": None,
        "top_n_regions": [],
        "top_n_share": None,
        "labels": ["no_total_amount"],
    }


def test_single_region_is_labelled_and_never_an_outlier():
    result = analyzeAwardGeographicDisparity([_award("North", "10.00")])

    (record,) = result["regions"]
    assert record.share == "1.0000"
    assert record.share_pct == "100.00"
    assert record.relative_to_top == "1.0000"
    assert record.is_outlier is False
    assert record.is_dominant is True
    assert record.labels == ("dominant_region",)
    concentration = result["concentration"]
    assert concentration["hhi"] == "10000.00"
    assert concentration["top_region_share"] == "1.0000"
    assert concentration["labels"] == ["highly_disparate", "single_region"]


def test_single_region_needs_two_regions_before_outlier_label():
    result = analyzeAwardGeographicDisparity(
        [_award("North", "90.00"), _award("South", "10.00")],
        {"min_regions": 2},
    )

    assert [record.is_outlier for record in result["regions"]] == [True, False]


def test_min_regions_suppresses_outlier_flag():
    result = analyzeAwardGeographicDisparity(
        [_award("North", "90.00"), _award("South", "10.00")],
        {"min_regions": 3},
    )

    north, south = result["regions"]
    assert north.is_outlier is False
    assert north.is_dominant is True
    assert north.labels == ("above_average", "dominant_region")
    assert south.labels == ("below_average",)


def test_thresholds_are_strict_comparisons():
    # A share of exactly 0.30 is not an outlier under the default 0.30 rule,
    # while anything above 0.30 is.
    exact = analyzeAwardGeographicDisparity(
        [_award("A", "30.00"), _award("B", "70.00")]
    )
    above = analyzeAwardGeographicDisparity(
        [_award("A", "30.01"), _award("B", "69.99")]
    )
    assert exact["regions"][1].region == "A"
    assert exact["regions"][1].share == "0.3000"
    assert exact["regions"][1].labels == ("below_average",)
    assert above["regions"][1].share == "0.3001"
    assert above["regions"][1].labels == ("below_average", "outlier_region")

    # Raising both thresholds to 0.45 clears every flag while the region
    # stays above the regional average.
    high = analyzeAwardGeographicDisparity(
        [_award("A", "40.00"), _award("B", "30.00"), _award("C", "30.00")],
        {"disparity_threshold": 0.45, "dominant_threshold": 0.45},
    )
    a, b, c = high["regions"]
    assert a.share == "0.4000"
    assert a.is_outlier is False
    assert a.is_dominant is False
    assert a.is_flagged is False
    assert a.labels == ("above_average",)
    assert b.labels == ("below_average",)
    assert c.labels == ("below_average",)
    assert high["concentration"]["hhi"] == "3400.00"
    assert high["concentration"]["labels"] == ["moderately_disparate"]

    # Both thresholds may be equal; then the two flags coincide.
    equal = analyzeAwardGeographicDisparity(
        [_award("A", "40.00"), _award("B", "30.00"), _award("C", "30.00")],
        {"disparity_threshold": 0.35, "dominant_threshold": 0.35},
    )
    a = equal["regions"][0]
    assert a.is_outlier is True
    assert a.is_dominant is True
    assert a.labels == ("above_average", "dominant_region", "outlier_region")

    # Lowering only the outlier threshold flags the 30% regions as well; the
    # 40% region does not reach the default 50% dominant threshold.
    relaxed = analyzeAwardGeographicDisparity(
        [_award("A", "40.00"), _award("B", "30.00"), _award("C", "30.00")],
        {"disparity_threshold": 0.25},
    )
    a, b, c = relaxed["regions"]
    assert a.is_dominant is False
    assert a.labels == ("above_average", "outlier_region")
    assert b.labels == ("below_average", "outlier_region")
    assert c.labels == ("below_average", "outlier_region")
    assert relaxed == analyzeAwardGeographicDisparity(
        [_award("A", "40.00"), _award("B", "30.00"), _award("C", "30.00")],
        {"disparity_threshold": 0.25, "dominant_threshold": 0.50},
    )


def test_dominant_requires_more_than_half_under_defaults():
    exact_half = analyzeAwardGeographicDisparity(
        [_award("A", "45.00"), _award("B", "45.00")]
    )
    majority = analyzeAwardGeographicDisparity(
        [_award("A", "45.01"), _award("B", "44.99")]
    )

    assert all(not record.is_dominant for record in exact_half["regions"])
    assert majority["regions"][0].is_dominant is True
    assert majority["regions"][0].labels == (
        "above_average",
        "dominant_region",
        "outlier_region",
    )


def test_default_options_constant_is_consistent():
    assert DEFAULT_DISPARITY_THRESHOLD == 0.30
    assert DEFAULT_DOMINANT_THRESHOLD == 0.50
    assert DEFAULT_OPTIONS == {
        "disparity_threshold": 0.30,
        "dominant_threshold": 0.50,
        "min_regions": 2,
        "top_n": 3,
    }


def test_explicit_none_options_match_defaults():
    awards = [_award("A", "60.00"), _award("B", "40.00")]

    assert analyzeAwardGeographicDisparity(awards) == analyzeAwardGeographicDisparity(
        awards, None
    )


def test_top_n_limits_concentration_listing():
    awards = [
        _award("A", "50.00"),
        _award("B", "30.00"),
        _award("C", "15.00"),
        _award("D", "5.00"),
    ]
    default = analyzeAwardGeographicDisparity(awards)
    limited = analyzeAwardGeographicDisparity(awards, {"top_n": 1})

    assert len(default["concentration"]["top_n_regions"]) == 3
    assert default["concentration"]["top_n_share"] == "0.9500"
    assert limited["concentration"]["top_n_regions"] == [
        {
            "region": "A",
            "region_key": "a",
            "amount": "50.00",
            "share": "0.5000",
            "share_pct": "50.00",
        }
    ]
    assert limited["concentration"]["top_n_share"] == "0.5000"
    # The region rows are unaffected by top_n.
    assert [record.region for record in limited["regions"]] == ["A", "B", "C", "D"]


@pytest.mark.parametrize(
    ("amounts", "expected_hhi", "label"),
    [
        (["100.00"], "10000.00", "highly_disparate"),
        (["50.00", "50.00"], "5000.00", "highly_disparate"),
        (["40.00", "30.00", "30.00"], "3400.00", "moderately_disparate"),
        (["30.00", "30.00", "20.00", "20.00"], "2600.00", "moderately_disparate"),
        (["50.00", "20.00", "10.00", "10.00", "10.00"], "3200.00", "moderately_disparate"),
        (
            ["20.00", "20.00", "20.00", "20.00", "20.00", "10.00", "10.00", "10.00", "10.00"],
            "1224.49",
            "balanced",
        ),
    ],
)
def test_hhi_scales_and_disparity_bands(amounts, expected_hhi, label):
    awards = [_award(f"R{i}", amount) for i, amount in enumerate(amounts)]
    result = analyzeAwardGeographicDisparity(awards)

    assert result["concentration"]["hhi"] == expected_hhi
    labels = list(result["concentration"]["labels"])
    assert label in labels
    assert [value for value in labels if value != "single_region"] == [label]


def test_average_labels_follow_exact_regional_mean():
    # Mean is 25.00: 30.00 is above, 25.01 is above, 25.00 is exactly average.
    result = analyzeAwardGeographicDisparity(
        [
            _award("High", "30.00"),
            _award("JustAbove", "25.01"),
            _award("At", "25.00"),
            _award("Low", "19.99"),
        ]
    )

    regions = _by_region(result)
    assert "above_average" in regions["High"].labels
    assert "above_average" in regions["JustAbove"].labels
    assert "above_average" not in regions["At"].labels
    assert "below_average" not in regions["At"].labels
    assert regions["At"].labels == ()
    assert "below_average" in regions["Low"].labels


@pytest.mark.parametrize(
    ("amounts", "shares"),
    [
        (["1.00", "2.00"], ["0.6667", "0.3333"]),
        (["2.00", "1.00"], ["0.6667", "0.3333"]),
        (["1.50", "1.50", "3.00"], ["0.5000", "0.2500", "0.2500"]),
        (["1.00", "2.00", "3.00"], ["0.5000", "0.3333", "0.1667"]),
    ],
)
def test_shares_round_half_up_to_four_places(amounts, shares):
    awards = [_award(f"R{i}", amount) for i, amount in enumerate(amounts)]
    result = analyzeAwardGeographicDisparity(awards)

    assert [record.share for record in result["regions"]] == shares


def test_share_formatting_is_fixed_width():
    result = analyzeAwardGeographicDisparity(
        [_award("Alpha", "1.00"), _award("Beta", "2.00"), _award("Gamma", "3.00")]
    )

    alpha, beta, gamma = result["regions"]
    assert alpha.share == "0.5000"
    assert beta.share == "0.3333"
    assert gamma.share == "0.1667"
    assert alpha.share_pct == "50.00"
    assert beta.share_pct == "33.33"
    assert gamma.share_pct == "16.67"


def test_result_is_deterministic_and_order_independent():
    awards = [
        _award("North", "30.00", award_id="a1"),
        _award("South", "20.00", award_id="a2"),
        _award("East", "50.00", award_id="a3"),
    ]
    forward = analyzeAwardGeographicDisparity(awards)
    backward = analyzeAwardGeographicDisparity(list(reversed(awards)))

    assert forward == backward
    assert forward["regions"][0].region == "East"
    assert json.loads(json.dumps(forward["concentration"])) == forward["concentration"]
    assert json.loads(json.dumps([r.to_dict() for r in forward["regions"]])) == [
        r.to_dict() for r in forward["regions"]
    ]


def test_generator_input_is_accepted():
    awards = (
        award
        for award in [
            _award("North", "10.00"),
            _award("South", "10.00"),
        ]
    )
    result = analyzeAwardGeographicDisparity(awards)

    assert result["concentration"]["award_count"] == 2
    assert result["concentration"]["labels"] == ["highly_disparate"]


@pytest.mark.parametrize("bad", [None, {"region": "A", "amount": "1"}, "abc", b"abc", 12])
def test_non_iterable_or_text_input_is_rejected(bad):
    with pytest.raises(TypeError):
        analyzeAwardGeographicDisparity(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [{"region": "A"}, {"amount": "1"}, "not an award", 42, None])
def test_malformed_award_items_are_rejected(bad):
    with pytest.raises((TypeError, ValueError)):
        analyzeAwardGeographicDisparity([bad])  # type: ignore[list-item]


@pytest.mark.parametrize(
    "overrides",
    [
        {"region": " "},
        {"region": 7},
        {"region": None},
    ],
)
def test_invalid_region_values(overrides):
    fields = {"region": "A", "amount": "1.00"}
    fields.update(overrides)
    with pytest.raises((TypeError, ValueError)):
        analyzeAwardGeographicDisparity([fields])


@pytest.mark.parametrize(
    "amount",
    ["abc", "", "   ", "NaN", "Infinity", "-Infinity", "1.005", Decimal("0.001")],
)
def test_invalid_amount_values(amount):
    with pytest.raises(ValueError):
        analyzeAwardGeographicDisparity([_award("A", amount)])


@pytest.mark.parametrize("amount", [1.5, True, False, None, [1], {"amount": 1}, object()])
def test_invalid_amount_types(amount):
    with pytest.raises(TypeError):
        analyzeAwardGeographicDisparity([_award("A", amount)])


def test_duplicate_award_ids_are_rejected():
    with pytest.raises(ValueError, match="duplicate award_id"):
        analyzeAwardGeographicDisparity(
            [
                _award("A", "10.00", award_id="a1"),
                _award("B", "20.00", award_id=" a1 "),
            ]
        )


def test_duplicate_missing_ids_are_not_duplicates():
    result = analyzeAwardGeographicDisparity([_award("A", "1.00"), _award("A", "2.00")])

    assert result["regions"][0].award_count == 2


@pytest.mark.parametrize("award_id", [object(), True, 1.5, [1]])
def test_invalid_award_id_types(award_id):
    with pytest.raises(TypeError, match="award_id"):
        analyzeAwardGeographicDisparity([_award("A", "1.00", award_id=award_id)])


@pytest.mark.parametrize("award_id", ["", "   "])
def test_blank_award_id_is_rejected(award_id):
    with pytest.raises(ValueError, match="award_id"):
        analyzeAwardGeographicDisparity([_award("A", "1.00", award_id=award_id)])


@pytest.mark.parametrize("vendor", [7, 1.5, ["Acme"], {"name": "Acme"}])
def test_invalid_vendor_types(vendor):
    with pytest.raises(TypeError, match="vendor"):
        analyzeAwardGeographicDisparity([_award("A", "1.00", vendor=vendor)])


def test_blank_vendor_is_rejected():
    with pytest.raises(ValueError, match="vendor"):
        analyzeAwardGeographicDisparity([_award("A", "1.00", vendor="  ")])


def test_unknown_award_keys_are_ignored():
    result = analyzeAwardGeographicDisparity(
        [_award("A", "1.00", note="ignored", extra={"x": 1})]
    )

    assert result["regions"][0].amount == "1.00"


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ([("top_n", 1)], TypeError),
        ("options", TypeError),
        ({"unknown": 1}, ValueError),
        ({"disparity_threshold": 0}, ValueError),
        ({"disparity_threshold": -0.1}, ValueError),
        ({"disparity_threshold": 1.01}, ValueError),
        ({"dominant_threshold": 0}, ValueError),
        ({"dominant_threshold": "0.5"}, TypeError),
        ({"disparity_threshold": 0.6, "dominant_threshold": 0.4}, ValueError),
        ({"min_regions": 1}, ValueError),
        ({"min_regions": 2.5}, TypeError),
        ({"min_regions": True}, TypeError),
        ({"top_n": 0}, ValueError),
        ({"top_n": 1.5}, TypeError),
    ],
)
def test_invalid_options(options, error):
    with pytest.raises(error):
        analyzeAwardGeographicDisparity([_award("A", "1.00")], options)


def test_does_not_mutate_inputs():
    awards = [
        {"region": "North", "amount": "300.00", "vendor": "Acme"},
        {"region": "South", "amount": "100.00"},
    ]
    options = {"disparity_threshold": 0.25, "top_n": 1}
    snapshot_awards = [dict(award) for award in awards]
    snapshot_options = dict(options)

    analyzeAwardGeographicDisparity(awards, options)

    assert awards == snapshot_awards
    assert options == snapshot_options


def test_result_does_not_depend_on_decimal_context():
    awards = [
        _award("A", Decimal("1.00")),
        _award("B", Decimal("2.00")),
    ]
    with localcontext() as context:
        context.prec = 1
        context.rounding = ROUND_DOWN
        result = analyzeAwardGeographicDisparity(awards)
        options_result = analyzeAwardGeographicDisparity(
            awards, {"disparity_threshold": Decimal("0.30")}
        )

    assert result["concentration"]["hhi"] == "5555.56"
    assert result["concentration"]["top_region"] == "B"
    assert result["concentration"]["top_region_share"] == "0.6667"
    assert result["regions"][0].relative_to_top == "1.0000"
    assert result["regions"][1].relative_to_top == "0.5000"
    assert result["regions"][0].share == "0.6667"
    assert result["regions"][1].share == "0.3333"
    assert result["regions"][0].share_pct == "66.67"
    assert result["regions"][1].share_pct == "33.33"
    assert options_result == result


def test_large_amounts_stay_exact():
    awards = [
        _award("A", "123456789012345.67"),
        _award("B", "123456789012345.67"),
    ]
    result = analyzeAwardGeographicDisparity(awards)

    assert result["concentration"]["total_amount"] == "246913578024691.34"
    assert result["concentration"]["hhi"] == "5000.00"
    assert [record.share for record in result["regions"]] == ["0.5000", "0.5000"]


def test_zero_amount_awards_are_kept_as_regions():
    result = analyzeAwardGeographicDisparity(
        [
            _award("North", "100.00"),
            _award("South", "0"),
            _award("East", "0.00"),
        ]
    )

    regions = _by_region(result)
    assert regions["North"].labels == ("above_average", "dominant_region", "outlier_region")
    assert regions["South"].amount == "0.00"
    assert regions["South"].share == "0.0000"
    assert regions["South"].relative_to_top == "0.0000"
    assert regions["South"].labels == ("below_average",)
    assert regions["East"].labels == ("below_average",)
    assert result["concentration"]["region_count"] == 3


def test_region_netting_to_zero_is_listed_with_zero_share():
    result = analyzeAwardGeographicDisparity(
        [
            _award("North", "100.00"),
            _award("North", "-100.00"),
            _award("South", "50.00"),
        ]
    )

    regions = _by_region(result)
    assert regions["North"].amount == "0.00"
    assert regions["North"].award_count == 2
    assert regions["North"].share == "0.0000"
    assert regions["North"].labels == ("below_average",)
    assert regions["South"].share == "1.0000"
    assert regions["South"].labels == ("above_average", "dominant_region", "outlier_region")


def test_region_average_flags_need_positive_total():
    result = analyzeAwardGeographicDisparity(
        [_award("North", "-300.00"), _award("South", "-100.00")]
    )

    assert all(record.labels == ("negative_amount",) for record in result["regions"])
    assert result["concentration"]["labels"] == []


def test_most_negative_region_is_top_for_negative_totals():
    result = analyzeAwardGeographicDisparity(
        [_award("Alpha", "-10.00"), _award("Beta", "-20.00"), _award("Gamma", "-30.00")]
    )

    assert [record.region for record in result["regions"]] == ["Gamma", "Beta", "Alpha"]
    assert result["concentration"]["total_amount"] == "-60.00"
    assert result["concentration"]["top_region"] == "Gamma"
    assert result["regions"][0].share == "0.5000"
    assert result["regions"][0].share_pct == "50.00"
    assert result["concentration"]["top_n_regions"][0]["region"] == "Gamma"
    assert result["concentration"]["hhi"] == "3888.89"
    assert result["concentration"]["top_region_share"] is None


def test_record_is_frozen_and_has_properties():
    result = analyzeAwardGeographicDisparity(
        [
            _award("A", "80.00", vendor="Acme"),
            _award("B", "20.00", vendor="Beta"),
        ]
    )
    record = result["regions"][0]

    assert record.is_flagged is True
    assert record.labels == ("above_average", "dominant_region", "outlier_region")
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.amount = "0.00"  # type: ignore[misc]

    spread = [
        _award("A", "45.00"),
        _award("B", "40.00"),
        _award("C", "35.00"),
        _award("D", "30.00"),
        _award("E", "25.00"),
    ]
    unflagged = analyzeAwardGeographicDisparity(spread)["regions"][0]
    assert unflagged.is_flagged is False


def test_threshold_accepts_decimal_and_int_fractions():
    awards = [
        _award("A", "25.00"),
        _award("B", "25.00"),
        _award("C", "25.00"),
        _award("D", "25.00"),
    ]
    result = analyzeAwardGeographicDisparity(
        awards,
        {"disparity_threshold": Decimal("0.25"), "dominant_threshold": 1},
    )

    assert all(not record.is_dominant for record in result["regions"])
    assert all(record.is_outlier is False for record in result["regions"])
    assert result["regions"][0].labels == ()
    # Equal shares give HHI 2500.00, the bottom edge of the moderate band.
    assert result["concentration"]["hhi"] == "2500.00"
    assert result["concentration"]["labels"] == ["moderately_disparate"]


def test_even_spread_is_labelled_balanced():
    awards = [_award(f"R{i}", "50.00") for i in range(10)]
    result = analyzeAwardGeographicDisparity(awards)

    assert result["concentration"]["hhi"] == "1000.00"
    assert result["concentration"]["labels"] == ["balanced"]
    assert all(record.labels == () for record in result["regions"])
    assert all(record.is_outlier is False for record in result["regions"])
