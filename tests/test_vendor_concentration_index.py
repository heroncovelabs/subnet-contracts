from __future__ import annotations

import dataclasses
import json
from decimal import ROUND_DOWN, Decimal, localcontext

import pytest

from subnet_contracts.sunlight.vendor_concentration_index import (
    REPORT_TITLE,
    VendorAward,
    build_vendor_concentration_index,
    render_vendor_concentration_report,
)

AGENCY = "Department of Commerce"


def _award(award_id: str, vendor: str, amount, **overrides) -> VendorAward:
    fields = {
        "award_id": award_id,
        "agency": AGENCY,
        "vendor": vendor,
        "amount": amount,
    }
    fields.update(overrides)
    return VendorAward(**fields)


def test_basic_concentration_metrics():
    index = build_vendor_concentration_index(
        [
            _award("a1", "Acme Corp", "600.00"),
            _award("a2", "Beta LLC", "400.00"),
        ]
    )

    assert index["agency"] == AGENCY
    assert index["award_count"] == 2
    assert index["vendor_count"] == 2
    assert index["total_amount"] == "1000.00"
    assert index["top_vendor"] == "Acme Corp"
    assert index["top_vendor_share"] == "0.6000"
    assert index["hhi"] == "5200.00"
    assert index["labels"] == ["highly_concentrated", "majority_vendor"]
    assert index["vendors"] == [
        {
            "vendor": "Acme Corp",
            "award_count": 1,
            "total_amount": "600.00",
            "share": "0.6000",
            "share_pct": "60.00",
        },
        {
            "vendor": "Beta LLC",
            "award_count": 1,
            "total_amount": "400.00",
            "share": "0.4000",
            "share_pct": "40.00",
        },
    ]


def test_vendor_totals_aggregate_multiple_awards():
    awards = [
        _award("a1", "Acme", "100.00"),
        _award("a2", "Beta", "250.00"),
        _award("a3", "Acme", Decimal("50.50")),
        _award("a4", "Acme", 49),
    ]
    index = build_vendor_concentration_index(awards)

    assert index["award_count"] == 4
    assert index["total_amount"] == "449.50"
    assert index["vendors"][0]["vendor"] == "Beta"
    assert index["vendors"][0]["total_amount"] == "250.00"
    assert index["vendors"][0]["share"] == "0.5562"
    assert index["vendors"][1] == {
        "vendor": "Acme",
        "award_count": 3,
        "total_amount": "199.50",
        "share": "0.4438",
        "share_pct": "44.38",
    }
    assert index["top_vendor"] == "Beta"
    assert index["top_vendor_share"] == "0.5562"
    assert index["hhi"] == "5063.11"
    assert index["labels"] == ["highly_concentrated", "majority_vendor"]


def test_equal_shares_tie_break_by_vendor_name():
    index = build_vendor_concentration_index(
        [
            _award("a1", "Zeta", "50.00"),
            _award("a2", "Alpha", "50.00"),
        ]
    )

    assert index["top_vendor"] == "Alpha"
    assert index["top_vendor_share"] == "0.5000"
    assert [row["vendor"] for row in index["vendors"]] == ["Alpha", "Zeta"]
    assert index["hhi"] == "5000.00"
    assert index["labels"] == ["highly_concentrated"]
    assert "majority_vendor" not in index["labels"]


def test_three_vendor_index():
    index = build_vendor_concentration_index(
        [
            _award("a1", "Alpha", "40.00"),
            _award("a2", "Beta", "30.00"),
            _award("a3", "Gamma", "30.00"),
        ]
    )

    assert index["hhi"] == "3400.00"
    assert index["top_vendor"] == "Alpha"
    assert index["top_vendor_share"] == "0.4000"
    assert index["labels"] == ["highly_concentrated"]
    assert [row["vendor"] for row in index["vendors"]] == ["Alpha", "Beta", "Gamma"]


