import base64
import copy
import hashlib
import inspect
import json
import zlib

import pytest

from subnet_contracts.snapshot_bundle import (
    BUNDLE_SCHEMA_VERSION,
    pack_snapshot_bundle,
    unpack_snapshot_bundle,
)

SCHEMA_VERSION = "subnet.snapshot-bundle.v1"
BUNDLE_ID = "bundle-2026-01-01"
CREATED_AT = "2026-01-01T00:00:00Z"


def _canonical_bytes(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _digest(value):
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _payload_for_raw(raw):
    return base64.b64encode(zlib.compress(raw)).decode("ascii")


def _payload_for_compressed(compressed):
    return base64.b64encode(compressed).decode("ascii")


def _compress_with_wbits(raw, wbits):
    compressor = zlib.compressobj(
        level=zlib.Z_DEFAULT_COMPRESSION,
        method=zlib.DEFLATED,
        wbits=wbits,
    )
    return compressor.compress(raw) + compressor.flush()


def _entry(index, digest):
    return {"index": index, "sha256": digest}


def _bundle_for(snapshots, *, bundle_id=BUNDLE_ID, created_at=CREATED_AT):
    """Build a bundle independently from the documented format."""
    return {
        "schema_version": SCHEMA_VERSION,
        "bundle_id": bundle_id,
        "created_at": created_at,
        "manifest": [
            _entry(index, _digest(snapshot)) for index, snapshot in enumerate(snapshots)
        ],
        "payload": _payload_for_raw(_canonical_bytes(snapshots)),
    }


def _forge_bundle(payload, manifest):
    return {
        "schema_version": SCHEMA_VERSION,
        "bundle_id": BUNDLE_ID,
        "created_at": CREATED_AT,
        "manifest": manifest,
        "payload": payload,
    }


def _sample_snapshots():
    return [
        {
            "netuid": 21,
            "name": "alpha",
            "active": True,
            "ratio": 0.125,
            "nothing": None,
            "tags": ["inference", "café"],
            "nested": {"z": [1, 2, {"deep": "雪"}]},
        },
        {
            "netuid": 7,
            "name": "βeta",
            "active": False,
            "ratio": -0.0,
            "nothing": None,
            "tags": [],
            "nested": {},
        },
    ]


# --- constants and pack shape -------------------------------------------


def test_schema_version_constant_is_exact():
    assert BUNDLE_SCHEMA_VERSION == SCHEMA_VERSION


def test_pack_matches_independently_constructed_bundle():
    snapshots = _sample_snapshots()
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    assert bundle == _bundle_for(snapshots)


def test_pack_has_exact_top_level_keys_in_deterministic_order():
    bundle = pack_snapshot_bundle(
        _sample_snapshots(), bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    assert list(bundle) == [
        "schema_version",
        "bundle_id",
        "created_at",
        "manifest",
        "payload",
    ]
    assert set(bundle) == {
        "schema_version",
        "bundle_id",
        "created_at",
        "manifest",
        "payload",
    }
    assert bundle["schema_version"] == SCHEMA_VERSION
    assert bundle["bundle_id"] == BUNDLE_ID
    assert bundle["created_at"] == CREATED_AT


def test_manifest_entries_have_exact_keys_and_sequential_indexes():
    snapshots = _sample_snapshots()
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    assert len(bundle["manifest"]) == len(snapshots)
    for index, entry in enumerate(bundle["manifest"]):
        assert list(entry) == ["index", "sha256"]
        assert type(entry["index"]) is int
        assert entry["index"] == index
        assert type(entry["sha256"]) is str
        assert len(entry["sha256"]) == 64
        assert entry["sha256"] == entry["sha256"].lower()
        int(entry["sha256"], 16)


def test_pack_payload_matches_independent_canonical_json_and_zlib():
    snapshots = _sample_snapshots()
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    raw = _canonical_bytes(snapshots)
    expected_payload = base64.b64encode(zlib.compress(raw)).decode("ascii")

    assert bundle["payload"] == expected_payload
    assert isinstance(bundle["payload"], str)
    assert bundle["payload"].isascii()
    assert base64.b64decode(bundle["payload"], validate=True) == zlib.compress(raw)
    assert zlib.decompress(base64.b64decode(bundle["payload"], validate=True)) == raw


def test_manifest_digests_are_independent_per_snapshot_sha256():
    snapshots = _sample_snapshots()
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    assert [entry["sha256"] for entry in bundle["manifest"]] == [
        hashlib.sha256(_canonical_bytes(snapshot)).hexdigest()
        for snapshot in snapshots
    ]


def test_empty_snapshot_list_is_valid_and_has_empty_manifest():
    bundle = pack_snapshot_bundle([], bundle_id=BUNDLE_ID, created_at=CREATED_AT)
    assert bundle == _bundle_for([])
    assert bundle["manifest"] == []
    assert bundle["payload"] == _payload_for_raw(b"[]")
    assert unpack_snapshot_bundle(bundle) == []


def test_unpack_accepts_independently_constructed_bundle():
    snapshots = _sample_snapshots()
    assert unpack_snapshot_bundle(_bundle_for(snapshots)) == snapshots
    assert unpack_snapshot_bundle(_bundle_for([])) == []


# --- valid values, round trips, and determinism --------------------------


@pytest.mark.parametrize(
    "snapshot",
    [
        {},
        {"none": None, "true": True, "false": False, "int": -7, "float": 1.25},
        {"empty_list": [], "empty_object": {}, "nested": [[{"deep": [1, 2]}]]},
        {"unicode": "café 雪 🛰️", "键": ["值", "line\nbreak", "\u0000"]},
        {"large": 2**80, "negative_zero": -0.0, "exponent": 1e308},
    ],
)
def test_pack_unpack_round_trip_json_values(snapshot):
    snapshots = [snapshot]
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    assert unpack_snapshot_bundle(bundle) == snapshots


def test_pack_preserves_snapshot_order_and_duplicates():
    first = {"id": "same", "nested": {"values": [1, 2]}}
    second = {"id": "other"}
    snapshots = [first, second, copy.deepcopy(first), copy.deepcopy(first)]
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )

    assert [entry["sha256"] for entry in bundle["manifest"]] == [
        _digest(snapshot) for snapshot in snapshots
    ]
    restored = unpack_snapshot_bundle(bundle)
    assert restored == snapshots
    assert restored[0] == restored[2] == restored[3]


def test_pack_is_deterministic_and_independent_of_input_key_order():
    first = {
        "z": 1,
        "a": {"z": [1, {"b": 2, "a": 3}], "a": "雪"},
        "list": [{"y": 1, "x": 2}, {"d": 4, "c": 5}],
    }
    second = {
        "list": [{"x": 2, "y": 1}, {"c": 5, "d": 4}],
        "a": {"a": "雪", "z": [1, {"a": 3, "b": 2}]},
        "z": 1,
    }
    assert first == second

    bundle_one = pack_snapshot_bundle(
        [first], bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    bundle_two = pack_snapshot_bundle(
        [second], bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )

    assert bundle_one == bundle_two
    assert json.dumps(bundle_one) == json.dumps(bundle_two)
    assert list(bundle_one) == [
        "schema_version",
        "bundle_id",
        "created_at",
        "manifest",
        "payload",
    ]
    assert [list(entry) for entry in bundle_one["manifest"]] == [["index", "sha256"]]
    assert (
        pack_snapshot_bundle([first], bundle_id=BUNDLE_ID, created_at=CREATED_AT)
        == bundle_one
    )


def test_metadata_round_trips_verbatim():
    snapshots = _sample_snapshots()
    bundle_id = "  bundle-ü  "
    created_at = "  2026-01-01T00:00:00Z  "
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=bundle_id, created_at=created_at
    )
    assert bundle["bundle_id"] == bundle_id
    assert bundle["created_at"] == created_at
    assert unpack_snapshot_bundle(json.loads(json.dumps(bundle))) == snapshots


def test_bundle_is_json_serializable_and_unpacks_after_round_trip():
    snapshots = _sample_snapshots()
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    restored = json.loads(json.dumps(bundle))
    assert restored == bundle
    assert unpack_snapshot_bundle(restored) == snapshots


def test_pack_does_not_mutate_or_alias_snapshots():
    snapshots = _sample_snapshots()
    original = copy.deepcopy(snapshots)
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    assert snapshots == original

    bundle["manifest"][0]["sha256"] = "0" * 64
    bundle["manifest"][0]["index"] = 99
    bundle["manifest"].append(_entry(2, "1" * 64))
    assert snapshots == original

    second_bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    expected_payload = second_bundle["payload"]
    expected_manifest = copy.deepcopy(second_bundle["manifest"])
    snapshots[0]["nested"]["z"].append("mutation")
    snapshots.append({"new": True})
    assert second_bundle["payload"] == expected_payload
    assert second_bundle["manifest"] == expected_manifest


def test_unpack_does_not_mutate_bundle_and_returns_fresh_dicts():
    snapshots = _sample_snapshots()
    bundle = pack_snapshot_bundle(
        snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
    )
    bundle_before = copy.deepcopy(bundle)

    first = unpack_snapshot_bundle(bundle)
    second = unpack_snapshot_bundle(bundle)

    assert bundle == bundle_before
    assert first == second == snapshots
    assert first is not second
    for first_snapshot, second_snapshot in zip(first, second):
        assert first_snapshot is not second_snapshot
        for key in first_snapshot:
            if isinstance(first_snapshot[key], dict):
                assert first_snapshot[key] is not second_snapshot[key]

    first[0]["nested"]["z"].append("mutation")
    first[0]["tags"].append("mutation")
    first.append({"new": True})
    assert second == snapshots
    assert bundle == bundle_before


def test_failed_unpack_does_not_mutate_bundle():
    bundle = _bundle_for(_sample_snapshots())
    bundle["manifest"][0]["sha256"] = "0" * 64
    bundle_before = copy.deepcopy(bundle)
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)
    assert bundle == bundle_before


