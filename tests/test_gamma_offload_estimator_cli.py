"""Deterministic tests for the read-only subnet Gamma offload estimator."""
from __future__ import annotations

import copy
import json
from decimal import Decimal

import pytest

from subnet_contracts.gamma_offload_estimator_cli import (
    CATALOG_DEFAULTS,
    DEFAULT_CATALOG,
    DISCLAIMER,
    EFFORT_CLASSES,
    REPO_KINDS,
    CatalogRange,
    InvalidBacklogError,
    estimate_offload,
    load_backlog,
    main,
    render_json,
    render_markdown,
)


def _task(task_id: str, kind: str = "public repo", graded: bool = True, **extra):
    task = {"task_id": task_id, "kind": kind, "graded_eligible": graded}
    task.update(extra)
    return task


def _backlog(*tasks, subnet: str = "orn-42", **extra):
    doc = {"subnet": subnet, "tasks": list(tasks)}
    doc.update(extra)
    return doc


def test_basic_estimate_counts_and_totals():
    result = estimate_offload(
        _backlog(
            _task("t2", "private repo", True, effort_class="medium"),
            _task("t1", "public repo", True),
            _task("t3", "public repo", False, effort_class="long"),
        )
    )
    assert result["subnet"] == "orn-42"
    assert result["read_only"] is True
    assert result["candidate_task_count"] == 3
    assert result["graded_task_count"] == 2
    assert result["non_graded_task_count"] == 1
    assert result["graded_share_pct"] == 66.67
    assert result["by_kind"] == {"public repo": 2, "private repo": 1}
    # All tasks: 2-6 + 6-16 + 16-40
    assert result["public_catalog_hours"] == {"min": 24.0, "max": 62.0}
    # Graded tasks only: 2-6 + 6-16
    assert result["estimated_hours_saved"] == {"min": 8.0, "max": 22.0}


def test_tasks_sorted_by_task_id_deterministically():
    first = estimate_offload(_backlog(_task("b"), _task("a"), _task("c")))
    second = estimate_offload(_backlog(_task("c"), _task("b"), _task("a")))
    assert [row["task_id"] for row in first["tasks"]] == ["a", "b", "c"]
    assert first == second


def test_empty_backlog_yields_zero_totals():
    result = estimate_offload(_backlog())
    assert result["candidate_task_count"] == 0
    assert result["graded_task_count"] == 0
    assert result["non_graded_task_count"] == 0
    assert result["graded_share_pct"] == 0.0
    assert result["by_kind"] == {"public repo": 0, "private repo": 0}
    assert result["public_catalog_hours"] == {"min": 0.0, "max": 0.0}
    assert result["estimated_hours_saved"] == {"min": 0.0, "max": 0.0}
    assert result["tasks"] == []


def test_all_nongraded_share_is_zero():
    result = estimate_offload(_backlog(_task("a", graded=False), _task("b", graded=False)))
    assert result["graded_task_count"] == 0
    assert result["graded_share_pct"] == 0.0
    assert result["estimated_hours_saved"] == {"min": 0.0, "max": 0.0}
    assert result["public_catalog_hours"] == {"min": 4.0, "max": 12.0}


def test_all_graded_share_is_100():
    result = estimate_offload(_backlog(_task("a"), _task("b")))
    assert result["graded_share_pct"] == 100.0


def test_share_rounds_half_up_to_two_decimals():
    # 1 of 3 -> 33.33; 2 of 3 -> 66.67; 1 of 8 -> 12.5
    one_of_three = estimate_offload(_backlog(_task("a"), _task("b", graded=False), _task("c", graded=False)))
    assert one_of_three["graded_share_pct"] == 33.33
    one_of_eight = estimate_offload(
        _backlog(*[_task(f"t{i}", graded=(i == 0)) for i in range(8)])
    )
    assert one_of_eight["graded_share_pct"] == 12.5


def test_effort_class_defaults_to_short_when_omitted():
    result = estimate_offload(_backlog(_task("a")))
    assert result["tasks"][0]["effort_class"] == "short"
    assert result["tasks"][0]["hours"] == {"min": 2.0, "max": 6.0}


def test_graded_alias_is_accepted():
    result = estimate_offload(
        _backlog({"task_id": "a", "kind": "public repo", "graded": True})
    )
    assert result["graded_task_count"] == 1
    assert result["tasks"][0]["graded_eligible"] is True


def test_input_is_not_mutated():
    doc = _backlog(_task("b"), _task("a", "private repo", False))
    snapshot = copy.deepcopy(doc)
    estimate_offload(doc)
    assert doc == snapshot


