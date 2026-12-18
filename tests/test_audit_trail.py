"""Deterministic tests for the audit trail hash-chain contract."""

import copy
import hashlib
import json

import pytest

from subnet_contracts.audit_trail import (
    GENESIS_HASH,
    append_hash_chain,
    verify_hash_chain,
)


TIMESTAMP_0 = "2026-01-01T00:00:00Z"
TIMESTAMP_1 = "2026-01-01T00:01:00Z"
TIMESTAMP_2 = "2026-01-01T00:02:00Z"
ENTRY_KEYS = {
    "index",
    "timestamp_utc",
    "payload",
    "previous_hash",
    "prev_hash",
    "entry_hash",
    "hash",
}
LOWERCASE_HEX = set("0123456789abcdef")


def expected_entry_hash(index, timestamp_utc, payload, previous_hash):
    canonical = json.dumps(
        {
            "index": index,
            "timestamp_utc": timestamp_utc,
            "payload": payload,
            "previous_hash": previous_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_chain():
    chain = []
    payloads = [
        {"event": "create", "details": {"ids": [1, 2], "active": True}},
        {"event": "update", "details": {"ids": [2, 3], "note": "héllo"}},
        {"event": "close", "details": {"ids": [], "result": None}},
    ]
    for index, (timestamp, payload) in enumerate(
        zip((TIMESTAMP_0, TIMESTAMP_1, TIMESTAMP_2), payloads)
    ):
        chain = append_hash_chain(chain, payload, timestamp_utc=timestamp)
        assert len(chain) == index + 1
    return chain


def assert_valid(entries):
    expected = {
        "valid": True,
        "length": len(entries),
        "head_hash": entries[-1]["entry_hash"] if entries else None,
        "errors": [],
    }
    assert verify_hash_chain(entries) == expected


def assert_invalid(entries):
    result = verify_hash_chain(entries)
    assert isinstance(result, dict)
    assert set(result) == {"valid", "length", "head_hash", "errors"}
    assert result["valid"] is False
    assert type(result["length"]) is int
    assert result["head_hash"] is None or isinstance(result["head_hash"], str)
    assert isinstance(result["errors"], list)
    assert result["errors"]
    assert all(isinstance(error, str) for error in result["errors"])


def changed_hex(value):
    replacement = "0" if value[0] != "0" else "1"
    return replacement + value[1:]


def test_genesis_entry_shape_aliases_and_hash():
    entries = []
    payload = {
        "message": "héllo ☃",
        "nested": {"items": [1, True, None, 1.25]},
    }

    result = append_hash_chain(entries, payload, timestamp_utc=TIMESTAMP_0)

    assert entries == []
    assert isinstance(result, list)
    assert len(result) == 1
    entry = result[0]
    assert set(entry) == ENTRY_KEYS
    assert type(entry["index"]) is int
    assert entry["index"] == 0
    assert entry["timestamp_utc"] == TIMESTAMP_0
    assert entry["payload"] == payload
    assert GENESIS_HASH == "0" * 64
    assert entry["previous_hash"] == GENESIS_HASH
    assert entry["prev_hash"] == entry["previous_hash"]
    assert entry["hash"] == entry["entry_hash"]
    for key in ("previous_hash", "prev_hash", "entry_hash", "hash"):
        assert isinstance(entry[key], str)
        assert len(entry[key]) == 64
        assert set(entry[key]) <= LOWERCASE_HEX
    assert entry["entry_hash"] == expected_entry_hash(
        0, TIMESTAMP_0, payload, GENESIS_HASH
    )


def test_multi_append_builds_sequential_linked_entries():
    chain = build_chain()
    timestamps = (TIMESTAMP_0, TIMESTAMP_1, TIMESTAMP_2)
    expected_payloads = [
        {"event": "create", "details": {"ids": [1, 2], "active": True}},
        {"event": "update", "details": {"ids": [2, 3], "note": "héllo"}},
        {"event": "close", "details": {"ids": [], "result": None}},
    ]

    for index, entry in enumerate(chain):
        assert set(entry) == ENTRY_KEYS
        assert type(entry["index"]) is int
        assert entry["index"] == index
        assert entry["timestamp_utc"] == timestamps[index]
        assert entry["payload"] == expected_payloads[index]
        assert entry["prev_hash"] == entry["previous_hash"]
        assert entry["hash"] == entry["entry_hash"]
        assert entry["entry_hash"] == expected_entry_hash(
            index,
            timestamps[index],
            expected_payloads[index],
            entry["previous_hash"],
        )
        if index == 0:
            assert entry["previous_hash"] == GENESIS_HASH
        else:
            assert entry["previous_hash"] == chain[index - 1]["entry_hash"]
            assert entry["prev_hash"] == chain[index - 1]["entry_hash"]

    assert_valid(chain)


def test_repeated_appends_are_deterministic():
    def make_chain():
        first = append_hash_chain(
            [],
            {"alpha": [1, 2, {"beta": False}]},
            timestamp_utc=TIMESTAMP_0,
        )
        return append_hash_chain(
            first,
            {"gamma": None, "delta": 3.5},
            timestamp_utc=TIMESTAMP_1,
        )

    assert make_chain() == make_chain()


def test_payload_dict_insertion_order_does_not_affect_hash():
    first_payload = {
        "z": 0,
        "a": {"z": 1, "a": 2},
        "m": [3, 2, 1],
    }
    second_payload = {
        "m": [3, 2, 1],
        "a": {"a": 2, "z": 1},
        "z": 0,
    }
    assert list(first_payload) != list(second_payload)
    assert list(first_payload["a"]) != list(second_payload["a"])

    first = append_hash_chain([], first_payload, timestamp_utc=TIMESTAMP_0)
    second = append_hash_chain([], second_payload, timestamp_utc=TIMESTAMP_0)

    assert first == second
    assert first[0]["entry_hash"] == second[0]["entry_hash"]


@pytest.mark.parametrize(
    ("payload", "timestamp_utc"),
    [
        pytest.param({"value": 2}, TIMESTAMP_0, id="different-payload"),
        pytest.param({"value": 1}, TIMESTAMP_1, id="different-timestamp"),
    ],
)
def test_different_payload_or_timestamp_changes_entry_hash(payload, timestamp_utc):
    baseline = append_hash_chain(
        [], {"value": 1}, timestamp_utc=TIMESTAMP_0
    )[0]
    changed = append_hash_chain([], payload, timestamp_utc=timestamp_utc)[0]

    assert changed["entry_hash"] != baseline["entry_hash"]


def test_append_does_not_mutate_or_alias_existing_entries():
    existing = append_hash_chain(
        [], {"nested": {"values": [1]}}, timestamp_utc=TIMESTAMP_0
    )
    existing = append_hash_chain(
        existing, {"nested": {"values": [2]}}, timestamp_utc=TIMESTAMP_1
    )
    before = copy.deepcopy(existing)

    extended = append_hash_chain(
        existing, {"nested": {"values": [3]}}, timestamp_utc=TIMESTAMP_2
    )

    assert existing == before
    assert extended is not existing
    assert len(existing) == 2
    assert extended[:2] == before
    for index in range(len(existing)):
        assert extended[index] is not existing[index]
        assert extended[index]["payload"] is not existing[index]["payload"]
        assert (
            extended[index]["payload"]["nested"]
            is not existing[index]["payload"]["nested"]
        )

    extended[0]["payload"]["nested"]["values"].append(99)
    extended[0]["timestamp_utc"] = "changed"
    extended[1]["previous_hash"] = "changed"
    extended.append("local list mutation")
    assert existing == before


def test_append_deep_copies_the_new_payload():
    payload = {"nested": {"values": [1, 2]}}
    original_payload = copy.deepcopy(payload)
    entry = append_hash_chain([], payload, timestamp_utc=TIMESTAMP_0)[0]

    payload["nested"]["values"].append(3)
    payload["new"] = "added later"
    assert entry["payload"] == original_payload

    payload_after_input_mutation = copy.deepcopy(payload)
    entry["payload"]["nested"]["values"].append(4)
    entry["payload"]["returned-only"] = True
    assert payload == payload_after_input_mutation


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(None, id="null"),
        pytest.param("text", id="string"),
        pytest.param(True, id="boolean"),
        pytest.param(7, id="integer"),
        pytest.param(1.25, id="finite-float"),
        pytest.param([1, "two", False, None], id="list"),
        pytest.param({"key": {"nested": [1, 2]}}, id="object"),
    ],
)
def test_append_accepts_json_payload_values(payload):
    chain = append_hash_chain([], payload, timestamp_utc=TIMESTAMP_0)

    assert chain[0]["payload"] == payload
    assert_valid(chain)


