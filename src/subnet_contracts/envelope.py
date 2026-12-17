"""Minimal content-addressed artifact envelope for cross-subnet composition."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class ArtifactEnvelope:
    schema_version: str
    sha256: str
    size_bytes: int
    media_type: str
    storage_uri: str


def build_envelope(payload: bytes, *, media_type: str, storage_uri: str) -> ArtifactEnvelope:
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError("payload must be bytes")
    digest = hashlib.sha256(payload).hexdigest()
    return ArtifactEnvelope(
        schema_version="subnet.artifact-envelope.v1",
        sha256=digest,
        size_bytes=len(payload),
        media_type=media_type,
        storage_uri=storage_uri,
    )


def verify_payload(envelope: ArtifactEnvelope, payload: bytes) -> bool:
    return len(payload) == envelope.size_bytes and hashlib.sha256(payload).hexdigest() == envelope.sha256