@pytest.mark.parametrize(
    "amounts, expected_hhi",
    [
        (["100.00"], "10000.00"),
        (["50.00", "50.00"], "5000.00"),
        (["40.00", "30.00", "30.00"], "3400.00"),
        (["30.00", "30.00", "20.00", "20.00"], "2600.00"),
        (["50.00", "20.00", "10.00", "10.00", "10.00"], "3200.00"),
        (
            ["20.00", "20.00", "20.00", "20.00", "20.00", "10.00", "10.00", "10.00", "10.00"],
            "1224.49",
        ),
    ],
)
def test_hhi_scales_from_10000_to_unconcentrated(amounts, expected_hhi):
    awards = [_award(f"a{i}", f"Vendor {i}", amount) for i, amount in enumerate(amounts)]
    index = build_vendor_concentration_index(awards)

    assert index["hhi"] == expected_hhi


def test_concentration_labels_follow_hhi_thresholds():
    spread = build_vendor_concentration_index(
        [
            _award("a1", "V0", "60.00"),
            _award("a2", "V1", "50.00"),
            _award("a3", "V2", "40.00"),
            _award("a4", "V3", "30.00"),
            _award("a5", "V4", "20.00"),
            _award("a6", "V5", "20.00"),
        ]
    )
    moderate = build_vendor_concentration_index(
        [
            _award("b1", "V0", "40.00"),
            _award("b2", "V1", "30.00"),
            _award("b3", "V2", "30.00"),
            _award("b4", "V3", "20.00"),
            _award("b5", "V4", "20.00"),
            _award("b6", "V5", "20.00"),
            _award("b7", "V6", "20.00"),
            _award("b8", "V7", "20.00"),
        ]
    )

    assert spread["hhi"] == "1942.15"
    assert spread["labels"] == ["moderately_concentrated"]
    assert moderate["hhi"] == "1350.00"
    assert moderate["labels"] == ["unconcentrated"]


def test_uniform_ten_vendor_index():
    index = build_vendor_concentration_index(
        [_award(f"a{i}", f"V{i}", "10.00") for i in range(10)]
    )

    assert index["hhi"] == "1000.00"
    assert index["labels"] == ["unconcentrated"]
    assert index["top_vendor_share"] == "0.1000"


def test_deobligations_are_kept_in_totals():
    index = build_vendor_concentration_index(
        [
            _award("a1", "Acme", "100.00"),
            _award("a2", "Acme", "-20.00"),
            _award("a3", "Beta", "20.00"),
        ]
    )

    assert index["award_count"] == 3
    assert index["total_amount"] == "100.00"
    assert index["vendors"][0]["vendor"] == "Acme"
    assert index["vendors"][0]["award_count"] == 2
    assert index["vendors"][0]["total_amount"] == "80.00"
    assert index["top_vendor"] == "Acme"
    assert index["top_vendor_share"] == "0.8000"
    assert index["hhi"] == "6800.00"


def test_zero_net_total_has_zero_measures():
    index = build_vendor_concentration_index(
        [
            _award("a1", "Acme", "100.00"),
            _award("a2", "Beta", "-100.00"),
        ]
    )

    assert index["total_amount"] == "0.00"
    assert index["hhi"] == "0.00"
    assert index["top_vendor"] == "Acme"
    assert index["top_vendor_share"] == "0.0000"
    assert index["labels"] == ["no_total_amount"]
    assert all(row["share"] == "0.0000" for row in index["vendors"])
    assert all(row["share_pct"] == "0.00" for row in index["vendors"])


def test_negative_net_total_is_reported_honestly():
    index = build_vendor_concentration_index(
        [
            _award("a1", "Acme", "-100.00"),
            _award("a2", "Beta", "-300.00"),
        ]
    )

    assert index["total_amount"] == "-400.00"
    assert [row["vendor"] for row in index["vendors"]] == ["Beta", "Acme"]
    assert index["top_vendor"] == "Beta"
    assert index["top_vendor_share"] == "0.7500"
    assert index["hhi"] == "6250.00"
    assert index["labels"] == ["highly_concentrated", "majority_vendor"]