def test_verify_valid_chain_returns_exact_result():
    chain = build_chain()

    assert verify_hash_chain(chain) == {
        "valid": True,
        "length": 3,
        "head_hash": chain[-1]["entry_hash"],
        "errors": [],
    }


def test_verify_empty_chain_returns_exact_result():
    assert verify_hash_chain([]) == {
        "valid": True,
        "length": 0,
        "head_hash": None,
        "errors": [],
    }


def test_verify_accepts_json_round_tripped_chain():
    chain = build_chain()
    restored = json.loads(json.dumps(chain))

    assert restored == chain
    assert_valid(restored)


def apply_tamper(chain, operation):
    if operation == "payload":
        chain[1]["payload"]["event"] = "tampered"
    elif operation == "timestamp":
        chain[1]["timestamp_utc"] = "2027-02-03T04:05:06Z"
    elif operation == "index":
        chain[1]["index"] = 7
    elif operation == "previous_hash":
        chain[1]["previous_hash"] = changed_hex(chain[1]["previous_hash"])
    elif operation == "entry_hash":
        chain[1]["entry_hash"] = changed_hex(chain[1]["entry_hash"])
    elif operation == "prev_hash-alias":
        chain[1]["prev_hash"] = changed_hex(chain[1]["prev_hash"])
    elif operation == "hash-alias":
        chain[1]["hash"] = changed_hex(chain[1]["hash"])
    elif operation == "extra-field":
        chain[1]["unexpected"] = "extra"
    elif operation == "missing-field":
        del chain[1]["payload"]
    elif operation == "reorder":
        chain[0], chain[1] = chain[1], chain[0]
    elif operation == "remove-middle":
        del chain[1]
    elif operation == "duplicate":
        chain.insert(2, copy.deepcopy(chain[1]))
    elif operation == "swap-payloads":
        chain[0]["payload"], chain[2]["payload"] = (
            chain[2]["payload"],
            chain[0]["payload"],
        )
    else:
        raise AssertionError(f"unknown tamper operation: {operation}")


