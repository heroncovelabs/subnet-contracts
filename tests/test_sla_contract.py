from copy import deepcopy
from decimal import Decimal
import json

import pytest

from subnet_contracts.sla_contract import evaluate_sla_compliance

METRIC_ORDER = ("uptime_pct", "p95_latency_ms", "error_rate", "throughput_rpm")
TOP_LEVEL_KEYS = {
    "compliant",
    "checks",
    "violations",
    "credit_tier",
    "credit_amount",
    "penalty_tier",
    "penalty_amount",
}

BASE_METRICS = {
    "uptime_pct": Decimal("99.95"),
    "p95_latency_ms": 200,
    "error_rate": "0.005",
    "throughput_rpm": 1200.0,
}
BASE_TARGETS = {
    "uptime_pct": Decimal("99.9"),
    "p95_latency_ms": 250,
    "error_rate": "0.010",
    "throughput_rpm": 1000,
}


def make_metrics(**overrides):
    metrics = dict(BASE_METRICS)
    metrics.update(overrides)
    return metrics


def make_contract(**overrides):
    contract = {"targets": dict(BASE_TARGETS)}
    contract.update(overrides)
    return contract


def make_top_level_contract(**overrides):
    contract = dict(BASE_TARGETS)
    contract.update(overrides)
    return contract


def evaluate(metrics, contract):
    return evaluate_sla_compliance(metrics, contract)


def _metrics_with_failures(count):
    metrics = make_metrics()
    if count >= 1:
        metrics["uptime_pct"] = 0
    if count >= 2:
        metrics["p95_latency_ms"] = 999
    if count >= 3:
        metrics["error_rate"] = 1
    if count >= 4:
        metrics["throughput_rpm"] = 0
    return metrics


def _assert_violations(result, expected_metrics):
    """Violations are failed canonical metric names in canonical order."""
    expected_metrics = list(expected_metrics)
    failed = [
        name for name in METRIC_ORDER if not result["checks"][name]["passed"]
    ]
    assert failed == expected_metrics
    assert result["violations"] == expected_metrics
    assert all(isinstance(name, str) for name in result["violations"])


# --- happy paths and exact result shape ---------------------------------


def test_ordinary_compliant_result_exact():
    result = evaluate(make_metrics(), make_contract())
    assert set(result) == TOP_LEVEL_KEYS
    assert list(result) == [
        "compliant",
        "checks",
        "violations",
        "credit_tier",
        "credit_amount",
        "penalty_tier",
        "penalty_amount",
    ]
    assert list(result["checks"]) == list(METRIC_ORDER)
    assert result == {
        "compliant": True,
        "checks": {
            "uptime_pct": {
                "actual": "99.95",
                "target": "99.9",
                "comparator": ">=",
                "passed": True,
            },
            "p95_latency_ms": {
                "actual": "200",
                "target": "250",
                "comparator": "<=",
                "passed": True,
            },
            "error_rate": {
                "actual": "0.005",
                "target": "0.01",
                "comparator": "<=",
                "passed": True,
            },
            "throughput_rpm": {
                "actual": "1200",
                "target": "1000",
                "comparator": ">=",
                "passed": True,
            },
        },
        "violations": [],
        "credit_tier": None,
        "credit_amount": "0",
        "penalty_tier": None,
        "penalty_amount": "0",
    }


def test_targets_may_be_nested_or_top_level():
    targets = {
        "uptime_pct": "99.9",
        "p95_latency_ms": Decimal("250.0"),
        "error_rate": 0.01,
        "throughput_rpm": "1000",
    }
    tiers = [{"name": "gold", "amount": Decimal("5.00"), "min_exceeded": 4}]
    nested = {"targets": dict(targets), "credit_tiers": tiers}
    top_level = dict(targets)
    top_level["credit_tiers"] = tiers

    nested_result = evaluate(make_metrics(), nested)
    top_level_result = evaluate(make_metrics(), top_level)
    assert nested_result == top_level_result
    assert (nested_result["credit_tier"], nested_result["credit_amount"]) == (
        "gold",
        "5",
    )


