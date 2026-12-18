"""Deterministic tests for the sunlight snapshot store contract.

All fixtures are synthetic public-record observations.  Expected content
digests are computed independently with :mod:`hashlib`; no test depends on
the wall clock, network access, or implementation-provided hash values.
"""

from array import array
from dataclasses import FrozenInstanceError, fields, is_dataclass
from types import MappingProxyType
from typing import get_type_hints
import hashlib
import importlib
import inspect

import pytest

from subnet_contracts.sunlight.snapshot_store import (
    SnapshotRecord,
    SnapshotStore,
    verify_snapshot_integrity,
)


JURISDICTION_A = "jurisdiction-a"
JURISDICTION_B = "jurisdiction-b"

URL_A = "https://records.example.gov/daily?edition=1"
URL_B = "https://records.example.gov/daily?edition=2"
URL_C = "https://records.example.gov/notices?office=clerk#attachments"

T0 = "2026-01-01T00:00:00Z"
T1 = "2026-01-01T01:00:00Z"
T2 = "2026-01-01T02:00:00Z"
T3 = "2026-01-01T03:00:00Z"
T4 = "2026-01-01T04:00:00Z"

RAW_ONE = b'{"agenda_items": 3, "attachments": 2}\n'
RAW_TWO = b'{"agenda_items": 4, "attachments": 1}\n'
RAW_BINARY = b"\x00\x01\x02\xff\xfe\x80binary-record\x00"

COMPARE_BOOLEAN_KEYS = {
    "captured_bytes_changed",
    "content_changed",
    "source_url_changed",
    "url_changed",
    "fetch_status_changed",
    "observation_window_changed",
    "retrieved_at_changed",
}
COMPARE_KEYS = COMPARE_BOOLEAN_KEYS | {
    "fetch_status_before",
    "fetch_status_after",
}


def _digest(raw):
    """Return the independent expected SHA-256 for bytes-like test data."""
    return hashlib.sha256(bytes(raw)).hexdigest()


def _record_kwargs(raw=RAW_ONE, **overrides):
    kwargs = {
        "raw_bytes": raw,
        "sha256": _digest(raw),
        "source_url": URL_A,
        "jurisdiction_id": JURISDICTION_A,
        "retrieved_at": T2,
        "observation_window": (T0, T1),
        "fetch_status": "complete",
    }
    kwargs.update(overrides)
    return kwargs


def _make_record(raw=RAW_ONE, **overrides):
    return SnapshotRecord(**_record_kwargs(raw, **overrides))


def _compare(store, before, after):
    """Call the required SnapshotStore.compare instance API directly."""
    assert callable(store.compare)
    return store.compare(before, after)


def _build_lookup_store():
    store = SnapshotStore()
    first = store.add(
        RAW_ONE,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T3,
        observation_window=(T0, T3),
        fetch_status="complete",
    )
    second = store.add(
        RAW_TWO,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T1,
        observation_window=(T0, T1),
        fetch_status="partial",
    )
    third = store.add(
        RAW_BINARY,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T4,
        observation_window=(T2, T4),
        fetch_status="complete",
    )
    fourth = store.add(
        RAW_BINARY,
        source_url=URL_C,
        jurisdiction_id=JURISDICTION_B,
        retrieved_at=T2,
        observation_window=(T1, T2),
        fetch_status="failed",
    )
    return store, (first, second, third, fourth)


# --- module and record shape --------------------------------------------


def test_module_all_is_exact_contract_list():
    module = importlib.import_module("subnet_contracts.sunlight.snapshot_store")
    assert module.__all__ == [
        "SnapshotRecord",
        "SnapshotStore",
        "verify_snapshot_integrity",
    ]


def test_snapshot_record_is_frozen_dataclass_with_exact_field_order():
    assert is_dataclass(SnapshotRecord)
    assert SnapshotRecord.__dataclass_params__.frozen is True
    assert [field.name for field in fields(SnapshotRecord)] == [
        "raw_bytes",
        "sha256",
        "source_url",
        "jurisdiction_id",
        "retrieved_at",
        "observation_window",
        "fetch_status",
    ]


def test_snapshot_record_annotations_match_contract():
    hints = get_type_hints(SnapshotRecord)
    assert hints["raw_bytes"] is bytes
    assert hints["sha256"] is str
    assert hints["source_url"] is str
    assert hints["jurisdiction_id"] is str
    assert hints["retrieved_at"] is str
    assert hints["observation_window"] == tuple[str, str]
    assert hints["fetch_status"] is str


@pytest.mark.parametrize(
    "field_name",
    [
        "raw_bytes",
        "sha256",
        "source_url",
        "jurisdiction_id",
        "retrieved_at",
        "observation_window",
        "fetch_status",
    ],
)
def test_snapshot_record_fields_are_immutable(field_name):
    record = _make_record()
    with pytest.raises(FrozenInstanceError):
        setattr(record, field_name, None)