def test_pack_metadata_arguments_are_keyword_only():
    parameters = inspect.signature(pack_snapshot_bundle).parameters
    assert parameters["bundle_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["created_at"].kind is inspect.Parameter.KEYWORD_ONLY
    with pytest.raises(TypeError):
        pack_snapshot_bundle([], BUNDLE_ID, CREATED_AT)
    with pytest.raises(TypeError):
        pack_snapshot_bundle([], BUNDLE_ID, created_at=CREATED_AT)


# --- invalid pack inputs -------------------------------------------------


@pytest.mark.parametrize(
    "snapshots",
    [
        None,
        (),
        {},
        set(),
        "[]",
        b"[]",
        bytearray(b"[]"),
        42,
        1.5,
        True,
        iter([{"a": 1}]),
        [None],
        [[]],
        [()],
        ["snapshot"],
        [1],
        [b"{}"],
        [bytearray(b"{}")],
    ],
)
def test_pack_rejects_non_list_containers_and_non_dict_snapshots(snapshots):
    with pytest.raises(TypeError):
        pack_snapshot_bundle(
            snapshots, bundle_id=BUNDLE_ID, created_at=CREATED_AT
        )


@pytest.mark.parametrize("field", ["bundle_id", "created_at"])
@pytest.mark.parametrize(
    "value",
    [None, 1, 1.5, True, b"bundle", bytearray(b"bundle"), [], {}, (), set()],
)
def test_pack_rejects_non_string_metadata(field, value):
    metadata = {"bundle_id": BUNDLE_ID, "created_at": CREATED_AT}
    metadata[field] = value
    with pytest.raises(TypeError):
        pack_snapshot_bundle([], **metadata)


@pytest.mark.parametrize("field", ["bundle_id", "created_at"])
@pytest.mark.parametrize("value", ["", " ", "   ", "\t", "\n", "\r\n\t "])
def test_pack_rejects_blank_metadata(field, value):
    metadata = {"bundle_id": BUNDLE_ID, "created_at": CREATED_AT}
    metadata[field] = value
    with pytest.raises(ValueError):
        pack_snapshot_bundle([], **metadata)


@pytest.mark.parametrize(
    "bad",
    [
        (1, 2),
        [1, (2, 3)],
        b"bytes",
        bytearray(b"bytes"),
        {1, 2},
        frozenset({1, 2}),
        {1: "integer key"},
        {"1": "string", 1: "integer"},
        {None: "null key"},
        {("a",): "tuple key"},
        {b"key": "bytes key"},
        {True: "bool key"},
        1 + 2j,
        object(),
        range(3),
        Ellipsis,
    ],
)
def test_pack_rejects_non_json_values_and_non_string_keys(bad):
    with pytest.raises(ValueError):
        pack_snapshot_bundle(
            [{"nested": [bad]}], bundle_id=BUNDLE_ID, created_at=CREATED_AT
        )


def test_pack_rejects_non_string_key_at_snapshot_root():
    with pytest.raises(ValueError):
        pack_snapshot_bundle(
            [{1: "value"}], bundle_id=BUNDLE_ID, created_at=CREATED_AT
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_pack_rejects_non_finite_floats_anywhere(value):
    for snapshot in ({"value": value}, {"outer": [1, {"value": value}]}):
        with pytest.raises(ValueError):
            pack_snapshot_bundle(
                [snapshot], bundle_id=BUNDLE_ID, created_at=CREATED_AT
            )


def test_pack_rejects_self_referential_dict():
    snapshot = {}
    snapshot["self"] = snapshot
    with pytest.raises(ValueError):
        pack_snapshot_bundle(
            [snapshot], bundle_id=BUNDLE_ID, created_at=CREATED_AT
        )


def test_pack_rejects_self_referential_list():
    loop = []
    loop.append(loop)
    with pytest.raises(ValueError):
        pack_snapshot_bundle(
            [{"loop": loop}], bundle_id=BUNDLE_ID, created_at=CREATED_AT
        )


def test_pack_rejects_indirect_cycle():
    first = {}
    second = {"first": first}
    first["second"] = second
    with pytest.raises(ValueError):
        pack_snapshot_bundle(
            [first], bundle_id=BUNDLE_ID, created_at=CREATED_AT
        )


# --- malformed bundle top level, schema, metadata ------------------------


@pytest.mark.parametrize(
    "bundle", [None, [], (), set(), "bundle", b"{}", 0, 1.5, True]
)
def test_unpack_rejects_non_object_bundle(bundle):
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "field", ["schema_version", "bundle_id", "created_at", "manifest", "payload"]
)
def test_unpack_rejects_missing_top_level_field(field):
    bundle = _bundle_for(_sample_snapshots())
    del bundle[field]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("key,value", [("extra", 1), ("", None), (1, "numeric")])
def test_unpack_rejects_extra_top_level_field(key, value):
    bundle = _bundle_for(_sample_snapshots())
    bundle[key] = value
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "schema",
    [
        "",
        "subnet.snapshot-bundle.v2",
        "subnet.snapshot-bundle.v1 ",
        " subnet.snapshot-bundle.v1",
        "SUBNET.SNAPSHOT-BUNDLE.V1",
        "subnet.snapshot-bundle.v1\n",
        None,
        1,
        1.0,
        True,
        b"subnet.snapshot-bundle.v1",
        ["subnet.snapshot-bundle.v1"],
        {"version": 1},
    ],
)
def test_unpack_rejects_wrong_schema(schema):
    bundle = _bundle_for(_sample_snapshots())
    bundle["schema_version"] = schema
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("field", ["bundle_id", "created_at"])
@pytest.mark.parametrize(
    "value",
    ["", " ", "   ", "\t\n", None, 1, 1.5, True, b"bundle", [], {}],
)
def test_unpack_rejects_blank_or_non_string_metadata(field, value):
    bundle = _bundle_for(_sample_snapshots())
    bundle[field] = value
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


