import copy
import datetime as dt
import json
import sys

import pytest

from subnet_contracts.sunlight import open_data_schema_conformance_validator as module
from subnet_contracts.sunlight.open_data_schema_conformance_validator import (
    DATE_FORMATS,
    PROBLEM_CODES,
    SCALAR_TYPES,
    STRING_FORMATS,
    SchemaProblem,
    validate_open_data_schema as validate,
)


SCHEMA = {
    "columns": {
        "permit_id": {"type": "string", "required": True},
        "status": {"enum": ["open", "closed", "pending"], "required": True},
        "issued_on": {"type": "date", "format": "%Y-%m-%d", "required": True},
        "fee": {"type": "number", "minimum": 0, "maximum": 1000},
        "inspection_date": {"type": ["date", "null"]},
    }
}

ROWS = [
    {
        "permit_id": "P-1",
        "status": "open",
        "issued_on": "2026-03-04",
        "fee": 125,
        "inspection_date": None,
    },
    {
        "permit_id": "P-2",
        "status": "pending",
        "issued_on": "2025-12-31",
        "fee": 0.0,
        "inspection_date": dt.date(2026, 4, 1),
    },
]

LIST_SCHEMA = {
    "columns": [
        {"name": "permit_id", "type": "string", "required": True},
        {"name": "status", "enum": ["open", "closed"], "required": True},
        {"name": "issued_on", "type": "date", "format": "%Y-%m-%d"},
    ]
}


def test_exports_and_constants_are_declared():
    assert module.__all__ == [
        "DATE_FORMATS",
        "PROBLEM_CODES",
        "SCALAR_TYPES",
        "STRING_FORMATS",
        "SchemaProblem",
        "validate_open_data_schema",
    ]
    assert set(SCALAR_TYPES) == {
        "string",
        "integer",
        "number",
        "boolean",
        "date",
        "datetime",
        "null",
    }
    assert "invalid_record" in PROBLEM_CODES
    assert {"missing_field", "type_mismatch", "enum_violation", "invalid_date"} <= set(
        PROBLEM_CODES
    )
    assert {"email", "url", "uuid", "zip", "zip+4", "date", "datetime"} <= set(
        STRING_FORMATS
    )
    assert "%Y-%m-%d" in DATE_FORMATS


def test_happy_path_report_is_clean_and_deterministic():
    snapshot = copy.deepcopy((ROWS, SCHEMA))
    first = validate(ROWS, SCHEMA)
    second = validate(ROWS, SCHEMA)
    assert first == second
    assert (ROWS, SCHEMA) == snapshot
    assert first == {
        "ok": True,
        "record_count": 2,
        "problem_count": 0,
        "problem_counts": {},
        "problems": [],
        "summary": "2 records, 0 problems",
    }
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_equivalent_list_schema_form_accepts_the_same_records():
    records = [{"permit_id": "P-1", "status": "open", "issued_on": "2026-03-04"}]
    mapping_schema = {
        "columns": {
            "permit_id": {"type": "string", "required": True},
            "status": {"enum": ["open", "closed"], "required": True},
            "issued_on": {"type": "date", "format": "%Y-%m-%d"},
        }
    }
    assert validate(records, LIST_SCHEMA)["ok"] is True
    assert validate(records, mapping_schema)["ok"] is True


def test_empty_inputs_are_conformant():
    report = validate([], SCHEMA)
    assert report["ok"] is True
    assert report["record_count"] == 0
    assert report["problem_count"] == 0
    assert report["problems"] == []
    assert report["summary"] == "0 records, 0 problems"
    assert validate([{"anything": 1}], {"columns": {}})["ok"] is True


def test_issue_order_and_counts_are_stable():
    schema = {
        "columns": {
            "z_col": {"type": "integer", "required": True},
            "a_col": {"type": "string", "required": True},
        }
    }
    records = [
        {"a_col": 5, "z_col": "x"},
        {},
    ]
    report = validate(records, schema)
    assert not report["ok"]
    assert report["record_count"] == 2
    assert report["problem_count"] == 4
    assert report["problem_counts"] == {"missing_field": 2, "type_mismatch": 2}
    assert [
        (p["record_index"], p["field"], p["code"]) for p in report["problems"]
    ] == [
        (0, "a_col", "type_mismatch"),
        (0, "z_col", "type_mismatch"),
        (1, "a_col", "missing_field"),
        (1, "z_col", "missing_field"),
    ]
    assert report["summary"].startswith("2 records, 4 problems (missing_field=2, ")


