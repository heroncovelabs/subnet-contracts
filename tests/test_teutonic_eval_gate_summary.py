"""Deterministic tests for the SN3 Teutonic evaluation gate summary builder."""

import copy
from fractions import Fraction

import pytest

from subnet_contracts.teutonic_eval_gate_summary import (
    GATE_NAME,
    SIGNATURE,
    build_eval_gate_summary,
    render_eval_gate_markdown,
)

BASELINE = {
    "reasoning": {"passed": 80, "failed": 20},
    "retrieval": {"passed": 45, "failed": 5},
}
CANDIDATE = {
    "reasoning": {"passed": 82, "failed": 18},
    "retrieval": {"passed": 46, "failed": 4},
}


def subset(summary, name):
    return next(row for row in summary["subsets"] if row["subset"] == name)


# --- full results -----------------------------------------------------------


def test_healthy_runs_release_with_full_result():
    summary = build_eval_gate_summary(BASELINE, CANDIDATE)

    assert summary == {
        "gate": GATE_NAME,
        "source": "public repo",
        "verdict": "release",
        "reasons": [],
        "thresholds": {
            "max_pass_rate_drop": 0.0,
            "min_pass_rate": 0.0,
            "required_subsets": [],
        },
        "totals": {
            "baseline_passed": 125,
            "baseline_failed": 25,
            "candidate_passed": 128,
            "candidate_failed": 22,
            "pass_delta": 3,
            "fail_delta": -3,
        },
        "subsets": [
            {
                "subset": "reasoning",
                "status": "pass",
                "baseline_passed": 80,
                "baseline_failed": 20,
                "candidate_passed": 82,
                "candidate_failed": 18,
                "pass_delta": 2,
                "fail_delta": -2,
                "baseline_pass_rate": 0.8,
                "candidate_pass_rate": 0.82,
                "pass_rate_delta": 0.02,
            },
            {
                "subset": "retrieval",
                "status": "pass",
                "baseline_passed": 45,
                "baseline_failed": 5,
                "candidate_passed": 46,
                "candidate_failed": 4,
                "pass_delta": 1,
                "fail_delta": -1,
                "baseline_pass_rate": 0.9,
                "candidate_pass_rate": 0.92,
                "pass_rate_delta": 0.02,
            },
        ],
    }


def test_subsets_sorted_and_deterministic():
    candidate = {"zeta": {"passed": 1, "failed": 0}, **CANDIDATE}
    first = build_eval_gate_summary(BASELINE, candidate)
    second = build_eval_gate_summary(dict(reversed(BASELINE.items())), candidate)

    assert first == second
    assert [row["subset"] for row in first["subsets"]] == [
        "reasoning",
        "retrieval",
        "zeta",
    ]


def test_inputs_not_mutated():
    baseline = copy.deepcopy(BASELINE)
    candidate = copy.deepcopy(CANDIDATE)
    build_eval_gate_summary(baseline, candidate, required_subsets=["reasoning"])

    assert baseline == BASELINE
    assert candidate == CANDIDATE


# --- statuses and fail-closed verdicts ------------------------------------


def test_any_drop_blocks_with_default_tolerance():
    candidate = {**CANDIDATE, "retrieval": {"passed": 44, "failed": 6}}
    summary = build_eval_gate_summary(BASELINE, candidate)

    assert summary["verdict"] == "block"
    assert summary["reasons"] == ["subset:retrieval:regressed"]
    row = subset(summary, "retrieval")
    assert row["pass_delta"] == -1
    assert row["fail_delta"] == 1
    assert row["pass_rate_delta"] == -0.02


def test_drop_within_tolerance_releases_and_boundary_is_inclusive():
    candidate = {**CANDIDATE, "retrieval": {"passed": 44, "failed": 6}}

    exact = build_eval_gate_summary(BASELINE, candidate, max_pass_rate_drop=0.02)
    tighter = build_eval_gate_summary(BASELINE, candidate, max_pass_rate_drop=0.019)

    assert exact["verdict"] == "release"
    assert subset(exact, "retrieval")["status"] == "pass"
    assert tighter["reasons"] == ["subset:retrieval:regressed"]