def test_empty_input():
    index = build_vendor_concentration_index([])

    assert index["agency"] is None
    assert index["award_count"] == 0
    assert index["vendor_count"] == 0
    assert index["total_amount"] == "0.00"
    assert index["hhi"] == "0.00"
    assert index["top_vendor"] is None
    assert index["top_vendor_share"] == "0.0000"
    assert index["vendors"] == []
    assert index["labels"] == ["no_awards", "no_total_amount"]
    assert "No vendors recorded." in index["report"]


def test_single_vendor_is_labelled_single_vendor():
    index = build_vendor_concentration_index([_award("a1", "Acme", "10.00")])

    assert index["hhi"] == "10000.00"
    assert index["top_vendor_share"] == "1.0000"
    assert index["labels"] == [
        "highly_concentrated",
        "majority_vendor",
        "single_vendor",
    ]


def test_majority_vendor_requires_more_than_half():
    # With an awards total of 90.00, Acme at 45.01 is just over half while a
    # four-decimal share still rounds to 0.5001; 45.00 is exactly half.
    majority = build_vendor_concentration_index(
        [_award("a1", "Acme", "45.01"), _award("a2", "Beta", "44.99")]
    )
    exact_half = build_vendor_concentration_index(
        [_award("b1", "Acme", "45.00"), _award("b2", "Beta", "45.00")]
    )

    assert majority["top_vendor_share"] == "0.5001"
    assert "majority_vendor" in majority["labels"]
    assert "majority_vendor" not in exact_half["labels"]


@pytest.mark.parametrize(
    "amounts, shares",
    [
        (["1.00", "2.00"], ["0.6667", "0.3333"]),
        (["2.00", "1.00"], ["0.6667", "0.3333"]),
        (["1.50", "1.50", "3.00"], ["0.5000", "0.2500", "0.2500"]),
        (["1.00", "2.00", "3.00"], ["0.5000", "0.3333", "0.1667"]),
    ],
)
def test_shares_round_half_up_to_four_places(amounts, shares):
    awards = [_award(f"a{i}", f"V{i}", amount) for i, amount in enumerate(amounts)]
    index = build_vendor_concentration_index(awards)

    assert [row["share"] for row in index["vendors"]] == shares


def test_share_formatting_is_fixed_width():
    index = build_vendor_concentration_index(
        [_award("a1", "Alpha", "1.00"), _award("a2", "Beta", "2.00"), _award("a3", "Gamma", "3.00")]
    )

    assert index["vendors"][0]["share"] == "0.5000"
    assert index["vendors"][1]["share"] == "0.3333"
    assert index["vendors"][2]["share"] == "0.1667"
    assert index["vendors"][0]["share_pct"] == "50.00"
    assert index["vendors"][1]["share_pct"] == "33.33"
    assert index["vendors"][2]["share_pct"] == "16.67"


def test_report_is_deterministic_and_escaped():
    awards = [
        _award("a1", "Acme | *Corp*", "60.00"),
        _award("a2", "Beta #LLC", "40.00"),
    ]
    first = build_vendor_concentration_index(awards)
    second = build_vendor_concentration_index(list(reversed(awards)))

    assert first == second
    assert first["report"].startswith(f"# {REPORT_TITLE}\n")
    assert first["report"].endswith("\n")
    assert "Agency: Department of Commerce" in first["report"]
    assert "Acme \\| \\*Corp\\*" in first["report"]
    assert "Beta \\#LLC" in first["report"]
    assert "| Acme \\| \\*Corp\\* | 1 | $60.00 | 0.6000 | 60.00% |" in first["report"]
    assert first["report"] == render_vendor_concentration_report(first)


def test_report_rejects_non_mapping():
    with pytest.raises(TypeError):
        render_vendor_concentration_report([])  # type: ignore[arg-type]


