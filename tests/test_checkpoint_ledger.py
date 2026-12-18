"""Deterministic tests for the chained epoch checkpoint ledger."""

import copy
import hashlib
import json
from collections import UserDict

import pytest

from subnet_contracts.checkpoint_ledger import (
    CHECKPOINT_SCHEMA_VERSION,
    build_checkpoint,
    verify_checkpoint_sequence,
)

RECORDS_A = [
    {"account": "alice", "delta": 10},
    {"account": "bob", "delta": -3},
]
RECORDS_B = [{"account": "carol", "delta": 7}]
PREV_ROOT = hashlib.sha256(b"previous epoch").hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _leaf(record):
    payload = _canonical(record).encode("utf-8")
    return hashlib.sha256(b"\x00" + payload).digest()


def _node(left, right):
    return hashlib.sha256(b"\x01" + left + right).digest()


def _records_root(records):
    if not records:
        return hashlib.sha256(b"").hexdigest()
    level = [_leaf(record) for record in records]
    while len(level) > 1:
        next_level = [
            _node(level[index], level[index + 1])
            for index in range(0, len(level) - 1, 2)
        ]
        if len(level) % 2:
            next_level.append(level[-1])
        level = next_level
    return level[0].hex()


def _checkpoint_root(checkpoint):
    body = {key: value for key, value in checkpoint.items() if key != "root"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def _build_chain(record_batches, start_epoch=0):
    checkpoints = []
    prev_root = None
    for offset, records in enumerate(record_batches):
        checkpoint = build_checkpoint(
            records, epoch_index=start_epoch + offset, prev_root=prev_root
        )
        checkpoints.append(checkpoint)
        prev_root = checkpoint["root"]
    return checkpoints


# --- build_checkpoint -----------------------------------------------------


def test_schema_version_constant():
    assert CHECKPOINT_SCHEMA_VERSION == "subnet.checkpoint.v1"


def test_build_checkpoint_full_structure():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)

    assert checkpoint == {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "epoch_index": 0,
        "prev_root": None,
        "record_count": 2,
        "records_root": _records_root(RECORDS_A),
        "records": RECORDS_A,
        "root": _checkpoint_root(checkpoint),
    }


def test_key_order_is_stable():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)

    assert list(checkpoint) == [
        "schema_version",
        "epoch_index",
        "prev_root",
        "record_count",
        "records_root",
        "records",
        "root",
    ]


def test_build_is_deterministic():
    first = build_checkpoint(RECORDS_A, epoch_index=4, prev_root=PREV_ROOT)
    second = build_checkpoint(RECORDS_A, epoch_index=4, prev_root=PREV_ROOT)

    assert first == second
    assert first is not second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_record_key_order_does_not_matter():
    forward = build_checkpoint([{"a": 1, "b": 2}], epoch_index=0)
    backward = build_checkpoint([{"b": 2, "a": 1}], epoch_index=0)

    assert forward == backward
    assert list(forward["records"][0]) == ["a", "b"]


def test_build_accepts_generators_and_tuples():
    from_generator = build_checkpoint((record for record in RECORDS_A), epoch_index=0)
    from_tuple = build_checkpoint(tuple(RECORDS_A), epoch_index=0)

    assert from_generator == from_tuple == build_checkpoint(RECORDS_A, epoch_index=0)


def test_build_normalizes_nested_json_values():
    records = [{"pair": (1, 2), "flags": [True, None], "meta": {"z": "last", "a": "first"}}]

    checkpoint = build_checkpoint(records, epoch_index=0)

    assert checkpoint["records"] == [
        {"flags": [True, None], "meta": {"a": "first", "z": "last"}, "pair": [1, 2]}
    ]
    assert verify_checkpoint_sequence([checkpoint])["valid"] is True


def test_build_does_not_alias_or_mutate_input():
    records = [{"account": "alice", "delta": 10}]
    snapshot = copy.deepcopy(records)

    checkpoint = build_checkpoint(records, epoch_index=0)
    records[0]["delta"] = 999
    records.append({"account": "mallory"})

    assert checkpoint["records"] == snapshot
    assert checkpoint["record_count"] == 1


def test_empty_records_use_empty_tree_root():
    checkpoint = build_checkpoint([], epoch_index=0)

    assert checkpoint["records"] == []
    assert checkpoint["record_count"] == 0
    assert checkpoint["records_root"] == hashlib.sha256(b"").hexdigest()
    assert checkpoint["root"] == _checkpoint_root(checkpoint)
    assert verify_checkpoint_sequence([checkpoint])["valid"] is True