def test_all_problems_are_reported_without_short_circuiting():
    schema = {
        "columns": {
            "code": {
                "type": "string",
                "pattern": r"[A-Z]{3}-\d{3}",
                "min_length": 8,
                "max_length": 8,
            },
            "state": {"enum": ["open", "closed"]},
        }
    }
    report = validate([{"code": "bad", "state": "other"}], schema)
    assert sorted((p["field"], p["code"]) for p in report["problems"]) == [
        ("code", "min_length"),
        ("code", "pattern_violation"),
        ("state", "enum_violation"),
    ]
    assert [p["field"] for p in report["problems"]] == ["code", "code", "state"]


def test_missing_required_and_optional_fields():
    schema = {
        "columns": {
            "req": {"type": "string", "required": True},
            "opt": {"type": "string"},
        }
    }
    report = validate([{}, {"opt": "x"}, {"req": "y"}], schema)
    assert report["problem_count"] == 2
    assert [(p["record_index"], p["code"]) for p in report["problems"]] == [
        (0, "missing_field"),
        (1, "missing_field"),
    ]
    assert {p["field"] for p in report["problems"]} == {"req"}


def test_present_none_is_a_type_mismatch_unless_nullable():
    schema = {
        "columns": {
            "name": {"type": "string", "required": True},
            "note": {"type": "string", "nullable": True},
            "when": {"type": ["date", "null"]},
        }
    }
    report = validate([{"name": None, "note": None, "when": None}], schema)
    assert [(p["field"], p["code"]) for p in report["problems"]] == [
        ("name", "type_mismatch")
    ]
    assert "null" in report["problems"][0]["message"]


def test_empty_string_is_a_present_string_value():
    schema = {"columns": {"code": {"type": "string", "required": True, "min_length": 1}}}
    report = validate([{"code": ""}], schema)
    assert [(p["field"], p["code"]) for p in report["problems"]] == [
        ("code", "min_length")
    ]


@pytest.mark.parametrize("bad", [1, 2.5, True, False, ["a"], {"a": 1}, dt.date(2026, 1, 1)])
def test_string_column_rejects_non_strings(bad):
    schema = {"columns": {"name": {"type": "string"}}}
    report = validate([{"name": bad}], schema)
    assert report["problem_counts"] == {"type_mismatch": 1}


def test_integer_column_accepts_int_and_digits_only():
    schema = {"columns": {"n": {"type": "integer"}}}
    good = [{"n": 0}, {"n": -12}, {"n": "42"}, {"n": " -7 "}]
    assert validate(good, schema)["ok"] is True
    bad = [{"n": True}, {"n": 1.5}, {"n": "1.5"}, {"n": "1e3"}, {"n": ""}, {"n": "1_000"}]
    for record in bad:
        report = validate([record], schema)
        assert report["problem_counts"] == {"type_mismatch": 1}, record


def test_number_column_accepts_ints_floats_and_numeric_text():
    schema = {"columns": {"n": {"type": "number"}}}
    good = [{"n": 3}, {"n": 3.5}, {"n": "2.25"}, {"n": "1e3"}, {"n": -0.5}]
    assert validate(good, schema)["ok"] is True
    bad = [{"n": True}, {"n": "abc"}, {"n": ""}, {"n": float("nan")}, {"n": "nan"}, {"n": ["1"]}]
    for record in bad:
        report = validate([record], schema)
        assert report["problem_counts"] == {"type_mismatch": 1}, record


def test_temporal_objects_do_not_leak_into_number_columns():
    schema = {"columns": {"n": {"type": "number"}}}
    for value in (dt.date(2026, 1, 1), dt.datetime(2026, 1, 1, 12, 0)):
        report = validate([{"n": value}], schema)
        assert report["problem_counts"] == {"type_mismatch": 1}


def test_boolean_column_accepts_bool_and_common_words():
    schema = {"columns": {"b": {"type": "boolean"}}}
    good = [{"b": True}, {"b": False}, {"b": "yes"}, {"b": "NO"}, {"b": "1"}, {"b": " false "}]
    assert validate(good, schema)["ok"] is True
    bad = [{"b": 1}, {"b": 0}, {"b": "maybe"}, {"b": ""}, {"b": ["true"]}]
    for record in bad:
        report = validate([record], schema)
        assert report["problem_counts"] == {"type_mismatch": 1}, record