# --- malformed manifest --------------------------------------------------


@pytest.mark.parametrize(
    "manifest", [None, {}, (), set(), "manifest", b"[]", 1, 1.5, True]
)
def test_unpack_rejects_non_list_manifest(manifest):
    bundle = _bundle_for(_sample_snapshots())
    bundle["manifest"] = manifest
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "entry", [None, [], (), set(), "entry", b"{}", 1, 1.5, True]
)
def test_unpack_rejects_non_object_manifest_entry(entry):
    bundle = _bundle_for([{"a": 1}])
    bundle["manifest"] = [entry]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("field", ["index", "sha256"])
def test_unpack_rejects_missing_manifest_entry_field(field):
    bundle = _bundle_for([{"a": 1}])
    del bundle["manifest"][0][field]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("key,value", [("extra", 0), ("", None), (1, "numeric")])
def test_unpack_rejects_extra_manifest_entry_field(key, value):
    bundle = _bundle_for([{"a": 1}])
    bundle["manifest"][0][key] = value
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "indexes",
    [
        [1, 2],
        [0, 2],
        [1, 0],
        [0, 0],
        [-1, 1],
        [0, -1],
        ["0", 1],
        [0, "1"],
        [True, 1],
        [0, True],
        [0.0, 1.0],
        [None, 1],
        [0, None],
        [0, 2**63],
    ],
)
def test_unpack_rejects_invalid_manifest_indexes(indexes):
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    for entry, index in zip(bundle["manifest"], indexes):
        entry["index"] = index
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "digest",
    [
        "",
        "0" * 63,
        "0" * 64,
        "0" * 65,
        "g" * 64,
        "A" * 64,
        "0x" + "0" * 62,
        " " + "0" * 63,
        "0" * 63 + "\n",
        None,
        1,
        1.0,
        True,
        b"0" * 64,
        bytearray(b"0" * 64),
        ["0" * 64],
        {"digest": "0" * 64},
    ],
)
def test_unpack_rejects_malformed_or_wrong_digests(digest):
    bundle = _bundle_for([{"a": 1}])
    bundle["manifest"][0]["sha256"] = digest
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_uppercase_form_of_correct_digest():
    bundle = _bundle_for([{"a": 1}])
    correct = bundle["manifest"][0]["sha256"]
    assert any("a" <= char <= "f" for char in correct)
    bundle["manifest"][0]["sha256"] = correct.upper()
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_digest_of_a_different_snapshot():
    bundle = _bundle_for([{"a": 1}])
    bundle["manifest"][0]["sha256"] = _digest({"a": 2})
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_swapped_manifest_entries():
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    bundle["manifest"][0], bundle["manifest"][1] = (
        bundle["manifest"][1],
        bundle["manifest"][0],
    )
    assert [entry["index"] for entry in bundle["manifest"]] == [1, 0]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_swapped_digests_with_sequential_indexes():
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    first, second = bundle["manifest"]
    bundle["manifest"] = [
        _entry(0, second["sha256"]),
        _entry(1, first["sha256"]),
    ]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_manifest_with_too_few_entries():
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    bundle["manifest"].pop()
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_manifest_with_too_many_entries():
    bundle = _bundle_for([{"a": 1}])
    bundle["manifest"].append(_entry(1, _digest({"b": 2})))
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_nonempty_manifest_for_empty_payload():
    bundle = _bundle_for([])
    bundle["manifest"] = [_entry(0, _digest({}))]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