def test_targets_key_is_used_exclusively_when_present():
    contract = make_contract()
    contract["uptime_pct"] = 0
    contract["p95_latency_ms"] = 0
    contract["error_rate"] = 1
    contract["throughput_rpm"] = 0
    contract["unknown_future_key"] = object()
    contract["targets"]["extra_target_key"] = object()

    result = evaluate(make_metrics(), contract)

    assert result["compliant"] is True
    assert result["checks"]["uptime_pct"]["target"] == "99.9"


@pytest.mark.parametrize(
    "values, expected",
    [
        (
            {
                "uptime_pct": Decimal("100.0"),
                "p95_latency_ms": 0,
                "error_rate": 0,
                "throughput_rpm": 0,
            },
            ["100", "0", "0", "0"],
        ),
        (
            {
                "uptime_pct": 0,
                "p95_latency_ms": 0,
                "error_rate": Decimal("1.0"),
                "throughput_rpm": 0,
            },
            ["0", "0", "1", "0"],
        ),
    ],
)
def test_inclusive_boundaries_and_canonical_zero(values, expected):
    result = evaluate(dict(values), {"targets": dict(values)})
    assert result["compliant"] is True
    assert [
        result["checks"][name]["passed"] for name in METRIC_ORDER
    ] == [True] * 4
    assert [
        result["checks"][name]["actual"] for name in METRIC_ORDER
    ] == expected
    assert [
        result["checks"][name]["target"] for name in METRIC_ORDER
    ] == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        (Decimal("100.0"), "100"),
        (Decimal("1E+2"), "100"),
        ("1e2", "100"),
        (Decimal("0.010"), "0.01"),
        (0.010, "0.01"),
        ("0.010", "0.01"),
        (Decimal("0"), "0"),
        (0, "0"),
        (0.0, "0"),
        ("0.000", "0"),
        (Decimal("12.3400"), "12.34"),
        (99.5, "99.5"),
    ],
)
def test_numeric_representations_are_canonicalized(value, expected):
    metrics = make_metrics(uptime_pct=value)
    contract = make_contract()
    contract["targets"]["uptime_pct"] = value
    check = evaluate(metrics, contract)["checks"]["uptime_pct"]
    assert check["actual"] == expected
    assert check["target"] == expected
    assert check["passed"] is True


@pytest.mark.parametrize(
    "metric, value, expected",
    [
        ("uptime_pct", Decimal("-0"), "0"),
        ("uptime_pct", -0.0, "0"),
        ("throughput_rpm", Decimal("1E+3"), "1000"),
        ("p95_latency_ms", Decimal("2.5000"), "2.5"),
    ],
)
def test_canonical_decimal_edge_forms(metric, value, expected):
    metrics = make_metrics(**{metric: value})
    contract = make_contract()
    contract["targets"][metric] = value
    check = evaluate(metrics, contract)["checks"][metric]
    assert check["actual"] == expected
    assert check["target"] == expected
    assert check["passed"] is True


def test_high_precision_decimals_are_not_rounded_through_float():
    metrics = make_metrics(error_rate=Decimal("0.0100000000000000000001"))
    result = evaluate(metrics, make_contract())
    check = result["checks"]["error_rate"]
    assert check["actual"] == "0.0100000000000000000001"
    assert check["target"] == "0.01"
    assert check["passed"] is False
    assert result["compliant"] is False


@pytest.mark.parametrize(
    "metric, value",
    [
        ("uptime_pct", "99.899999"),
        ("p95_latency_ms", "250.000001"),
        ("error_rate", "0.0100001"),
        ("throughput_rpm", "999.999999"),
    ],
)
def test_strictly_worse_than_target_fails(metric, value):
    metrics = make_metrics(**{metric: Decimal(value)})
    result = evaluate(metrics, make_contract())
    assert result["compliant"] is False
    assert result["checks"][metric]["passed"] is False
    _assert_violations(result, [metric])


# --- credit tiers --------------------------------------------------------


