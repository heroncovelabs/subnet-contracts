from subnet_contracts.schema_check import validate_json_schema as v


def test_valid_instance_has_no_errors():
    schema = {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}, "age": {"type": "integer", "minimum": 0}},
    }
    assert v({"name": "a", "age": 3}, schema) == []


def test_boolean_schemas():
    assert v(1, True) == []
    assert v(1, {}) == []
    assert v(1, False) == [": schema forbids any value"]


def test_type_mismatch_root_pointer():
    assert v("x", {"type": "integer"}) == [": expected type integer, got string"]


def test_type_list_and_null():
    assert v(None, {"type": ["string", "null"]}) == []
    assert v(1, {"type": ["string", "null"]}) == [
        ": expected type string or null, got integer"
    ]


def test_integer_accepts_integral_float_rejects_bool():
    assert v(2.0, {"type": "integer"}) == []
    assert v(2.5, {"type": "integer"}) != []
    assert v(True, {"type": "number"}) != []
    assert v(True, {"type": "boolean"}) == []


def test_required_missing():
    errs = v({}, {"required": ["a", "b"]})
    assert errs == [": missing required property 'a'", ": missing required property 'b'"]


def test_nested_properties_pointer_escaping():
    schema = {"properties": {"a/b": {"properties": {"c~d": {"type": "string"}}}}}
    assert v({"a/b": {"c~d": 1}}, schema) == [
        "/a~1b/c~0d: expected type string, got integer"
    ]
    schema2 = {"properties": {"a/b": {"type": "string"}}}
    assert v({"a/b": 1}, schema2) == ["/a~1b: expected type string, got integer"]


def test_additional_properties_false_sorted():
    schema = {"properties": {"a": {}}, "additionalProperties": False}
    assert v({"a": 1, "z": 1, "b": 2}, schema) == [
        "/b: additional property not allowed",
        "/z: additional property not allowed",
    ]


def test_additional_properties_schema():
    schema = {"properties": {"a": {}}, "additionalProperties": {"type": "string"}}
    assert v({"a": 1, "b": "ok", "c": 3}, schema) == ["/c: expected type string, got integer"]


def test_additional_properties_true_allowed():
    assert v({"x": 1}, {"additionalProperties": True}) == []


def test_items_schema_paths():
    schema = {"type": "array", "items": {"type": "integer"}}
    assert v([1, "x", 3, None], schema) == [
        "/1: expected type integer, got string",
        "/3: expected type integer, got null",
    ]


def test_items_tuple_form():
    schema = {"items": [{"type": "string"}, {"type": "integer"}]}
    assert v(["a", 1, "extra"], schema) == []
    assert v([1, "b"], schema) == [
        "/0: expected type string, got integer",
        "/1: expected type integer, got string",
    ]


def test_nested_array_object_pointer():
    schema = {
        "properties": {
            "items": {"type": "array", "items": {"properties": {"name": {"type": "string"}}}}
        }
    }
    assert v({"items": [{"name": "ok"}, {"name": 5}]}, schema) == [
        "/items/1/name: expected type string, got integer"
    ]


def test_enum_including_bool_vs_int_distinction():
    assert v("a", {"enum": ["a", "b"]}) == []
    assert v("c", {"enum": ["a", "b"]}) == [
        ": value is not one of the allowed enum values"
    ]
    assert v(1, {"enum": [True]}) != []
    assert v(1.0, {"enum": [1]}) == []
    assert v([1, {"a": 2}], {"enum": [[1, {"a": 2.0}]]}) == []


def test_minimum_maximum_inclusive():
    assert v(5, {"minimum": 5, "maximum": 5}) == []
    assert v(4, {"minimum": 5}) == [": 4 is less than minimum 5"]
    assert v(6, {"maximum": 5}) == [": 6 is greater than maximum 5"]


def test_minimum_ignores_non_numbers():
    assert v("x", {"minimum": 5}) == []


def test_min_max_length_counts_characters():
    assert v("héllo", {"minLength": 5, "maxLength": 5}) == []
    assert v("", {"minLength": 1}) == [": string is shorter than minLength 1"]
    assert v("abcd", {"maxLength": 3}) == [": string is longer than maxLength 3"]


def test_pattern_uses_search_semantics():
    assert v("abc123", {"pattern": "[0-9]+"}) == []
    assert v("abc", {"pattern": "^[0-9]+$"}) == [
        ": string does not match pattern '^[0-9]+$'"
    ]


def test_constraints_ignore_other_types():
    assert v(3, {"pattern": "x", "minLength": 9}) == []


def test_type_failure_short_circuits_other_keywords():
    assert v("abc", {"type": "integer", "minLength": 10}) == [
        ": expected type integer, got string"
    ]


def test_multiple_errors_deterministic_order():
    schema = {
        "type": "object",
        "required": ["a"],
        "properties": {"b": {"type": "integer", "minimum": 10}},
        "additionalProperties": False,
    }
    first = v({"b": 1, "q": 2}, schema)
    assert first == v({"b": 1, "q": 2}, schema)
    assert first == [
        ": missing required property 'a'",
        "/b: 1 is less than minimum 10",
        "/q: additional property not allowed",
    ]


def test_empty_schema_accepts_anything():
    assert v({"any": [1, "x"]}, {}) == []