def test_date_column_uses_declared_format():
    schema = {"columns": {"d": {"type": "date", "format": "%Y-%m-%d"}}}
    good = [{"d": "2026-03-04"}, {"d": " 2026-03-04 "}, {"d": dt.date(2026, 3, 4)}]
    assert validate(good, schema)["ok"] is True
    for bad in ("2026/03/04", "03/04/2026", "2026-02-30", "", "not-a-date"):
        report = validate([{"d": bad}], schema)
        assert report["problem_counts"] == {"invalid_date": 1}, bad
    for bad in (20260304, True, ["2026-03-04"], dt.datetime(2026, 3, 4, 1, 2)):
        report = validate([{"d": bad}], schema)
        assert report["problem_counts"] == {"type_mismatch": 1}, bad


def test_date_column_without_format_tries_documented_formats():
    schema = {"columns": {"d": {"type": "date"}}}
    for text in ("2026-03-04", "2026/03/04", "03/04/2026"):
        assert validate([{"d": text}], schema)["ok"] is True, text
    assert DATE_FORMATS == ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y")
    report = validate([{"d": "2026-13-01"}], schema)
    assert report["problem_counts"] == {"invalid_date": 1}


def test_datetime_column_accepts_iso_text_and_objects():
    schema = {"columns": {"ts": {"type": "datetime"}}}
    good = [
        {"ts": "2026-03-04T12:30:00"},
        {"ts": "2026-03-04 12:30"},
        {"ts": "2026-03-04T12:30:00Z"},
        {"ts": "2026-03-04T12:30:00+02:00"},
        {"ts": dt.datetime(2026, 3, 4, 12, 30)},
    ]
    assert validate(good, schema)["ok"] is True
    for bad in ("2026-13-04T00:00:00", "", "noon"):
        report = validate([{"ts": bad}], schema)
        assert report["problem_counts"] == {"invalid_date": 1}, bad
    assert validate([{"ts": dt.date(2026, 3, 4)}], schema)["problem_counts"] == {
        "type_mismatch": 1
    }
    report = validate([{"ts": dt.date(2026, 3, 4)}], schema)
    assert report["problem_counts"] == {"type_mismatch": 1}


def test_datetime_column_with_explicit_format():
    schema = {"columns": {"ts": {"type": "datetime", "format": "%Y-%m-%d %H:%M"}}}
    assert validate([{"ts": "2026-03-04 09:15"}], schema)["ok"] is True
    assert validate([{"ts": "2026-03-04T09:15:00"}], schema)["problem_counts"] == {
        "invalid_date": 1
    }


def test_type_lists_accept_any_listed_type():
    schema = {"columns": {"v": {"type": ["integer", "string"]}}}
    good = [{"v": 3}, {"v": "three"}, {"v": "4"}, {"v": None}]
    assert validate(good[:3], schema)["ok"] is True
    assert validate(good, schema)["problem_counts"] == {"type_mismatch": 1}
    schema_null = {"columns": {"v": {"type": ["integer", "null"]}}}
    assert validate([{"v": None}, {"v": 1}], schema_null)["ok"] is True
    report = validate([{"v": "1"}], schema_null)
    assert report["problem_counts"] == {}
    report = validate([{"v": "one"}], schema_null)
    assert report["problem_counts"] == {"type_mismatch": 1}
    assert "null" in report["problems"][0]["message"]


def test_null_type_only_accepts_none():
    schema = {"columns": {"v": {"type": "null"}}}
    assert validate([{"v": None}], schema)["ok"] is True
    assert validate([{"v": 0}], schema)["problem_counts"] == {"type_mismatch": 1}


def test_enum_is_type_strict_and_coerces_to_column_type():
    schema = {
        "columns": {
            "flag": {"enum": [True]},
            "count": {"enum": [1, 2]},
            "kind": {"type": "string", "enum": ["a", "b"]},
            "when": {"type": "date", "enum": ["2026-03-04", "2026-03-05"]},
        }
    }
    report = validate(
        [{"flag": 1, "count": True, "kind": "a", "when": "2026/03/04"}], schema
    )
    assert sorted((p["field"], p["code"]) for p in report["problems"]) == [
        ("count", "enum_violation"),
        ("flag", "enum_violation"),
    ]
    ok = validate(
        [{"flag": True, "count": 1, "kind": "b", "when": "2026-03-05"}], schema
    )
    assert validate([{"when": "2026-03-06"}], schema)["problem_counts"] == {
        "enum_violation": 1
    }
    assert ok["ok"] is True
    assert validate([{"count": "1"}], schema)["problem_counts"] == {
        "enum_violation": 1
    }