def test_credit_requires_strictly_better_metrics():
    metrics = make_metrics(
        uptime_pct=Decimal("99.9"),
        p95_latency_ms=250,
        error_rate=Decimal("0.010"),
        throughput_rpm=1000,
    )
    tiers = [
        {"name": "base", "amount": 1, "min_exceeded": 0},
        {"name": "strict", "amount": 2, "min_exceeded": 1},
    ]
    result = evaluate(metrics, make_contract(credit_tiers=tiers))
    assert result["compliant"] is True
    assert (result["credit_tier"], result["credit_amount"]) == ("base", "1")

    only_strict = evaluate(metrics, make_contract(credit_tiers=[tiers[1]]))
    assert (only_strict["credit_tier"], only_strict["credit_amount"]) == (None, "0")

    impossible = evaluate(
        make_metrics(),
        make_contract(
            credit_tiers=[
                {"name": "impossible", "amount": 1, "min_exceeded": 5}
            ]
        ),
    )
    assert (impossible["credit_tier"], impossible["credit_amount"]) == (None, "0")


def test_credit_tier_with_greatest_eligible_threshold_wins():
    metrics = make_metrics(uptime_pct=Decimal("99.9"), p95_latency_ms=250)
    tiers = [
        {"name": "top", "amount": 10, "min_exceeded": 3},
        {"name": "mid", "amount": Decimal("2.50"), "min_exceeded": 2},
        {"name": "base", "amount": 1, "min_exceeded": 0},
    ]
    result = evaluate(metrics, make_contract(credit_tiers=tiers))
    assert result["compliant"] is True
    assert (result["credit_tier"], result["credit_amount"]) == ("mid", "2.5")


def test_credit_tier_schedule_accepts_a_tuple_and_defaults_min_exceeded():
    tiers = ({"name": "only", "amount": Decimal("1.00")},)
    result = evaluate(make_metrics(), make_contract(credit_tiers=tiers))
    assert (result["credit_tier"], result["credit_amount"]) == ("only", "1")


# The module contract defines tier amounts as Decimal-compatible values,
# so numeric strings are accepted and canonicalized like other decimals.
def test_tier_amounts_accept_decimal_compatible_values():
    credit = [{"name": "c", "amount": "1.250", "min_exceeded": 0}]
    penalty = [{"name": "p", "amount": "2.500", "min_violations": 1}]

    compliant = evaluate(
        make_metrics(),
        make_contract(credit_tiers=credit, penalty_tiers=penalty),
    )
    assert (compliant["credit_tier"], compliant["credit_amount"]) == (
        "c",
        "1.25",
    )
    assert (compliant["penalty_tier"], compliant["penalty_amount"]) == (
        None,
        "0",
    )

    noncompliant = evaluate(
        make_metrics(uptime_pct=0),
        make_contract(credit_tiers=credit, penalty_tiers=penalty),
    )
    assert (noncompliant["credit_tier"], noncompliant["credit_amount"]) == (
        None,
        "0",
    )
    assert (noncompliant["penalty_tier"], noncompliant["penalty_amount"]) == (
        "p",
        "2.5",
    )


# --- noncompliant results and penalty tiers ------------------------------


def test_noncompliant_result_exact_selected_values():
    metrics = make_metrics(
        uptime_pct=99.0,
        p95_latency_ms=300,
        throughput_rpm=900,
    )
    contract = make_contract(
        credit_tiers=[{"name": "unused", "amount": 5, "min_exceeded": 0}],
        penalty_tiers=[
            {
                "name": "low",
                "amount": 1,
                "min_violations": 1,
                "max_violations": 2,
            },
            {
                "name": "high",
                "amount": Decimal("2.50"),
                "min_violations": 3,
                "max_violations": 4,
            },
        ],
    )
    result = evaluate(metrics, contract)

    assert set(result) == TOP_LEVEL_KEYS
    assert result["compliant"] is False
    assert result["checks"] == {
        "uptime_pct": {
            "actual": "99",
            "target": "99.9",
            "comparator": ">=",
            "passed": False,
        },
        "p95_latency_ms": {
            "actual": "300",
            "target": "250",
            "comparator": "<=",
            "passed": False,
        },
        "error_rate": {
            "actual": "0.005",
            "target": "0.01",
            "comparator": "<=",
            "passed": True,
        },
        "throughput_rpm": {
            "actual": "900",
            "target": "1000",
            "comparator": ">=",
            "passed": False,
        },
    }
    assert (result["credit_tier"], result["credit_amount"]) == (None, "0")
    assert (result["penalty_tier"], result["penalty_amount"]) == ("high", "2.5")
    _assert_violations(
        result, ["uptime_pct", "p95_latency_ms", "throughput_rpm"]
    )