# --- malformed payload encoding and compression -------------------------


@pytest.mark.parametrize(
    "payload", [None, b"", bytearray(b""), 1, 1.5, True, [], {}, ()]
)
def test_unpack_rejects_non_string_payload(payload):
    bundle = _bundle_for(_sample_snapshots())
    bundle["payload"] = payload
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "!",
        "!!!!",
        "abcde",
        "AA=A",
        "====",
        "A",
        "Zm9v",
        "Zm9v\n",
        "Zm9v\r\n",
        " Zm9v",
        "Zm9v ",
        "Zm9v\t",
        "Zm9v$",
        "é",
        "🛰️",
        "not base64!",
    ],
)
def test_unpack_rejects_invalid_base64_payload(payload):
    bundle = _bundle_for(_sample_snapshots())
    bundle["payload"] = payload
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("whitespace", ["\n", "\r\n", " ", "\t"])
def test_unpack_rejects_whitespace_inside_valid_base64_payload(whitespace):
    bundle = _bundle_for(_sample_snapshots())
    payload = bundle["payload"]
    middle = len(payload) // 2
    bundle["payload"] = payload[:middle] + whitespace + payload[middle:]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("compressed", [b"", b"not zlib", b"\x78\x9c", b"\x00" * 10])
def test_unpack_rejects_payload_that_is_not_a_zlib_stream(compressed):
    bundle = _forge_bundle(_payload_for_compressed(compressed), [])
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("wbits", [-zlib.MAX_WBITS, zlib.MAX_WBITS | 16])
def test_unpack_rejects_raw_deflate_and_gzip_streams(wbits):
    compressed = _compress_with_wbits(_canonical_bytes([]), wbits)
    bundle = _forge_bundle(_payload_for_compressed(compressed), [])
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("cut", [1, 2, 5, 10])
def test_unpack_rejects_truncated_zlib_stream(cut):
    snapshots = _sample_snapshots()
    compressed = zlib.compress(_canonical_bytes(snapshots))
    assert len(compressed) > cut
    bundle = _bundle_for(snapshots)
    bundle["payload"] = _payload_for_compressed(compressed[:-cut])
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "trailer", [b"x", b"\x00", b"junk", zlib.compress(b"[]")]
)
def test_unpack_rejects_trailing_bytes_after_zlib_stream(trailer):
    snapshots = _sample_snapshots()
    compressed = zlib.compress(_canonical_bytes(snapshots))
    bundle = _bundle_for(snapshots)
    bundle["payload"] = _payload_for_compressed(compressed + trailer)
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


