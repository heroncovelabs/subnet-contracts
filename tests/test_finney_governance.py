import dataclasses
import json

import pytest

from subnet_contracts.finney_governance import (
    FinneySubnetSnapshot,
    diff_finney_snapshots,
    normalize_finney_snapshot,
)


def _raw(**overrides):
    base = {
        "netuid": 7,
        "block_number": 4_200_000,
        "block_hash": "0x" + "ab" * 32,
        "timestamp_utc": "2026-12-01T12:00:00Z",
        "tempo": 360,
        "owner_cut_u16": 11_796,
        "emission_weights": {"0": 0.25, "1": 0.75},
        "hyperparameters": {"rho": 10, "kappa": 32_767, "immunity_period": 5_000},
    }
    base.update(overrides)
    return base


def _changes(result):
    return [
        (change["kind"], change["record_id"], change["field"],
         change["before"], change["after"])
        for change in result["changes"]
    ]


def test_dataclass_exposes_expected_fields():
    assert [field.name for field in dataclasses.fields(FinneySubnetSnapshot)] == [
        "netuid",
        "block_number",
        "block_hash",
        "timestamp_utc",
        "tempo",
        "owner_cut_u16",
        "emission_weights",
        "hyperparameters",
    ]


def test_normalize_happy_path():
    normalized = normalize_finney_snapshot(_raw())
    assert normalized == {
        "netuid": 7,
        "block_number": 4_200_000,
        "block_hash": "0x" + "ab" * 32,
        "timestamp_utc": "2026-12-01T12:00:00Z",
        "tempo": 360,
        "owner_cut_u16": 11_796,
        "emission_weights": {"0": 0.25, "1": 0.75},
        "hyperparameters": {"immunity_period": 5_000, "kappa": 32_767, "rho": 10},
    }
    assert json.loads(json.dumps(normalized)) == normalized


def test_normalize_canonicalises_values():
    normalized = normalize_finney_snapshot(_raw(
        block_hash="  0xdeadbeef  ",
        timestamp_utc="2026-12-01T14:30:00+02:30",
        emission_weights={10: 1, "2": 3, 0: 0},
        hyperparameters={"b": {"z": 1, "a": [1, 2]}, "a": None},
    ))
    assert normalized["block_hash"] == "0xdeadbeef"
    assert normalized["timestamp_utc"] == "2026-12-01T12:00:00Z"
    assert list(normalized["emission_weights"].items()) == [
        ("0", 0), ("2", 3), ("10", 1)
    ]
    assert list(normalized["hyperparameters"]) == ["a", "b"]
    assert list(normalized["hyperparameters"]["b"]) == ["a", "z"]


def test_naive_timestamp_is_treated_as_utc():
    normalized = normalize_finney_snapshot(_raw(timestamp_utc="2026-12-01T12:00:00"))
    assert normalized["timestamp_utc"] == "2026-12-01T12:00:00Z"


def test_normalize_is_independent_of_key_order():
    raw = _raw(
        emission_weights={"0": 0.1, "1": 0.2, "2": 0.7},
        hyperparameters={"rho": 10, "kappa": 1, "nested": {"x": 1, "y": 2}},
    )
    reordered = {key: raw[key] for key in reversed(list(raw))}
    reordered["emission_weights"] = dict(reversed(list(raw["emission_weights"].items())))
    reordered["hyperparameters"] = {
        "nested": {"y": 2, "x": 1}, "kappa": 1, "rho": 10,
    }
    first = normalize_finney_snapshot(raw)
    second = normalize_finney_snapshot(reordered)
    assert json.dumps(first) == json.dumps(second)


def test_normalize_does_not_mutate_input():
    raw = _raw()
    snapshot = json.dumps(raw, sort_keys=True)
    normalize_finney_snapshot(raw)
    assert json.dumps(raw, sort_keys=True) == snapshot


