import json

import pytest

from subnet_contracts.bitts_ui_flow_spec_parser import (
    PARSER_VERSION,
    VIEWPORT_PRESETS,
    FlowSpecError,
    FlowStep,
    parse_flow_spec,
    validate_route,
)


def _spec(**overrides):
    spec = {
        "spec_id": "public-repo.docs-search",
        "viewport": "desktop",
        "steps": [
            {"action": "navigate", "route": "/docs?tab=api"},
            {"action": "fill", "selector": "#search", "value": "Graded"},
            {"action": "press", "selector": "#search", "key": "Enter"},
            {"action": "wait_for", "selector": ".results", "timeout_ms": 5000},
            {"action": "click", "selector": ".results a"},
            {"action": "assert_url", "route": "/docs/graded"},
            {"action": "assert_text", "selector": "h1", "expected": "Graded runs"},
            {"action": "assert_visible", "selector": "nav"},
            {"action": "assert_count", "selector": "li.item", "expected": 3},
            {"action": "assert_title", "expected": "Docs - The Ormas team"},
        ],
    }
    spec.update(overrides)
    return spec


def _issues(spec):
    with pytest.raises(FlowSpecError) as info:
        parse_flow_spec(spec)
    return info.value.issues


def test_parses_valid_spec():
    flow = parse_flow_spec(_spec())
    assert flow.spec_id == "public-repo.docs-search"
    assert flow.viewport == VIEWPORT_PRESETS["desktop"]
    assert (flow.viewport.width, flow.viewport.height) == (1920, 1080)
    assert flow.parser_version == PARSER_VERSION
    assert len(flow.steps) == 10
    assert flow.assertion_count == 5
    assert flow.steps[0] == FlowStep(index=0, action="navigate", route="/docs?tab=api")
    assert flow.steps[3].timeout_ms == 5000
    assert flow.steps[8].expected == 3
    assert not flow.steps[1].is_assertion and flow.steps[6].is_assertion


def test_json_text_matches_mapping_and_is_deterministic():
    spec = _spec(viewport="mobile")
    first = parse_flow_spec(json.dumps(spec))
    second = parse_flow_spec(spec)
    assert first == second
    assert first.viewport.name == "mobile"


@pytest.mark.parametrize("name", sorted(VIEWPORT_PRESETS))
def test_all_viewport_presets_accepted(name):
    assert parse_flow_spec(_spec(viewport=name)).viewport.name == name


@pytest.mark.parametrize("viewport", ["Desktop", "4k", "", None, 1920, {"width": 10}])
def test_rejects_unknown_viewport(viewport):
    assert any(issue.startswith("viewport must be one of") for issue in _issues(_spec(viewport=viewport)))


@pytest.mark.parametrize("route", ["/", "/docs", "/a/b-c_d.e", "/search?q=x&page=2", "/a/..b"])
def test_valid_routes(route):
    assert validate_route(route) is None


@pytest.mark.parametrize(
    "route, fragment",
    [
        ("", "non-empty"),
        (None, "non-empty"),
        ("docs", "single '/'"),
        ("//evil.example/x", "single '/'"),
        ("https://example.org/", "single '/'"),
        ("/a b", "whitespace"),
        ("/a\\b", "backslashes"),
        ("/docs#top", "fragment"),
        ("/a/../private-repo", "'..'"),
        ("/user/{{id}}", "placeholders"),
        ("/user/${id}", "placeholders"),
    ],
)
def test_invalid_routes(route, fragment):
    reason = validate_route(route)
    assert reason is not None and fragment in reason


def test_invalid_route_in_step_reported_with_path():
    spec = _spec()
    spec["steps"][5] = {"action": "assert_url", "route": "https://example.org"}
    issues = _issues(spec)
    assert len(issues) == 1
    assert issues[0].startswith("steps[5].route must be a same-origin")


@pytest.mark.parametrize("spec_id", ["", "Upper", "-lead", "a b", "x" * 65, None, 7])
def test_rejects_bad_spec_id(spec_id):
    assert any(issue.startswith("spec_id") for issue in _issues(_spec(spec_id=spec_id)))


def test_rejects_unexpected_top_level_fields():
    assert _issues(_spec(seed=1)) == ("spec has unexpected fields: ['seed']",)


