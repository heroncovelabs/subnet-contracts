import json

import pytest

from subnet_contracts.bot_bridge_openapi_linter import (
    classify_property,
    lint_openapi,
    lint_openapi_json,
    main,
)


def spec_with(schema, extra=None):
    s = {
        "openapi": "3.0.0",
        "paths": {
            "/quote": {
                "get": {
                    "responses": {
                        "200": {"content": {"application/json": {"schema": schema}}}
                    }
                }
            }
        },
    }
    if extra:
        s["components"] = {"schemas": extra}
    return s


def test_clean_spec_passes():
    schema = {"type": "object", "properties": {"id": {"type": "string"}, "price": {"type": "number"}}}
    assert lint_openapi(spec_with(schema)) == []


@pytest.mark.parametrize(
    "name,cat",
    [
        ("estimator_score", "estimator"),
        ("privateEstimator", "estimator"),
        ("reserve_floor", "reserve"),
        ("reserveRatio", "reserve"),
        ("model_id", "model-identity"),
        ("modelName", "model-identity"),
        ("llm_name", "model-identity"),
    ],
)
def test_classify_forbidden(name, cat):
    assert classify_property(name) == cat


@pytest.mark.parametrize("name", ["id", "model", "models_count", "price", "modeled"])
def test_classify_allowed(name):
    assert classify_property(name) is None


def test_nested_and_array_detected():
    schema = {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {"type": "object", "properties": {"model_id": {}}}}
        },
    }
    f = lint_openapi(spec_with(schema))
    assert len(f) == 1
    assert f[0].category == "model-identity"
    assert f[0].path.endswith("items[].model_id")


def test_ref_resolution_and_cycle():
    comps = {
        "Node": {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Node"}, "reserve": {}}}
    }
    f = lint_openapi(spec_with({"$ref": "#/components/schemas/Node"}, comps))
    assert [x.category for x in f] == ["reserve"]


def test_unresolved_ref_reported():
    f = lint_openapi(spec_with({"$ref": "#/components/schemas/Missing"}))
    assert f[0].category == "unresolved-ref"


def test_composition_detected():
    schema = {"allOf": [{"properties": {"estimator": {}}}], "oneOf": [{"properties": {"model_version": {}}}]}
    cats = sorted(x.category for x in lint_openapi(spec_with(schema)))
    assert cats == ["estimator", "model-identity"]


def test_required_only_property_detected():
    f = lint_openapi(spec_with({"required": ["reserve_floor"]}))
    assert len(f) == 1 and f[0].category == "reserve"


def test_header_detected():
    spec = spec_with({})
    spec["paths"]["/quote"]["get"]["responses"]["200"]["headers"] = {"X-Model-Id": {}}
    f = lint_openapi(spec)
    assert len(f) == 1 and f[0].category == "model-identity"


def test_request_bodies_ignored():
    spec = spec_with({})
    spec["paths"]["/quote"]["get"]["requestBody"] = {
        "content": {"application/json": {"schema": {"properties": {"model_id": {}}}}}
    }
    assert lint_openapi(spec) == []


def test_deterministic_and_sorted():
    schema = {"properties": {"reserve_b": {}, "estimator_a": {}, "model_id": {}}}
    a = lint_openapi(spec_with(schema))
    b = lint_openapi(json.loads(json.dumps(spec_with(schema))))
    assert a == b
    assert [x.path for x in a] == sorted(x.path for x in a)


def test_json_helper_and_type_error():
    assert lint_openapi_json('{"paths": {}}') == []
    with pytest.raises(TypeError):
        lint_openapi([])


def test_cli(tmp_path, capsys):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(spec_with({"properties": {"reserve": {}}})))
    assert main([str(p)]) == 1
    assert "reserve" in capsys.readouterr().out
    p.write_text(json.dumps(spec_with({"properties": {"id": {}}})))
    assert main([str(p)]) == 0
    assert main([]) == 2