def test_json_round_trip_and_determinism():
    doc = _backlog(
        _task("t1", "public repo", True, effort_class="long"),
        _task("t2", "private repo", False),
        subnet="sn-9",
    )
    text = render_json(estimate_offload(doc))
    assert text.endswith("\n")
    assert text == render_json(estimate_offload(doc))
    parsed = json.loads(text)
    assert parsed["subnet"] == "sn-9"
    assert parsed["candidate_task_count"] == 2
    assert list(parsed.keys()) == sorted(parsed.keys())


def test_render_markdown_contains_figures_and_disclaimer():
    result = estimate_offload(_backlog(_task("a", "public repo", True, effort_class="medium")))
    md = render_markdown(result)
    assert "Graded tasks: 1" in md
    assert "Public catalog reference hours: 6.00-16.00" in md
    assert "Estimated engineering hours saved: 6.00-16.00" in md
    assert DISCLAIMER in md
    assert md.rstrip().endswith("The Ormas team")


def test_custom_catalog_entries_are_used():
    catalog = [
        {"effort_class": "short", "min_hours": 1, "max_hours": "1.5"},
        CatalogRange("long", Decimal("10"), Decimal("20")),
    ]
    result = estimate_offload(
        _backlog(
            _task("a", effort_class="short"),
            _task("b", effort_class="long"),
            _task("c", effort_class="medium"),
            catalog=catalog,
        )
    )
    hours = {row["task_id"]: row["hours"] for row in result["tasks"]}
    assert hours["a"] == {"min": 1.0, "max": 1.5}
    assert hours["b"] == {"min": 10.0, "max": 20.0}
    # Missing class falls back to public catalog default for "medium".
    assert hours["c"] == {"min": 6.0, "max": 16.0}
    assert result["public_catalog_hours"] == {"min": 17.0, "max": 37.5}
    assert result["estimated_hours_saved"] == {"min": 17.0, "max": 37.5}


def test_default_catalog_matches_documented_defaults():
    assert CATALOG_DEFAULTS == {"short": ("2", "6"), "medium": ("6", "16"), "long": ("16", "40")}
    assert [entry.effort_class for entry in DEFAULT_CATALOG] == list(EFFORT_CLASSES)


def test_subnet_text_is_collapsed_and_validated():
    result = estimate_offload({"subnet": "  orn   7  ", "tasks": []})
    assert result["subnet"] == "orn 7"


@pytest.mark.parametrize("document", [None, [], "x", 3])
def test_document_must_be_mapping(document):
    with pytest.raises(InvalidBacklogError):
        estimate_offload(document)


@pytest.mark.parametrize("document", [
    {},
    {"subnet": "x"},
    {"tasks": []},
    {"subnet": "", "tasks": []},
    {"subnet": "  ", "tasks": []},
    {"subnet": 3, "tasks": []},
])
def test_document_requires_subnet_and_tasks(document):
    with pytest.raises(InvalidBacklogError):
        estimate_offload(document)


@pytest.mark.parametrize("tasks", [None, "abc", 3, {"a": 1}])
def test_tasks_must_be_iterable_of_mappings(tasks):
    with pytest.raises(InvalidBacklogError):
        estimate_offload({"subnet": "x", "tasks": tasks})


@pytest.mark.parametrize("bad", [None, "x", 3, []])
def test_task_entries_must_be_mappings(bad):
    with pytest.raises(InvalidBacklogError):
        estimate_offload({"subnet": "x", "tasks": [bad]})


@pytest.mark.parametrize("task", [
    {"task_id": "a", "kind": "public repo"},
    {"task_id": "a", "graded_eligible": True},
    {"kind": "public repo", "graded_eligible": True},
])
def test_task_requires_task_id_kind_and_flag(task):
    with pytest.raises(InvalidBacklogError):
        estimate_offload({"subnet": "x", "tasks": [task]})


@pytest.mark.parametrize("task_id", ["", "  ", 5, None])
def test_task_id_must_be_nonempty_text(task_id):
    with pytest.raises(InvalidBacklogError):
        estimate_offload({"subnet": "x", "tasks": [_task(task_id)]})


def test_duplicate_task_id_rejected():
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(_task("a"), _task("a", "private repo", False)))


@pytest.mark.parametrize("kind", ["public", "public-repo", "Public Repo", "", "graded"])
def test_unknown_repo_kind_rejected(kind):
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(_task("a", kind=kind)))


@pytest.mark.parametrize("flag", [0, 1, "true", "yes", None, "false"])
def test_graded_flag_must_be_bool(flag):
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog({"task_id": "a", "kind": "public repo", "graded_eligible": flag}))