# --- malformed JSON, roots, items, counts, canonical form ----------------


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b" ",
        b"not json",
        b"{",
        b"[",
        b"[] trailing",
        b'{"a":1}{"b":2}',
        b"[]\n[]",
        b"\xff\xfe\x00\x00",
        b"\x80\x81",
    ],
)
def test_unpack_rejects_invalid_json_bytes(raw):
    bundle = _forge_bundle(_payload_for_raw(raw), [])
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "root",
    [
        {},
        {"0": {"a": 1}},
        "[]",
        "snapshot",
        0,
        1.5,
        True,
        None,
    ],
)
def test_unpack_rejects_non_list_json_root(root):
    bundle = _forge_bundle(
        _payload_for_raw(_canonical_bytes(root)),
        [_entry(0, _digest(root))],
    )
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "items",
    [
        [1],
        [1.5],
        [True],
        [None],
        ["x"],
        [[]],
        [[{"a": 1}]],
        [{"a": 1}, 2],
        [{}, "x"],
    ],
)
def test_unpack_rejects_non_dict_items_in_root_list(items):
    manifest = [
        _entry(index, _digest(item)) for index, item in enumerate(items)
    ]
    bundle = _forge_bundle(_payload_for_raw(_canonical_bytes(items)), manifest)
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_payload_with_more_snapshots_than_manifest():
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    bundle["manifest"] = bundle["manifest"][:1]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_payload_with_fewer_snapshots_than_manifest():
    bundle = _bundle_for([{"a": 1}])
    bundle["manifest"].append(_entry(1, _digest({"b": 2})))
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_noncanonical_key_order_and_whitespace():
    snapshots = [{"b": 1, "a": 2, "nested": {"z": [1, 2], "a": "é"}}]
    canonical = _canonical_bytes(snapshots)
    variants = [
        json.dumps(snapshots).encode("ascii"),
        json.dumps(snapshots, sort_keys=True).encode("ascii"),
        json.dumps(snapshots, sort_keys=False, separators=(",", ":")).encode(
            "ascii"
        ),
        json.dumps(snapshots, sort_keys=True, separators=(", ", ":")).encode(
            "ascii"
        ),
        json.dumps(
            snapshots, sort_keys=True, separators=(",", ": "), ensure_ascii=True
        ).encode("ascii"),
    ]
    for raw in variants:
        assert raw != canonical
        bundle = _bundle_for(snapshots)
        bundle["payload"] = _payload_for_raw(raw)
        with pytest.raises(ValueError):
            unpack_snapshot_bundle(bundle)