def test_block_number_zero_is_allowed():
    assert normalize_finney_snapshot(_raw(block_number=0))["block_number"] == 0


@pytest.mark.parametrize("block_number", [-1, 1.5, "10", True, None])
def test_rejects_invalid_block_number(block_number):
    with pytest.raises(ValueError, match="block_number"):
        normalize_finney_snapshot(_raw(block_number=block_number))


@pytest.mark.parametrize("block_hash", ["", "   ", None, 123])
def test_rejects_empty_block_hash(block_hash):
    with pytest.raises(ValueError, match="block_hash"):
        normalize_finney_snapshot(_raw(block_hash=block_hash))


@pytest.mark.parametrize(
    "field, value",
    [
        ("netuid", -1),
        ("netuid", 65_536),
        ("tempo", -5),
        ("tempo", "360"),
        ("owner_cut_u16", 65_536),
        ("owner_cut_u16", False),
    ],
)
def test_rejects_out_of_range_integers(field, value):
    with pytest.raises(ValueError, match=field):
        normalize_finney_snapshot(_raw(**{field: value}))


def test_owner_cut_accepts_u16_bounds():
    assert normalize_finney_snapshot(_raw(owner_cut_u16=0))["owner_cut_u16"] == 0
    assert normalize_finney_snapshot(_raw(owner_cut_u16=65_535))["owner_cut_u16"] == 65_535


@pytest.mark.parametrize("timestamp", ["", "yesterday", "2026-13-01T00:00:00Z", 0])
def test_rejects_invalid_timestamp(timestamp):
    with pytest.raises(ValueError, match="timestamp_utc"):
        normalize_finney_snapshot(_raw(timestamp_utc=timestamp))


@pytest.mark.parametrize(
    "weights",
    [
        [0.5, 0.5],
        {"-1": 0.5},
        {"abc": 0.5},
        {"0": -0.1},
        {"0": float("nan")},
        {"0": float("inf")},
        {"0": True},
        {"0": "0.5"},
        {0: 0.5, "0": 0.5},
    ],
)
def test_rejects_invalid_emission_weights(weights):
    with pytest.raises(ValueError, match="emission_weights"):
        normalize_finney_snapshot(_raw(emission_weights=weights))


@pytest.mark.parametrize(
    "hyperparameters",
    [
        [("rho", 10)],
        {"": 1},
        {1: 1},
        {"rho": float("nan")},
        {"rho": object()},
    ],
)
def test_rejects_invalid_hyperparameters(hyperparameters):
    with pytest.raises(ValueError, match="hyperparameters"):
        normalize_finney_snapshot(_raw(hyperparameters=hyperparameters))


def test_rejects_cyclic_hyperparameters():
    cyclic = {}
    cyclic["self"] = cyclic
    with pytest.raises(ValueError, match="hyperparameters"):
        normalize_finney_snapshot(_raw(hyperparameters=cyclic))


def test_rejects_missing_and_unknown_fields():
    raw = _raw()
    del raw["tempo"]
    with pytest.raises(ValueError, match="missing fields"):
        normalize_finney_snapshot(raw)
    with pytest.raises(ValueError, match="unknown fields"):
        normalize_finney_snapshot(_raw(extra=1))


def test_rejects_non_mapping_snapshot():
    with pytest.raises(TypeError):
        normalize_finney_snapshot([("netuid", 7)])


def test_diff_identical_snapshots_has_no_changes():
    result = diff_finney_snapshots(_raw(), _raw())
    assert result["changes"] == []
    assert result["incomplete_fetch"] is False
    assert result["before"] == result["after"]


