"""Deterministic tests for the Sunlight municipal agenda diff engine.

Fixtures describe public agenda records only; no individual-level metrics are
produced.
"""
import copy
import dataclasses
import json

import pytest

from subnet_contracts.sunlight.agenda_diff import (
    AgendaDiffResult,
    AgendaItem,
    diff_agendas,
)


def _item(item_id, title=None, **fields):
    item = {"item_id": item_id}
    if title is not None:
        item["title"] = title
    item.update(fields)
    return item


def _snapshot(items, status="complete", **metadata):
    snapshot = {"fetch_status": status, "items": items}
    snapshot.update(metadata)
    return snapshot


def _ids(entries):
    return [entry.item_id for entry in entries]


def test_exports_and_public_dataclasses():
    assert [field.name for field in dataclasses.fields(AgendaItem)] == [
        "item_id",
        "title",
        "status",
        "position",
    ]
    assert [field.name for field in dataclasses.fields(AgendaDiffResult)] == [
        "added",
        "removed",
        "modified",
        "reordered",
    ]
    item = AgendaItem("2026-001", "Approve minutes", "scheduled", 0)
    assert dataclasses.is_dataclass(item)
    with pytest.raises(dataclasses.FrozenInstanceError):
        item.title = "changed"
    result = AgendaDiffResult()
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.added = []


def test_empty_and_identical_snapshots_have_no_changes():
    result = diff_agendas(_snapshot([]), _snapshot([]))
    assert result.added == []
    assert result.removed == []
    assert result.modified == []
    assert result.reordered == []
    assert result.has_changes is False
    assert bool(result) is False
    assert result.suppressed_removals is False

    same = _snapshot([_item("a", "A"), _item("b", "B")])
    assert diff_agendas(same, copy.deepcopy(same)).has_changes is False


def test_added_and_removed_are_sorted_with_provenance():
    before = _snapshot(
        [_item("b", "B"), _item("a", "A")],
        source_url="https://records.example.gov/before",
        fetched_at="2026-03-01T00:00:00Z",
    )
    after = _snapshot(
        [_item("c", "C"), _item("a", "A")],
        source_url="https://records.example.gov/after",
        fetched_at="2026-03-02T00:00:00Z",
    )
    result = diff_agendas(before, after)
    assert _ids(result.added) == ["c"]
    assert _ids(result.removed) == ["b"]
    assert result.before["source_url"] == "https://records.example.gov/before"
    assert result.after["fetched_at"] == "2026-03-02T00:00:00Z"
    assert result.before["fetch_status"] == "complete"


def test_modified_entries_expose_before_after_and_changed_fields():
    before = _snapshot(
        [_item("a", "A", status="scheduled", nested={"x": 1, "y": [1, 2]})]
    )
    after = _snapshot(
        [_item("a", "A", status="continued", nested={"x": 1, "y": [1, 3]})]
    )
    result = diff_agendas(before, after)
    assert len(result.modified) == 1
    change = result.modified[0]
    assert change.item_id == "a"
    assert change.before.status == "scheduled"
    assert change.after.status == "continued"
    assert change.changed_fields == ("nested", "status")
    old, new = change
    assert old.title == "A"
    assert new["status"] == "continued"
    assert change["before"]["status"] == "scheduled"
    assert change["after"]["status"] == "continued"


def test_missing_field_and_none_are_distinct_modifications():
    before = _snapshot([_item("a", "A")])
    after = _snapshot([_item("a", "A", note=None)])
    change = diff_agendas(before, after).modified[0]
    assert change.changed_fields == ("note",)
    assert change.before.get("note") is None
    assert change.after.get("note") is None
    assert "note" not in change.before
    assert "note" in change.after


def test_reorder_only_never_invents_modifications():
    before = _snapshot([_item("a", "A"), _item("b", "B")])
    after = _snapshot([_item("b", "B"), _item("a", "A")])
    result = diff_agendas(before, after)
    assert result.modified == []
    assert _ids(result.reordered) == ["a", "b"]
    assert result.reordered == ["a", "b"]
    assert result.reordered == [("a", 0, 1), ("b", 1, 0)]
    assert result.reordered[0].previous_position == 0
    assert result.reordered[0].position == 1