@pytest.mark.parametrize("bad", [[], None, "steps", {"0": {}}])
def test_rejects_missing_or_empty_steps(bad):
    assert "steps must be a non-empty list" in _issues(_spec(steps=bad))


def test_rejects_too_many_steps():
    steps = [{"action": "navigate", "route": "/"}] + [{"action": "assert_visible", "selector": "a"}] * 200
    assert _issues(_spec(steps=steps)) == ("steps must contain at most 200 entries",)


def test_first_step_must_navigate():
    spec = _spec(steps=[{"action": "assert_visible", "selector": "nav"}])
    assert _issues(spec) == ("steps[0] must be a navigate step",)


def test_requires_an_assertion():
    spec = _spec(steps=[{"action": "navigate", "route": "/"}, {"action": "click", "selector": "a"}])
    assert _issues(spec) == ("steps must include at least one assertion step",)


def test_rejects_unknown_action_and_non_mapping_step():
    spec = _spec()
    spec["steps"][1] = {"action": "sleep", "ms": 100}
    spec["steps"][2] = "click"
    issues = _issues(spec)
    assert issues[0].startswith("steps[1].action must be one of")
    assert issues[1] == "steps[2] must be a mapping"


def test_reports_missing_and_unexpected_fields():
    spec = _spec()
    spec["steps"][4] = {"action": "click", "route": "/x"}
    assert _issues(spec) == (
        "steps[4] has unexpected fields for click: ['route']",
        "steps[4] is missing fields for click: ['selector']",
    )


@pytest.mark.parametrize("timeout", [0, -1, 30_001, 1.5, True, "100"])
def test_rejects_bad_timeout(timeout):
    spec = _spec()
    spec["steps"][3]["timeout_ms"] = timeout
    assert _issues(spec) == ("steps[3].timeout_ms must be an integer in [1, 30000]",)


@pytest.mark.parametrize("expected", [-1, 1.0, True, "3"])
def test_rejects_bad_assert_count(expected):
    spec = _spec()
    spec["steps"][8]["expected"] = expected
    assert _issues(spec) == ("steps[8].expected must be a non-negative integer",)


@pytest.mark.parametrize(
    "step_index, field, value, message",
    [
        (6, "expected", "Hello {{name}}", "steps[6].expected must not contain template placeholders"),
        (9, "expected", "${title}", "steps[9].expected must not contain template placeholders"),
        (1, "value", "{{random}}", "steps[1].value must not contain template placeholders"),
        (6, "expected", 42, "steps[6].expected must be a string"),
        (2, "key", "", "steps[2].key must be a non-empty string"),
    ],
)
def test_assertions_and_inputs_must_be_literal(step_index, field, value, message):
    spec = _spec()
    spec["steps"][step_index][field] = value
    assert _issues(spec) == (message,)


def test_empty_fill_value_and_expected_text_allowed():
    spec = _spec()
    spec["steps"][1]["value"] = ""
    spec["steps"][6]["expected"] = ""
    flow = parse_flow_spec(spec)
    assert flow.steps[1].value == "" and flow.steps[6].expected == ""


@pytest.mark.parametrize(
    "selector, fragment",
    [("", "non-empty"), ("  ", "non-empty"), (" nav", "whitespace"), ("a" * 513, "at most 512"), (None, "string")],
)
def test_rejects_bad_selector(selector, fragment):
    spec = _spec()
    spec["steps"][7]["selector"] = selector
    issues = _issues(spec)
    assert len(issues) == 1 and issues[0].startswith("steps[7].selector") and fragment in issues[0]


def test_collects_all_issues_in_order():
    issues = _issues({"spec_id": "", "viewport": "watch", "steps": [{"action": "click", "selector": "a"}]})
    assert issues == (
        "spec_id must match [a-z0-9][a-z0-9._-]* (at most 64 characters)",
        "viewport must be one of ['desktop', 'laptop', 'mobile', 'tablet']",
        "steps[0] must be a navigate step",
        "steps must include at least one assertion step",
    )


@pytest.mark.parametrize("spec", ["{not json", "[1, 2]", 3, None])
def test_rejects_non_mapping_input(spec):
    with pytest.raises(FlowSpecError) as info:
        parse_flow_spec(spec)
    assert len(info.value.issues) == 1
    assert isinstance(info.value, ValueError)
    assert str(info.value).startswith("invalid flow spec: spec ")