def test_untyped_column_checks_enum_against_the_raw_value():
    schema = {"columns": {"v": {"enum": ["x", 1, None]}}}
    assert validate([{"v": "x"}, {"v": 1}, {"v": None}], schema)["ok"] is True
    assert validate([{"v": True}], schema)["problem_counts"] == {"enum_violation": 1}
    assert validate([{"v": 2}], schema)["problem_counts"] == {"enum_violation": 1}


def test_string_format_catalog_matches_whole_value():
    cases = {
        "email": ("clerk@example.gov", "not-an-email"),
        "url": ("https://example.gov/agenda", "example.gov/agenda"),
        "uuid": ("123e4567-e89b-12d3-a456-426614174000", "123e4567"),
        "zip": ("12345", "1234"),
        "zip+4": ("12345-6789", "12345"),
        "date": ("2026-03-04", "2026-03-04T00:00"),
        "datetime": ("2026-03-04T12:30:00Z", "2026-03-04"),
    }
    assert set(cases) == set(STRING_FORMATS)
    for name, (good, bad) in cases.items():
        schema = {"columns": {"v": {"type": "string", "format": name}}}
        assert validate([{"v": good}], schema)["ok"] is True, name
        report = validate([{"v": bad + " trailing"}], schema)
        assert report["problem_counts"] == {"pattern_violation": 1}, name
    email_schema = {"columns": {"v": {"type": "string", "format": "email"}}}
    assert validate([{"v": "x@y.gov extra"}], email_schema)["problem_counts"] == {
        "pattern_violation": 1
    }


def test_string_format_can_be_a_regular_expression():
    schema = {"columns": {"code": {"type": "string", "format": r"[A-Z]{2}-\d{4}"}}}
    assert validate([{"code": "AB-1234"}], schema)["ok"] is True
    assert validate([{"code": "AB-1234x"}], schema)["problem_counts"] == {
        "pattern_violation": 1
    }


def test_pattern_length_and_range_bounds():
    schema = {
        "columns": {
            "code": {"type": "string", "pattern": r"[A-Z]{2}\d{2}", "min_length": 4, "max_length": 4},
            "amount": {"type": "number", "minimum": 1, "maximum": 10},
            "count": {"type": "integer", "minimum": 0},
        }
    }
    assert validate(
        [{"code": "AB12", "amount": 10, "count": 0}], schema
    )["ok"] is True
    report = validate(
        [{"code": "AB123", "amount": 0.5, "count": -1}], schema
    )
    assert sorted(p["code"] for p in report["problems"]) == [
        "max_length",
        "pattern_violation",
        "range_violation",
        "range_violation",
    ]
    assert validate([{"amount": 11}], schema)["problem_counts"] == {
        "range_violation": 1
    }
    assert validate([{"amount": "10.5"}], schema)["problem_counts"] == {
        "range_violation": 1
    }


def test_string_bounds_count_characters():
    schema = {"columns": {"v": {"type": "string", "min_length": 2, "max_length": 3}}}
    assert validate([{"v": "ab"}, {"v": "héllo"[:3]}], schema)["ok"] is True
    assert validate([{"v": "h"}], schema)["problem_counts"] == {"min_length": 1}
    assert validate([{"v": "abcd"}], schema)["problem_counts"] == {"max_length": 1}


def test_invalid_record_entries_are_reported_not_raised():
    schema = {"columns": {"a": {"type": "string"}}}
    report = validate([{"a": "ok"}, "not-a-mapping", 7, None, ["a"]], schema)
    assert report["record_count"] == 5
    assert report["problem_counts"] == {"invalid_record": 4}
    assert [(p["record_index"], p["field"], p["code"]) for p in report["problems"]] == [
        (1, "", "invalid_record"),
        (2, "", "invalid_record"),
        (3, "", "invalid_record"),
        (4, "", "invalid_record"),
    ]


def test_records_may_be_any_iterable_of_mappings():
    schema = {"columns": {"a": {"type": "string"}}}
    tuples = ({"a": "x"}, {"a": "y"})
    assert validate(iter(tuples), schema)["record_count"] == 2
    assert validate((row for row in tuples), schema)["ok"] is True


def test_unknown_fields_are_ignored_by_default_and_reportable():
    schema = {"columns": {"a": {"type": "string"}}}
    assert validate([{"a": "x", "extra": 1}], schema)["ok"] is True
    report = validate([{"a": "x", "extra": 1}], schema, allow_unknown_fields=False)
    assert report["problem_counts"] == {"unknown_field": 1}
    assert report["problems"][0]["field"] == "extra"


