"""Validate open-data records against a declared column schema.

A portal that publishes open data should be able to state, up front, which
columns each record carries, which of them are mandatory, what kind of value
each column holds, which enumerations are allowed and which date shape is
expected.  This module validates a batch of record mappings against that
declared schema and renders a deterministic conformance report.

Only the Python standard library is used and inputs are never modified.

Schema
------
A schema is a mapping with a ``columns`` member.  Columns may be declared as
a mapping from column name to column options::

    {"columns": {"permit_id": {"type": "string", "required": True},
                 "status": {"enum": ["open", "closed"]}}}

or as a list of mappings that each name their column::

    {"columns": [{"name": "permit_id", "type": "string", "required": True},
                 {"name": "status", "enum": ["open", "closed"]}]}

Column options
--------------
``type``
    A scalar type from :data:`SCALAR_TYPES` or a list of them (for example
    ``["string", "null"]``).  A list accepts any one of its members.  The
    accepted forms are:

    * ``string``: a ``str``
    * ``integer``: an ``int`` (not ``bool``) or a string of digits
    * ``number``: an ``int`` or ``float`` (not ``bool``) or numeric text
    * ``boolean``: a ``bool`` or ``"true"``/``"false"``/``"yes"``/``"no"``
    * ``date``: a ``datetime.date`` (not a ``datetime``) or text parsed with
      ``format``; without a ``format`` the shapes in :data:`DATE_FORMATS`
      are tried
    * ``datetime``: a ``datetime.datetime`` or ISO-8601 text; with a
      ``format``, ``strptime`` text
    * ``null``: only ``None``
``required``
    ``True`` when the key must be present.  A present ``None`` is checked as
    a value and accepted when the column is nullable.
``nullable``
    Allow ``None`` regardless of ``type``.  Types that include ``"null"``
    are always nullable.
``enum``
    A non-empty list of allowed values.  Comparison is type-strict:
    ``True`` does not equal ``1`` and ``1`` does not equal ``"1"``.  Values
    are coerced to the column type before comparison, so a date column may
    list dates written as text.
``format``
    For ``date`` and ``datetime`` columns a ``strptime`` format.  For string
    columns one of the names in :data:`STRING_FORMATS` or a regular
    expression that must match the entire value.
``pattern``
    A regular expression that a string value must match entirely.
``min_length`` / ``max_length``
    Inclusive bounds on the number of characters in a string value.
``minimum`` / ``maximum``
    Inclusive bounds on an integer or number value.

Records
-------
``records`` is an iterable of mappings.  Each record is identified in the
report by its zero-based ``record_index``.  A record that is not a mapping
yields a single ``invalid_record`` problem with an empty ``field``.  Unknown
record keys are reported as ``unknown_field`` unless ``allow_unknown_fields``
is true.

Report
------
:func:`validate_open_data_schema` returns a JSON-compatible mapping::

    {"ok": bool, "record_count": int, "problem_count": int,
     "problem_counts": {"<code>": int, ...},
     "problems": [{"record_index": int, "field": str, "code": str,
                   "message": str}, ...],
     "summary": str}

``problems`` is sorted by ``(record_index, field, code, message)`` and is
identical for identical input.  Each problem is represented by
:class:`SchemaProblem` and serialized into the report as a plain dictionary.
"""

from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DATE_FORMATS",
    "PROBLEM_CODES",
    "SCALAR_TYPES",
    "STRING_FORMATS",
    "SchemaProblem",
    "validate_open_data_schema",
]

SCALAR_TYPES = (
    "string",
    "integer",
    "number",
    "boolean",
    "date",
    "datetime",
    "null",
)

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y")

STRING_FORMATS = {
    "email": r"[^@\s]+@[^@\s]+\.[^@\s]+",
    "url": r"[A-Za-z][A-Za-z0-9+.-]*://[^\s]+",
    "uuid": r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}",
    "zip": r"\d{5}",
    "zip+4": r"\d{5}-\d{4}",
    "date": r"\d{4}[-/]\d{2}[-/]\d{2}",
    "datetime": r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?",
}

PROBLEM_CODES = (
    "invalid_record",
    "missing_field",
    "type_mismatch",
    "invalid_date",
    "enum_violation",
    "pattern_violation",
    "min_length",
    "max_length",
    "range_violation",
    "unknown_field",
)