def test_snapshot_record_properties_use_embedded_content():
    record = _make_record()

    assert record.raw_bytes == RAW_ONE
    assert record.sha256 == _digest(RAW_ONE)
    assert record.content_sha256 == hashlib.sha256(RAW_ONE).hexdigest()
    assert record.captured_bytes == RAW_ONE
    assert type(record.captured_bytes) is bytes
    assert record.size_bytes == len(RAW_ONE)
    assert type(record.size_bytes) is int
    assert record.window_start == T0
    assert record.window_end == T1


def test_record_does_not_enforce_hash_binding_but_verifier_does():
    other_digest = _digest(RAW_TWO)
    record = _make_record(raw=RAW_ONE, sha256=other_digest)

    assert record.sha256 == other_digest
    assert record.captured_bytes == RAW_ONE
    assert verify_snapshot_integrity(record) is False


# --- raw bytes -----------------------------------------------------------


def test_bytearray_input_is_copied_to_immutable_bytes():
    source = bytearray(RAW_ONE)
    record = _make_record(raw=source)

    assert type(record.raw_bytes) is bytes
    assert record.raw_bytes == RAW_ONE
    source[:]
    source[0] = 0
    source.extend(b"mutation")
    assert record.raw_bytes == RAW_ONE
    assert record.content_sha256 == _digest(RAW_ONE)


def test_empty_bytes_and_empty_bytearray_are_valid():
    for raw in (b"", bytearray()):
        record = _make_record(raw=raw)
        assert record.raw_bytes == b""
        assert record.size_bytes == 0
        assert record.content_sha256 == hashlib.sha256(b"").hexdigest()
        assert record.sha256 == hashlib.sha256(b"").hexdigest()
        assert verify_snapshot_integrity(record) is True


@pytest.mark.parametrize(
    "raw",
    [
        "text",
        memoryview(b"bytes"),
        None,
        123,
        1.5,
        True,
        [1, 2, 3],
        (1, 2, 3),
        {"bytes": 1},
        {1, 2},
        array("B", [1, 2, 3]),
        object(),
    ],
)
def test_record_rejects_non_bytes_raw_data(raw):
    with pytest.raises(TypeError):
        _make_record(raw=raw)


# --- digest validation ---------------------------------------------------


@pytest.mark.parametrize(
    "digest",
    [
        "",
        "0" * 63,
        "0" * 65,
        "g" * 64,
        "A" * 64,
        "0" * 63 + "\n",
        " " + "0" * 63,
        "0" * 63 + " ",
        "0x" + "0" * 62,
        "0" * 64 + "\x00",
        "é" + "0" * 63,
    ],
)
def test_record_rejects_malformed_digest_strings(digest):
    with pytest.raises(ValueError):
        _make_record(sha256=digest)


@pytest.mark.parametrize(
    "digest",
    [None, 0, 1.5, True, b"0" * 64, bytearray(b"0" * 64), [], {}, object()],
)
def test_record_rejects_non_string_digests(digest):
    with pytest.raises(TypeError):
        _make_record(sha256=digest)


def test_record_accepts_strict_lowercase_digest_without_rebinding():
    digest = "0123456789abcdef" * 4
    record = _make_record(raw=RAW_ONE, sha256=digest)
    assert record.sha256 == digest
    assert verify_snapshot_integrity(record) is False


# --- source URLs ---------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        URL_A,
        "http://records.example.gov/notices",
        "https://records.example.gov",
        "HTTPS://RECORDS.EXAMPLE.GOV:443/daily?edition=1#summary",
        "https://[2001:db8::1]:8443/public?edition=1#table-2",
        "https://records.example.gov/a%20path?x=1&y=2#fragment",
    ],
)
def test_source_url_is_preserved_exactly(url):
    record = _make_record(source_url=url)
    assert record.source_url == url


@pytest.mark.parametrize(
    "url",
    [None, 0, 1.5, True, b"https://records.example.gov", [], {}, object()],
)
def test_source_url_rejects_non_strings(url):
    with pytest.raises(TypeError):
        _make_record(source_url=url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        " ",
        "records.example.gov/daily",
        "//records.example.gov/daily",
        "/daily",
        "ftp://records.example.gov/daily",
        "file:///records/daily",
        "mailto:records@example.gov",
        "https://",
        "https:///daily",
        "https://?edition=1",
        "https://#fragment",
        "https://user@records.example.gov/daily",
        "https://user:pass@records.example.gov/daily",
        "https://records.example.gov:bad/daily",
        "https://records.example.gov:99999/daily",
        "https://records.example.gov:/daily",
        "https://[2001:db8::1/daily",
        "https://[not-ipv6]/daily",
        "https://2001:db8::1/daily",
        " https://records.example.gov/daily",
        "https://records.example.gov/daily ",
        "https://records.example.gov/daily\t",
        "https://records.example.gov/daily\n",
        "https://records.example.gov/a b",
        "https://records.example.gov/a\x00b",
        "https://records.example.gov/a\x7fb",
    ],
)
def test_source_url_rejects_malformed_or_unsafe_urls(url):
    with pytest.raises(ValueError):
        _make_record(source_url=url)


# --- jurisdiction and fetch status --------------------------------------


@pytest.mark.parametrize(
    "jurisdiction",
    [JURISDICTION_A, JURISDICTION_B, "jurisdiction-a/2026", "public records"],
)
def test_jurisdiction_id_is_preserved(jurisdiction):
    assert _make_record(jurisdiction_id=jurisdiction).jurisdiction_id == jurisdiction