def test_below_floor_blocks_even_without_regression():
    summary = build_eval_gate_summary(BASELINE, CANDIDATE, min_pass_rate=0.85)

    assert summary["verdict"] == "block"
    assert summary["reasons"] == ["subset:reasoning:below_floor"]
    assert subset(summary, "retrieval")["status"] == "pass"


def test_floor_boundary_is_inclusive():
    summary = build_eval_gate_summary(BASELINE, CANDIDATE, min_pass_rate=0.82)

    assert summary["verdict"] == "release"


def test_missing_candidate_subset_blocks():
    candidate = {"reasoning": CANDIDATE["reasoning"]}
    summary = build_eval_gate_summary(BASELINE, candidate)

    assert summary["verdict"] == "block"
    assert summary["reasons"] == ["subset:retrieval:missing"]
    row = subset(summary, "retrieval")
    assert row["candidate_passed"] == 0
    assert row["candidate_pass_rate"] is None
    assert row["pass_rate_delta"] is None
    assert row["pass_delta"] == -45


def test_empty_candidate_subset_blocks():
    candidate = {**CANDIDATE, "retrieval": {"passed": 0, "failed": 0}}
    summary = build_eval_gate_summary(BASELINE, candidate)

    assert summary["reasons"] == ["subset:retrieval:empty"]
    assert subset(summary, "retrieval")["candidate_pass_rate"] is None


def test_new_candidate_subset_is_healthy_but_checked_against_floor():
    candidate = {**CANDIDATE, "coding": {"passed": 9, "failed": 1}}

    healthy = build_eval_gate_summary(BASELINE, candidate)
    floored = build_eval_gate_summary(BASELINE, candidate, min_pass_rate=0.95)

    assert healthy["verdict"] == "release"
    row = subset(healthy, "coding")
    assert row["status"] == "new"
    assert row["baseline_pass_rate"] is None
    assert row["pass_rate_delta"] is None
    assert row["pass_delta"] == 9
    assert "subset:coding:below_floor" in floored["reasons"]


def test_empty_baseline_subset_skips_regression_check():
    baseline = {**BASELINE, "retrieval": {"passed": 0, "failed": 0}}
    summary = build_eval_gate_summary(baseline, CANDIDATE)

    assert summary["verdict"] == "release"
    row = subset(summary, "retrieval")
    assert row["status"] == "pass"
    assert row["baseline_pass_rate"] is None


def test_required_subset_missing_blocks():
    summary = build_eval_gate_summary(
        BASELINE, CANDIDATE, required_subsets=["safety", "reasoning", "safety"]
    )

    assert summary["verdict"] == "block"
    assert summary["reasons"] == ["required_missing:safety"]
    assert summary["thresholds"]["required_subsets"] == ["reasoning", "safety"]


def test_no_subsets_blocks():
    summary = build_eval_gate_summary({}, {})

    assert summary["verdict"] == "block"
    assert summary["reasons"] == ["no_subsets"]
    assert summary["subsets"] == []


def test_multiple_reasons_are_sorted():
    candidate = {"reasoning": {"passed": 10, "failed": 90}}
    summary = build_eval_gate_summary(
        BASELINE, candidate, min_pass_rate=0.5, required_subsets=["safety"]
    )

    assert summary["reasons"] == [
        "required_missing:safety",
        "subset:reasoning:below_floor",
        "subset:retrieval:missing",
    ]


def test_exact_rational_comparison_avoids_float_drift():
    baseline = {"s": {"passed": 7, "failed": 3}}
    candidate = {"s": {"passed": 6, "failed": 4}}

    summary = build_eval_gate_summary(baseline, candidate, max_pass_rate_drop=0.1)

    assert summary["verdict"] == "release"


def test_fraction_threshold_accepted():
    summary = build_eval_gate_summary(
        BASELINE, CANDIDATE, min_pass_rate=Fraction(4, 5)
    )

    assert summary["verdict"] == "release"
    assert summary["thresholds"]["min_pass_rate"] == 0.8