def test_unpack_rejects_noncanonical_unicode_encodings():
    snapshots = [{"name": "café 雪 🛰️"}]
    canonical = _canonical_bytes(snapshots)
    variants = [
        json.dumps(
            snapshots, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8"),
        json.dumps(
            snapshots, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-16"),
        b"\xef\xbb\xbf" + canonical,
    ]
    for raw in variants:
        assert raw != canonical
        bundle = _bundle_for(snapshots)
        bundle["payload"] = _payload_for_raw(raw)
        with pytest.raises(ValueError):
            unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize("suffix", [b"\n", b" ", b"\t\r\n", b"\x00"])
def test_unpack_rejects_trailing_bytes_in_decompressed_json(suffix):
    snapshots = _sample_snapshots()
    canonical = _canonical_bytes(snapshots)
    bundle = _bundle_for(snapshots)
    bundle["payload"] = _payload_for_raw(canonical + suffix)
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_json_spellings_that_parse_to_same_value():
    cases = [
        (b'[{"a":1,"a":2}]', {"a": 2}),
        (b'[{"a":"\\u00E9"}]', {"a": "é"}),
        (b'[{"url":"a\\/b"}]', {"url": "a/b"}),
    ]
    for raw, parsed in cases:
        bundle = _forge_bundle(
            _payload_for_raw(raw), [_entry(0, _digest(parsed))]
        )
        with pytest.raises(ValueError):
            unpack_snapshot_bundle(bundle)


@pytest.mark.parametrize(
    "raw",
    [
        b'[{"value":NaN}]',
        b'[{"value":Infinity}]',
        b'[{"value":-Infinity}]',
        b'[{"value":1e999}]',
        b'[{"value":-1e999}]',
        b'[{"nested":[NaN]}]',
    ],
)
def test_unpack_rejects_nonfinite_json_numbers(raw):
    bundle = _forge_bundle(_payload_for_raw(raw), [_entry(0, "0" * 64)])
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


# --- cryptographic binding between manifest and payload -----------------


def test_unpack_rejects_tampered_payload_content():
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    tampered = [{"a": 1}, {"b": 3}]
    bundle["payload"] = _payload_for_raw(_canonical_bytes(tampered))
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_reordered_payload_snapshots():
    snapshots = [{"a": 1}, {"b": 2}]
    bundle = _bundle_for(snapshots)
    reordered = [snapshots[1], snapshots[0]]
    bundle["payload"] = _payload_for_raw(_canonical_bytes(reordered))
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_payload_replaced_by_another_valid_payload():
    bundle = _bundle_for([{"a": 1}, {"b": 2}])
    other = _bundle_for([{"x": "different"}, {"y": "content"}])
    bundle["payload"] = other["payload"]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)


def test_unpack_rejects_manifest_digest_tampering():
    snapshots = [{"a": 1}, {"b": 2}]
    bundle = _bundle_for(snapshots)
    bundle["manifest"][1]["sha256"] = bundle["manifest"][0]["sha256"]
    with pytest.raises(ValueError):
        unpack_snapshot_bundle(bundle)