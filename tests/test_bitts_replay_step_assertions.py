import json

import pytest

from subnet_contracts.bitts_replay_step_assertions import (
    AssertionFailure,
    StepAssertion,
    evaluate_trace,
    parse_trace,
)


def _trace(**overrides):
    trace = {
        "run_id": "public-repo-run-1",
        "steps": [
            {
                "step_id": "open",
                "http_status": 200,
                "selectors": ["#app", "nav.main"],
                "console": [{"level": "info", "message": "ready"}],
            },
            {
                "step_id": "submit",
                "http_status": 302,
                "selectors": ["form.login"],
                "console": [
                    {"level": "error", "message": "bad token"},
                    {"level": "ERROR", "message": "retry failed"},
                ],
            },
        ],
    }
    trace.update(overrides)
    return trace


def test_all_invariants_pass():
    report = evaluate_trace(
        _trace(), [StepAssertion("open", (200,), ("#app", "nav.main"))]
    )
    assert report.passed
    assert report.to_dict() == {
        "run_id": "public-repo-run-1",
        "passed": True,
        "steps": [{"step_id": "open", "passed": True, "failures": []}],
    }


def test_default_status_accepts_any_2xx_only():
    assert evaluate_trace(_trace(), [StepAssertion("open")]).passed
    trace = _trace(steps=[{"step_id": "open", "http_status": 204}])
    assert evaluate_trace(trace, [StepAssertion("open")]).passed
    trace = _trace(steps=[{"step_id": "open", "http_status": 301}])
    result = evaluate_trace(trace, [StepAssertion("open")]).results[0]
    assert result.failures == (AssertionFailure("status", "expected 2xx, got 301"),)


def test_status_mismatch_reports_expected_codes():
    report = evaluate_trace(_trace(), [StepAssertion("open", (201, 204))])
    assert not report.passed
    assert report.results[0].failures == (
        AssertionFailure("status", "expected [201, 204], got 200"),
    )


def test_missing_selectors_reported_in_assertion_order():
    report = evaluate_trace(
        _trace(), [StepAssertion("open", required_selectors=("#z", "#app", "#a"))]
    )
    kinds = [(f.kind, f.detail) for f in report.results[0].failures]
    assert kinds == [
        ("selector", "missing selector '#z'"),
        ("selector", "missing selector '#a'"),
    ]


def test_console_errors_fail_case_insensitively():
    report = evaluate_trace(_trace(), [StepAssertion("submit", (302,))])
    assert report.results[0].failures == (
        AssertionFailure("console", "2 console error(s)"),
    )


def test_console_errors_can_be_allowed():
    assertion = StepAssertion("submit", (302,), allow_console_errors=True)
    assert evaluate_trace(_trace(), [assertion]).passed


def test_failures_combine_in_fixed_order():
    report = evaluate_trace(
        _trace(), [StepAssertion("submit", (200,), ("#missing",))]
    )
    assert [f.kind for f in report.results[0].failures] == [
        "status",
        "selector",
        "console",
    ]


def test_missing_step_fails():
    report = evaluate_trace(_trace(), [StepAssertion("checkout")])
    assert not report.passed
    assert report.results[0].failures == (
        AssertionFailure("missing_step", "step 'checkout' not in trace"),
    )


def test_selectors_and_console_default_to_empty():
    trace = _trace(steps=[{"step_id": "open", "http_status": 200}])
    assert evaluate_trace(trace, [StepAssertion("open")]).passed
    report = evaluate_trace(trace, [StepAssertion("open", required_selectors=("#app",))])
    assert report.results[0].failures[0].kind == "selector"


def test_json_text_and_bytes_inputs_match_mapping():
    assertions = [StepAssertion("open"), StepAssertion("submit", (302,))]
    expected = evaluate_trace(_trace(), assertions).to_dict()
    text = json.dumps(_trace())
    assert evaluate_trace(text, assertions).to_dict() == expected
    assert evaluate_trace(text.encode(), assertions).to_dict() == expected


def test_report_is_deterministic_and_preserves_assertion_order():
    assertions = [StepAssertion("submit"), StepAssertion("open")]
    first = evaluate_trace(_trace(), assertions).to_dict()
    second = evaluate_trace(_trace(), assertions).to_dict()
    assert first == second
    assert [s["step_id"] for s in first["steps"]] == ["submit", "open"]
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_parse_trace_returns_steps():
    run_id, steps = parse_trace(_trace())
    assert run_id == "public-repo-run-1"
    assert sorted(steps) == ["open", "submit"]
    assert steps["submit"].console_errors == ("bad token", "retry failed")
    assert steps["open"].selectors == frozenset({"#app", "nav.main"})


@pytest.mark.parametrize(
    "source, error",
    [
        ("{not json", ValueError),
        (b"\xff\xfe", ValueError),
        ("[]", TypeError),
        (_trace(run_id=""), ValueError),
        (_trace(run_id=7), TypeError),
        (_trace(steps="open"), TypeError),
        (_trace(steps=["open"]), TypeError),
        (_trace(steps=[{"http_status": 200}]), TypeError),
        (_trace(steps=[{"step_id": "a", "http_status": "200"}]), TypeError),
        (_trace(steps=[{"step_id": "a", "http_status": True}]), TypeError),
        (_trace(steps=[{"step_id": "a", "http_status": 99}]), ValueError),
        (_trace(steps=[{"step_id": "a", "http_status": 600}]), ValueError),
        (_trace(steps=[{"step_id": "a", "http_status": 200, "selectors": "#app"}]), TypeError),
        (_trace(steps=[{"step_id": "a", "http_status": 200, "selectors": [""]}]), ValueError),
        (_trace(steps=[{"step_id": "a", "http_status": 200, "console": [1]}]), TypeError),
        (
            _trace(steps=[{"step_id": "a", "http_status": 200, "console": [{"message": "x"}]}]),
            TypeError,
        ),
        (
            _trace(
                steps=[
                    {"step_id": "a", "http_status": 200, "console": [{"level": "error", "message": 3}]}
                ]
            ),
            TypeError,
        ),
        (
            _trace(
                steps=[
                    {"step_id": "a", "http_status": 200},
                    {"step_id": "a", "http_status": 200},
                ]
            ),
            ValueError,
        ),
    ],
)
def test_malformed_traces_raise(source, error):
    with pytest.raises(error):
        parse_trace(source)


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"step_id": ""}, ValueError),
        ({"step_id": 1}, TypeError),
        ({"step_id": "a", "expected_status": 200}, TypeError),
        ({"step_id": "a", "expected_status": (True,)}, TypeError),
        ({"step_id": "a", "expected_status": (42,)}, ValueError),
        ({"step_id": "a", "required_selectors": ["#app"]}, TypeError),
        ({"step_id": "a", "required_selectors": (" ",)}, ValueError),
        ({"step_id": "a", "allow_console_errors": 1}, TypeError),
    ],
)
def test_invalid_assertions_raise(kwargs, error):
    with pytest.raises(error):
        StepAssertion(**kwargs)


def test_evaluate_rejects_bad_assertion_lists():
    with pytest.raises(ValueError):
        evaluate_trace(_trace(), [])
    with pytest.raises(ValueError):
        evaluate_trace(_trace(), [StepAssertion("open"), StepAssertion("open")])
    with pytest.raises(TypeError):
        evaluate_trace(_trace(), [{"step_id": "open"}])