@pytest.mark.parametrize(
    "jurisdiction", [None, 0, 1.5, True, b"jurisdiction-a", [], {}, object()]
)
def test_jurisdiction_rejects_non_strings(jurisdiction):
    with pytest.raises(TypeError):
        _make_record(jurisdiction_id=jurisdiction)


@pytest.mark.parametrize(
    "jurisdiction",
    ["", " ", "   ", "\t", "\n", "jurisdiction\x00a", "jurisdiction\na"],
)
def test_jurisdiction_rejects_empty_or_control_characters(jurisdiction):
    with pytest.raises(ValueError):
        _make_record(jurisdiction_id=jurisdiction)


@pytest.mark.parametrize("status", ["complete", "partial", "failed"])
def test_fetch_status_accepts_exact_vocabulary(status):
    assert _make_record(fetch_status=status).fetch_status == status


@pytest.mark.parametrize(
    "status",
    [
        "",
        " ",
        "COMPLETE",
        "Complete",
        " complete",
        "complete ",
        "success",
        "unknown",
        "complete\x00",
    ],
)
def test_fetch_status_rejects_other_strings(status):
    with pytest.raises(ValueError):
        _make_record(fetch_status=status)


@pytest.mark.parametrize("status", [None, 0, 1.5, True, b"complete", [], {}])
def test_fetch_status_rejects_non_strings(status):
    with pytest.raises((TypeError, ValueError)):
        _make_record(fetch_status=status)


# --- timestamps and observation windows ---------------------------------


@pytest.mark.parametrize(
    ("supplied", "expected"),
    [
        ("2026-01-01T00:00:00Z", T0),
        ("2026-01-01T00:00:00z", T0),
        ("2026-01-01T00:00:00+00:00", T0),
        ("2026-01-01T00:00:00+0000", T0),
        ("2026-01-01T00:00:00", T0),
        ("2026-01-01T01:00:00+01:00", T0),
        ("2025-12-31T19:00:00-05:00", T0),
        ("2026-01-01T05:30:00+05:30", T0),
        ("2026-01-01T00:00:00.250000Z", "2026-01-01T00:00:00.250000Z"),
        ("2026-01-01T01:00:00.250000+01:00", "2026-01-01T00:00:00.250000Z"),
    ],
)
def test_retrieved_at_normalizes_to_utc_z(supplied, expected):
    assert _make_record(retrieved_at=supplied).retrieved_at == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        "not-a-time",
        "2026-13-01T00:00:00Z",
        "2026-01-01T25:00:00Z",
        "2026-01-01T00:00:00+25:00",
        "2026-01-01T00:00:00Zjunk",
        "2026-01-01T00:00:00+01:00junk",
    ],
)
def test_retrieved_at_rejects_malformed_strings(value):
    with pytest.raises(ValueError):
        _make_record(retrieved_at=value)


@pytest.mark.parametrize(
    "value", [None, 0, 1.5, True, b"2026-01-01T00:00:00Z", [], {}, object()]
)
def test_retrieved_at_rejects_non_strings(value):
    with pytest.raises(TypeError):
        _make_record(retrieved_at=value)


@pytest.mark.parametrize(
    "window",
    [
        (T0, T1),
        [T0, T1],
        {"start": T0, "end": T1},
        {"window_start": T0, "window_end": T1},
        MappingProxyType({"start": T0, "end": T1}),
        MappingProxyType({"window_start": T0, "window_end": T1}),
    ],
)
def test_observation_window_accepts_pair_and_mapping_forms(window):
    record = _make_record(observation_window=window)
    assert record.observation_window == (T0, T1)
    assert type(record.observation_window) is tuple
    assert record.window_start == T0
    assert record.window_end == T1


def test_observation_window_values_are_normalized_independently():
    record = _make_record(
        observation_window={
            "window_start": "2026-01-01T01:00:00+01:00",
            "window_end": "2026-01-01T01:00:00z",
        }
    )
    assert record.observation_window == (T0, T1)


def test_observation_window_is_copied_from_mutable_list():
    window = [T0, T1]
    record = _make_record(observation_window=window)
    window[0] = T2
    window[1] = T3
    window.append(T4)
    assert record.observation_window == (T0, T1)


def test_observation_window_allows_equal_start_and_end():
    record = _make_record(
        observation_window=("2026-01-01T01:00:00+01:00", T0)
    )
    assert record.observation_window == (T0, T0)


def test_observation_window_compares_instants_not_source_spelling():
    record = _make_record(
        observation_window=("2026-01-01T01:00:00+01:00", T0)
    )
    assert record.window_start == record.window_end == T0

    with pytest.raises(ValueError):
        _make_record(
            observation_window=("2025-12-31T23:30:00-01:00", T0)
        )


