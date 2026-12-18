import pytest

from subnet_contracts.schema_migration import plan_schema_migration


def test_identical_schemas_are_safe_and_empty():
    s = {"a": {"type": "int", "required": True}, "b": "string"}
    plan = plan_schema_migration(s, s)
    assert plan["breaking"] is False
    assert plan["safe"] is True
    assert plan["added_optional"] == []
    assert plan["added_required"] == []
    assert plan["removed"] == []
    assert plan["widened"] == []
    assert plan["narrowed"] == []
    assert plan["type_changed"] == []


def test_added_optional_field_is_safe():
    old = {"a": {"type": "int"}}
    new = {"a": {"type": "int"}, "b": {"type": "string", "required": False}}
    plan = plan_schema_migration(old, new)
    assert plan["added_optional"] == ["b"]
    assert plan["added_required"] == []
    assert plan["breaking"] is False


def test_added_required_field_is_breaking():
    old = {"a": {"type": "int"}}
    new = {"a": {"type": "int"}, "b": {"type": "string", "required": True}}
    plan = plan_schema_migration(old, new)
    assert plan["added_required"] == ["b"]
    assert plan["added_optional"] == []
    assert plan["breaking"] is True
    assert plan["safe"] is False


def test_removed_field_is_breaking():
    old = {"a": "int", "b": "string"}
    new = {"a": "int"}
    plan = plan_schema_migration(old, new)
    assert plan["removed"] == ["b"]
    assert plan["breaking"] is True


def test_int_to_float_is_widening_and_safe():
    plan = plan_schema_migration({"x": "int"}, {"x": "float"})
    assert plan["widened"] == [{"field": "x", "from": "int", "to": "float"}]
    assert plan["narrowed"] == []
    assert plan["breaking"] is False


def test_float_to_int_is_narrowing_and_breaking():
    plan = plan_schema_migration({"x": "float"}, {"x": "int"})
    assert plan["narrowed"] == [{"field": "x", "from": "float", "to": "int"}]
    assert plan["widened"] == []
    assert plan["breaking"] is True


def test_number_widening_chain():
    plan = plan_schema_migration({"x": "int"}, {"x": "number"})
    assert plan["widened"] == [{"field": "x", "from": "int", "to": "number"}]
    plan = plan_schema_migration({"x": "number"}, {"x": "int"})
    assert plan["narrowed"] == [{"field": "x", "from": "number", "to": "int"}]


def test_unrelated_type_change_is_breaking():
    plan = plan_schema_migration({"x": "string"}, {"x": "int"})
    assert plan["type_changed"] == [{"field": "x", "from": "string", "to": "int"}]
    assert plan["widened"] == [] and plan["narrowed"] == []
    assert plan["breaking"] is True


def test_optional_to_required_is_breaking():
    old = {"x": {"type": "int", "required": False}}
    new = {"x": {"type": "int", "required": True}}
    plan = plan_schema_migration(old, new)
    assert plan["required_tightened"] == ["x"]
    assert plan["breaking"] is True


def test_required_to_optional_is_safe():
    old = {"x": {"type": "int", "required": True}}
    new = {"x": {"type": "int", "required": False}}
    plan = plan_schema_migration(old, new)
    assert plan["required_loosened"] == ["x"]
    assert plan["breaking"] is False


def test_wrapped_fields_key_is_accepted():
    old = {"fields": {"a": "int"}}
    new = {"fields": {"a": "int", "b": "string"}}
    plan = plan_schema_migration(old, new)
    assert plan["added_optional"] == ["b"]


def test_output_is_deterministic_and_sorted():
    old = {"z": "int", "m": "int"}
    new = {"c": "int", "b": {"type": "int", "required": True}, "a": "int"}
    plan1 = plan_schema_migration(old, new)
    plan2 = plan_schema_migration(dict(reversed(list(old.items()))), new)
    assert plan1 == plan2
    assert plan1["added_optional"] == ["a", "c"]
    assert plan1["added_required"] == ["b"]
    assert plan1["removed"] == ["m", "z"]


def test_empty_schemas():
    plan = plan_schema_migration({}, {})
    assert plan["safe"] is True
    assert plan["added_optional"] == [] and plan["removed"] == []


def test_from_empty_adding_required_is_breaking():
    plan = plan_schema_migration({}, {"a": {"type": "int", "required": True}})
    assert plan["added_required"] == ["a"]
    assert plan["breaking"] is True


def test_any_to_concrete_is_narrowing():
    plan = plan_schema_migration({"x": "any"}, {"x": "int"})
    assert plan["narrowed"] == [{"field": "x", "from": "any", "to": "int"}]
    assert plan["breaking"] is True


def test_non_dict_schema_raises():
    with pytest.raises(TypeError):
        plan_schema_migration([], {})


def test_bad_field_spec_raises():
    with pytest.raises(TypeError):
        plan_schema_migration({"a": 3}, {})