def test_single_record_root_is_its_leaf_hash():
    checkpoint = build_checkpoint(RECORDS_B, epoch_index=0)

    assert checkpoint["records_root"] == _leaf(RECORDS_B[0]).hex()


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 8])
def test_records_root_matches_independent_merkle_computation(count):
    records = [{"index": index, "value": f"record-{index}"} for index in range(count)]

    checkpoint = build_checkpoint(records, epoch_index=0)

    assert checkpoint["records_root"] == _records_root(records)


def test_root_covers_every_other_field():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=7, prev_root=PREV_ROOT)

    assert checkpoint["root"] == _checkpoint_root(checkpoint)


def test_root_changes_with_record_content():
    baseline = build_checkpoint(RECORDS_A, epoch_index=0)
    changed = build_checkpoint(
        [{"account": "alice", "delta": 11}, RECORDS_A[1]], epoch_index=0
    )

    assert changed["records_root"] != baseline["records_root"]
    assert changed["root"] != baseline["root"]


def test_root_changes_with_record_order():
    forward = build_checkpoint([{"a": 1}, {"b": 2}], epoch_index=0)
    reverse = build_checkpoint([{"b": 2}, {"a": 1}], epoch_index=0)

    assert forward["records_root"] != reverse["records_root"]
    assert forward["root"] != reverse["root"]


def test_root_changes_with_epoch_index():
    first = build_checkpoint(RECORDS_A, epoch_index=0)
    second = build_checkpoint(RECORDS_A, epoch_index=1)

    assert first["records_root"] == second["records_root"]
    assert first["root"] != second["root"]


def test_root_changes_with_prev_root():
    first = build_checkpoint(RECORDS_A, epoch_index=1)
    second = build_checkpoint(RECORDS_A, epoch_index=1, prev_root=PREV_ROOT)

    assert first["records_root"] == second["records_root"]
    assert first["root"] != second["root"]


def test_epoch_index_and_prev_root_are_keyword_only():
    with pytest.raises(TypeError):
        build_checkpoint([], 0)
    with pytest.raises(TypeError):
        build_checkpoint([], 0, None)


@pytest.mark.parametrize(
    "records",
    [
        None,
        5,
        "records",
        b"records",
        {"account": "alice"},
        [{"ok": True}, 5],
        [{"ok": True}, None],
        [{"ok": True}, ["nested"]],
    ],
)
def test_invalid_record_collections_raise_type_error(records):
    with pytest.raises(TypeError):
        build_checkpoint(records, epoch_index=0)


@pytest.mark.parametrize(
    "record",
    [
        {1: "non-string key"},
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": object()},
    ],
)
def test_invalid_record_content_raises(record):
    with pytest.raises((TypeError, ValueError)):
        build_checkpoint([record], epoch_index=0)


def test_circular_record_raises_value_error():
    record = {"name": "loop"}
    record["self"] = record

    with pytest.raises(ValueError, match="circular"):
        build_checkpoint([record], epoch_index=0)


@pytest.mark.parametrize(
    "epoch_index,error",
    [
        (-1, ValueError),
        (-100, ValueError),
        (1.0, TypeError),
        ("0", TypeError),
        (True, TypeError),
        (None, TypeError),
    ],
)
def test_invalid_epoch_index_raises(epoch_index, error):
    with pytest.raises(error):
        build_checkpoint([], epoch_index=epoch_index)


@pytest.mark.parametrize(
    "prev_root,error",
    [
        (5, TypeError),
        (b"0" * 64, TypeError),
        ("", ValueError),
        ("0" * 63, ValueError),
        ("0" * 65, ValueError),
        ("A" * 64, ValueError),
        ("g" * 64, ValueError),
        ("0" * 63 + " ", ValueError),
    ],
)
def test_invalid_prev_root_raises(prev_root, error):
    with pytest.raises(error):
        build_checkpoint([], epoch_index=0, prev_root=prev_root)


def test_uppercase_prev_root_rejected():
    with pytest.raises(ValueError, match="lowercase"):
        build_checkpoint([], epoch_index=0, prev_root=PREV_ROOT.upper())


# --- verify_checkpoint_sequence ------------------------------------------


def test_verify_empty_sequence():
    assert verify_checkpoint_sequence([]) == {
        "valid": True,
        "length": 0,
        "head_root": None,
        "errors": [],
    }


def test_verify_single_checkpoint():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)

    assert verify_checkpoint_sequence([checkpoint]) == {
        "valid": True,
        "length": 1,
        "head_root": checkpoint["root"],
        "errors": [],
    }