def test_problem_sorting_handles_extra_fields_deterministically():
    schema = {"columns": {"a": {"type": "string"}}}
    records = [{"a": "x", "zeta": 1, "alpha": 2}]
    report = validate(records, schema, allow_unknown_fields=False)
    assert [p["field"] for p in report["problems"]] == ["alpha", "zeta"]
    assert report["problems"] == sorted(
        report["problems"], key=lambda p: (p["record_index"], p["field"], p["code"], p["message"])
    )


def test_schema_problem_round_trip():
    problem = SchemaProblem(2, "a", "type_mismatch", "bad")
    assert problem.as_dict() == {
        "record_index": 2,
        "field": "a",
        "code": "type_mismatch",
        "message": "bad",
    }
    assert problem.sort_key() == (2, "a", "type_mismatch", "bad")
    assert hash(problem) == hash(copy.deepcopy(problem))


def test_report_is_json_serializable():
    report = validate(ROWS + [{"permit_id": 5}], SCHEMA)
    text = json.dumps(report)
    assert json.loads(text) == report


@pytest.mark.parametrize(
    "schema",
    [
        ["not", "a", "mapping"],
        {"columns": "permit_id"},
        {"columns": 5},
        {"columns": [{"type": "string"}]},
    ],
)
def test_schema_structure_errors(schema):
    with pytest.raises((TypeError, ValueError)):
        validate([], schema)


def test_columns_list_rejects_non_mappings_and_duplicates():
    with pytest.raises(TypeError):
        validate([], {"columns": [["a", {"type": "string"}]]})
    with pytest.raises(ValueError):
        validate(
            [],
            {
                "columns": [
                    {"name": "a", "type": "string"},
                    {"name": "a", "type": "integer"},
                ]
            },
        )


def test_unknown_schema_and_column_keys_are_rejected():
    with pytest.raises(ValueError):
        validate([], {**SCHEMA, "colums": {}})
    with pytest.raises(ValueError):
        validate([], {"columns": {"a": {"type": "string", "requiredd": True}}})


@pytest.mark.parametrize(
    "override",
    [
        {"type": "text"},
        {"type": []},
        {"type": ["string", "text"]},
        {"type": "string", "required": "yes"},
        {"type": "string", "nullable": 1},
        {"type": "string", "format": ""},
        {"type": "string", "format": "[unclosed"},
        {"type": "string", "pattern": "("},
        {"type": "integer", "pattern": "[0-9]+"},
        {"type": "string", "min_length": -1},
        {"type": "string", "min_length": True},
        {"type": "string", "min_length": 5, "max_length": 2},
        {"type": "number", "minimum": "0"},
        {"type": "number", "minimum": 5, "maximum": 1},
        {"type": "string", "minimum": 0},
        {"enum": []},
        {"enum": "abc"},
        {"enum": [[1]]},
        {"enum": [float("nan")]},
        {"type": "date", "enum": ["not-a-date"]},
        {"type": "date", "format": "%Q"},
        {"type": "date", "format": "%Y-%m-%d", "type_extra": 1},
        {"type": "integer", "format": "email"},
    ],
)
def test_invalid_column_options_raise(override):
    with pytest.raises((TypeError, ValueError)):
        validate([], {"columns": {"a": override}})


@pytest.mark.parametrize("entry", [{"type": "string"}, {"name": "a", "type": 5}, {"name": "a", "type": None, "required": True}])
def test_invalid_columns_list_entries_raise_or_accept(entry):
    if entry.get("type") is None and entry.get("required") is True:
        schema = {"columns": [entry]}
        assert validate([{"a": "x"}], schema)["ok"] is True
        return
    with pytest.raises((TypeError, ValueError)):
        validate([], {"columns": [entry]})


def test_invalid_records_argument_raises_type_error():
    for bad in ("abc", b"abc", {"a": 1}):
        with pytest.raises(TypeError):
            validate(bad, SCHEMA)
    with pytest.raises(TypeError):
        validate(None, SCHEMA)


def test_allow_unknown_fields_must_be_boolean():
    with pytest.raises(ValueError):
        validate([], SCHEMA, allow_unknown_fields="no")


def test_records_as_mutated_after_report_are_not_shared():
    record = {"permit_id": "P-1", "status": "open", "issued_on": "2026-03-04"}
    report = validate([record], SCHEMA)
    record["status"] = "bogus"
    assert report["ok"] is True


def test_module_uses_only_standard_library():
    import ast
    from pathlib import Path

    source = Path(module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    allowed = set(sys.stdlib_module_names) | {"__future__"}
    assert imported <= allowed, imported - allowed
