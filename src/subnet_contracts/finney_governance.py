"""GovernanceDiff adapter for Bittensor Finney subnet state snapshots.

A raw snapshot is a mapping with exactly the fields of ``FinneySubnetSnapshot``.
Normalisation validates every field and produces a canonical, JSON-compatible
dict whose content does not depend on the key order of the input mappings.

For diffing, each snapshot becomes a ``governance_diff.SourceSnapshot`` with
one record per comparable unit:

- ``subnet``: fields ``tempo`` and ``owner_cut_u16``;
- ``hyperparameter:<name>``: field ``value``;
- ``emission_weight:<uid>``: field ``value``.

Block number, block hash and timestamp identify the observation and are
reported as snapshot provenance rather than as changes.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from typing import Any

from .governance_diff import SourceSnapshot, diff_snapshots

__all__ = [
    "FinneySubnetSnapshot",
    "normalize_finney_snapshot",
    "diff_finney_snapshots",
]

_U16_MAX = 0xFFFF


@dataclass(frozen=True)
class FinneySubnetSnapshot:
    netuid: int
    block_number: int
    block_hash: str
    timestamp_utc: str
    tempo: int
    owner_cut_u16: int
    emission_weights: dict[str, int | float]
    hyperparameters: dict[str, Any]


_FIELDS = tuple(field.name for field in fields(FinneySubnetSnapshot))


def _integer(value: Any, label: str, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label}: must be an integer")
    if value < 0 or (maximum is not None and value > maximum):
        bound = "non-negative" if maximum is None else f"between 0 and {maximum}"
        raise ValueError(f"{label}: must be {bound}")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value.strip()


def _timestamp(value: Any) -> str:
    text = _text(value, "timestamp_utc")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("timestamp_utc: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _emission_weights(value: Any) -> dict[str, int | float]:
    if not isinstance(value, Mapping):
        raise ValueError("emission_weights: must be a mapping of uid to weight")
    weights: dict[str, int | float] = {}
    for uid, weight in value.items():
        if isinstance(uid, str) and uid.isdecimal():
            uid = int(uid)
        key = str(_integer(uid, "emission_weights.uid", _U16_MAX))
        if key in weights:
            raise ValueError(f"emission_weights: duplicate uid {key}")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(f"emission_weights.{key}: must be a number")
        if not math.isfinite(weight) or weight < 0:
            raise ValueError(f"emission_weights.{key}: must be finite and non-negative")
        weights[key] = weight
    return {key: weights[key] for key in sorted(weights, key=int)}


def _hyperparameters(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("hyperparameters: must be a mapping")
    for name in value:
        _text(name, "hyperparameters.name")
    try:
        canonical = json.dumps(dict(value), sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError(
            "hyperparameters: values must be finite, acyclic JSON with string keys"
        ) from None
    return json.loads(canonical)


def _parse(raw: Any) -> FinneySubnetSnapshot:
    if not isinstance(raw, Mapping):
        raise TypeError("snapshot: must be a mapping")
    missing = sorted(set(_FIELDS) - raw.keys())
    if missing:
        raise ValueError(f"snapshot: missing fields {missing}")
    unknown = sorted(str(key) for key in raw.keys() - set(_FIELDS))
    if unknown:
        raise ValueError(f"snapshot: unknown fields {unknown}")
    return FinneySubnetSnapshot(
        netuid=_integer(raw["netuid"], "netuid", _U16_MAX),
        block_number=_integer(raw["block_number"], "block_number"),
        block_hash=_text(raw["block_hash"], "block_hash"),
        timestamp_utc=_timestamp(raw["timestamp_utc"]),
        tempo=_integer(raw["tempo"], "tempo", _U16_MAX),
        owner_cut_u16=_integer(raw["owner_cut_u16"], "owner_cut_u16", _U16_MAX),
        emission_weights=_emission_weights(raw["emission_weights"]),
        hyperparameters=_hyperparameters(raw["hyperparameters"]),
    )


def normalize_finney_snapshot(raw_dict: Any) -> dict:
    """Validate a raw Finney snapshot and return its canonical dict form."""
    return asdict(_parse(raw_dict))


def _source_snapshot(raw: Any) -> SourceSnapshot:
    snapshot = _parse(raw)
    normalized = asdict(snapshot)
    body = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    items: dict[str, dict] = {
        "subnet": {"tempo": snapshot.tempo, "owner_cut_u16": snapshot.owner_cut_u16},
    }
    for name, value in snapshot.hyperparameters.items():
        items[f"hyperparameter:{name}"] = {"value": value}
    for uid, weight in snapshot.emission_weights.items():
        items[f"emission_weight:{uid}"] = {"value": weight}
    return SourceSnapshot(
        source_url=(
            f"finney://netuid/{snapshot.netuid}"
            f"/block/{snapshot.block_number}/{snapshot.block_hash}"
        ),
        retrieved_at=snapshot.timestamp_utc,
        record_id=f"netuid:{snapshot.netuid}",
        body_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        items=items,
    )


def diff_finney_snapshots(before_raw: Any, after_raw: Any) -> dict:
    """Return GovernanceDiff evidence between two snapshots of one subnet."""
    before = _source_snapshot(before_raw)
    after = _source_snapshot(after_raw)
    if before.record_id != after.record_id:
        raise ValueError("snapshots: netuid must match")
    return diff_snapshots(before, after)