def test_verify_chained_checkpoints():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B, []])

    assert checkpoints[1]["prev_root"] == checkpoints[0]["root"]
    assert checkpoints[2]["prev_root"] == checkpoints[1]["root"]
    assert verify_checkpoint_sequence(checkpoints) == {
        "valid": True,
        "length": 3,
        "head_root": checkpoints[-1]["root"],
        "errors": [],
    }


def test_verify_accepts_tuple():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])

    assert verify_checkpoint_sequence(tuple(checkpoints))["valid"] is True


def test_verify_accepts_mapping_checkpoints():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])
    wrapped = [UserDict(checkpoint) for checkpoint in checkpoints]

    assert verify_checkpoint_sequence(wrapped)["valid"] is True


def test_verify_survives_json_roundtrip():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B, []])
    restored = json.loads(json.dumps(checkpoints))

    assert verify_checkpoint_sequence(restored) == {
        "valid": True,
        "length": 3,
        "head_root": checkpoints[-1]["root"],
        "errors": [],
    }


def test_verify_does_not_mutate_input():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])
    snapshot = copy.deepcopy(checkpoints)

    verify_checkpoint_sequence(checkpoints)

    assert checkpoints == snapshot


def test_report_key_order_is_stable():
    report = verify_checkpoint_sequence([])

    assert list(report) == ["valid", "length", "head_root", "errors"]


@pytest.mark.parametrize("bad", [None, "checkpoints", {"a": 1}, iter([]), 5])
def test_verify_rejects_non_sequence(bad):
    with pytest.raises(TypeError):
        verify_checkpoint_sequence(bad)


def test_verify_reports_non_mapping_checkpoint():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])
    checkpoints[1] = "not a checkpoint"

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["head_root"] is None
    assert report["errors"] == ["checkpoints[1]: must be a mapping"]


def test_verify_reports_missing_required_fields():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    del checkpoint["epoch_index"]
    del checkpoint["prev_root"]
    del checkpoint["root"]

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0]: missing fields epoch_index, prev_root, root"
    ]


def test_verify_detects_removed_optional_fields_via_root():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    del checkpoint["records"]
    del checkpoint["record_count"]

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == ["checkpoints[0].root: does not match recomputed root"]


def test_verify_detects_added_fields_via_root():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["extra"] = "unexpected"

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == ["checkpoints[0].root: does not match recomputed root"]


def test_verify_accepts_compact_checkpoint():
    body = {
        "epoch_index": 0,
        "prev_root": None,
        "records_root": _records_root(RECORDS_A),
    }
    compact = {
        **body,
        "root": hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest(),
    }

    assert verify_checkpoint_sequence([compact]) == {
        "valid": True,
        "length": 1,
        "head_root": compact["root"],
        "errors": [],
    }


def test_verify_accepts_compact_chain_with_metadata():
    first_body = {
        "epoch_index": 4,
        "prev_root": None,
        "records_root": _records_root(RECORDS_A),
        "note": "compact checkpoints may carry extra committed metadata",
    }
    first = {
        **first_body,
        "root": hashlib.sha256(_canonical(first_body).encode("utf-8")).hexdigest(),
    }
    second_body = {
        "epoch_index": 5,
        "prev_root": first["root"],
        "records_root": _records_root(RECORDS_B),
        "note": "second",
    }
    second = {
        **second_body,
        "root": hashlib.sha256(_canonical(second_body).encode("utf-8")).hexdigest(),
    }

    assert verify_checkpoint_sequence([first, second])["valid"] is True


def test_verify_rejects_non_string_schema_version():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["schema_version"] = 5

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0].schema_version: must be a non-empty string",
        "checkpoints[0].root: does not match recomputed root",
    ]


@pytest.mark.parametrize("epoch_index", [-1, 1.5, "1", True, None])
def test_verify_rejects_malformed_epoch_index(epoch_index):
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["epoch_index"] = epoch_index

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert any("epoch_index" in error for error in report["errors"])


@pytest.mark.parametrize("prev_root", [5, "", "A" * 64, "0" * 63])
def test_verify_rejects_malformed_prev_root(prev_root):
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["prev_root"] = prev_root

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert any("prev_root" in error for error in report["errors"])


def test_verify_rejects_non_none_first_prev_root():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0, prev_root=PREV_ROOT)

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == ["checkpoints[0].prev_root: first checkpoint must be None"]


def test_verify_detects_broken_link():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])
    checkpoints[1]["prev_root"] = PREV_ROOT

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[1].prev_root: does not match checkpoints[0].root",
        "checkpoints[1].root: does not match recomputed root",
    ]