@pytest.mark.parametrize(
    "window",
    [
        None,
        T0,
        b"window",
        42,
        1.5,
        True,
        object(),
        (),
        (T0,),
        (T0, T1, T2),
        [T0],
        [T0, T1, T2],
        {T0, T1},
        frozenset({T0, T1}),
        iter((T0, T1)),
        {},
        {"start": T0},
        {"end": T1},
        {"window_start": T0},
        {"window_end": T1},
        {"start": T0, "window_end": T1},
        {"window_start": T0, "end": T1},
        {1: T0, 2: T1},
    ],
)
def test_observation_window_rejects_malformed_containers_or_keys(window):
    with pytest.raises((TypeError, ValueError)):
        _make_record(observation_window=window)


@pytest.mark.parametrize(
    "window",
    [
        (None, T1),
        (T0, None),
        (1, T1),
        (T0, 1),
        (b"time", T1),
        (T0, b"time"),
        ("", T1),
        (T0, ""),
        ("not-a-time", T1),
        (T0, "not-a-time"),
        (T2, T1),
    ],
)
def test_observation_window_rejects_bad_endpoints(window):
    with pytest.raises((TypeError, ValueError)):
        _make_record(observation_window=window)


# --- store construction and add -----------------------------------------


def test_store_constructor_signature_and_empty_default():
    signature = inspect.signature(SnapshotStore)
    assert list(signature.parameters) == ["records"]
    assert signature.parameters["records"].default == ()

    store = SnapshotStore()
    assert len(store) == 0
    assert store.records() == ()
    assert list(store) == []
    assert store.latest() is None
    assert store.latest_complete() is None


def test_store_accepts_list_tuple_and_generator_of_valid_records():
    first = _make_record(raw=RAW_ONE)
    second = _make_record(raw=RAW_TWO)

    for records in ([first, second], (first, second)):
        store = SnapshotStore(records)
        assert store.records() == (first, second)
        assert len(store) == 2

    store = SnapshotStore(record for record in [first, second])
    assert store.records() == (first, second)


def test_store_accepts_records_keyword_and_does_not_mutate_input():
    records = [_make_record(raw=RAW_ONE), _make_record(raw=RAW_TWO)]
    snapshot = list(records)
    store = SnapshotStore(records=records)
    assert store.records() == tuple(snapshot)
    assert records == snapshot


@pytest.mark.parametrize(
    "records",
    [
        None,
        42,
        1.5,
        True,
        "records",
        b"records",
        object(),
        [_make_record(), object()],
        [_make_record(), "record"],
        [_make_record(), None],
        {1: _make_record()},
    ],
)
def test_store_rejects_non_record_initial_inputs(records):
    with pytest.raises(TypeError):
        SnapshotStore(records)


def test_store_rejects_bare_record_as_iterable():
    with pytest.raises(TypeError):
        SnapshotStore(_make_record())


@pytest.mark.parametrize("position", [0, 1])
def test_store_rejects_initial_records_with_bad_integrity(position):
    valid = _make_record(raw=RAW_ONE)
    tampered = _make_record(raw=RAW_TWO, sha256=_digest(RAW_ONE))
    records = [valid, valid]
    records[position] = tampered
    with pytest.raises(ValueError):
        SnapshotStore(records)


def test_store_initial_exact_duplicates_are_idempotent():
    record = _make_record()
    store = SnapshotStore([record, record, _make_record()])
    assert store.records() == (record,)
    assert len(store) == 1


def test_add_signature_has_keyword_only_metadata_and_status_default():
    signature = inspect.signature(SnapshotStore.add)
    assert list(signature.parameters) == [
        "self",
        "raw_bytes",
        "source_url",
        "jurisdiction_id",
        "retrieved_at",
        "observation_window",
        "fetch_status",
    ]
    for name in (
        "source_url",
        "jurisdiction_id",
        "retrieved_at",
        "observation_window",
        "fetch_status",
    ):
        assert signature.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["fetch_status"].default == "complete"


def test_add_computes_digest_and_appends_record():
    store = SnapshotStore()
    record = store.add(
        RAW_ONE,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T2,
        observation_window=(T0, T1),
    )

    assert isinstance(record, SnapshotRecord)
    assert record.raw_bytes == RAW_ONE
    assert record.sha256 == hashlib.sha256(RAW_ONE).hexdigest()
    assert record.content_sha256 == hashlib.sha256(RAW_ONE).hexdigest()
    assert record.source_url == URL_A
    assert record.jurisdiction_id == JURISDICTION_A
    assert record.retrieved_at == T2
    assert record.observation_window == (T0, T1)
    assert record.fetch_status == "complete"
    assert store.records() == (record,)
    assert len(store) == 1
    assert list(store) == [record]


def test_add_copies_bytearray_before_digest_and_storage():
    store = SnapshotStore()
    raw = bytearray(RAW_BINARY)
    record = store.add(
        raw,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_B,
        retrieved_at="2026-01-01T01:00:00+01:00",
        observation_window=["2025-12-31T19:00:00-05:00", T1],
        fetch_status="partial",
    )
    expected = bytes(raw)
    raw[:] = b"caller mutation"

    assert record.raw_bytes == expected
    assert record.sha256 == hashlib.sha256(expected).hexdigest()
    assert record.retrieved_at == T0
    assert record.observation_window == (T0, T1)
    assert store.get_bytes(record.sha256) == expected
    assert verify_snapshot_integrity(record) is True