def test_insertion_and_removal_shift_do_not_create_false_reorders():
    before = _snapshot([_item("a", "A"), _item("b", "B")])
    inserted = _snapshot(
        [_item("x", "X"), _item("a", "A"), _item("b", "B")]
    )
    result = diff_agendas(before, inserted)
    assert _ids(result.added) == ["x"]
    assert result.reordered == []

    removed = _snapshot([_item("b", "B")])
    result = diff_agendas(before, removed)
    assert _ids(result.removed) == ["a"]
    assert result.reordered == []


def test_reorder_and_modification_are_independent_observations():
    before = _snapshot([_item("a", "A"), _item("b", "B")])
    after = _snapshot([_item("b", "B", status="continued"), _item("a", "A")])
    result = diff_agendas(before, after)
    assert _ids(result.modified) == ["b"]
    assert _ids(result.reordered) == ["a", "b"]
    assert result.reordered == [("a", 0, 1), ("b", 1, 0)]


def test_explicit_position_changes_are_reorders_not_modifications():
    before = _snapshot(
        [_item("a", "A", position=10), _item("b", "B", position=20)]
    )
    after = _snapshot(
        [_item("a", "A", position=20), _item("b", "B", position=10)]
    )
    result = diff_agendas(before, after)
    assert result.modified == []
    assert result.reordered == [("a", 10, 20), ("b", 20, 10)]


def test_uniform_position_shift_is_not_a_reorder():
    before = _snapshot(
        [_item("a", "A", position=0), _item("b", "B", position=1)]
    )
    after = _snapshot(
        [_item("a", "A", position=10), _item("b", "B", position=11)]
    )
    assert diff_agendas(before, after).has_changes is False


def test_explicit_positions_are_authoritative_over_list_order():
    before = _snapshot(
        [_item("a", "A", position=10), _item("b", "B", position=20)]
    )
    reversed_list = _snapshot(
        [_item("b", "B", position=20), _item("a", "A", position=10)]
    )
    assert diff_agendas(before, reversed_list).reordered == []

    reversed_both = _snapshot(
        [_item("b", "B", position=10), _item("a", "A", position=20)]
    )
    result = diff_agendas(before, reversed_both)
    assert result.reordered == [("a", 10, 20), ("b", 20, 10)]
    assert result.modified == []


def test_partial_after_suppresses_removals_only():
    before = _snapshot(
        [_item("gone", "Gone"), _item("same", "Before"), _item("moved", "M")],
        status="complete",
    )
    after = _snapshot(
        [_item("moved", "M"), _item("same", "After"), _item("new", "New")],
        status="partial",
    )
    result = diff_agendas(before, after)
    assert result.removed == []
    assert result.suppressed_removals is True
    assert result.removals_suppressed is True
    assert result.incomplete_fetch is True
    assert _ids(result.suppressed_removed) == ["gone"]
    assert _ids(result.added) == ["new"]
    assert _ids(result.modified) == ["same"]
    assert _ids(result.reordered) == ["moved", "same"]


@pytest.mark.parametrize("status", ["partial", "incomplete", "truncated"])
def test_partial_before_also_suppresses_removals(status):
    before = _snapshot([_item("a", "A"), _item("b", "B")], status=status)
    after = _snapshot([_item("a", "A")], status="complete")
    result = diff_agendas(before, after)
    assert result.removed == []
    assert _ids(result.suppressed_removed) == ["b"]


@pytest.mark.parametrize(
    "snapshot_overrides",
    [
        {"fetch_status": "incomplete"},
        {"fetch_status": "complete", "complete": False},
        {"fetch_status": "complete", "partial": True},
        {"fetch_status": "complete", "metadata": {"fetch_status": "partial"}},
        {"fetch_status": {"complete": True, "partial": True}},
        {"fetch_status": {"complete": False}},
    ],
)
def test_incomplete_status_variants_suppress_removals(snapshot_overrides):
    before = _snapshot([_item("a", "A"), _item("b", "B")])
    before.update(snapshot_overrides)
    after = _snapshot([_item("a", "A")])
    assert diff_agendas(before, after).removed == []


@pytest.mark.parametrize(
    "status",
    [{"complete": True}, {"partial": False}, {"incomplete": False}],
)
def test_structured_complete_statuses_allow_removals(status):
    before = _snapshot([_item("a", "A"), _item("b", "B")], status=status)
    after = _snapshot([_item("a", "A")])
    assert _ids(diff_agendas(before, after).removed) == ["b"]