def test_verify_detects_non_consecutive_epoch():
    first = build_checkpoint(RECORDS_A, epoch_index=0)
    skipped = build_checkpoint(RECORDS_B, epoch_index=2, prev_root=first["root"])

    report = verify_checkpoint_sequence([first, skipped])

    assert report["valid"] is False
    assert report["errors"] == ["checkpoints[1].epoch_index: must be 1"]


def test_verify_detects_record_count_mismatch():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["record_count"] = 3

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0].record_count: does not match the number of records",
        "checkpoints[0].root: does not match recomputed root",
    ]


def test_verify_rejects_non_list_records():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["records"] = tuple(checkpoint["records"])

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == ["checkpoints[0].records: must be a list"]


def test_verify_rejects_non_mapping_record():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["records"][0] = 5

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0].records[0]: must be a mapping",
        "checkpoints[0].root: does not match recomputed root",
    ]


def test_verify_detects_tampered_record_content():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["records"][0]["delta"] = 999

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0].records_root: does not match recomputed records root",
        "checkpoints[0].root: does not match recomputed root",
    ]


def test_verify_detects_tampered_records_root():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["records_root"] = "0" * 64

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0].records_root: does not match recomputed records root",
        "checkpoints[0].root: does not match recomputed root",
    ]


def test_verify_detects_tampered_root():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["root"] = "0" * 64

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert report["head_root"] is None
    assert report["errors"] == ["checkpoints[0].root: does not match recomputed root"]


def test_verify_detects_rehashed_tampering_in_middle_checkpoint():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B, [{"last": True}]])
    checkpoints[1]["records"] = [{"account": "mallory", "delta": 100}]
    checkpoints[1]["records_root"] = _records_root(checkpoints[1]["records"])
    checkpoints[1]["root"] = _checkpoint_root(checkpoints[1])

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[2].prev_root: does not match checkpoints[1].root"
    ]


def test_fully_rehashed_tail_needs_an_external_anchor_to_detect():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])
    original_head = checkpoints[-1]["root"]
    checkpoints[-1]["records"] = [{"account": "mallory", "delta": 100}]
    checkpoints[-1]["records_root"] = _records_root(checkpoints[-1]["records"])
    checkpoints[-1]["root"] = _checkpoint_root(checkpoints[-1])

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is True
    assert report["head_root"] != original_head


def test_verify_detects_reordered_checkpoints():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B, [{"last": True}]])
    checkpoints[1], checkpoints[2] = checkpoints[2], checkpoints[1]

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[1].prev_root: does not match checkpoints[0].root",
        "checkpoints[1].epoch_index: must be 1",
        "checkpoints[2].prev_root: does not match checkpoints[1].root",
        "checkpoints[2].epoch_index: must be 3",
    ]


def test_verify_detects_removed_checkpoint():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B, [{"last": True}]])
    del checkpoints[1]

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["length"] == 2
    assert report["errors"] == [
        "checkpoints[1].prev_root: does not match checkpoints[0].root",
        "checkpoints[1].epoch_index: must be 1",
    ]


def test_verify_detects_truncated_head():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B])[1:]

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["errors"] == ["checkpoints[0].prev_root: first checkpoint must be None"]


def test_verify_reports_uncanonicalizable_record_content():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["records"][0]["bad"] = float("nan")

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert any("cannot be canonicalized" in error for error in report["errors"])


def test_verify_reports_uncanonicalizable_checkpoint_body():
    checkpoint = build_checkpoint(RECORDS_A, epoch_index=0)
    checkpoint["records"] = [{"bad": object()}]

    report = verify_checkpoint_sequence([checkpoint])

    assert report["valid"] is False
    assert any("cannot be canonicalized" in error for error in report["errors"])


def test_verify_accepts_arbitrary_starting_epoch_when_consecutive():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B], start_epoch=9)

    assert verify_checkpoint_sequence(checkpoints)["valid"] is True


def test_verify_reports_multiple_problems_in_sequence_order():
    checkpoints = _build_chain([RECORDS_A, RECORDS_B, [{"last": True}]])
    checkpoints[0]["record_count"] = 99
    checkpoints[2]["root"] = "f" * 64

    report = verify_checkpoint_sequence(checkpoints)

    assert report["valid"] is False
    assert report["errors"] == [
        "checkpoints[0].record_count: does not match the number of records",
        "checkpoints[0].root: does not match recomputed root",
        "checkpoints[2].root: does not match recomputed root",
    ]