@pytest.mark.parametrize(
    "operation",
    [
        "payload",
        "timestamp",
        "index",
        "previous_hash",
        "entry_hash",
        "prev_hash-alias",
        "hash-alias",
        "extra-field",
        "missing-field",
        "reorder",
        "remove-middle",
        "duplicate",
        "swap-payloads",
    ],
)
def test_verify_detects_tampering(operation):
    chain = build_chain()
    apply_tamper(chain, operation)

    assert_invalid(chain)


def test_verify_detects_a_broken_link_between_independently_valid_entries():
    left = append_hash_chain([], {"event": "left"}, timestamp_utc=TIMESTAMP_0)
    left = append_hash_chain(left, {"event": "next"}, timestamp_utc=TIMESTAMP_1)
    right = append_hash_chain([], {"event": "right"}, timestamp_utc=TIMESTAMP_0)
    right = append_hash_chain(right, {"event": "next"}, timestamp_utc=TIMESTAMP_1)

    combined = [copy.deepcopy(left[0]), copy.deepcopy(right[1])]
    assert combined[1]["index"] == 1
    assert combined[1]["previous_hash"] != combined[0]["entry_hash"]
    assert combined[1]["entry_hash"] == expected_entry_hash(
        1,
        TIMESTAMP_1,
        {"event": "next"},
        combined[1]["previous_hash"],
    )
    assert_invalid(combined)


@pytest.mark.parametrize(
    "entries",
    [
        pytest.param(None, id="none"),
        pytest.param("chain", id="string"),
        pytest.param(42, id="integer"),
        pytest.param({}, id="dictionary"),
        pytest.param([None], id="none-entry"),
        pytest.param([{}], id="empty-entry"),
    ],
)
def test_verify_malformed_containers_never_raise(entries):
    assert_invalid(entries)


@pytest.mark.parametrize("missing_key", sorted(ENTRY_KEYS))
def test_verify_rejects_each_missing_entry_field(missing_key):
    chain = build_chain()
    del chain[1][missing_key]

    assert_invalid(chain)


@pytest.mark.parametrize(
    "bad_index",
    [pytest.param(True, id="bool"), -1, pytest.param("0", id="string")],
)
def test_verify_rejects_bad_index_types_and_values(bad_index):
    chain = build_chain()
    chain[1]["index"] = bad_index

    assert_invalid(chain)


@pytest.mark.parametrize(
    "bad_timestamp",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="whitespace"),
        pytest.param(5, id="non-string"),
    ],
)
def test_verify_rejects_bad_timestamps(bad_timestamp):
    chain = build_chain()
    chain[1]["timestamp_utc"] = bad_timestamp

    assert_invalid(chain)


@pytest.mark.parametrize(
    "hash_field", ["previous_hash", "prev_hash", "entry_hash", "hash"]
)
@pytest.mark.parametrize(
    "bad_hash",
    [
        pytest.param("abc", id="wrong-length"),
        pytest.param("A" * 64, id="uppercase"),
        pytest.param("g" * 64, id="non-hex"),
        pytest.param(123, id="integer"),
        pytest.param(None, id="none"),
    ],
)
def test_verify_rejects_bad_hash_formats(hash_field, bad_hash):
    chain = build_chain()
    chain[1][hash_field] = bad_hash

    assert_invalid(chain)


