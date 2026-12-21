"""Deterministic tests for the SN3 Teutonic replay score delta checker."""

import math

import pytest

from subnet_contracts.teutonic_replay_score_delta import (
    MetricDelta,
    ScoreDeltaReport,
    check_score_deltas,
    render_markdown,
)

BASELINE = {"accuracy": 0.80, "loss": 0.50, "pass_rate": 0.90}


def by_metric(report):
    return {d.metric: d for d in report.deltas}


def test_identical_scores_pass():
    report = check_score_deltas(BASELINE, dict(BASELINE))
    assert report.passed is True
    assert report.regressions == ()
    assert all(d.delta == 0.0 and not d.regressed for d in report.deltas)


def test_improvement_never_flagged():
    candidate = {"accuracy": 0.95, "loss": 0.10, "pass_rate": 1.0}
    report = check_score_deltas(BASELINE, candidate, lower_is_better=["loss"])
    assert report.passed is True
    assert by_metric(report)["loss"].regression == pytest.approx(-0.4)


def test_drop_beyond_default_tolerance_is_flagged():
    candidate = {"accuracy": 0.70, "loss": 0.50, "pass_rate": 0.90}
    report = check_score_deltas(BASELINE, candidate, default_tolerance=0.05)
    assert report.passed is False
    assert report.regressions == ("accuracy",)
    accuracy = by_metric(report)["accuracy"]
    assert accuracy.delta == pytest.approx(-0.10)
    assert accuracy.regression == pytest.approx(0.10)
    assert accuracy.higher_is_better is True


def test_regression_equal_to_tolerance_is_not_flagged():
    # 0.80 - 0.70 is 0.10000000000000009 in binary floating point.
    candidate = {"accuracy": 0.70, "loss": 0.50, "pass_rate": 0.90}
    report = check_score_deltas(BASELINE, candidate, {"accuracy": 0.1})
    assert report.passed is True


def test_zero_default_tolerance_flags_any_drop():
    candidate = {"accuracy": 0.7999, "loss": 0.50, "pass_rate": 0.90}
    report = check_score_deltas(BASELINE, candidate)
    assert report.regressions == ("accuracy",)


def test_per_metric_tolerance_overrides_default():
    candidate = {"accuracy": 0.70, "loss": 0.50, "pass_rate": 0.85}
    report = check_score_deltas(
        BASELINE, candidate, {"accuracy": 0.2}, default_tolerance=0.01
    )
    assert report.regressions == ("pass_rate",)
    assert by_metric(report)["accuracy"].tolerance == 0.2
    assert by_metric(report)["pass_rate"].tolerance == 0.01


def test_lower_is_better_flags_increase():
    candidate = {"accuracy": 0.80, "loss": 0.75, "pass_rate": 0.90}
    report = check_score_deltas(BASELINE, candidate, lower_is_better={"loss"})
    assert report.regressions == ("loss",)
    loss = by_metric(report)["loss"]
    assert loss.higher_is_better is False
    assert loss.delta == pytest.approx(0.25)
    assert loss.regression == pytest.approx(0.25)


def test_higher_is_better_increase_of_loss_not_flagged_without_direction():
    candidate = {"accuracy": 0.80, "loss": 0.75, "pass_rate": 0.90}
    assert check_score_deltas(BASELINE, candidate).passed is True


def test_multiple_regressions_sorted_by_metric_name():
    candidate = {"pass_rate": 0.1, "loss": 0.9, "accuracy": 0.1}
    report = check_score_deltas(BASELINE, candidate, lower_is_better=("loss",))
    assert report.regressions == ("accuracy", "loss", "pass_rate")
    assert [d.metric for d in report.deltas] == ["accuracy", "loss", "pass_rate"]


def test_deterministic_regardless_of_insertion_order():
    candidate = {"accuracy": 0.6, "loss": 0.7, "pass_rate": 0.95}
    reordered_base = dict(reversed(list(BASELINE.items())))
    reordered_cand = dict(reversed(list(candidate.items())))
    first = check_score_deltas(BASELINE, candidate, lower_is_better=["loss"])
    second = check_score_deltas(reordered_base, reordered_cand, lower_is_better=["loss"])
    assert first == second
    assert first.to_dict() == second.to_dict()


def test_integer_scores_are_accepted_as_floats():
    report = check_score_deltas({"wins": 10}, {"wins": 8}, {"wins": 3})
    delta = report.deltas[0]
    assert isinstance(delta.baseline, float)
    assert delta.delta == -2.0
    assert report.passed is True


def test_inputs_are_not_mutated():
    baseline = dict(BASELINE)
    candidate = {"accuracy": 0.5, "loss": 0.5, "pass_rate": 0.5}
    tolerances = {"accuracy": 0.1}
    check_score_deltas(baseline, candidate, tolerances)
    assert baseline == BASELINE
    assert candidate == {"accuracy": 0.5, "loss": 0.5, "pass_rate": 0.5}
    assert tolerances == {"accuracy": 0.1}