def test_complete_snapshots_report_removals():
    before = _snapshot([_item("a", "A"), _item("b", "B")])
    after = _snapshot([_item("a", "A")])
    result = diff_agendas(before, after)
    assert _ids(result.removed) == ["b"]
    assert result.suppressed_removals is False
    assert result.suppressed_removed == []


def test_incomplete_fetch_suppresses_missing_field_removals():
    before = _snapshot(
        [_item("a", "A", status="scheduled", note="published")]
    )
    after = _snapshot([_item("a", "A", status="scheduled")], status="partial")
    result = diff_agendas(before, after)
    assert result.modified == []

    after_changed = _snapshot(
        [_item("a", "A", status="continued")], status="partial"
    )
    change = diff_agendas(before, after_changed).modified[0]
    assert change.changed_fields == ("status",)
    assert change.before.status == "scheduled"
    assert change.after.status == "continued"


def test_complete_fetch_reports_missing_field_removals():
    before = _snapshot([_item("a", "A", note="published")])
    after = _snapshot([_item("a", "A")])
    change = diff_agendas(before, after).modified[0]
    assert change.changed_fields == ("note",)
    assert "note" in change.before
    assert "note" not in change.after


def test_partial_before_does_not_hide_after_field_removals():
    before = _snapshot(
        [_item("a", "A", note="published"), _item("gone", "Gone")],
        status="partial",
    )
    after = _snapshot([_item("a", "A")], status="complete")
    result = diff_agendas(before, after)
    assert result.removed == []
    assert result.suppressed_removals is True
    assert result.incomplete_fetch is True
    assert result.modified[0].changed_fields == ("note",)


def test_status_overrides_and_forced_suppression():
    before = ["a", "b"]
    after = ["a"]
    result = diff_agendas(
        before,
        after,
        before_fetch_status="complete",
        after_fetch_status="partial",
    )
    assert result.removed == []
    result = diff_agendas(
        before,
        after,
        before_status="partial",
        after_status="complete",
    )
    assert result.removed == []
    result = diff_agendas(before, after, incomplete_fetch=True)
    assert result.removed == []
    result = diff_agendas(before, after, suppress_removals=True)
    assert result.removed == []
    assert result.suppressed_removals is True
    assert result.incomplete_fetch is False
    assert _ids(diff_agendas(before, after).removed) == ["b"]


def test_identity_aliases_and_bare_identifier_lists():
    before = {"items": [{"id": "a", "title": "A"}, {"record_id": "b", "title": "B"}]}
    after = {"items": [{"agenda_item_id": "a", "title": "A"}, {"matter_id": "b", "title": "B"}]}
    result = diff_agendas(before, after)
    assert result.has_changes is False

    result = diff_agendas(["a", "b"], ["b", "c"])
    assert result.added == ["c"]
    assert result.removed == ["a"]
    assert result.reordered == []


def test_mapping_snapshots_are_order_independent():
    before = {"a": {"title": "A"}, "b": {"title": "B"}}
    after = {"b": {"title": "B"}, "a": {"title": "A"}}
    result = diff_agendas(before, after)
    assert result.has_changes is False
    assert result.reordered == []


def test_input_is_not_mutated_and_result_is_isolated():
    before = _snapshot([_item("a", "A", nested={"values": [1, 2]})])
    after = _snapshot([_item("a", "A", nested={"values": [1, 3]})])
    before_copy = copy.deepcopy(before)
    after_copy = copy.deepcopy(after)
    result = diff_agendas(before, after)
    assert before == before_copy
    assert after == after_copy

    result.modified[0].after.raw["nested"]["values"].append(99)
    assert after == after_copy
    fresh = diff_agendas(before, after)
    assert fresh.modified[0].after.to_dict()["nested"]["values"] == [1, 3]