@pytest.mark.parametrize(
    "bad_payload",
    [
        pytest.param({1, 2}, id="set"),
        pytest.param(b"bytes", id="bytes"),
        pytest.param((1, 2), id="tuple"),
        pytest.param(float("nan"), id="nan"),
        pytest.param(float("inf"), id="positive-infinity"),
        pytest.param(float("-inf"), id="negative-infinity"),
        pytest.param({1: "one"}, id="non-string-key"),
        pytest.param({"nested": [{2: "two"}]}, id="nested-non-string-key"),
    ],
)
def test_verify_rejects_non_json_payloads_without_raising(bad_payload):
    chain = build_chain()
    chain[1]["payload"] = bad_payload

    assert_invalid(chain)


@pytest.mark.parametrize(
    "entries",
    [pytest.param(None, id="none"), pytest.param((), id="tuple"), pytest.param({}, id="dict")],
)
def test_append_requires_entries_to_be_a_list(entries):
    with pytest.raises(TypeError):
        append_hash_chain(entries, {"valid": True}, timestamp_utc=TIMESTAMP_0)


@pytest.mark.parametrize(
    "timestamp_utc",
    [pytest.param(None, id="none"), 5, pytest.param(b"2026-01-01", id="bytes")],
)
def test_append_requires_a_string_timestamp(timestamp_utc):
    with pytest.raises(TypeError):
        append_hash_chain([], {"valid": True}, timestamp_utc=timestamp_utc)


@pytest.mark.parametrize("timestamp_utc", ["", " ", "\t\n"])
def test_append_rejects_empty_or_whitespace_timestamps(timestamp_utc):
    with pytest.raises(ValueError):
        append_hash_chain([], {"valid": True}, timestamp_utc=timestamp_utc)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(float("nan"), id="nan"),
        pytest.param(float("inf"), id="positive-infinity"),
        pytest.param(float("-inf"), id="negative-infinity"),
        pytest.param({1, 2}, id="set"),
        pytest.param(b"bytes", id="bytes"),
        pytest.param((1, 2), id="tuple"),
        pytest.param({1: "one"}, id="non-string-key"),
        pytest.param({"nested": [float("nan")]}, id="nested-nan"),
        pytest.param({"nested": [{2: "two"}]}, id="nested-non-string-key"),
    ],
)
def test_append_rejects_non_json_payloads(payload):
    with pytest.raises(ValueError):
        append_hash_chain([], payload, timestamp_utc=TIMESTAMP_0)


def test_append_rejects_cyclic_payload():
    payload = {"nested": []}
    payload["nested"].append(payload)

    with pytest.raises(ValueError):
        append_hash_chain([], payload, timestamp_utc=TIMESTAMP_0)


def test_append_timestamp_is_keyword_only():
    with pytest.raises(TypeError):
        append_hash_chain([], {"valid": True}, TIMESTAMP_0)


def test_append_rejects_a_tampered_existing_chain():
    chain = build_chain()
    chain[1]["payload"]["event"] = "tampered"
    before = copy.deepcopy(chain)

    with pytest.raises(ValueError):
        append_hash_chain(chain, {"event": "new"}, timestamp_utc=TIMESTAMP_2)
    assert chain == before


@pytest.mark.parametrize(
    "entries",
    [pytest.param([None], id="none-entry"), pytest.param([{}], id="empty-entry")],
)
def test_append_rejects_invalid_nonempty_existing_entries(entries):
    with pytest.raises(ValueError):
        append_hash_chain(entries, {"event": "new"}, timestamp_utc=TIMESTAMP_0)


def test_verify_does_not_mutate_valid_or_invalid_input():
    valid_chain = build_chain()
    valid_before = copy.deepcopy(valid_chain)
    assert_valid(valid_chain)
    assert valid_chain == valid_before

    invalid_chain = build_chain()
    invalid_chain[1]["payload"]["details"]["ids"].append(99)
    invalid_before = copy.deepcopy(invalid_chain)
    assert_invalid(invalid_chain)
    assert invalid_chain == invalid_before


def test_valid_prefixes_verify_while_middle_deletion_fails():
    """No external head anchor exists, so every valid prefix is self-contained."""
    chain = build_chain()

    for end in range(len(chain) + 1):
        prefix = copy.deepcopy(chain[:end])
        assert_valid(prefix)

    middle_deleted = copy.deepcopy(chain)
    del middle_deleted[1]
    assert_invalid(middle_deleted)