@pytest.mark.parametrize(
    "violation_count, expected_tier, expected_amount",
    [
        (1, "one", "1"),
        (2, "many", "2"),
        (3, "many", "2"),
        (4, "many", "2"),
    ],
)
def test_penalty_tier_ranges_are_inclusive_and_default_to_four(
    violation_count, expected_tier, expected_amount
):
    tiers = [
        {
            "name": "one",
            "amount": 1,
            "min_violations": 1,
            "max_violations": 1,
        },
        {"name": "many", "amount": Decimal("2.0"), "min_violations": 2},
    ]
    result = evaluate(
        _metrics_with_failures(violation_count),
        make_contract(penalty_tiers=tiers),
    )
    assert result["compliant"] is False
    assert (result["penalty_tier"], result["penalty_amount"]) == (
        expected_tier,
        expected_amount,
    )


def test_penalty_tiers_with_non_overlapping_ranges_are_usable():
    tiers = [
        {
            "name": "one",
            "amount": 1,
            "min_violations": 1,
            "max_violations": 1,
        },
        {
            "name": "two",
            "amount": 2,
            "min_violations": 2,
            "max_violations": 2,
        },
        {
            "name": "four",
            "amount": 4,
            "min_violations": 4,
            "max_violations": 4,
        },
    ]
    first = evaluate(
        _metrics_with_failures(1), make_contract(penalty_tiers=tiers)
    )
    second = evaluate(
        _metrics_with_failures(2), make_contract(penalty_tiers=tiers)
    )
    third = evaluate(
        _metrics_with_failures(3), make_contract(penalty_tiers=tiers)
    )
    fourth = evaluate(
        _metrics_with_failures(4), make_contract(penalty_tiers=tiers)
    )
    assert (first["penalty_tier"], first["penalty_amount"]) == ("one", "1")
    assert (second["penalty_tier"], second["penalty_amount"]) == ("two", "2")
    assert (third["penalty_tier"], third["penalty_amount"]) == (None, "0")
    assert (fourth["penalty_tier"], fourth["penalty_amount"]) == ("four", "4")


# Any overlap is rejected eagerly because some violation count could
# otherwise match multiple tiers.
def test_overlapping_penalty_ranges_are_rejected():
    tiers = [
        {
            "name": "one",
            "amount": 1,
            "min_violations": 1,
            "max_violations": 2,
        },
        {
            "name": "two",
            "amount": 2,
            "min_violations": 2,
            "max_violations": 3,
        },
    ]
    with pytest.raises(ValueError):
        evaluate(
            _metrics_with_failures(2), make_contract(penalty_tiers=tiers)
        )


def test_no_matching_penalty_schedule_uses_none_and_zero():
    tiers = [{"name": "severe", "amount": 9, "min_violations": 3}]
    result = evaluate(
        _metrics_with_failures(1), make_contract(penalty_tiers=tiers)
    )
    assert result["compliant"] is False
    assert (result["penalty_tier"], result["penalty_amount"]) == (None, "0")


def test_penalty_side_is_unused_when_compliant():
    tiers = [{"name": "p", "amount": 1, "min_violations": 1}]
    result = evaluate(make_metrics(), make_contract(penalty_tiers=tiers))
    assert result["compliant"] is True
    assert (result["penalty_tier"], result["penalty_amount"]) == (None, "0")


# --- schedule validation -------------------------------------------------


