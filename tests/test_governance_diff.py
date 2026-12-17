import copy
import dataclasses
import json

import pytest

from subnet_contracts.governance_diff import (
    SemanticChange,
    SourceSnapshot,
    diff_snapshots,
    render_evidence_html,
)

def snapshot(items, **overrides):
    values = {
        "source_url": "https://records.example.gov/agenda",
        "retrieved_at": "2026-03-01T00:00:00Z",
        "record_id": "agenda-1",
        "body_sha256": "a" * 64,
        "items": items,
    }
    values.update(overrides)
    return SourceSnapshot(**values)

def attachment(digest="b", url="https://records.example.gov/report.pdf"):
    return {"id": "report", "url": url, "sha256": digest * 64}

def test_empty_snapshots_and_public_dataclasses():
    result = diff_snapshots(snapshot([]), snapshot({}))
    assert result["changes"] == []
    assert result["incomplete_fetch"] is False
    assert json.loads(json.dumps(result)) == result
    change = SemanticChange("added", "1", "", None, {}, "https://example.gov", "now")
    assert dataclasses.is_dataclass(change)
    with pytest.raises(dataclasses.FrozenInstanceError):
        change.kind = "removed"

def test_records_and_fields_have_provenance():
    before = snapshot({
        "removed": {"title": "Old"},
        "shared": {"title": "Before", "obsolete": True, "nullable": None},
    })
    after = snapshot(
        {
            "added": {"title": "New"},
            "shared": {"title": "After", "extra": None},
        },
        retrieved_at="2026-03-02T00:00:00Z",
    )
    changes = diff_snapshots(before, after)["changes"]
    assert [(c["record_id"], c["field"], c["kind"]) for c in changes] == [
        ("added", "", "added"),
        ("removed", "", "removed"),
        ("shared", "extra", "added"),
        ("shared", "nullable", "removed"),
        ("shared", "obsolete", "removed"),
        ("shared", "title", "modified"),
    ]
    assert changes[-1]["before"] == "Before"
    assert changes[-1]["after"] == "After"
    assert all(c["source_url"] == after.source_url for c in changes)
    assert all(c["observed_at"] == after.retrieved_at for c in changes)

def test_incomplete_fetch_suppresses_only_removals():
    before = snapshot({
        "missing": {},
        "shared": {"title": "Old", "missing_field": True},
    })
    after = snapshot({"shared": {"title": "New"}, "new": {}})
    changes = diff_snapshots(before, after, incomplete_fetch=True)["changes"]
    assert [(c["record_id"], c["field"], c["kind"]) for c in changes] == [
        ("new", "", "added"),
        ("shared", "title", "modified"),
    ]

def test_attachment_url_move_with_identical_bytes_is_ignored():
    before = snapshot({"1": {"attachments": [attachment()]}})
    moved = attachment(url="https://cdn.example.gov/moved.pdf")
    moved["body_sha256"] = moved.pop("sha256").upper()
    after = snapshot({"1": {"attachments": [moved]}}, body_sha256="c" * 64)
    assert diff_snapshots(before, after)["changes"] == []

def test_changed_attachment_bytes_at_same_url_are_reported():
    before = snapshot({"1": {"attachments": [attachment()]}})
    after = snapshot({"1": {"attachments": [attachment("c")]}})
    changes = diff_snapshots(before, after)["changes"]
    assert len(changes) == 1
    assert changes[0]["kind"] == "attachment_changed"
    assert changes[0]["field"] == "attachments"
    assert changes[0]["before"][0]["sha256"] == "b" * 64
    assert changes[0]["after"][0]["sha256"] == "c" * 64

def test_attachment_removals_suppressed_but_updates_preserved():
    second = {"id": "second", "sha256": "d" * 64}
    before = snapshot({"1": {"attachments": [attachment(), second]}})
    missing = snapshot({"1": {"attachments": [attachment()]}})
    assert diff_snapshots(before, missing, incomplete_fetch=True)["changes"] == []
    assert diff_snapshots(before, missing)["changes"][0]["kind"] == "attachment_changed"
    updated = snapshot({"1": {"attachments": [attachment("c")]}})
    change = diff_snapshots(before, updated, incomplete_fetch=True)["changes"][0]
    assert len(change["after"]) == 2
    assert change["after"][0]["sha256"] == "c" * 64

