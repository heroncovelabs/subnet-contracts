"""Minimal JSON Schema validator (draft-07 / 2020-12 core subset), stdlib only.

Supported keywords: type, required, properties, additionalProperties, items,
enum, minimum, maximum, minLength, maxLength, pattern.

Errors are returned as strings of the form ``"<json-pointer>: <message>"``.
The root pointer is the empty string. Ordering is deterministic: keywords are
applied in a fixed order, properties follow schema order, and extra properties
are reported in sorted key order.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["validate_json_schema"]

_TYPE_NAMES = ("null", "boolean", "integer", "number", "string", "array", "object")


def _escape(token: str) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def _child(pointer: str, token: Any) -> str:
    return f"{pointer}/{_escape(token)}"


def _is_type(instance: Any, type_name: str) -> bool:
    if type_name == "null":
        return instance is None
    if type_name == "boolean":
        return isinstance(instance, bool)
    if type_name == "integer":
        if isinstance(instance, bool):
            return False
        if isinstance(instance, int):
            return True
        return isinstance(instance, float) and instance.is_integer()
    if type_name == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if type_name == "string":
        return isinstance(instance, str)
    if type_name == "array":
        return isinstance(instance, list)
    if type_name == "object":
        return isinstance(instance, dict)
    return False


def _json_equal(a: Any, b: Any) -> bool:
    """JSON equality: booleans are never equal to numbers, and containers compare recursively."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return a == b


def _describe(instance: Any) -> str:
    if instance is None:
        return "null"
    if isinstance(instance, bool):
        return "boolean"
    if isinstance(instance, int):
        return "integer"
    if isinstance(instance, float):
        return "number"
    if isinstance(instance, str):
        return "string"
    if isinstance(instance, list):
        return "array"
    if isinstance(instance, dict):
        return "object"
    return type(instance).__name__


def _validate(instance: Any, schema: Any, pointer: str, errors: list[str]) -> None:
    if schema is True or schema == {}:
        return
    if schema is False:
        errors.append(f"{pointer}: schema forbids any value")
        return
    if not isinstance(schema, dict):
        raise TypeError("schema must be a dict or boolean")

    # type
    if "type" in schema:
        types = schema["type"]
        if isinstance(types, str):
            types = [types]
        if not any(_is_type(instance, t) for t in types):
            errors.append(
                f"{pointer}: expected type {' or '.join(types)}, got {_describe(instance)}"
            )
            return  # further keyword checks would be noise

    # enum
    if "enum" in schema:
        if not any(_json_equal(instance, option) for option in schema["enum"]):
            errors.append(f"{pointer}: value is not one of the allowed enum values")

    # numeric bounds
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{pointer}: {instance} is less than minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{pointer}: {instance} is greater than maximum {schema['maximum']}")

    # string constraints
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{pointer}: string is shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{pointer}: string is longer than maxLength {schema['maxLength']}")
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(f"{pointer}: string does not match pattern {schema['pattern']!r}")

    # object constraints
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{pointer}: missing required property {key!r}")
        properties = schema.get("properties", {})
        for key, subschema in properties.items():
            if key in instance:
                _validate(instance[key], subschema, _child(pointer, key), errors)
        if "additionalProperties" in schema:
            additional = schema["additionalProperties"]
            extras = sorted(k for k in instance if k not in properties)
            for key in extras:
                child = _child(pointer, key)
                if additional is False:
                    errors.append(f"{child}: additional property not allowed")
                elif additional is not True:
                    _validate(instance[key], additional, child, errors)

    # array constraints
    if isinstance(instance, list) and "items" in schema:
        items = schema["items"]
        if isinstance(items, list):  # tuple form (draft-07 style)
            for index, subschema in enumerate(items):
                if index < len(instance):
                    _validate(instance[index], subschema, _child(pointer, index), errors)
        else:
            for index, item in enumerate(instance):
                _validate(item, items, _child(pointer, index), errors)


def validate_json_schema(instance: Any, schema: Any) -> list[str]:
    """Validate ``instance`` against ``schema``; return a list of error strings.

    An empty list means the instance is valid. Each error is prefixed with a
    JSON pointer (RFC 6901) locating the offending value, e.g. ``/items/0/name``.
    """
    errors: list[str] = []
    _validate(instance, schema, "", errors)
    return errors
