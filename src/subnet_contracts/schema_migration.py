"""Classify schema changes between two versions of a field schema.

Pure stdlib. A schema is either a mapping of field name -> spec, or a dict
with a top-level ``"fields"`` mapping. A field spec is a dict with optional
keys ``"type"`` (str, default ``"any"``) and ``"required"`` (bool, default
False). Bare strings are accepted as shorthand for ``{"type": <str>}``.

Classification rules:
  * field only in new, optional      -> added_optional (safe)
  * field only in new, required      -> added_required (breaking)
  * field only in old                -> removed (breaking)
  * optional -> required             -> required_tightened (breaking)
  * required -> optional             -> required_loosened (safe)
  * type widened (e.g. int -> float) -> widened (safe)
  * type narrowed (e.g. float -> int) -> narrowed (breaking)
  * any other type change            -> type_changed (breaking)

Output lists are sorted by field name so results are deterministic.
"""

from __future__ import annotations

from typing import Any

# (from_type, to_type) pairs where every value of from_type is a valid to_type.
_WIDENINGS: frozenset = frozenset(
    {
        ("int", "float"),
        ("int", "number"),
        ("float", "number"),
        ("bool", "int"),
        ("bool", "float"),
        ("bool", "number"),
    }
)


def _normalise_fields(schema: Any) -> dict:
    if not isinstance(schema, dict):
        raise TypeError("schema must be a dict")
    if "fields" in schema and isinstance(schema["fields"], dict):
        schema = schema["fields"]
    out: dict = {}
    for name in sorted(schema):
        spec = schema[name]
        if isinstance(spec, str):
            spec = {"type": spec}
        elif not isinstance(spec, dict):
            raise TypeError(f"field {name!r} spec must be a dict or str")
        out[name] = {
            "type": str(spec.get("type", "any")),
            "required": bool(spec.get("required", False)),
        }
    return out


def _classify_type(old_type: str, new_type: str) -> str:
    """Return 'same', 'widened', 'narrowed' or 'changed'."""
    if old_type == new_type:
        return "same"
    if (old_type, new_type) in _WIDENINGS:
        return "widened"
    if (new_type, old_type) in _WIDENINGS:
        return "narrowed"
    if old_type == "any" or new_type == "any":
        # Moving to "any" is an unconstrained widening; moving from "any"
        # to a concrete type is a narrowing.
        return "widened" if new_type == "any" else "narrowed"
    return "changed"


def plan_schema_migration(old_schema: Any, new_schema: Any) -> dict:
    """Plan a migration from ``old_schema`` to ``new_schema``.

    Returns a dict with sorted lists under ``added_optional``,
    ``added_required``, ``removed``, ``required_tightened``,
    ``required_loosened``, ``widened``, ``narrowed`` and ``type_changed``,
    plus booleans ``breaking`` and ``safe`` (``safe`` is ``not breaking``).
    """
    old = _normalise_fields(old_schema)
    new = _normalise_fields(new_schema)

    added_optional: list = []
    added_required: list = []
    removed: list = []
    required_tightened: list = []
    required_loosened: list = []
    widened: list = []
    narrowed: list = []
    type_changed: list = []

    for name in sorted(set(old) | set(new)):
        if name not in old:
            if new[name]["required"]:
                added_required.append(name)
            else:
                added_optional.append(name)
            continue
        if name not in new:
            removed.append(name)
            continue

        o, n = old[name], new[name]
        if not o["required"] and n["required"]:
            required_tightened.append(name)
        elif o["required"] and not n["required"]:
            required_loosened.append(name)

        change = _classify_type(o["type"], n["type"])
        entry = {"field": name, "from": o["type"], "to": n["type"]}
        if change == "widened":
            widened.append(entry)
        elif change == "narrowed":
            narrowed.append(entry)
        elif change == "changed":
            type_changed.append(entry)

    breaking = bool(
        added_required
        or removed
        or required_tightened
        or narrowed
        or type_changed
    )
    return {
        "added_optional": added_optional,
        "added_required": added_required,
        "removed": removed,
        "required_tightened": required_tightened,
        "required_loosened": required_loosened,
        "widened": widened,
        "narrowed": narrowed,
        "type_changed": type_changed,
        "breaking": breaking,
        "safe": not breaking,
    }
