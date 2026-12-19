"""Deterministic tests for emergency appropriation severity flagging."""

from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.emergency_appropriation_flagger import (
    DEFAULT_THRESHOLDS,
    FLAGS,
    SEVERITIES,
    AppropriationItem,
    Thresholds,
    flag_emergency_appropriations,
)


def item(item_id: str, *, amount="1000", vote_margin=0, notice_days=10, title=None) -> AppropriationItem:
    return AppropriationItem(
        item_id=item_id,
        amount=amount,
        vote_margin=vote_margin,
        notice_days=notice_days,
        title=title,
    )


def record(item_id: str, **overrides) -> dict:
    data = {
        "item_id": item_id,
        "amount": "1000",
        "vote_margin": 0,
        "notice_days": 10,
    }
    data.update(overrides)
    return data


# --- AppropriationItem -----------------------------------------------------


def test_item_normalizes_fields():
    created = AppropriationItem(
        item_id="  AP-1  ",
        amount=" 1250.50 ",
        vote_margin=3,
        notice_days=2,
        title=" Snow   Removal   Overtime ",
    )
    assert created.item_id == "AP-1"
    assert created.amount == Decimal("1250.50")
    assert isinstance(created.amount, Decimal)
    assert created.vote_margin == 3
    assert created.notice_days == 2
    assert created.title == "Snow Removal Overtime"


@pytest.mark.parametrize("amount", [Decimal("10.25"), 10, "10.25", "0", Decimal("-0.00")])
def test_item_amount_accepts_decimal_int_and_string(amount):
    assert item("a", amount=amount).amount == Decimal(str(amount).strip())


def test_item_amount_signed_zero_is_canonical():
    assert str(item("a", amount="-0.00").amount) == "0"
    assert item("a", amount="-0.00").amount.as_tuple().sign == 0


def test_item_without_title_has_none():
    assert item("a").title is None


@pytest.mark.parametrize("amount", [1.5, True, None, b"1", object()])
def test_item_rejects_non_decimal_amount_types(amount):
    with pytest.raises(TypeError):
        AppropriationItem("a", amount, 0, 0)


@pytest.mark.parametrize("amount", ["abc", "", "   ", "NaN", "Infinity", "-Infinity"])
def test_item_rejects_malformed_amount(amount):
    with pytest.raises(ValueError):
        AppropriationItem("a", amount, 0, 0)


@pytest.mark.parametrize("amount", [-1, Decimal("-0.01"), "-5"])
def test_item_rejects_negative_amount(amount):
    with pytest.raises(ValueError, match="negative"):
        AppropriationItem("a", amount, 0, 0)


@pytest.mark.parametrize("field_name", ["vote_margin", "notice_days"])
def test_item_rejects_bool_and_non_int_counts(field_name):
    kwargs = {"vote_margin": 0, "notice_days": 0}
    kwargs[field_name] = True
    with pytest.raises(TypeError):
        AppropriationItem("a", "1", **kwargs)
    kwargs[field_name] = 1.0
    with pytest.raises(TypeError):
        AppropriationItem("a", "1", **kwargs)


@pytest.mark.parametrize("field_name", ["vote_margin", "notice_days"])
def test_item_rejects_negative_counts(field_name):
    kwargs = {"vote_margin": 0, "notice_days": 0}
    kwargs[field_name] = -1
    with pytest.raises(ValueError, match="at least 0"):
        AppropriationItem("a", "1", **kwargs)


@pytest.mark.parametrize("value", ["", "   ", None])
def test_item_requires_item_id(value):
    with pytest.raises((TypeError, ValueError)):
        AppropriationItem(value, "1", 0, 0)


def test_item_rejects_non_string_item_id():
    with pytest.raises(TypeError):
        AppropriationItem(123, "1", 0, 0)


def test_item_is_frozen_and_hashable():
    created = item("a", amount="5")
    with pytest.raises(Exception):
        created.amount = Decimal("6")  # type: ignore[misc]
    assert hash(created)


def test_item_rejects_non_string_or_blank_title():
    with pytest.raises(TypeError):
        AppropriationItem("a", "1", 0, 0, title=5)
    with pytest.raises(ValueError, match="title"):
        AppropriationItem("a", "1", 0, 0, title="   ")