@pytest.mark.parametrize(
    "tiers, expected_exception",
    [
        ([{"name": "", "amount": 1}], ValueError),
        ([{"name": 7, "amount": 1}], TypeError),
        ([{"name": "x"}], ValueError),
        ([{"amount": 1}], ValueError),
        ([{"name": "x", "amount": -1}], ValueError),
        ([{"name": "x", "amount": "abc"}], ValueError),
        ([{"name": "x", "amount": "NaN"}], ValueError),
        ([{"name": "x", "amount": True}], TypeError),
        ([{"name": "x", "amount": None}], TypeError),
        ([{"name": "x", "amount": Decimal("NaN")}], ValueError),
        ([{"name": "x", "amount": Decimal("Infinity")}], ValueError),
        ([{"name": "x", "amount": 1, "min_exceeded": -1}], ValueError),
        ([{"name": "x", "amount": 1, "min_exceeded": True}], TypeError),
        ([{"name": "x", "amount": 1, "min_exceeded": 1.0}], TypeError),
        ([{"name": "x", "amount": 1, "min_exceeded": "1"}], TypeError),
        ([{"name": "x", "amount": 1, "extra": 0}], ValueError),
        (
            [
                {"name": "x", "amount": 1, "min_exceeded": 0},
                {"name": "x", "amount": 2, "min_exceeded": 1},
            ],
            ValueError,
        ),
        (
            [
                {"name": "x", "amount": 1, "min_exceeded": 1},
                {"name": "y", "amount": 2, "min_exceeded": 1},
            ],
            ValueError,
        ),
        (["not-a-mapping"], TypeError),
        ([None], TypeError),
    ],
)
def test_invalid_credit_tiers_raise(tiers, expected_exception):
    with pytest.raises(expected_exception):
        evaluate(make_metrics(), make_contract(credit_tiers=tiers))


@pytest.mark.parametrize(
    "tiers, expected_exception",
    [
        ([{"name": "p", "amount": 1}], ValueError),
        ([{"name": "p", "amount": 1, "min_violations": 0}], ValueError),
        ([{"name": "p", "amount": 1, "min_violations": 5}], ValueError),
        ([{"name": "p", "amount": 1, "min_violations": -1}], ValueError),
        ([{"name": "p", "amount": 1, "min_violations": True}], TypeError),
        ([{"name": "p", "amount": 1, "min_violations": 1.0}], TypeError),
        ([{"name": "p", "amount": 1, "min_violations": "1"}], TypeError),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 1,
                    "max_violations": 0,
                }
            ],
            ValueError,
        ),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 3,
                    "max_violations": 2,
                }
            ],
            ValueError,
        ),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 1,
                    "max_violations": 5,
                }
            ],
            ValueError,
        ),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 1,
                    "max_violations": True,
                }
            ],
            TypeError,
        ),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 1,
                    "max_violations": 2.0,
                }
            ],
            TypeError,
        ),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 1,
                    "max_violations": None,
                }
            ],
            TypeError,
        ),
        (
            [{"name": "p", "amount": 1, "min_violations": 1, "extra": 0}],
            ValueError,
        ),
        ([{"name": "", "amount": 1, "min_violations": 1}], ValueError),
        ([{"name": "p", "amount": -1, "min_violations": 1}], ValueError),
        ([{"name": "p", "amount": "abc", "min_violations": 1}], ValueError),
        (
            [{"name": "p", "amount": "NaN", "min_violations": 1}],
            ValueError,
        ),
        ([{"name": "p", "amount": True, "min_violations": 1}], TypeError),
        (
            [{"name": "p", "amount": Decimal("NaN"), "min_violations": 1}],
            ValueError,
        ),
        (
            [
                {
                    "name": "p",
                    "amount": 1,
                    "min_violations": 1,
                    "max_violations": 1,
                },
                {
                    "name": "p",
                    "amount": 2,
                    "min_violations": 2,
                    "max_violations": 2,
                },
            ],
            ValueError,
        ),
        ([{"name": "p", "min_violations": 1}], ValueError),
        ([{"amount": 1, "min_violations": 1}], ValueError),
        (["not-a-mapping"], TypeError),
    ],
)
def test_invalid_penalty_tiers_raise(tiers, expected_exception):
    with pytest.raises(expected_exception):
        evaluate(make_metrics(), make_contract(penalty_tiers=tiers))


@pytest.mark.parametrize("key", ["credit_tiers", "penalty_tiers"])
@pytest.mark.parametrize(
    "value",
    [
        {"tier": {"name": "x", "amount": 1}},
        "tiers",
        b"tiers",
        42,
        None,
        {1, 2},
        [None],
        [1],
    ],
)
def test_tier_schedules_must_be_sequences_of_mappings(key, value):
    contract = make_contract(**{key: value})
    with pytest.raises(TypeError):
        evaluate(make_metrics(), contract)