def test_output_is_json_serializable_and_order_independent():
    awards = [
        _award("a1", "Acme", "30.00"),
        _award("a2", "Beta", "20.00"),
        _award("a3", "Gamma", "50.00"),
    ]
    forward = build_vendor_concentration_index(awards)
    backward = build_vendor_concentration_index(list(reversed(awards)))

    assert forward == backward
    assert json.loads(json.dumps(forward)) == forward
    assert forward["vendors"][0]["vendor"] == "Gamma"


def test_generator_input_and_different_agency_case():
    awards = (
        award
        for award in [
            _award("a1", "Acme", "10.00", agency="department of commerce"),
            _award("a2", "Beta", "10.00", agency="Department of Commerce"),
        ]
    )
    index = build_vendor_concentration_index(awards)

    assert index["agency"] == "department of commerce"
    assert index["award_count"] == 2


def test_mixed_agency_is_rejected():
    with pytest.raises(ValueError, match="agency"):
        build_vendor_concentration_index(
            [
                _award("a1", "Acme", "10.00"),
                _award("a2", "Beta", "10.00", agency="Department of State"),
            ]
        )


def test_duplicate_award_ids_are_rejected():
    with pytest.raises(ValueError, match="duplicate award_id"):
        build_vendor_concentration_index(
            [_award("a1", "Acme", "10.00"), _award("a1", "Beta", "20.00")]
        )


@pytest.mark.parametrize("bad", [None, {"award_id": "a1"}, "abc", b"abc", 12])
def test_non_iterable_or_text_input_is_rejected(bad):
    with pytest.raises(TypeError):
        build_vendor_concentration_index(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [{"award_id": "a1"}, "not an award", 42, None])
def test_non_award_items_are_rejected(bad):
    with pytest.raises(TypeError, match="award 0"):
        build_vendor_concentration_index([bad])  # type: ignore[list-item]


def test_result_does_not_depend_on_decimal_context():
    awards = [
        _award("a1", "Acme", "1.00"),
        _award("a2", "Beta", "2.00"),
    ]
    with localcontext() as context:
        context.prec = 1
        context.rounding = ROUND_DOWN
        index = build_vendor_concentration_index(awards)

    assert index["hhi"] == "5555.56"
    assert index["top_vendor"] == "Beta"
    assert index["top_vendor_share"] == "0.6667"


def test_award_normalizes_text_and_amount():
    award = _award(
        "  a1  ",
        "  Acme   Corp ",
        "$1,250.50",
        agency="  Department   of  Commerce ",
        description="  supplies,   office  ",
    )

    assert award.award_id == "a1"
    assert award.vendor == "Acme Corp"
    assert award.agency == "Department of Commerce"
    assert award.amount == Decimal("1250.50")
    assert str(award.amount) == "1250.50"
    assert award.description == "supplies, office"
    with pytest.raises(dataclasses.FrozenInstanceError):
        award.amount = Decimal("1")  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    [
        {"award_id": " "},
        {"vendor": "  "},
        {"agency": "  "},
        {"amount": "abc"},
        {"amount": "NaN"},
        {"amount": "Infinity"},
        {"amount": "1.005"},
        {"description": "  "},
    ],
)
def test_award_rejects_invalid_values(overrides):
    fields = {
        "award_id": "a1",
        "agency": AGENCY,
        "vendor": "Acme",
        "amount": "10.00",
    }
    fields.update(overrides)
    with pytest.raises(ValueError):
        VendorAward(**fields)


@pytest.mark.parametrize(
    "overrides",
    [
        {"award_id": None},
        {"vendor": 7},
        {"agency": None},
        {"amount": 1.5},
        {"amount": True},
        {"amount": None},
        {"description": 42},
    ],
)
def test_award_rejects_wrong_types(overrides):
    fields = {
        "award_id": "a1",
        "agency": AGENCY,
        "vendor": "Acme",
        "amount": "10.00",
    }
    fields.update(overrides)
    with pytest.raises(TypeError):
        VendorAward(**fields)