def test_add_accepts_empty_and_binary_payloads():
    store = SnapshotStore()
    empty = store.add(
        b"",
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T0,
        observation_window=(T0, T0),
    )
    binary = store.add(
        RAW_BINARY,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T1,
        observation_window=(T0, T1),
        fetch_status="failed",
    )
    assert empty.size_bytes == 0
    assert empty.sha256 == hashlib.sha256(b"").hexdigest()
    assert binary.raw_bytes == RAW_BINARY
    assert binary.sha256 == hashlib.sha256(RAW_BINARY).hexdigest()
    assert store.records() == (empty, binary)


@pytest.mark.parametrize(
    "raw",
    [
        "text",
        memoryview(RAW_ONE),
        None,
        123,
        True,
        [1, 2],
        (1, 2),
        array("B", [1, 2]),
        object(),
    ],
)
def test_add_rejects_bad_raw_types_without_appending(raw):
    store = SnapshotStore()
    with pytest.raises(TypeError):
        store.add(
            raw,
            source_url=URL_A,
            jurisdiction_id=JURISDICTION_A,
            retrieved_at=T0,
            observation_window=(T0, T1),
        )
    assert len(store) == 0


@pytest.mark.parametrize(
    ("overrides", "exception"),
    [
        ({"source_url": ""}, ValueError),
        ({"source_url": "ftp://records.example.gov/x"}, ValueError),
        ({"jurisdiction_id": ""}, ValueError),
        ({"jurisdiction_id": "bad\x00id"}, ValueError),
        ({"retrieved_at": "not-a-time"}, ValueError),
        ({"observation_window": (T1, T0)}, ValueError),
        ({"observation_window": (T0,)}, (TypeError, ValueError)),
        ({"fetch_status": "COMPLETE"}, ValueError),
        ({"fetch_status": "unknown"}, ValueError),
    ],
)
def test_add_rejects_invalid_metadata_without_appending(overrides, exception):
    store = SnapshotStore()
    kwargs = {
        "source_url": URL_A,
        "jurisdiction_id": JURISDICTION_A,
        "retrieved_at": T2,
        "observation_window": (T0, T1),
        "fetch_status": "complete",
    }
    kwargs.update(overrides)
    with pytest.raises(exception):
        store.add(RAW_ONE, **kwargs)
    assert len(store) == 0


# --- aliases, duplicates, and append-only ordering -----------------------


@pytest.mark.parametrize("alias", ["put", "store", "add_snapshot"])
def test_store_add_aliases_have_same_behavior(alias):
    store = SnapshotStore()
    method = getattr(store, alias)
    record = method(
        RAW_TWO,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_B,
        retrieved_at=T3,
        observation_window=(T1, T3),
        fetch_status="partial",
    )
    assert record.sha256 == _digest(RAW_TWO)
    assert store.records() == (record,)
    assert len(store) == 1

    duplicate = method(
        RAW_TWO,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_B,
        retrieved_at=T3,
        observation_window={"start": T1, "end": T3},
        fetch_status="partial",
    )
    assert duplicate == record
    assert store.records() == (record,)
    assert len(store) == 1


def test_exact_duplicate_add_is_idempotent_across_input_spellings():
    store = SnapshotStore()
    first = store.add(
        RAW_ONE,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at="2026-01-01T01:00:00+01:00",
        observation_window=[T0, T1],
        fetch_status="complete",
    )
    second = store.add(
        bytearray(RAW_ONE),
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T0,
        observation_window={"window_start": T0, "window_end": T1},
        fetch_status="complete",
    )
    assert second == first
    assert len(store) == 1
    assert store.records() == (first,)


@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": URL_B},
        {"fetch_status": "partial"},
        {"fetch_status": "failed"},
        {"retrieved_at": T3},
        {"observation_window": (T0, T2)},
        {"jurisdiction_id": JURISDICTION_B},
    ],
)
def test_same_digest_with_different_observation_coexists_without_overwrite(overrides):
    store = SnapshotStore()
    baseline_kwargs = {
        "source_url": URL_A,
        "jurisdiction_id": JURISDICTION_A,
        "retrieved_at": T2,
        "observation_window": (T0, T1),
        "fetch_status": "complete",
    }
    first = store.add(RAW_ONE, **baseline_kwargs)
    changed_kwargs = dict(baseline_kwargs)
    changed_kwargs.update(overrides)
    second = store.add(RAW_ONE, **changed_kwargs)

    assert first.sha256 == second.sha256 == _digest(RAW_ONE)
    assert len(store) == 2
    assert store.records() == (first, second)
    assert store.records()[0] == first
    assert store.records()[1] == second

    # Re-adding the original exact observation is still idempotent.
    assert store.add(RAW_ONE, **baseline_kwargs) == first
    assert len(store) == 2


def test_out_of_order_timestamps_are_accepted_and_append_order_is_kept():
    store = SnapshotStore()
    newer = store.add(
        RAW_ONE,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T4,
        observation_window=(T2, T4),
    )
    older = store.add(
        RAW_TWO,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T0,
        observation_window=(T0, T1),
    )
    assert store.records() == (newer, older)
    assert [record.retrieved_at for record in store] == [T4, T0]
    assert store.latest() == older