_TYPE_LABELS = {
    "string": "a string",
    "integer": "an integer",
    "number": "a number",
    "boolean": "a boolean",
    "date": "a date",
    "datetime": "a datetime",
    "null": "null",
}

_NUMERIC_TYPES = frozenset({"integer", "number"})
_DATE_TYPES = frozenset({"date", "datetime"})
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:[Zz]|[+-]\d{2}:?\d{2})?$"
)
_INT_RE = re.compile(r"[+-]?\d+")
_TRUE_WORDS = frozenset({"true", "yes", "y", "1"})
_FALSE_WORDS = frozenset({"false", "no", "n", "0"})
_SCHEMA_KEYS = frozenset({"columns", "title", "description", "version"})
_COLUMN_KEYS = frozenset(
    {
        "name",
        "type",
        "required",
        "nullable",
        "enum",
        "format",
        "pattern",
        "min_length",
        "max_length",
        "minimum",
        "maximum",
    }
)


@dataclass(frozen=True)
class SchemaProblem:
    """One conformance problem found in one record."""

    record_index: int
    field: str
    code: str
    message: str

    def sort_key(self) -> tuple[int, str, str, str]:
        return (self.record_index, self.field, self.code, self.message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "record_index": self.record_index,
            "field": self.field,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class _Column:
    name: str
    types: tuple[str, ...]
    required: bool
    nullable: bool
    enum: tuple[Any, ...] | None
    fmt: str | None
    pattern: re.Pattern[str] | None
    min_length: int | None
    max_length: int | None
    minimum: int | float | None
    maximum: int | float | None

    @property
    def accepts_null(self) -> bool:
        return self.nullable or "null" in self.types

    def expected_label(self) -> str:
        labels = [_TYPE_LABELS[kind] for kind in self.types]
        if self.nullable and "null" not in self.types:
            labels.append("null")
        return " or ".join(labels) or "any value"


def _describe(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean " + ("true" if value else "false")
    if isinstance(value, int):
        return f"integer {value!r}"
    if isinstance(value, float):
        if value != value:
            return "number nan"
        return f"number {value!r}"
    if isinstance(value, str):
        return f"string {value!r}"
    if isinstance(value, _dt.datetime):
        return f"datetime {value.isoformat()!r}"
    if isinstance(value, _dt.date):
        return f"date {value.isoformat()!r}"
    return type(value).__name__


def _types(name: str, raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        items: list[Any] = [raw]
    elif isinstance(raw, Iterable) and not isinstance(raw, (bytes, Mapping)):
        items = list(raw)
    else:
        raise TypeError(f"column {name!r}: 'type' must be a string or a list of strings")
    if not items:
        raise ValueError(f"column {name!r}: 'type' must list at least one type")
    for item in items:
        if not isinstance(item, str):
            raise TypeError(f"column {name!r}: 'type' entries must be strings")
        if item not in SCALAR_TYPES:
            raise ValueError(f"column {name!r}: unknown type {item!r}")
    return tuple(dict.fromkeys(items))


def _flag(name: str, key: str, raw: Any) -> bool:
    if raw is None:
        return False
    if not isinstance(raw, bool):
        raise ValueError(f"column {name!r}: {key!r} must be a boolean")
    return raw


def _length(name: str, key: str, raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise ValueError(f"column {name!r}: {key!r} must be a non-negative integer")
    return raw


def _bound(name: str, key: str, raw: Any) -> int | float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw != raw:
        raise ValueError(f"column {name!r}: {key!r} must be a number")
    return raw


def _enum_raw(name: str, raw: Any) -> tuple[Any, ...] | None:
    if raw is None:
        return None
    if isinstance(raw, (str, bytes, Mapping)) or not isinstance(raw, Iterable):
        raise TypeError(f"column {name!r}: 'enum' must be a list of scalar values")
    items = list(raw)
    if not items:
        raise ValueError(f"column {name!r}: 'enum' must list at least one value")
    for item in items:
        if isinstance(item, (list, tuple, set, frozenset, dict, bytes, bytearray)):
            raise TypeError(f"column {name!r}: 'enum' values must be scalars")
        if isinstance(item, float) and item != item:
            raise ValueError(f"column {name!r}: 'enum' values must not be NaN")
    return tuple(items)


def _parse_date_text(text: str, fmt: str | None) -> _dt.date | None:
    text = text.strip()
    if not text:
        return None
    if fmt is not None:
        try:
            return _dt.datetime.strptime(text, fmt).date()
        except ValueError:
            return None
    for candidate in DATE_FORMATS:
        try:
            return _dt.datetime.strptime(text, candidate).date()
        except ValueError:
            continue
    return None


def _matches_iso_date_shape(text: str) -> bool:
    """Check that every numeric component has the expected width."""
    text = text.strip()
    if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", text) is not None:
        return True
    return re.fullmatch(r"\d{2}/\d{2}/\d{4}", text) is not None


def _parse_datetime_text(text: str, fmt: str | None) -> _dt.datetime | None:
    text = text.strip()
    if not text:
        return None
    if fmt is not None:
        try:
            return _dt.datetime.strptime(text, fmt)
        except ValueError:
            return None
    if not _ISO_DATETIME_RE.match(text):
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return _dt.datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _make_pattern(name: str, raw: Any) -> re.Pattern[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise ValueError(f"column {name!r}: 'pattern' must be a non-empty regular expression")
    try:
        return re.compile(raw)
    except re.error as exc:
        raise ValueError(f"column {name!r}: invalid regular expression: {exc}") from None


def _check_enum_members(name: str, enum: tuple[Any, ...], types: tuple[str, ...]) -> None:
    """Reject enum members that could never equal a valid value of the type."""
    for member in enum:
        if not isinstance(member, str):
            continue
        if "date" in types and _parse_date_text(member, None) is None:
            raise ValueError(f"column {name!r}: enum member {member!r} is not a date")
        if "datetime" in types and _parse_datetime_text(member, None) is None:
            raise ValueError(f"column {name!r}: enum member {member!r} is not a datetime")


def _format_problem(name: str, kind: str, fmt: str) -> str | None:
    """Return an error when ``fmt`` is not usable for ``kind``."""
    sample = (
        _dt.datetime(2000, 1, 2, 3, 4, 5) if kind == "datetime" else _dt.date(2000, 1, 2)
    )
    try:
        _dt.datetime.strptime(sample.strftime(fmt), fmt)
    except (ValueError, TypeError):
        return f"column {name!r}: 'format' {fmt!r} is not a valid {kind} format"
    return None


def _check_date_format(name: str, kind: str, fmt: str) -> None:
    problem = _format_problem(name, kind, fmt)
    if problem is not None:
        raise ValueError(problem)


def _make_column(name: str, spec: Mapping[str, Any]) -> _Column:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("column names must be non-empty strings")
    if not isinstance(spec, Mapping):
        raise TypeError(f"column {name!r}: options must be a mapping")
    unknown = sorted(str(key) for key in set(spec) - _COLUMN_KEYS)
    if unknown:
        raise ValueError(f"column {name!r}: unknown options {unknown}")
    types = _types(name, spec.get("type"))
    required = _flag(name, "required", spec.get("required"))
    nullable = _flag(name, "nullable", spec.get("nullable"))
    enum = _enum_raw(name, spec.get("enum"))
    fmt = spec.get("format")
    if fmt is not None and (not isinstance(fmt, str) or not fmt):
        raise ValueError(f"column {name!r}: 'format' must be a non-empty string")
    pattern = _make_pattern(name, spec.get("pattern"))
    if spec.get("pattern") is not None and types and "string" not in types:
        raise ValueError(f"column {name!r}: 'pattern' requires type 'string'")
    date_fmt: str | None = None
    if fmt is not None:
        if "datetime" in types and "date" not in types:
            _check_date_format(name, "datetime", fmt)
            date_fmt = fmt
        elif "date" in types and "datetime" not in types:
            _check_date_format(name, "date", fmt)
            date_fmt = fmt
        elif "date" in types and "datetime" in types:
            date_fmt = fmt
            problems = [
                _format_problem(name, "date", fmt),
                _format_problem(name, "datetime", fmt),
            ]
            if all(problems):
                raise ValueError(problems[0])
        elif not types or "string" in types:
            regex = STRING_FORMATS.get(fmt, fmt)
            if fmt in STRING_FORMATS:
                pattern = _make_pattern(name, regex)
            else:
                try:
                    re.compile(regex)
                except re.error:
                    raise ValueError(
                        f"column {name!r}: 'format' must be one of "
                        f"{sorted(STRING_FORMATS)} or a regular expression"
                    ) from None
                pattern = _make_pattern(name, regex)
        else:
            raise ValueError(f"column {name!r}: 'format' is not supported for type {types}")
    min_length = _length(name, "min_length", spec.get("min_length"))
    max_length = _length(name, "max_length", spec.get("max_length"))
    minimum = _bound(name, "minimum", spec.get("minimum"))
    maximum = _bound(name, "maximum", spec.get("maximum"))
    if min_length is not None and types and "string" not in types:
        raise ValueError(f"column {name!r}: 'min_length' requires type 'string'")
    if max_length is not None and types and "string" not in types:
        raise ValueError(f"column {name!r}: 'max_length' requires type 'string'")
    if minimum is not None and types and not (_NUMERIC_TYPES & set(types)):
        raise ValueError(f"column {name!r}: 'minimum' requires an integer or number type")
    if maximum is not None and types and not (_NUMERIC_TYPES & set(types)):
        raise ValueError(f"column {name!r}: 'maximum' requires an integer or number type")
    if min_length is not None and max_length is not None and min_length > max_length:
        raise ValueError(f"column {name!r}: 'min_length' cannot exceed 'max_length'")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError(f"column {name!r}: 'minimum' cannot exceed 'maximum'")
    if enum is not None:
        _check_enum_members(name, enum, types)
    return _Column(
        name=name,
        types=types,
        required=required,
        nullable=nullable,
        enum=enum,
        fmt=date_fmt,
        pattern=pattern,
        min_length=min_length,
        max_length=max_length,
        minimum=minimum,
        maximum=maximum,
    )


def _columns(schema: Any) -> tuple[_Column, ...]:
    if not isinstance(schema, Mapping):
        raise TypeError("schema: must be a mapping")
    unknown = sorted(str(key) for key in set(schema) - _SCHEMA_KEYS)
    if unknown:
        raise ValueError(f"schema: unknown keys {unknown}")
    if "columns" not in schema:
        raise ValueError("schema: missing 'columns'")
    raw = schema["columns"]
    parsed: list[_Column] = []
    if isinstance(raw, Mapping):
        for name, spec in raw.items():
            parsed.append(_make_column(name, spec))
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes, bytearray)):
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, Mapping):
                raise TypeError("schema.columns entries must be mappings")
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("schema.columns entries require a non-empty 'name'")
            if name in seen:
                raise ValueError(f"schema.columns contains duplicate column {name!r}")
            seen.add(name)
            parsed.append(_make_column(name, item))
    else:
        raise TypeError("schema.columns must be a mapping or a list of mappings")
    if len({column.name for column in parsed}) != len(parsed):
        raise ValueError("schema.columns contains duplicate column names")
    return tuple(parsed)


def _to_date(value: Any, fmt: str | None) -> _dt.date | None:
    if isinstance(value, _dt.datetime):
        return None
    if isinstance(value, _dt.date):
        return value
    if isinstance(value, str):
        return _parse_date_text(value, fmt)
    return None


def _to_datetime(value: Any, fmt: str | None) -> _dt.datetime | None:
    if isinstance(value, _dt.datetime):
        return value
    if isinstance(value, str):
        return _parse_datetime_text(value, fmt)
    return None


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if _INT_RE.fullmatch(text):
            return int(text)
    return None


def _to_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value != value:
            return None
        return value
    if isinstance(value, str):
        text = value.strip()
        if text:
            try:
                parsed = float(text)
            except ValueError:
                return None
            if parsed != parsed:
                return None
            return parsed
    return None


def _to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_WORDS:
            return True
        if lowered in _FALSE_WORDS:
            return False
    return None


def _coerce(kind: str, value: Any, column: _Column) -> tuple[bool, Any]:
    """Return ``(matched, coerced)`` for one candidate type."""
    if kind == "string":
        return isinstance(value, str), value
    if kind == "integer":
        coerced = _to_int(value)
        return coerced is not None, coerced
    if kind == "number":
        coerced = _to_number(value)
        return coerced is not None, coerced
    if kind == "boolean":
        coerced = _to_bool(value)
        return coerced is not None, coerced
    if kind == "date":
        if column.fmt is None and isinstance(value, str) and not _matches_iso_date_shape(value):
            return False, None
        coerced = _to_date(value, column.fmt)
        return coerced is not None, coerced
    if kind == "datetime":
        coerced = _to_datetime(value, column.fmt)
        return coerced is not None, coerced
    return False, None


def _same_scalar(left: Any, right: Any) -> bool:
    """Type-strict equality: bools only equal bools, numbers only numbers."""
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, str) and isinstance(right, str):
        return left == right
    if isinstance(left, _dt.datetime) and isinstance(right, _dt.datetime):
        return left == right
    if isinstance(left, _dt.date) and isinstance(right, _dt.date):
        return left == right
    return type(left) is type(right) and left == right


def _enum_allowed(column: _Column, coerced: Any, kind: str | None) -> bool:
    enum = column.enum
    if enum is None:
        return True
    for member in enum:
        if kind in _DATE_TYPES and isinstance(member, str):
            parsed = (
                _to_date(member, column.fmt)
                if kind == "date"
                else _to_datetime(member, column.fmt)
            )
            if parsed is not None and _same_scalar(parsed, coerced):
                return True
        if _same_scalar(member, coerced):
            return True
    return False


def _apply_constraints(
    column: _Column, value: Any, problems: list[tuple[str, str]]
) -> None:
    if column.pattern is not None and not (
        isinstance(value, str) and column.pattern.fullmatch(value) is not None
    ):
        problems.append(
            (
                "pattern_violation",
                f"{_describe(value)} does not match pattern {column.pattern.pattern!r}",
            )
        )
    if isinstance(value, str):
        if column.min_length is not None and len(value) < column.min_length:
            problems.append(
                (
                    "min_length",
                    f"{value!r} has length {len(value)}, below the minimum {column.min_length}",
                )
            )
        if column.max_length is not None and len(value) > column.max_length:
            problems.append(
                (
                    "max_length",
                    f"{value!r} has length {len(value)}, above the maximum {column.max_length}",
                )
            )
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and value != value:
            return
        if column.minimum is not None and value < column.minimum:
            problems.append(
                ("range_violation", f"{value!r} is below the minimum {column.minimum!r}")
            )
        if column.maximum is not None and value > column.maximum:
            problems.append(
                ("range_violation", f"{value!r} is above the maximum {column.maximum!r}")
            )


def _invalid_date(column: _Column, value: Any) -> bool:
    """A string on a date/datetime column that does not parse as one."""
    if not isinstance(value, str):
        return False
    if not value.strip() and ("date" in column.types or "datetime" in column.types):
        return False
    if "date" in column.types:
        if column.fmt is None and not _matches_iso_date_shape(value):
            return True
        return _parse_date_text(value, column.fmt) is None
    if "datetime" in column.types:
        return _parse_datetime_text(value, column.fmt) is None
    return False


def _check_value(column: _Column, value: Any) -> list[tuple[str, str]]:
    if value is None:
        if column.accepts_null or not column.types:
            return []
        return [("type_mismatch", f"null is not {column.expected_label()}")]
    if not column.types:
        problems: list[tuple[str, str]] = []
        if not _enum_allowed(column, value, None):
            allowed = ", ".join(repr(item) for item in column.enum or ())
            problems.append(
                ("enum_violation", f"{_describe(value)} is not one of [{allowed}]")
            )
        _apply_constraints(column, value, problems)
        return problems
    if "date" in column.types and "datetime" in column.types:
        if "string" not in column.types and isinstance(value, str):
            if (
                (column.fmt is None and not _matches_iso_date_shape(value))
                or _parse_date_text(value, column.fmt) is None
            ) and _parse_datetime_text(value, column.fmt) is None:
                return [
                    (
                        "invalid_date",
                        f"{_describe(value)} is not a valid date or datetime",
                    )
                ]
    kind: str | None = None
    coerced: Any = value
    for candidate in column.types:
        if candidate == "null":
            continue
        matched, candidate_value = _coerce(candidate, value, column)
        if matched:
            kind = candidate
            coerced = candidate_value
            break
    if kind is None:
        if (
            "string" not in column.types
            and ("date" in column.types or "datetime" in column.types)
            and isinstance(value, str)
            and (not value.strip() or _invalid_date(column, value))
        ):
            label = "datetime" if "datetime" in column.types else "date"
            if column.fmt is not None:
                message = f"{_describe(value)} does not match format {column.fmt!r}"
            else:
                message = f"{_describe(value)} is not a valid {label}"
            return [("invalid_date", message)]
        if "date" in column.types and "datetime" in column.types and isinstance(value, str):
            return [("invalid_date", f"{_describe(value)} is not a valid date or datetime")]
        return [
            ("type_mismatch", f"{_describe(value)} is not {column.expected_label()}")
        ]
    problems = []
    if not _enum_allowed(column, coerced, kind):
        allowed = ", ".join(repr(item) for item in column.enum or ())
        problems.append(("enum_violation", f"{coerced!r} is not one of [{allowed}]"))
    _apply_constraints(column, coerced, problems)
    return problems


def _check_record(
    index: int,
    record: Any,
    columns: tuple[_Column, ...],
    allow_unknown_fields: bool,
) -> list[SchemaProblem]:
    if not isinstance(record, Mapping):
        return [
            SchemaProblem(
                record_index=index,
                field="",
                code="invalid_record",
                message=f"record is {_describe(record)}, not a mapping",
            )
        ]
    problems: list[SchemaProblem] = []
    declared = {column.name for column in columns}
    for column in columns:
        if column.name not in record:
            if column.required:
                problems.append(
                    SchemaProblem(
                        record_index=index,
                        field=column.name,
                        code="missing_field",
                        message=f"required field {column.name!r} is missing",
                    )
                )
            continue
        for code, message in _check_value(column, record[column.name]):
            problems.append(
                SchemaProblem(
                    record_index=index,
                    field=column.name,
                    code=code,
                    message=message,
                )
            )
    if not allow_unknown_fields:
        for key in record:
            if isinstance(key, str) and key in declared:
                continue
            name = key if isinstance(key, str) else _describe(key)
            problems.append(
                SchemaProblem(
                    record_index=index,
                    field=name,
                    code="unknown_field",
                    message=f"field {name!r} is not declared in the schema",
                )
            )
    return problems


def validate_open_data_schema(
    records: Iterable[Mapping[str, Any]],
    schema: Mapping[str, Any],
    *,
    allow_unknown_fields: bool = True,
) -> dict[str, Any]:
    """Validate ``records`` against the declared column ``schema``.

    ``records`` is an iterable of record mappings and ``schema`` is the
    mapping described in the module docstring.  Invalid schemas raise
    :class:`TypeError` or :class:`ValueError`; invalid records are reported
    in the returned mapping instead of raised.

    When ``allow_unknown_fields`` is ``False`` record keys that are not
    declared columns are reported with the ``unknown_field`` code.

    Returns a JSON-compatible report::

        {"ok": bool, "record_count": int, "problem_count": int,
         "problem_counts": {"<code>": int, ...},
         "problems": [{"record_index": int, "field": str, "code": str,
                       "message": str}, ...],
         "summary": str}

    The report is deterministic: identical inputs yield equal reports and a
    byte-for-byte identical ``json.dumps`` rendering.
    """
    if not isinstance(allow_unknown_fields, bool):
        raise ValueError("allow_unknown_fields: must be a boolean")
    if isinstance(records, (str, bytes, bytearray, Mapping)) or not isinstance(
        records, Iterable
    ):
        raise TypeError("records: must be an iterable of record mappings")
    columns = _columns(schema)
    problems: list[SchemaProblem] = []
    count = 0
    for index, record in enumerate(records):
        count += 1
        problems.extend(_check_record(index, record, columns, allow_unknown_fields))
    problems.sort(key=SchemaProblem.sort_key)
    tally: dict[str, int] = {}
    for problem in problems:
        tally[problem.code] = tally.get(problem.code, 0) + 1
    problem_counts = dict(sorted(tally.items()))
    records_word = "record" if count == 1 else "records"
    if problems:
        problems_word = "problem" if len(problems) == 1 else "problems"
        detail = ", ".join(f"{code}={n}" for code, n in problem_counts.items())
        summary = (
            f"{count} {records_word}, {len(problems)} {problems_word} ({detail})"
        )
    else:
        summary = f"{count} {records_word}, 0 problems"
    return {
        "ok": not problems,
        "record_count": count,
        "problem_count": len(problems),
        "problem_counts": problem_counts,
        "problems": [problem.as_dict() for problem in problems],
        "summary": summary,
    }