def test_tier_names_must_be_unique_across_schedules():
    contract = make_contract(
        credit_tiers=[{"name": "shared", "amount": 1}],
        penalty_tiers=[
            {"name": "shared", "amount": 1, "min_violations": 1}
        ],
    )
    with pytest.raises(ValueError):
        evaluate(make_metrics(), contract)


def test_schedules_are_validated_even_when_not_applicable():
    noncompliant = make_metrics(uptime_pct=0)
    with pytest.raises(ValueError):
        evaluate(
            noncompliant,
            make_contract(
                credit_tiers=[{"name": "x", "amount": 1, "min_exceeded": -1}]
            ),
        )

    with pytest.raises(ValueError):
        evaluate(
            make_metrics(),
            make_contract(
                penalty_tiers=[{"name": "x", "amount": 1, "min_violations": 0}]
            ),
        )


# --- malformed inputs ----------------------------------------------------


@pytest.mark.parametrize("metric", METRIC_ORDER)
@pytest.mark.parametrize("where", ["metrics", "targets", "top_targets"])
def test_missing_required_values_raise_value_error(where, metric):
    metrics = make_metrics()
    contract = make_contract()
    if where == "metrics":
        del metrics[metric]
    elif where == "targets":
        del contract["targets"][metric]
    else:
        contract = make_top_level_contract()
        del contract[metric]
    with pytest.raises(ValueError):
        evaluate(metrics, contract)


@pytest.mark.parametrize("where", ["metrics", "contract", "targets"])
@pytest.mark.parametrize("value", [None, [], "text", 42, b"bytes"])
def test_wrong_container_types_raise_type_error(where, value):
    if where == "metrics":
        args = (value, make_contract())
    elif where == "contract":
        args = (make_metrics(), value)
    else:
        args = (make_metrics(), {"targets": value})
    with pytest.raises(TypeError):
        evaluate(*args)


@pytest.mark.parametrize("where", ["metrics", "targets"])
@pytest.mark.parametrize(
    "value", [True, False, None, [], {}, object(), b"99.9", 1 + 2j]
)
def test_wrong_value_types_raise_type_error(where, value):
    metrics = make_metrics()
    contract = make_contract()
    if where == "metrics":
        metrics["uptime_pct"] = value
    else:
        contract["targets"]["uptime_pct"] = value
    with pytest.raises(TypeError):
        evaluate(metrics, contract)