# --- records filters and history ----------------------------------------


def test_records_returns_append_order_tuple_and_filters_independently():
    store, (first, second, third, fourth) = _build_lookup_store()

    assert type(store.records()) is tuple
    assert store.records() == (first, second, third, fourth)
    assert store.records(jurisdiction_id=JURISDICTION_A) == (first, second, third)
    assert store.records(source_url=URL_A) == (first, second)
    assert store.records(fetch_status="complete") == (first, third)
    assert store.records(fetch_status="partial") == (second,)
    assert store.records(fetch_status="failed") == (fourth,)


def test_records_combines_filters_and_returns_empty_tuple_for_no_match():
    store, (first, second, third, fourth) = _build_lookup_store()

    assert store.records(
        jurisdiction_id=JURISDICTION_A,
        source_url=URL_A,
        fetch_status="complete",
    ) == (first,)
    assert store.records(
        jurisdiction_id=JURISDICTION_A,
        source_url=URL_A,
        fetch_status="failed",
    ) == ()
    assert store.records(jurisdiction_id="jurisdiction-missing") == ()
    assert store.records(source_url="https://records.example.gov/missing") == ()
    assert store.records(fetch_status="complete", source_url=URL_C) == ()


@pytest.mark.parametrize(
    "filters",
    [
        {"jurisdiction_id": ""},
        {"jurisdiction_id": "bad\x00id"},
        {"jurisdiction_id": 7},
        {"source_url": ""},
        {"source_url": "not-a-url"},
        {"source_url": 7},
        {"fetch_status": ""},
        {"fetch_status": "COMPLETE"},
        {"fetch_status": "unknown"},
        {"fetch_status": 7},
    ],
)
def test_records_filters_are_exact_and_nonmatching_values_return_empty(filters):
    store, _ = _build_lookup_store()
    assert store.records(**filters) == ()


def test_history_requires_both_filters_as_keywords():
    store, _ = _build_lookup_store()
    signature = inspect.signature(SnapshotStore.history)
    assert list(signature.parameters) == [
        "self",
        "jurisdiction_id",
        "source_url",
    ]
    for name in ("jurisdiction_id", "source_url"):
        assert signature.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY

    with pytest.raises(TypeError):
        store.history()
    with pytest.raises(TypeError):
        store.history(jurisdiction_id=JURISDICTION_A)
    with pytest.raises(TypeError):
        store.history(source_url=URL_A)
    with pytest.raises(TypeError):
        store.history(JURISDICTION_A, URL_A)


def test_history_returns_matching_observations_in_append_order():
    store, (first, second, third, fourth) = _build_lookup_store()

    result = store.history(jurisdiction_id=JURISDICTION_A, source_url=URL_A)
    assert type(result) is tuple
    assert result == (first, second)
    assert store.history(
        jurisdiction_id=JURISDICTION_A, source_url=URL_B
    ) == (third,)
    assert store.history(
        jurisdiction_id=JURISDICTION_B, source_url=URL_C
    ) == (fourth,)
    assert store.history(
        jurisdiction_id=JURISDICTION_B, source_url=URL_A
    ) == ()


# --- get, get_bytes, latest ----------------------------------------------


def test_get_returns_most_recently_appended_record_for_digest():
    store, (first, second, third, fourth) = _build_lookup_store()

    assert store.get(_digest(RAW_ONE)) is first
    assert store.get(_digest(RAW_TWO)) is second
    assert store.get(_digest(RAW_BINARY)) is fourth
    assert fourth.sha256 == third.sha256


def test_get_bytes_returns_embedded_bytes_for_latest_matching_digest():
    store, _ = _build_lookup_store()
    result = store.get_bytes(_digest(RAW_BINARY))
    assert type(result) is bytes
    assert result == RAW_BINARY
    assert store.get_bytes(_digest(RAW_ONE)) == RAW_ONE


@pytest.mark.parametrize("lookup", ["get", "get_bytes"])
def test_digest_lookups_raise_key_error_for_unknown_valid_digest(lookup):
    store, _ = _build_lookup_store()
    with pytest.raises(KeyError):
        getattr(store, lookup)(_digest(b"not present"))


@pytest.mark.parametrize(
    "digest",
    ["", "0" * 63, "G" * 64, "A" * 64, None, 123, b"0" * 64, [], object()],
)
@pytest.mark.parametrize("lookup", ["get", "get_bytes"])
def test_digest_lookups_reject_malformed_digests(lookup, digest):
    store, _ = _build_lookup_store()
    with pytest.raises((KeyError, TypeError, ValueError)):
        getattr(store, lookup)(digest)


def test_latest_returns_last_matching_record_regardless_of_status():
    store, (first, second, third, fourth) = _build_lookup_store()

    assert store.latest() is fourth
    assert store.latest(jurisdiction_id=JURISDICTION_A) is third
    assert store.latest(source_url=URL_A) is second
    assert store.latest(source_url=URL_C) is fourth
    assert store.latest(
        jurisdiction_id=JURISDICTION_A, source_url=URL_A
    ) is second
    assert store.latest(
        jurisdiction_id=JURISDICTION_A, source_url=URL_C
    ) is None
    assert store.latest(jurisdiction_id="jurisdiction-missing") is None