def test_private_repo_source_recorded():
    summary = build_eval_gate_summary(BASELINE, CANDIDATE, source="private repo")

    assert summary["source"] == "private repo"


# --- invalid input --------------------------------------------------------


@pytest.mark.parametrize("run", [None, [], "reasoning"])
def test_non_mapping_run_rejected(run):
    with pytest.raises(TypeError, match="candidate"):
        build_eval_gate_summary(BASELINE, run)


@pytest.mark.parametrize(
    ("run", "error"),
    [
        ({1: {"passed": 1, "failed": 0}}, TypeError),
        ({"": {"passed": 1, "failed": 0}}, ValueError),
        ({" s ": {"passed": 1, "failed": 0}}, ValueError),
        ({"s": [1, 0]}, TypeError),
        ({"s": {"passed": 1}}, ValueError),
        ({"s": {"passed": 1, "failed": 0, "skipped": 2}}, ValueError),
        ({"s": {"passed": True, "failed": 0}}, TypeError),
        ({"s": {"passed": 1.0, "failed": 0}}, TypeError),
        ({"s": {"passed": 1, "failed": -1}}, ValueError),
    ],
)
def test_invalid_subset_entries_rejected(run, error):
    with pytest.raises(error, match="baseline"):
        build_eval_gate_summary(run, CANDIDATE)


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (True, TypeError),
        ("0.1", TypeError),
        (None, TypeError),
        (float("nan"), ValueError),
        (float("inf"), ValueError),
        (-0.01, ValueError),
        (1.01, ValueError),
    ],
)
@pytest.mark.parametrize("field", ["max_pass_rate_drop", "min_pass_rate"])
def test_invalid_thresholds_rejected(field, value, error):
    with pytest.raises(error, match=field):
        build_eval_gate_summary(BASELINE, CANDIDATE, **{field: value})


@pytest.mark.parametrize(
    ("required", "error"),
    [("reasoning", TypeError), (5, TypeError), ([""], ValueError), ([3], TypeError)],
)
def test_invalid_required_subsets_rejected(required, error):
    with pytest.raises(error, match="required_subsets"):
        build_eval_gate_summary(BASELINE, CANDIDATE, required_subsets=required)


@pytest.mark.parametrize("source", ["public", "Public Repo", "", None])
def test_invalid_source_rejected(source):
    with pytest.raises(ValueError, match="source"):
        build_eval_gate_summary(BASELINE, CANDIDATE, source=source)


# --- markdown rendering ---------------------------------------------------


def test_markdown_release_render_is_exact_and_signed():
    summary = build_eval_gate_summary(BASELINE, CANDIDATE)

    assert render_eval_gate_markdown(summary) == "\n".join(
        [
            f"# Graded release gate: {GATE_NAME}",
            "",
            "- Source: public repo",
            "- Verdict: **RELEASE**",
            "- Pass delta: +3",
            "- Fail delta: -3",
            "",
            "| Subset | Status | Pass delta | Fail delta | Pass rate delta |",
            "| --- | --- | --- | --- | --- |",
            "| reasoning | pass | +2 | -2 | 0.020000 |",
            "| retrieval | pass | +1 | -1 | 0.020000 |",
            "",
            "No blocking reasons.",
            "",
            "Signed, The Ormas team",
            "",
        ]
    )


def test_markdown_block_render_lists_reasons():
    candidate = {"reasoning": CANDIDATE["reasoning"]}
    text = render_eval_gate_markdown(
        build_eval_gate_summary(BASELINE, candidate, source="private repo")
    )

    assert "- Source: private repo" in text
    assert "- Verdict: **BLOCK**" in text
    assert "| retrieval | missing | -45 | -5 | n/a |" in text
    assert "Blocking reasons:\n- subset:retrieval:missing" in text
    assert text.endswith(f"Signed, {SIGNATURE}\n")


def test_markdown_rejects_invalid_summary():
    with pytest.raises(TypeError, match="summary"):
        render_eval_gate_markdown([])
    with pytest.raises(ValueError, match="missing keys"):
        render_eval_gate_markdown({"gate": GATE_NAME})