@pytest.mark.parametrize("where", ["metrics", "targets"])
@pytest.mark.parametrize(
    "value",
    [
        "abc",
        "",
        "1.2.3",
        "12,5",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_malformed_and_nonfinite_values_raise_value_error(where, value):
    metrics = make_metrics()
    contract = make_contract()
    if where == "metrics":
        metrics["error_rate"] = value
    else:
        contract["targets"]["error_rate"] = value
    with pytest.raises(ValueError):
        evaluate(metrics, contract)


@pytest.mark.parametrize("where", ["metrics", "targets"])
@pytest.mark.parametrize(
    "metric, value",
    [
        ("uptime_pct", Decimal("-0.001")),
        ("uptime_pct", Decimal("100.001")),
        ("error_rate", Decimal("-0.001")),
        ("error_rate", Decimal("1.001")),
        ("p95_latency_ms", Decimal("-0.001")),
        ("throughput_rpm", Decimal("-1")),
    ],
)
def test_out_of_range_values_raise_value_error(where, metric, value):
    metrics = make_metrics()
    contract = make_contract()
    if where == "metrics":
        metrics[metric] = value
    else:
        contract["targets"][metric] = value
    with pytest.raises(ValueError):
        evaluate(metrics, contract)


def test_extra_metric_keys_are_ignored():
    metrics = make_metrics()
    metrics["unrelated"] = object()
    metrics["another"] = {"nested": [1, 2]}
    metrics["uptime_pct_extra"] = Decimal("NaN")
    metrics[123] = object()
    assert evaluate(metrics, make_contract()) == evaluate(
        make_metrics(), make_contract()
    )


# --- ordering, determinism, serialization, immutability -----------------


def test_all_violations_follow_canonical_metric_order():
    metrics = {
        "throughput_rpm": 1,
        "error_rate": Decimal("0.5"),
        "p95_latency_ms": 999,
        "uptime_pct": 0,
    }
    targets = {
        "throughput_rpm": 1000,
        "p95_latency_ms": 250,
        "error_rate": Decimal("0.01"),
        "uptime_pct": Decimal("99.9"),
    }
    result = evaluate(metrics, {"targets": targets})
    assert result["compliant"] is False
    assert [
        result["checks"][name]["passed"] for name in METRIC_ORDER
    ] == [False] * 4
    _assert_violations(result, METRIC_ORDER)


def test_metric_and_target_insertion_order_does_not_affect_result():
    metrics = make_metrics()
    contract = make_contract(
        credit_tiers=[{"name": "base", "amount": 1, "min_exceeded": 0}]
    )
    reordered_metrics = dict(reversed(list(metrics.items())))
    reordered_targets = dict(reversed(list(contract["targets"].items())))
    reordered_contract = {
        "targets": reordered_targets,
        "credit_tiers": contract["credit_tiers"],
    }
    assert evaluate(metrics, contract) == evaluate(
        reordered_metrics, reordered_contract
    )


def test_tier_order_does_not_affect_selection():
    credit_tiers = [
        {"name": "top", "amount": 10, "min_exceeded": 3},
        {"name": "mid", "amount": Decimal("2.50"), "min_exceeded": 2},
        {"name": "base", "amount": 1, "min_exceeded": 0},
    ]
    metrics = make_metrics(uptime_pct=Decimal("99.9"), p95_latency_ms=250)
    first = evaluate(metrics, make_contract(credit_tiers=credit_tiers))
    second = evaluate(
        metrics, make_contract(credit_tiers=list(reversed(credit_tiers)))
    )
    assert first == second
    assert first["credit_tier"] == "mid"

    penalty_tiers = [
        {
            "name": "low",
            "amount": 1,
            "min_violations": 1,
            "max_violations": 2,
        },
        {
            "name": "high",
            "amount": Decimal("2.50"),
            "min_violations": 3,
            "max_violations": 4,
        },
    ]
    bad_metrics = make_metrics(uptime_pct=0, p95_latency_ms=999, throughput_rpm=0)
    first = evaluate(bad_metrics, make_contract(penalty_tiers=penalty_tiers))
    second = evaluate(
        bad_metrics,
        make_contract(penalty_tiers=list(reversed(penalty_tiers))),
    )
    assert first == second
    assert first["penalty_tier"] == "high"


def test_repeated_calls_are_deterministic():
    metrics = make_metrics(uptime_pct=0, error_rate=Decimal("0.5"))
    contract = make_contract(
        credit_tiers=[{"name": "base", "amount": 1}],
        penalty_tiers=[{"name": "p", "amount": 2, "min_violations": 1}],
    )
    first = evaluate(metrics, contract)
    for _ in range(10):
        assert evaluate(metrics, contract) == first


def test_results_are_json_serializable():
    results = [
        evaluate(
            make_metrics(),
            make_contract(credit_tiers=[{"name": "base", "amount": 1}]),
        ),
        evaluate(
            make_metrics(uptime_pct=0),
            make_contract(
                penalty_tiers=[
                    {
                        "name": "p",
                        "amount": Decimal("2.50"),
                        "min_violations": 1,
                    }
                ]
            ),
        ),
    ]
    for result in results:
        encoded = json.dumps(result, sort_keys=True)
        assert isinstance(encoded, str)
        assert json.loads(encoded) == result


def test_evaluation_does_not_mutate_inputs():
    metrics = make_metrics()
    metrics["extra"] = {"nested": [1, 2]}
    contract = make_contract(
        credit_tiers=[
            {"name": "base", "amount": Decimal("1.00"), "min_exceeded": 0}
        ],
        penalty_tiers=[
            {
                "name": "p",
                "amount": 2,
                "min_violations": 1,
                "max_violations": 4,
            }
        ],
    )
    metrics_copy = deepcopy(metrics)
    contract_copy = deepcopy(contract)

    evaluate(metrics, contract)

    assert metrics == metrics_copy
    assert contract == contract_copy