def test_diff_reports_semantic_changes():
    before = _raw()
    after = _raw(
        block_number=4_200_360,
        block_hash="0x" + "cd" * 32,
        timestamp_utc="2026-12-01T13:12:00Z",
        tempo=720,
        emission_weights={"1": 0.5, "2": 0.5},
        hyperparameters={"rho": 12, "kappa": 32_767, "max_validators": 64},
    )
    result = diff_finney_snapshots(before, after)
    assert _changes(result) == [
        ("removed", "emission_weight:0", "", {"value": 0.25}, None),
        ("modified", "emission_weight:1", "value", 0.75, 0.5),
        ("added", "emission_weight:2", "", None, {"value": 0.5}),
        ("removed", "hyperparameter:immunity_period", "", {"value": 5_000}, None),
        ("added", "hyperparameter:max_validators", "", None, {"value": 64}),
        ("modified", "hyperparameter:rho", "value", 10, 12),
        ("modified", "subnet", "tempo", 360, 720),
    ]
    source_url = "finney://netuid/7/block/4200360/0x" + "cd" * 32
    for change in result["changes"]:
        assert change["source_url"] == source_url
        assert change["observed_at"] == "2026-12-01T13:12:00Z"


def test_diff_reports_owner_cut_and_nested_hyperparameter_changes():
    before = _raw(hyperparameters={"bounds": {"min": 1, "max": 9}})
    after = _raw(owner_cut_u16=0, hyperparameters={"bounds": {"min": 1, "max": 10}})
    assert _changes(diff_finney_snapshots(before, after)) == [
        ("modified", "hyperparameter:bounds", "value",
         {"max": 9, "min": 1}, {"max": 10, "min": 1}),
        ("modified", "subnet", "owner_cut_u16", 11_796, 0),
    ]


def test_block_metadata_alone_is_not_a_change():
    after = _raw(
        block_number=4_200_001,
        block_hash="0x" + "ef" * 32,
        timestamp_utc="2026-12-01T12:00:12Z",
    )
    result = diff_finney_snapshots(_raw(), after)
    assert result["changes"] == []
    assert result["before"]["source_url"] != result["after"]["source_url"]
    assert result["after"]["retrieved_at"] == "2026-12-01T12:00:12Z"


def test_diff_metadata_is_provenance():
    result = diff_finney_snapshots(_raw(), _raw(tempo=99))
    metadata = result["after"]
    assert metadata["record_id"] == "netuid:7"
    assert metadata["source_url"] == "finney://netuid/7/block/4200000/0x" + "ab" * 32
    assert metadata["retrieved_at"] == "2026-12-01T12:00:00Z"
    assert len(metadata["body_sha256"]) == 64
    assert metadata["body_sha256"] != result["before"]["body_sha256"]


def test_diff_is_deterministic_across_key_orderings():
    before = _raw()
    after = _raw(tempo=1, hyperparameters={"rho": 1, "new": True})
    reordered_before = {key: before[key] for key in reversed(list(before))}
    reordered_before["hyperparameters"] = dict(
        reversed(list(before["hyperparameters"].items()))
    )
    reordered_after = {key: after[key] for key in reversed(list(after))}
    reordered_after["emission_weights"] = {"1": 0.75, "0": 0.25}
    first = diff_finney_snapshots(before, after)
    second = diff_finney_snapshots(reordered_before, reordered_after)
    assert json.dumps(first) == json.dumps(second)


def test_diff_rejects_different_subnets():
    with pytest.raises(ValueError, match="netuid"):
        diff_finney_snapshots(_raw(netuid=1), _raw(netuid=2))


def test_diff_validates_both_snapshots():
    with pytest.raises(ValueError, match="block_number"):
        diff_finney_snapshots(_raw(), _raw(block_number=-1))
    with pytest.raises(ValueError, match="block_hash"):
        diff_finney_snapshots(_raw(block_hash=""), _raw())


def test_hyperparameters_named_like_reserved_fields_are_compared():
    before = _raw(hyperparameters={"id": 1, "attachments": "x"})
    after = _raw(hyperparameters={"id": 2, "attachments": "x"})
    assert _changes(diff_finney_snapshots(before, after)) == [
        ("modified", "hyperparameter:id", "value", 1, 2),
    ]
