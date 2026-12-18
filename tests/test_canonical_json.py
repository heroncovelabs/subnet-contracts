import hashlib
import json
from collections import OrderedDict

import pytest

from subnet_contracts.canonical_json import (
    canonical_dumps,
    canonical_equal,
    canonical_sha256,
)


def test_scalars():
    assert canonical_dumps(None) == "null"
    assert canonical_dumps(True) == "true"
    assert canonical_dumps(False) == "false"
    assert canonical_dumps(0) == "0"
    assert canonical_dumps(-42) == "-42"
    assert canonical_dumps("hi") == '"hi"'


def test_compact_and_sorted_keys():
    obj = {"b": [1, 2, {"z": None, "a": True}], "a": "x"}
    assert canonical_dumps(obj) == '{"a":"x","b":[1,2,{"a":true,"z":null}]}'


def test_empty_containers():
    assert canonical_dumps({}) == "{}"
    assert canonical_dumps([]) == "[]"
    assert canonical_dumps(()) == "[]"
    assert canonical_dumps({"a": [], "b": {}}) == '{"a":[],"b":{}}'


def test_tuple_serializes_as_array():
    assert canonical_dumps((1, "a", None)) == '[1,"a",null]'


def test_insertion_order_does_not_matter():
    a = OrderedDict([("x", 1), ("y", 2), ("z", 3)])
    b = OrderedDict([("z", 3), ("x", 1), ("y", 2)])
    assert canonical_dumps(a) == canonical_dumps(b) == '{"x":1,"y":2,"z":3}'


def test_keys_sorted_by_utf16_code_units():
    # Example from RFC 8785 section 3.2.3: U+1F600 encodes as the surrogate
    # pair D83D DE00, which sorts before U+FB33 in UTF-16.
    obj = {
        "€": "Euro Sign",
        "\r": "Carriage Return",
        "דּ": "Hebrew Letter Dalet With Dagesh",
        "1": "One",
        "\U0001f600": "Emoji: Grinning Face",
        "\u0080": "Control",
        "ö": "Latin Small Letter O With Diaeresis",
    }
    keys = list(json.loads(canonical_dumps(obj)))
    assert keys == ["\r", "1", "\u0080", "ö", "€", "\U0001f600", "דּ"]


def test_string_escaping():
    assert canonical_dumps('a"b\\c') == '"a\\"b\\\\c"'
    assert canonical_dumps("\b\t\n\f\r") == '"\\b\\t\\n\\f\\r"'
    assert canonical_dumps("\x00\x1f") == '"\\u0000\\u001f"'
    assert canonical_dumps("/\x7f") == '"/\x7f"'


def test_non_ascii_emitted_verbatim():
    assert canonical_dumps("café € \U0001f600") == '"café € \U0001f600"'


def test_lone_surrogate_rejected():
    with pytest.raises(ValueError):
        canonical_dumps("\ud800")
    with pytest.raises(ValueError):
        canonical_dumps({"\udc00": 1})


@pytest.mark.parametrize(
    "value, expected",
    [
        (0.0, "0"),
        (-0.0, "0"),
        (1.0, "1"),
        (-1.5, "-1.5"),
        (4.50, "4.5"),
        (0.002, "0.002"),
        (0.000001, "0.000001"),
        (1e-7, "1e-7"),
        (1.5e-7, "1.5e-7"),
        (333333333.3333333, "333333333.3333333"),
        (9007199254740992.0, "9007199254740992"),
        (1e20, "100000000000000000000"),
        (1.23e20, "123000000000000000000"),
        (1e21, "1e+21"),
        (-1.25e22, "-1.25e+22"),
        (5e-324, "5e-324"),
        (1.7976931348623157e308, "1.7976931348623157e+308"),
    ],
)
def test_float_formatting(value, expected):
    assert canonical_dumps(value) == expected


def test_large_int_is_exact():
    assert canonical_dumps(2**70) == "1180591620717411303424"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_rejected(value):
    with pytest.raises(ValueError):
        canonical_dumps(value)
    with pytest.raises(ValueError):
        canonical_dumps({"nested": [value]})


def test_non_string_key_rejected():
    with pytest.raises(TypeError):
        canonical_dumps({1: "a"})


@pytest.mark.parametrize("value", [b"bytes", {1, 2}, object()])
def test_unsupported_type_rejected(value):
    with pytest.raises(TypeError):
        canonical_dumps(value)


def test_circular_reference_rejected():
    items = []
    items.append(items)
    with pytest.raises(ValueError):
        canonical_dumps(items)


def test_shared_reference_is_not_circular():
    shared = {"k": 1}
    assert canonical_dumps([shared, shared]) == '[{"k":1},{"k":1}]'


def test_output_is_valid_json_roundtrip():
    obj = {"n": [1, 2.5, -3], "s": "téxt\n", "b": False, "z": None}
    assert json.loads(canonical_dumps(obj)) == obj


def test_sha256_matches_utf8_digest():
    obj = {"b": 2, "a": "é"}
    expected = hashlib.sha256('{"a":"é","b":2}'.encode("utf-8")).hexdigest()
    assert canonical_sha256(obj) == expected


def test_sha256_is_stable_across_key_order():
    assert canonical_sha256({"a": 1, "b": 2}) == canonical_sha256({"b": 2, "a": 1})
    assert canonical_sha256({"a": 1}) != canonical_sha256({"a": 2})


def test_sha256_known_value():
    assert canonical_sha256({}) == hashlib.sha256(b"{}").hexdigest()


def test_canonical_equal():
    assert canonical_equal({"a": [1, 2]}, {"a": (1, 2)}) is True
    assert canonical_equal({"x": 1, "y": 2}, {"y": 2, "x": 1}) is True
    assert canonical_equal(1, 1.0) is True
    assert canonical_equal([1, 2], [2, 1]) is False
    assert canonical_equal({"a": 1}, {"a": "1"}) is False
    assert canonical_equal(True, 1) is False


def test_canonical_equal_propagates_errors():
    with pytest.raises(ValueError):
        canonical_equal({"a": float("nan")}, {"a": float("nan")})