# --- flagging: threshold semantics -----------------------------------------


def test_unflagged_item_is_low_with_no_flags():
    result = flag_emergency_appropriations(
        [item("a", amount="500", vote_margin=0, notice_days=10)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )["results"][0]
    assert result["exceeded"] == []
    assert result["flag_count"] == 0
    assert result["severity"] == "low"
    assert result["flagged"] is False


@pytest.mark.parametrize(
    ("amount", "expected_flagged"),
    [("999.99", False), ("1000.00", False), ("1000.01", True)],
)
def test_amount_exceeds_strictly(amount, expected_flagged):
    result = flag_emergency_appropriations(
        [item("a", amount=amount, vote_margin=0, notice_days=10)],
        thresholds={"amount": "1000.00", "vote_margin": 0, "notice_period": 3},
    )["results"][0]
    assert result["flagged"] is expected_flagged
    assert result["exceeded"] == (["amount"] if expected_flagged else [])


@pytest.mark.parametrize(
    ("vote_margin", "expected_flagged"),
    [(0, False), (1, True), (2, True)],
)
def test_vote_margin_exceeds_strictly(vote_margin, expected_flagged):
    result = flag_emergency_appropriations(
        [item("a", amount="10", vote_margin=vote_margin, notice_days=10)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )["results"][0]
    assert result["flagged"] is expected_flagged
    assert result["exceeded"] == (["vote_margin"] if expected_flagged else [])


@pytest.mark.parametrize(
    ("notice_days", "expected_flagged"),
    [(0, True), (2, True), (3, False), (4, False)],
)
def test_notice_period_exceeded_when_notice_is_shorter(notice_days, expected_flagged):
    result = flag_emergency_appropriations(
        [item("a", amount="10", vote_margin=0, notice_days=notice_days)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )["results"][0]
    assert result["flagged"] is expected_flagged
    assert result["exceeded"] == (["notice_period"] if expected_flagged else [])


def test_flags_are_reported_in_canonical_order():
    result = flag_emergency_appropriations(
        [item("a", amount="5000", vote_margin=3, notice_days=0)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )["results"][0]
    assert result["exceeded"] == list(FLAGS)
    assert result["flag_count"] == 3


def test_disabled_threshold_never_flags():
    result = flag_emergency_appropriations(
        [item("a", amount="999999", vote_margin=50, notice_days=0)],
        thresholds={"amount": None, "vote_margin": None, "notice_period": None},
    )["results"][0]
    assert result["exceeded"] == []
    assert result["flagged"] is False
    assert result["severity"] == "low"


def test_partial_threshold_overrides_keep_other_defaults():
    summary = flag_emergency_appropriations(
        [item("a", amount="150000.00", vote_margin=0, notice_days=10)],
        thresholds={"amount": "100000.00"},
    )
    assert summary["thresholds"] == {
        "amount": Decimal("100000.00"),
        "vote_margin": 0,
        "notice_period": Decimal(3),
        "critical_min_flags": 2,
        "critical_multiplier": Decimal(2),
    }
    assert summary["results"][0]["exceeded"] == ["amount"]


def test_default_thresholds_apply_when_none_given():
    summary = flag_emergency_appropriations(
        [
            item("a", amount="50000.00", vote_margin=0, notice_days=5),
            item("b", amount="100001.00", vote_margin=1, notice_days=0),
        ]
    )
    assert summary["thresholds"] == dict(DEFAULT_THRESHOLDS)
    assert summary["flagged_count"] == 1
    assert summary["results"][0]["item_id"] == "b"
    assert summary["results"][0]["exceeded"] == list(FLAGS)


def test_exact_decimal_arithmetic_has_no_binary_float_drift():
    summary = flag_emergency_appropriations(
        [item("a", amount="0.1", vote_margin=0, notice_days=10)],
        thresholds={"amount": "0.10", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["results"][0]["flagged"] is False
    summary = flag_emergency_appropriations(
        [item("a", amount="100000000000000000000000000000.01", vote_margin=0, notice_days=10)],
        thresholds={"amount": "100000000000000000000000000000.00", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["results"][0]["exceeded"] == ["amount"]


def test_huge_amount_does_not_round_against_large_multiplier():
    summary = flag_emergency_appropriations(
        [item("a", amount="199999999999999999999999999999.99", vote_margin=0, notice_days=10)],
        thresholds={
            "amount": "100000000000000000000000000000.00",
            "vote_margin": 0,
            "notice_period": 3,
            "critical_multiplier": 2,
        },
    )
    result = summary["results"][0]
    assert result["exceeded"] == ["amount"]
    assert result["severity"] == "high"


# --- severity tiers --------------------------------------------------------


def test_one_flag_is_high():
    summary = flag_emergency_appropriations(
        [item("a", amount="1500", vote_margin=0, notice_days=10)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["results"][0]["severity"] == "high"
    assert summary["counts"] == {"critical": 0, "high": 1, "moderate": 0, "low": 0}


def test_two_flags_are_critical():
    summary = flag_emergency_appropriations(
        [item("a", amount="1500", vote_margin=2, notice_days=10)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["results"][0]["flag_count"] == 2
    assert summary["results"][0]["severity"] == "critical"


def test_twice_the_amount_threshold_is_critical_alone():
    summary = flag_emergency_appropriations(
        [item("a", amount="2000.00", vote_margin=0, notice_days=10)],
        thresholds={"amount": "1000.00", "vote_margin": 0, "notice_period": 3},
    )
    result = summary["results"][0]
    assert result["exceeded"] == ["amount"]
    assert result["severity"] == "critical"


def test_just_under_twice_the_amount_threshold_stays_high():
    summary = flag_emergency_appropriations(
        [item("a", amount="1999.99", vote_margin=0, notice_days=10)],
        thresholds={"amount": "1000.00", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["results"][0]["severity"] == "high"


def test_multiplier_ignored_for_vote_margin_and_notice_period():
    summary = flag_emergency_appropriations(
        [item("a", amount="10", vote_margin=1, notice_days=10)],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3, "critical_multiplier": 2},
    )
    assert summary["results"][0]["exceeded"] == ["vote_margin"]
    assert summary["results"][0]["severity"] == "high"


def test_custom_critical_thresholds():
    summary = flag_emergency_appropriations(
        [
            item("one", amount="5000", vote_margin=0, notice_days=10),
            item("two", amount="5000", vote_margin=1, notice_days=10),
            item("three", amount="5000", vote_margin=1, notice_days=0),
            item("low", amount="10", vote_margin=0, notice_days=10),
        ],
        thresholds={
            "amount": "1000",
            "vote_margin": 0,
            "notice_period": 3,
            "critical_min_flags": 3,
            "critical_multiplier": 10,
        },
    )
    by_id = {row["item_id"]: row for row in summary["results"]}
    assert by_id["one"]["severity"] == "moderate"
    assert by_id["two"]["severity"] == "moderate"
    assert by_id["three"]["severity"] == "critical"
    assert by_id["low"]["severity"] == "low"


def test_critical_multiplier_of_one_makes_any_amount_flag_critical():
    summary = flag_emergency_appropriations(
        [item("a", amount="100.01", vote_margin=0, notice_days=10)],
        thresholds={"amount": "100", "vote_margin": 0, "notice_period": 3, "critical_multiplier": 1},
    )
    assert summary["results"][0]["severity"] == "critical"


# --- deterministic ordering and report shape ------------------------------


def test_results_sorted_by_severity_then_item_id():
    summary = flag_emergency_appropriations(
        [
            item("z-low", amount="10", vote_margin=0, notice_days=10),
            item("b-high", amount="1500", vote_margin=0, notice_days=10),
            item("a-high", amount="1500", vote_margin=0, notice_days=10),
            item("m-critical", amount="5000", vote_margin=0, notice_days=10),
        ],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )
    assert [row["item_id"] for row in summary["results"]] == [
        "m-critical",
        "a-high",
        "b-high",
        "z-low",
    ]
    assert [row["severity"] for row in summary["results"]] == ["critical", "high", "high", "low"]


def test_result_order_is_independent_of_input_order():
    items = [
        item("c", amount="1500", vote_margin=0, notice_days=10),
        item("a", amount="10", vote_margin=0, notice_days=10),
        item("b", amount="1500", vote_margin=0, notice_days=10),
    ]
    thresholds = {"amount": "1000", "vote_margin": 0, "notice_period": 3}
    forward = flag_emergency_appropriations(items, thresholds=thresholds)
    backward = flag_emergency_appropriations(list(reversed(items)), thresholds=thresholds)
    assert forward == backward
    assert [row["item_id"] for row in forward["results"]] == ["b", "c", "a"]


def test_summary_counts_and_flagged_list():
    summary = flag_emergency_appropriations(
        [
            item("critical-1", amount="10000", vote_margin=5, notice_days=0),
            item("high-1", amount="1500", vote_margin=0, notice_days=10),
            item("low-1", amount="10", vote_margin=0, notice_days=10),
        ],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["total"] == 3
    assert summary["flagged_count"] == 2
    assert [row["item_id"] for row in summary["flagged"]] == ["critical-1", "high-1"]
    assert summary["counts"] == {"critical": 1, "high": 1, "moderate": 0, "low": 0}
    assert summary["tier_counts"] == {"critical": 1, "high": 1, "moderate": 0, "low": 1}
    assert summary["by_tier"] == {
        "critical": ["critical-1"],
        "high": ["high-1"],
        "moderate": [],
        "low": [],
    }
    assert list(summary["counts"]) == list(SEVERITIES)


def test_result_row_shape():
    summary = flag_emergency_appropriations(
        [item("a", amount="1500.50", vote_margin=2, notice_days=1, title=" Equipment ")],
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )
    assert summary["results"] == [
        {
            "item_id": "a",
            "title": "Equipment",
            "amount": Decimal("1500.50"),
            "vote_margin": 2,
            "notice_days": 1,
            "exceeded": ["amount", "vote_margin", "notice_period"],
            "flag_count": 3,
            "severity": "critical",
            "flagged": True,
        }
    ]


def test_results_carry_normalized_decimal_amounts():
    summary = flag_emergency_appropriations([item("a", amount=2500)])
    assert isinstance(summary["results"][0]["amount"], Decimal)
    assert summary["results"][0]["amount"] == Decimal(2500)


def test_empty_input_returns_zero_counts():
    summary = flag_emergency_appropriations([])
    assert summary == {
        "thresholds": dict(DEFAULT_THRESHOLDS),
        "total": 0,
        "flagged_count": 0,
        "flagged": [],
        "counts": {"critical": 0, "high": 0, "moderate": 0, "low": 0},
        "tier_counts": {"critical": 0, "high": 0, "moderate": 0, "low": 0},
        "by_tier": {"critical": [], "high": [], "moderate": [], "low": []},
        "results": [],
    }


def test_accepts_generator_and_tuple_inputs():
    summary = flag_emergency_appropriations(
        (item(name, amount="1500") for name in ("a", "b")),
        thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3},
    )
    assert [row["item_id"] for row in summary["results"]] == ["a", "b"]


def test_does_not_mutate_inputs():
    items = [item("a", amount="1500"), item("b", amount="10")]
    snapshot = copy.deepcopy(items)
    thresholds = {"amount": "1000"}
    thresholds_snapshot = copy.deepcopy(thresholds)
    flag_emergency_appropriations(items, thresholds=thresholds)
    assert items == snapshot
    assert thresholds == thresholds_snapshot


def test_does_not_mutate_mapping_records():
    records = [record("a", amount="1500"), record("b", amount="10")]
    snapshot = copy.deepcopy(records)
    thresholds = {"amount": "1000"}
    thresholds_snapshot = copy.deepcopy(thresholds)
    flag_emergency_appropriations(records, thresholds=thresholds)
    assert records == snapshot
    assert thresholds == thresholds_snapshot


def test_accepts_mapping_records_without_mutation():
    records = [
        {"item_id": "a", "amount": "1500", "vote_margin": 1, "notice_days": 10, "title": "Line A"},
        {"item_id": "b", "amount": 50, "vote_margin": 0, "notice_days": 10},
    ]
    summary = flag_emergency_appropriations(
        records, thresholds={"amount": "1000", "vote_margin": 0, "notice_period": 3}
    )
    assert [row["item_id"] for row in summary["results"]] == ["a", "b"]
    assert summary["results"][0]["severity"] == "critical"
    assert summary["results"][1]["severity"] == "low"
    assert records[0]["amount"] == "1500"


def test_repeated_calls_are_deterministic():
    records = [record("a", amount="1500"), record("b", amount="5000", vote_margin=2)]
    thresholds = {"amount": "1000", "vote_margin": 0, "notice_period": 3}
    first = flag_emergency_appropriations(records, thresholds=thresholds)
    second = flag_emergency_appropriations(copy.deepcopy(records), thresholds=thresholds)
    assert first == second


# --- Thresholds object and validation --------------------------------------


def test_thresholds_defaults_match_module_defaults():
    assert Thresholds().as_dict() == dict(DEFAULT_THRESHOLDS)


def test_thresholds_normalize_values():
    thresholds = Thresholds(amount="1000.50", vote_margin=2, notice_period=5, critical_min_flags=3, critical_multiplier="1.5")
    assert thresholds.amount == Decimal("1000.50")
    assert thresholds.notice_period == Decimal(5)
    assert thresholds.critical_multiplier == Decimal("1.5")


def test_thresholds_instance_is_accepted_by_flagger():
    thresholds = Thresholds(amount="1000", vote_margin=0, notice_period=3)
    summary = flag_emergency_appropriations([item("a", amount="1500")], thresholds=thresholds)
    assert summary["thresholds"] == thresholds.as_dict()
    assert summary["results"][0]["severity"] == "high"


@pytest.mark.parametrize("value", [True, "5", None])
def test_thresholds_reject_non_int_vote_margin(value):
    if value is None:
        assert Thresholds(vote_margin=None).vote_margin is None
        return
    with pytest.raises(TypeError):
        Thresholds(vote_margin=value)


@pytest.mark.parametrize("value", [-1, Decimal("-1"), "-0.01"])
def test_thresholds_reject_negative_amount(value):
    with pytest.raises(ValueError, match="negative"):
        Thresholds(amount=value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1.5])
def test_thresholds_reject_float_and_non_finite_amount(value):
    with pytest.raises((TypeError, ValueError)):
        Thresholds(amount=value)


@pytest.mark.parametrize("value", [0, -1])
def test_thresholds_require_critical_min_flags_at_least_one(value):
    with pytest.raises(ValueError):
        Thresholds(critical_min_flags=value)


@pytest.mark.parametrize("value", ["0.5", Decimal("0.99")])
def test_thresholds_require_critical_multiplier_at_least_one(value):
    with pytest.raises(ValueError):
        Thresholds(critical_multiplier=value)


def test_unknown_threshold_key_is_rejected():
    with pytest.raises(ValueError, match="unknown key"):
        flag_emergency_appropriations([], thresholds={"amout": "10"})


@pytest.mark.parametrize("thresholds", ["amount=1", 5, [("amount", 1)]])
def test_non_mapping_thresholds_is_rejected(thresholds):
    with pytest.raises(TypeError):
        flag_emergency_appropriations([], thresholds=thresholds)


@pytest.mark.parametrize("items", ["abc", b"abc", {"item_id": "a"}])
def test_flagger_rejects_non_iterable_items(items):
    with pytest.raises(TypeError):
        flag_emergency_appropriations(items)


def test_flagger_rejects_non_item_records():
    with pytest.raises(TypeError, match=r"items\[1\]"):
        flag_emergency_appropriations([item("a"), ("b", 1, 2, 3)])


def test_flagger_rejects_duplicate_item_ids():
    with pytest.raises(ValueError, match="duplicate item_id"):
        flag_emergency_appropriations([item("a"), item("a")])


def test_mapping_record_requires_required_keys():
    with pytest.raises(ValueError, match="notice_days"):
        flag_emergency_appropriations([{"item_id": "a", "amount": "10", "vote_margin": 0}])


def test_mapping_record_rejects_unknown_keys():
    with pytest.raises(ValueError, match="unknown key"):
        flag_emergency_appropriations(
            [{"item_id": "a", "amount": "10", "vote_margin": 0, "notice_days": 1, "extra": 1}]
        )


def test_mapping_record_validation_errors_are_reported():
    with pytest.raises(ValueError, match="negative"):
        flag_emergency_appropriations(
            [{"item_id": "a", "amount": "-5", "vote_margin": 0, "notice_days": 1}]
        )
    with pytest.raises(TypeError):
        flag_emergency_appropriations(
            [{"item_id": "a", "amount": 1.5, "vote_margin": 0, "notice_days": 1}]
        )