def test_latest_complete_skips_partial_and_failed_records():
    store, (first, second, third, fourth) = _build_lookup_store()

    assert store.latest_complete() is third
    assert store.latest_complete(jurisdiction_id=JURISDICTION_A) is third
    assert store.latest_complete(source_url=URL_A) is first
    assert store.latest_complete(
        jurisdiction_id=JURISDICTION_A, source_url=URL_A
    ) is first
    assert store.latest_complete(jurisdiction_id=JURISDICTION_B) is None
    assert store.latest_complete(source_url=URL_C) is None


def test_len_and_iteration_follow_append_order_not_timestamp_order():
    store, records = _build_lookup_store()
    assert len(store) == len(records) == 4
    assert tuple(store) == records
    assert [record.retrieved_at for record in store] == [T3, T1, T4, T2]


# --- compare -------------------------------------------------------------


def test_compare_is_directly_available_on_store_instance():
    store = SnapshotStore()
    compare = store.compare
    assert callable(compare)

    result = compare(_make_record(), _make_record())
    assert set(result) == COMPARE_KEYS
    assert result["captured_bytes_changed"] is False
    assert result["content_changed"] is False


def _assert_compare(store, before, after, **expected):
    result = _compare(store, before, after)
    assert set(result) == COMPARE_KEYS
    for key in COMPARE_BOOLEAN_KEYS:
        assert type(result[key]) is bool, key
    assert result["fetch_status_before"] == before.fetch_status
    assert result["fetch_status_after"] == after.fetch_status
    assert result["source_url_changed"] == result["url_changed"]
    for key, value in expected.items():
        assert result[key] is value, key
    return result


def test_compare_equal_observations_reports_no_changes():
    store = SnapshotStore()
    before = _make_record()
    after = _make_record()
    result = _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=False,
        content_changed=False,
        source_url_changed=False,
        url_changed=False,
        fetch_status_changed=False,
        observation_window_changed=False,
        retrieved_at_changed=False,
    )
    assert result["fetch_status_before"] == "complete"
    assert result["fetch_status_after"] == "complete"


def test_compare_detects_bytes_only_change():
    store = SnapshotStore()
    before = _make_record(raw=RAW_ONE)
    after = _make_record(raw=RAW_TWO)
    _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=True,
        content_changed=True,
        source_url_changed=False,
        url_changed=False,
        fetch_status_changed=False,
        observation_window_changed=False,
        retrieved_at_changed=False,
    )


def test_compare_detects_url_only_change_with_same_bytes():
    store = SnapshotStore()
    before = _make_record(raw=RAW_ONE, source_url=URL_A)
    after = _make_record(raw=RAW_ONE, source_url=URL_B)
    _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=False,
        content_changed=False,
        source_url_changed=True,
        url_changed=True,
        fetch_status_changed=False,
        observation_window_changed=False,
        retrieved_at_changed=False,
    )


@pytest.mark.parametrize("after_status", ["partial", "failed"])
def test_compare_detects_status_change_independently(after_status):
    store = SnapshotStore()
    before = _make_record(fetch_status="complete")
    after = _make_record(fetch_status=after_status)
    result = _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=False,
        content_changed=False,
        source_url_changed=False,
        url_changed=False,
        fetch_status_changed=True,
        observation_window_changed=False,
        retrieved_at_changed=False,
    )
    assert result["fetch_status_before"] == "complete"
    assert result["fetch_status_after"] == after_status


def test_compare_detects_window_only_change():
    store = SnapshotStore()
    before = _make_record(observation_window=(T0, T1))
    after = _make_record(observation_window=(T0, T2))
    _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=False,
        content_changed=False,
        source_url_changed=False,
        url_changed=False,
        fetch_status_changed=False,
        observation_window_changed=True,
        retrieved_at_changed=False,
    )


def test_compare_detects_retrieved_at_only_change():
    store = SnapshotStore()
    before = _make_record(retrieved_at=T2)
    after = _make_record(retrieved_at=T3)
    _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=False,
        content_changed=False,
        source_url_changed=False,
        url_changed=False,
        fetch_status_changed=False,
        observation_window_changed=False,
        retrieved_at_changed=True,
    )


def test_compare_detects_combined_changes_independently():
    store = SnapshotStore()
    before = _make_record(
        raw=RAW_ONE,
        source_url=URL_A,
        retrieved_at=T2,
        observation_window=(T0, T1),
        fetch_status="complete",
    )
    after = _make_record(
        raw=RAW_TWO,
        source_url=URL_B,
        retrieved_at=T4,
        observation_window=(T2, T4),
        fetch_status="failed",
    )
    result = _assert_compare(
        store,
        before,
        after,
        captured_bytes_changed=True,
        content_changed=True,
        source_url_changed=True,
        url_changed=True,
        fetch_status_changed=True,
        observation_window_changed=True,
        retrieved_at_changed=True,
    )
    assert result["fetch_status_before"] == "complete"
    assert result["fetch_status_after"] == "failed"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, _make_record()),
        (_make_record(), None),
        ({}, _make_record()),
        (_make_record(), {}),
        ("record", _make_record()),
        (_make_record(), object()),
    ],
)
def test_compare_rejects_non_record_arguments(before, after):
    store = SnapshotStore()
    with pytest.raises(TypeError):
        _compare(store, before, after)