@pytest.mark.parametrize("effort_class", ["tiny", "SHORT", "", 1])
def test_unknown_effort_class_rejected(effort_class):
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(_task("a", effort_class=effort_class)))


def test_catalog_must_be_iterable_of_entries():
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(catalog={"effort_class": "short"}))
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(catalog="short"))
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(catalog=[3]))


@pytest.mark.parametrize("entry", [
    {"effort_class": "short", "min_hours": 1},
    {"min_hours": 1, "max_hours": 2},
    {"effort_class": "short", "min_hours": 1, "max_hours": 2, "extra": True},
])
def test_catalog_entry_validation(entry):
    if "extra" in entry:
        # Unknown extra keys are ignored; valid entry is usable.
        result = estimate_offload(_backlog(_task("a"), catalog=[entry]))
        assert result["public_catalog_hours"] == {"min": 1.0, "max": 2.0}
    else:
        with pytest.raises(InvalidBacklogError):
            estimate_offload(_backlog(_task("a"), catalog=[entry]))


@pytest.mark.parametrize("entry", [
    {"effort_class": "short", "min_hours": 5, "max_hours": 2},
    {"effort_class": "short", "min_hours": -1, "max_hours": 2},
    {"effort_class": "short", "min_hours": 1.005, "max_hours": 2},
    {"effort_class": "short", "min_hours": 2.5, "max_hours": 2.1},
    {"effort_class": "unknown", "min_hours": 1, "max_hours": 2},
    {"effort_class": "short", "min_hours": 1.0, "max_hours": 2.0},
    {"effort_class": "short", "min_hours": "abc", "max_hours": "2"},
    {"effort_class": "short", "min_hours": "NaN", "max_hours": "2"},
    {"effort_class": "short", "min_hours": True, "max_hours": 2},
])
def test_invalid_catalog_ranges_rejected(entry):
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(_task("a"), catalog=[entry]))


def test_duplicate_catalog_effort_class_rejected():
    catalog = [
        {"effort_class": "short", "min_hours": 1, "max_hours": 2},
        {"effort_class": "short", "min_hours": 3, "max_hours": 4},
    ]
    with pytest.raises(InvalidBacklogError):
        estimate_offload(_backlog(_task("a"), catalog=catalog))


def test_catalog_range_accepts_decimal_and_string_hours():
    entry = CatalogRange("medium", "2.50", Decimal("3.25"))
    assert entry.min_hours == Decimal("2.50")
    assert entry.max_hours == Decimal("3.25")


def test_public_terminology_only():
    result = estimate_offload(
        _backlog(
            _task("a", "public repo", True, effort_class="medium"),
            _task("b", "private repo", False, effort_class="long"),
        )
    )
    text = (render_json(result) + render_markdown(result)).lower()
    assert set(REPO_KINDS) == {"public repo", "private repo"}
    assert EFFORT_CLASSES == ("short", "medium", "long")
    assert "graded" in text
    for label in REPO_KINDS:
        assert label in text
    # External-facing text is signed by the neutral team name only.
    assert "the ormas team" in text


def test_load_backlog_round_trip(tmp_path):
    path = tmp_path / "backlog.json"
    doc = _backlog(_task("a"), subnet="sn-1")
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert load_backlog(path) == doc


def test_load_backlog_rejects_non_object_and_invalid_json(tmp_path):
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(InvalidBacklogError):
        load_backlog(bad_json)
    array = tmp_path / "array.json"
    array.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(InvalidBacklogError):
        load_backlog(array)


def test_cli_writes_json_to_stdout(tmp_path, capsys):
    path = tmp_path / "backlog.json"
    path.write_text(json.dumps(_backlog(_task("a"), _task("b", graded=False))), encoding="utf-8")
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["candidate_task_count"] == 2
    assert parsed["graded_task_count"] == 1


def test_cli_markdown_and_output_file(tmp_path, capsys):
    path = tmp_path / "backlog.json"
    path.write_text(json.dumps(_backlog(_task("a"))), encoding="utf-8")
    out_file = tmp_path / "report.md"
    assert main([str(path), "--markdown", "--output", str(out_file)]) == 0
    assert capsys.readouterr().out == ""
    text = out_file.read_text(encoding="utf-8")
    assert "Estimated engineering hours saved: 2.00-6.00" in text


def test_cli_invalid_input_returns_error_code(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"subnet": "x", "tasks": "nope"}), encoding="utf-8")
    assert main([str(bad)]) == 2
    assert "error:" in capsys.readouterr().err
    assert main([str(tmp_path / "missing.json")]) == 2