def test_unhashed_attachment_url_changes_remain_observable():
    before = snapshot({"1": {"attachments": [{"id": "a", "url": "https://a.gov"}]}})
    after = snapshot({"1": {"attachments": [{"id": "a", "url": "https://b.gov"}]}})
    assert diff_snapshots(before, after)["changes"][0]["kind"] == "attachment_changed"

def test_order_independence_and_input_isolation():
    first = [
        {"id": "b", "title": "Before"},
        {"id": "a", "attachments": [attachment(), {"id": "z", "sha256": "f" * 64}]},
    ]
    second = copy.deepcopy(first)
    second[0]["title"] = "After"
    saved = copy.deepcopy((first, second))
    result = diff_snapshots(snapshot(first), snapshot(second))
    for items in (first, second):
        items.reverse()
        for item in items:
            if "attachments" in item:
                item["attachments"].reverse()
    assert result == diff_snapshots(snapshot(first), snapshot(second))
    assert result["changes"][0]["before"] == "Before"
    result["changes"][0]["after"] = "Tampered"
    assert second[1]["title"] == saved[1][0]["title"]

def test_json_boolean_and_number_are_distinct():
    changes = diff_snapshots(
        snapshot({"1": {"value": True}}),
        snapshot({"1": {"value": 1}}),
    )["changes"]
    assert changes[0]["kind"] == "modified"

@pytest.mark.parametrize(
    "items",
    [
        None,
        "invalid",
        [None],
        [{"title": "Missing identity"}],
        [{"id": "duplicate"}, {"id": "duplicate"}],
        {"": {}},
        {"1": []},
        {"1": {"id": "2"}},
        {"1": {"value": float("nan")}},
        {"1": {"value": {1: "non-string key"}}},
        {"1": {"attachments": None}},
        {"1": {"attachments": [attachment(), attachment()]}},
        {"1": {"attachments": [{"sha256": "invalid"}]}},
        {"1": {"attachments": [{"sha256": "a" * 64, "body_sha256": "b" * 64}]}},
    ],
)
def test_malformed_items_are_rejected(items):
    with pytest.raises(ValueError):
        diff_snapshots(snapshot(items), snapshot([]))

def test_cyclic_values_are_rejected_without_echoing_contents():
    item = {"secret": "credential-do-not-echo"}
    item["cycle"] = item
    with pytest.raises(ValueError) as error:
        diff_snapshots(snapshot({"1": item}), snapshot([]))
    assert "credential-do-not-echo" not in str(error.value)

@pytest.mark.parametrize(
    "overrides",
    [{"source_url": ""}, {"record_id": None}, {"retrieved_at": 1}, {"body_sha256": "x"}],
)
def test_malformed_snapshot_metadata_is_rejected(overrides):
    with pytest.raises(ValueError):
        diff_snapshots(snapshot([], **overrides), snapshot([]))

def test_argument_types_are_validated():
    with pytest.raises(TypeError):
        diff_snapshots({}, snapshot([]))
    with pytest.raises(TypeError):
        diff_snapshots(snapshot([]), snapshot([]), incomplete_fetch=1)

def test_html_escapes_all_untrusted_evidence():
    hostile = '<script src="https://evil.example/x.js">alert(1)</script>'
    result = diff_snapshots(
        snapshot({}),
        snapshot(
            {hostile: {"title": hostile}},
            source_url='javascript:alert("unsafe")',
            record_id=hostile,
        ),
        incomplete_fetch=True,
    )
    page = render_evidence_html(result)
    assert page.startswith("<!doctype html>")
    assert "<script" not in page
    assert hostile not in page
    assert "&lt;script" in page
    assert "Incomplete fetch" in page
    assert "<a " not in page
    assert "href=" not in page
    assert page == render_evidence_html(copy.deepcopy(result))

def test_html_is_deterministic_for_reordered_changes():
    result = diff_snapshots(snapshot({}), snapshot({"b": {}, "a": {}}))
    reordered = copy.deepcopy(result)
    reordered["changes"].reverse()
    assert render_evidence_html(result) == render_evidence_html(reordered)

def test_empty_html_and_malformed_results():
    page = render_evidence_html(diff_snapshots(snapshot([]), snapshot([])))
    assert "No semantic changes." in page
    for malformed in (None, [], {}, {"changes": "invalid"}):
        with pytest.raises(ValueError):
            render_evidence_html(malformed)
