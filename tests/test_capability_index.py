import copy

import pytest

from subnet_contracts.capability_index import build_capability_index, query_capabilities
from subnet_contracts.manifest import canonical_manifest_sha256


def _manifest(**overrides):
    doc = {
        "schema_version": "1.0.0",
        "netuid": 21,
        "capability_class": "inference",
        "auth_mode": "hotkey_signature",
        "endpoints": [{"name": "generate", "path": "/generate", "streaming": True}],
        "error_codes": ["RATE_LIMITED", "TIMEOUT"],
    }
    doc.update(overrides)
    return doc


def test_build_groups_by_capability_class():
    idx = build_capability_index([
        _manifest(capability_class="inference"),
        _manifest(capability_class="storage", netuid=4),
    ])
    assert set(idx["capabilities"]) == {"inference", "storage"}
    assert len(idx["capabilities"]["storage"]) == 1
    assert idx["capabilities"]["storage"][0]["netuid"] == 4


def test_entries_carry_sha256_matching_manifest_hash():
    doc = _manifest()
    idx = build_capability_index([doc])
    entry = idx["capabilities"]["inference"][0]
    assert entry["sha256"] == canonical_manifest_sha256(doc)


def test_entries_sorted_by_semver_not_lexically():
    idx = build_capability_index([
        _manifest(schema_version="1.10.0", netuid=1),
        _manifest(schema_version="1.2.0", netuid=2),
        _manifest(schema_version="0.9.9", netuid=3),
    ])
    versions = [e["schema_version"] for e in idx["capabilities"]["inference"]]
    assert versions == ["0.9.9", "1.2.0", "1.10.0"]


def test_order_is_independent_of_input_order():
    docs = [
        _manifest(schema_version="2.0.0", netuid=5),
        _manifest(schema_version="1.0.0", netuid=7),
        _manifest(schema_version="1.0.0", netuid=3),
        _manifest(capability_class="storage", netuid=9),
    ]
    forward = build_capability_index(docs)
    backward = build_capability_index(list(reversed(docs)))
    assert forward == backward


def test_ties_broken_by_netuid_then_sha():
    idx = build_capability_index([
        _manifest(netuid=30),
        _manifest(netuid=10),
    ])
    netuids = [e["netuid"] for e in idx["capabilities"]["inference"]]
    assert netuids == [10, 30]


def test_build_does_not_mutate_inputs():
    doc = _manifest(endpoints=[
        {"name": "b", "path": "/b", "streaming": False},
        {"name": "a", "path": "/a", "streaming": True},
    ])
    snapshot = copy.deepcopy(doc)
    build_capability_index([doc])
    assert doc == snapshot


def test_build_empty_index():
    idx = build_capability_index([])
    assert idx["capabilities"] == {}


def test_build_rejects_invalid_manifest():
    with pytest.raises(ValueError):
        build_capability_index([_manifest(schema_version="1.0")])


def test_build_rejects_non_iterable():
    with pytest.raises(TypeError):
        build_capability_index(None)
    with pytest.raises(TypeError):
        build_capability_index(_manifest())


def test_build_is_deterministic():
    docs = [_manifest(schema_version="1.1.0"), _manifest(netuid=2)]
    assert build_capability_index(docs) == build_capability_index(list(docs))


def test_query_returns_all_without_min_version():
    idx = build_capability_index([
        _manifest(schema_version="1.0.0", netuid=1),
        _manifest(schema_version="2.0.0", netuid=2),
    ])
    results = query_capabilities(idx, capability="inference")
    assert [r["schema_version"] for r in results] == ["1.0.0", "2.0.0"]


def test_query_min_version_is_inclusive():
    idx = build_capability_index([
        _manifest(schema_version="1.0.0", netuid=1),
        _manifest(schema_version="1.5.0", netuid=2),
        _manifest(schema_version="1.10.0", netuid=3),
    ])
    results = query_capabilities(idx, capability="inference", min_version="1.5.0")
    assert [r["schema_version"] for r in results] == ["1.5.0", "1.10.0"]


def test_query_min_version_uses_semver_ordering():
    idx = build_capability_index([
        _manifest(schema_version="1.9.0", netuid=1),
        _manifest(schema_version="1.10.0", netuid=2),
    ])
    results = query_capabilities(idx, capability="inference", min_version="1.10.0")
    assert [r["schema_version"] for r in results] == ["1.10.0"]


def test_query_unknown_capability_is_empty():
    idx = build_capability_index([_manifest()])
    assert query_capabilities(idx, capability="storage") == []


def test_query_no_match_above_min_version_is_empty():
    idx = build_capability_index([_manifest(schema_version="1.0.0")])
    assert query_capabilities(idx, capability="inference", min_version="2.0.0") == []


def test_query_is_keyword_only():
    idx = build_capability_index([_manifest()])
    with pytest.raises(TypeError):
        query_capabilities(idx, "inference")


def test_query_rejects_bad_min_version():
    idx = build_capability_index([_manifest()])
    with pytest.raises(ValueError):
        query_capabilities(idx, capability="inference", min_version="1.0")
    with pytest.raises(ValueError):
        query_capabilities(idx, capability="inference", min_version="v1.0.0")


def test_query_rejects_non_string_capability():
    idx = build_capability_index([_manifest()])
    with pytest.raises(TypeError):
        query_capabilities(idx, capability=None)


def test_query_results_are_copies():
    idx = build_capability_index([_manifest()])
    results = query_capabilities(idx, capability="inference")
    results[0]["netuid"] = 999
    results[0]["endpoints"].append({"name": "x"})
    fresh = query_capabilities(idx, capability="inference")
    assert fresh[0]["netuid"] == 21
    assert len(fresh[0]["endpoints"]) == 1


def test_query_is_deterministic():
    idx = build_capability_index([_manifest(schema_version="1.0.0", netuid=2),
                                  _manifest(schema_version="1.0.0", netuid=1)])
    assert query_capabilities(idx, capability="inference") == query_capabilities(
        idx, capability="inference"
    )