def test_to_dict_shape():
    candidate = {"accuracy": 0.7, "loss": 0.5, "pass_rate": 0.9}
    payload = check_score_deltas(BASELINE, candidate).to_dict()
    assert list(payload) == ["passed", "regressions", "deltas"]
    assert payload["passed"] is False
    assert payload["regressions"] == ["accuracy"]
    assert list(payload["deltas"][0]) == [
        "metric",
        "baseline",
        "candidate",
        "delta",
        "regression",
        "tolerance",
        "higher_is_better",
        "regressed",
    ]


def test_report_is_frozen():
    report = check_score_deltas(BASELINE, BASELINE)
    with pytest.raises(AttributeError):
        report.deltas = ()
    with pytest.raises(AttributeError):
        report.deltas[0].regressed = True


@pytest.mark.parametrize("bad", [None, [("accuracy", 0.8)], "accuracy"])
def test_non_mapping_scores_rejected(bad):
    with pytest.raises(TypeError, match="baseline"):
        check_score_deltas(bad, BASELINE)
    with pytest.raises(TypeError, match="candidate"):
        check_score_deltas(BASELINE, bad)


def test_empty_scores_rejected():
    with pytest.raises(ValueError, match="at least one metric"):
        check_score_deltas({}, {})


@pytest.mark.parametrize("value", [True, "0.8", None, [0.8]])
def test_non_numeric_score_rejected(value):
    with pytest.raises(TypeError, match="accuracy"):
        check_score_deltas({"accuracy": value}, {"accuracy": 0.8})


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_score_rejected(value):
    with pytest.raises(ValueError, match="finite"):
        check_score_deltas({"accuracy": 0.8}, {"accuracy": value})


@pytest.mark.parametrize("name", ["", " accuracy", "accuracy "])
def test_bad_metric_name_value_rejected(name):
    with pytest.raises(ValueError, match="metric name"):
        check_score_deltas({name: 0.8}, {name: 0.8})


def test_non_string_metric_name_rejected():
    with pytest.raises(TypeError, match="metric names must be str"):
        check_score_deltas({1: 0.8}, {1: 0.8})


def test_mismatched_metric_sets_rejected():
    with pytest.raises(ValueError, match=r"missing \['loss'\], extra \['recall'\]"):
        check_score_deltas(
            {"accuracy": 0.8, "loss": 0.5}, {"accuracy": 0.8, "recall": 0.5}
        )


@pytest.mark.parametrize("value", [-0.01, math.nan, math.inf])
def test_invalid_default_tolerance_rejected(value):
    with pytest.raises(ValueError, match="default_tolerance"):
        check_score_deltas(BASELINE, BASELINE, default_tolerance=value)


def test_non_numeric_default_tolerance_rejected():
    with pytest.raises(TypeError, match="default_tolerance"):
        check_score_deltas(BASELINE, BASELINE, default_tolerance=False)


def test_negative_metric_tolerance_rejected():
    with pytest.raises(ValueError, match="non-negative"):
        check_score_deltas(BASELINE, BASELINE, {"accuracy": -0.1})


def test_unknown_tolerance_metric_rejected():
    with pytest.raises(ValueError, match=r"tolerances: unknown metrics \['recall'\]"):
        check_score_deltas(BASELINE, BASELINE, {"recall": 0.1})


def test_non_mapping_tolerances_rejected():
    with pytest.raises(TypeError, match="tolerances"):
        check_score_deltas(BASELINE, BASELINE, [("accuracy", 0.1)])


def test_unknown_lower_is_better_metric_rejected():
    with pytest.raises(ValueError, match=r"lower_is_better: unknown metrics \['latency'\]"):
        check_score_deltas(BASELINE, BASELINE, lower_is_better=["latency"])


@pytest.mark.parametrize("bad", ["loss", b"loss", 5, None])
def test_non_iterable_lower_is_better_rejected(bad):
    with pytest.raises(TypeError, match="lower_is_better"):
        check_score_deltas(BASELINE, BASELINE, lower_is_better=bad)


def test_render_markdown_pass_is_signed():
    text = render_markdown(check_score_deltas(BASELINE, BASELINE))
    assert text.startswith("## SN3 Teutonic replay score delta: PASS\n")
    assert "| accuracy | 0.8 | 0.8 | +0 | 0 | ok |" in text
    assert text.endswith("— The Ormas team\n")


def test_render_markdown_fail_marks_regressions():
    candidate = {"accuracy": 0.7, "loss": 0.6, "pass_rate": 0.9}
    report = check_score_deltas(BASELINE, candidate, lower_is_better=["loss"])
    text = render_markdown(report)
    assert "score delta: FAIL" in text
    assert "| accuracy | 0.8 | 0.7 | -0.1 | 0 | regressed |" in text
    assert "| loss | 0.5 | 0.6 | +0.1 | 0 | regressed |" in text
    assert "| pass_rate | 0.9 | 0.9 | +0 | 0 | ok |" in text
    assert render_markdown(report) == text


def test_render_markdown_rejects_non_report():
    with pytest.raises(TypeError, match="ScoreDeltaReport"):
        render_markdown({"passed": True})


def test_manual_report_construction():
    delta = MetricDelta("accuracy", 0.8, 0.7, -0.1, 0.1, 0.0, True, True)
    report = ScoreDeltaReport(deltas=(delta,))
    assert report.passed is False
    assert report.regressions == ("accuracy",)
