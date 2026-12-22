"""Deterministic tests for the zero-leak receipt sanitizer."""

import copy
import json
from decimal import Decimal
from types import MappingProxyType

import pytest

from subnet_contracts.receipt_zero_leak_sanitizer import (
    FORBIDDEN_KEYS,
    MAX_DEPTH,
    ForbiddenKeyLeak,
    assert_zero_leak,
    export_receipt_json,
    find_forbidden_keys,
    is_forbidden_key,
    sanitize_receipt,
)

NAMES = ["model", "provider", "client_reserve", "margin_curve", "estimator"]
SECRET = "private-repo-only-value"


def all_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_keys(item)


def test_forbidden_set_is_exact():
    assert FORBIDDEN_KEYS == set(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_removes_key_at_every_depth(name):
    receipt = {
        name: SECRET,
        "level": "Graded",
        "items": [{name: {"nested": SECRET}}, ({"deep": [{name: SECRET}]},)],
    }

    exported = export_receipt_json(receipt)

    assert SECRET not in exported
    assert name not in set(all_keys(json.loads(exported)))
    assert json.loads(exported) == {"level": "Graded", "items": [{}, [{"deep": [{}]}]]}


@pytest.mark.parametrize(
    "key",
    [
        "Model",
        "MODEL",
        "MODELs",
        "models",
        "model_id",
        "modelName",
        "model2",
        "base.model",
        "LLMProvider",
        "provider-id",
        "clientReserve",
        "CLIENTRESERVE",
        "client reserve usd",
        "client-reserves",
        "marginCurve",
        "margin__curve",
        "cost_estimator",
        "mo\u200bdel",
        "\uff4d\uff4f\uff44\uff45\uff4c",
    ],
)
def test_key_variants_are_forbidden(key):
    assert is_forbidden_key(key)
    assert sanitize_receipt({key: SECRET}) == {}


@pytest.mark.parametrize(
    "key",
    ["remodel", "modeled", "provided", "client", "reserve", "margin", "estimate", ""],
)
def test_unrelated_keys_are_kept(key):
    assert not is_forbidden_key(key)
    assert sanitize_receipt({key: 1}) == {key: 1}


def test_export_is_canonical_and_order_independent():
    first = {"b": Decimal("1.50"), "a": "public repo", "model": SECRET}
    second = {"a": "public repo", "b": Decimal("1.50")}

    assert export_receipt_json(first) == export_receipt_json(second)
    assert export_receipt_json(first) == '{"a":"public repo","b":"1.50"}'


def test_scalars_and_free_text_are_preserved():
    receipt = {
        "status": "Graded",
        "ok": True,
        "none": None,
        "count": 3,
        "note": "the model key is not exported",
        "bracketed": "[public repo] ready",
        "embedded": '{ "z": 1, "a": 2 }',
    }

    assert sanitize_receipt(receipt) == receipt


def test_does_not_mutate_input_and_accepts_any_mapping():
    receipt = {"items": [{"provider": SECRET, "id": 1}]}
    snapshot = copy.deepcopy(receipt)

    result = sanitize_receipt(MappingProxyType(receipt))

    assert result == {"items": [{"id": 1}]}
    assert receipt == snapshot


@pytest.mark.parametrize(
    "embedded",
    [
        json.dumps({"estimator": SECRET, "id": 1}),
        json.dumps([{"estimator": SECRET, "id": 1}]),
        json.dumps(json.dumps({"estimator": SECRET, "id": 1})),
        '{"estimator":"' + SECRET + '","id":1,"big":' + "9" * 5000 + "}",
    ],
)
def test_sanitizes_json_embedded_in_strings(embedded):
    exported = export_receipt_json({"payload": embedded})

    assert "estimator" not in exported
    assert SECRET not in exported


def test_find_reports_sorted_json_pointers():
    value = {
        "z": [{"model": 1}],
        "a/b": {"provider": {"model": 2}},
        "raw": '{"margin_curve": []}',
    }

    assert find_forbidden_keys(value) == [
        "/a~1b/provider",
        "/raw/margin_curve",
        "/z/0/model",
    ]


def test_assert_zero_leak_passes_clean_json():
    assert assert_zero_leak('{"repo":"public repo","items":[1,"model"]}') is None


@pytest.mark.parametrize("name", NAMES)
def test_assert_zero_leak_raises_without_echoing_values(name):
    text = json.dumps({"items": [{name: SECRET}]})

    with pytest.raises(ForbiddenKeyLeak) as caught:
        assert_zero_leak(text)

    assert caught.value.paths == (f"/items/0/{name}",)
    assert SECRET not in str(caught.value)


def test_assert_zero_leak_inspects_duplicate_keys():
    with pytest.raises(ForbiddenKeyLeak):
        assert_zero_leak('{"a":{"model":1},"a":2}')


def test_assert_zero_leak_rejects_bad_input():
    with pytest.raises(TypeError):
        assert_zero_leak(b"{}")
    with pytest.raises(ValueError):
        assert_zero_leak("{not json")
    with pytest.raises(ValueError, match="nest"):
        assert_zero_leak("[" * 100_000 + "]" * 100_000)


@pytest.mark.parametrize("receipt", [None, [], "{}", 1])
def test_rejects_non_mapping_receipt(receipt):
    with pytest.raises(TypeError, match="receipt"):
        export_receipt_json(receipt)


@pytest.mark.parametrize("value", [b"x", {1, 2}, object()])
def test_rejects_unsupported_values(value):
    with pytest.raises(TypeError, match="not exportable"):
        export_receipt_json({"v": value})


def test_rejects_non_string_keys():
    with pytest.raises(TypeError, match="keys must be str"):
        export_receipt_json({"v": {1: 2}})
    with pytest.raises(TypeError, match="key must be a string"):
        is_forbidden_key(1)


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), Decimal("NaN"), Decimal("Infinity"), "\ud800"]
)
def test_rejects_unserializable_values(value):
    with pytest.raises(ValueError):
        export_receipt_json({"v": value})


def test_rejects_circular_and_too_deep_input():
    circular = {}
    circular["self"] = circular
    deep = {}
    for _ in range(MAX_DEPTH + 1):
        deep = {"v": deep}

    for receipt in (circular, deep):
        with pytest.raises(ValueError, match="nesting"):
            export_receipt_json(receipt)