# --- integrity verification ---------------------------------------------


def test_verify_one_argument_checks_embedded_bytes_and_digest():
    good = _make_record(raw=RAW_ONE)
    bad = _make_record(raw=RAW_ONE, sha256=_digest(RAW_TWO))

    assert verify_snapshot_integrity(good) is True
    assert verify_snapshot_integrity(bad) is False


def test_verify_override_bytes_and_bytearray_positional_or_keyword():
    embedded = _make_record(raw=RAW_ONE, sha256=_digest(RAW_TWO))

    assert verify_snapshot_integrity(embedded, RAW_TWO) is True
    assert verify_snapshot_integrity(embedded, raw_bytes=RAW_TWO) is True
    assert verify_snapshot_integrity(embedded, bytearray(RAW_TWO)) is True
    assert verify_snapshot_integrity(embedded, RAW_ONE) is False
    assert verify_snapshot_integrity(embedded, b"") is False


def test_verify_override_can_validate_empty_content():
    record = _make_record(raw=b"not empty", sha256=hashlib.sha256(b"").hexdigest())
    assert verify_snapshot_integrity(record) is False
    assert verify_snapshot_integrity(record, b"") is True
    assert verify_snapshot_integrity(record, bytearray()) is True


@pytest.mark.parametrize(
    "record",
    [
        None,
        False,
        0,
        1.5,
        "record",
        b"record",
        bytearray(b"record"),
        [],
        (),
        {},
        object(),
    ],
)
def test_verify_returns_false_for_non_record_inputs(record):
    assert verify_snapshot_integrity(record) is False


@pytest.mark.parametrize(
    "override",
    [
        "text",
        memoryview(b"bytes"),
        123,
        1.5,
        True,
        [],
        (),
        {},
        object(),
        array("B", [1, 2]),
    ],
)
def test_verify_returns_false_for_malformed_override_types(override):
    record = _make_record()
    assert verify_snapshot_integrity(record, override) is False


def test_verify_returns_false_for_uninitialized_record_instance():
    malformed = object.__new__(SnapshotRecord)
    assert verify_snapshot_integrity(malformed) is False


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [
        ("raw_bytes", "not bytes"),
        ("raw_bytes", None),
        ("raw_bytes", memoryview(b"bytes")),
        ("sha256", "A" * 64),
        ("sha256", "0" * 63),
        ("sha256", None),
        ("sha256", 123),
    ],
)
def test_verify_returns_false_for_corrupted_record_internals(field_name, bad_value):
    record = _make_record()
    object.__setattr__(record, field_name, bad_value)
    assert verify_snapshot_integrity(record) is False


# --- deterministic repeat behavior --------------------------------------


def _build_deterministic_store():
    store = SnapshotStore()
    store.add(
        RAW_ONE,
        source_url=URL_A,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T2,
        observation_window=(T0, T1),
        fetch_status="complete",
    )
    store.put(
        RAW_TWO,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T1,
        observation_window={"start": T0, "end": T1},
        fetch_status="partial",
    )
    store.store(
        RAW_ONE,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T3,
        observation_window=[T1, T3],
        fetch_status="failed",
    )
    store.add_snapshot(
        RAW_BINARY,
        source_url=URL_C,
        jurisdiction_id=JURISDICTION_B,
        retrieved_at=T4,
        observation_window=(T2, T4),
        fetch_status="complete",
    )
    # A duplicate must not change the resulting sequence.
    store.add(
        RAW_TWO,
        source_url=URL_B,
        jurisdiction_id=JURISDICTION_A,
        retrieved_at=T1,
        observation_window=(T0, T1),
        fetch_status="partial",
    )
    return store


def test_repeated_store_construction_is_deterministic():
    first = _build_deterministic_store()
    second = _build_deterministic_store()

    assert first.records() == second.records()
    assert [record.sha256 for record in first] == [
        _digest(RAW_ONE),
        _digest(RAW_TWO),
        _digest(RAW_ONE),
        _digest(RAW_BINARY),
    ]
    assert [record.content_sha256 for record in first] == [
        hashlib.sha256(RAW_ONE).hexdigest(),
        hashlib.sha256(RAW_TWO).hexdigest(),
        hashlib.sha256(RAW_ONE).hexdigest(),
        hashlib.sha256(RAW_BINARY).hexdigest(),
    ]
    assert _compare(
        first, first.records()[0], first.records()[2]
    ) == _compare(second, second.records()[0], second.records()[2])
    assert len(first) == len(second) == 4


def test_repeated_lookups_and_verification_are_stable():
    store = _build_deterministic_store()
    for _ in range(3):
        assert store.records() == tuple(store)
        assert store.get(_digest(RAW_ONE)) is store.records()[2]
        assert store.latest() is store.records()[-1]
        assert store.latest_complete() is store.records()[-1]
        assert all(verify_snapshot_integrity(record) for record in store)
        assert store.records(jurisdiction_id=JURISDICTION_A) == store.records()[:3]