def test_deterministic_across_mapping_key_orderings():
    before = _snapshot(
        [
            _item("b", "B", status="scheduled"),
            _item("a", "A", status="scheduled"),
        ]
    )
    after = _snapshot(
        [
            _item("a", "A", status="continued"),
            _item("b", "B", status="scheduled"),
            _item("c", "C"),
        ]
    )
    reordered_before = {
        key: before[key] for key in reversed(list(before))
    }
    reordered_after = {
        key: after[key] for key in reversed(list(after))
    }
    first = diff_agendas(before, after).to_dict()
    second = diff_agendas(reordered_before, reordered_after).to_dict()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_to_dict_is_json_compatible_and_round_trips():
    before = _snapshot(
        [_item("a", "A", status="scheduled"), _item("b", "B")],
        source_url="https://records.example.gov/agenda",
    )
    after = _snapshot(
        [_item("b", "B", status="continued"), _item("a", "A"), _item("c", "C")],
        source_url="https://records.example.gov/agenda",
    )
    payload = diff_agendas(before, after).to_dict()
    assert json.loads(json.dumps(payload)) == payload
    assert payload["reordered"] == [
        {
            "item_id": "a",
            "title": "A",
            "previous_position": 0,
            "position": 1,
        },
        {
            "item_id": "b",
            "title": "B",
            "status": "continued",
            "previous_position": 1,
            "position": 0,
        },
    ]


def test_result_mapping_and_sequence_conveniences():
    result = diff_agendas(["a", "b"], ["b", "c"])
    assert result["added"] == ["c"]
    assert result["removed"] == ["a"]
    assert result[2] is result.modified
    assert result.get("reordered") is result.reordered
    assert result.get("missing", "fallback") == "fallback"
    assert list(dict(result))[0] == "added"
    added, removed, modified, reordered = result
    assert added is result.added
    assert removed is result.removed
    assert modified is result.modified
    assert reordered is result.reordered
    assert len(result) == 4


def test_item_equality_and_hash_are_consistent():
    item = AgendaItem("a", "A")
    assert item == "a"
    assert hash(item) == hash("a")
    assert len({item, "a"}) == 1
    assert item != ("a", "A")


def test_agenda_item_constructor_forms_and_equality():
    from_parts = AgendaItem("a", "A", "scheduled", 0)
    from_keywords = AgendaItem(item_id="a", title="A", status="scheduled", order=0)
    from_mapping = AgendaItem({"id": "a", "title": "A", "status": "scheduled", "index": 0})
    assert from_parts == from_keywords == from_mapping
    assert from_parts.item_id == "a"
    assert from_parts.id == "a"
    assert from_parts.record_id == "a"
    assert from_parts.order == 0
    assert from_parts["title"] == "A"
    assert from_parts.get("missing", "fallback") == "fallback"
    assert from_parts == "a"
    assert from_parts == {"id": "a", "title": "A", "status": "scheduled"}


def test_malformed_items_are_rejected():
    with pytest.raises(ValueError, match="missing item identity"):
        diff_agendas([{"title": "No identity"}], [])
    with pytest.raises(ValueError, match="duplicate item identity"):
        diff_agendas([{"item_id": "a"}, {"item_id": "a"}], [])
    with pytest.raises(ValueError, match="does not match its key"):
        diff_agendas({"a": {"item_id": "b"}}, {})
    with pytest.raises(ValueError, match="numbers must be finite"):
        diff_agendas([{"item_id": "a", "value": float("nan")}], [])
    with pytest.raises(ValueError, match="object keys must be strings"):
        diff_agendas([{"item_id": "a", "value": {1: "x"}}], [])
    with pytest.raises(ValueError, match="JSON-compatible"):
        diff_agendas([{"item_id": "a", "value": object()}], [])


def test_cyclic_items_are_rejected_without_echoing_values():
    item = {"item_id": "a", "secret": "do-not-echo"}
    item["cycle"] = item
    with pytest.raises(ValueError) as error:
        diff_agendas([item], [])
    assert "do-not-echo" not in str(error.value)


def test_argument_types_are_validated():
    with pytest.raises(TypeError):
        diff_agendas(None, [])
    with pytest.raises(TypeError):
        diff_agendas([], [], incomplete_fetch=1)
    with pytest.raises(TypeError):
        diff_agendas([], [], unknown_option=True)
    with pytest.raises(TypeError):
        AgendaItem("a", attributes=["not", "a", "mapping"])
    with pytest.raises(ValueError):
        AgendaItem("   ")


def test_result_contains_only_public_record_fields():
    result = diff_agendas(["a"], ["a"])
    assert set(result.keys()) == {
        "added",
        "removed",
        "modified",
        "reordered",
        "suppressed_removals",
        "incomplete_fetch",
        "before",
        "after",
    }