"""Hash-linked chains of ArtifactEnvelopes for multi-step subnet workflows.

Each step of a workflow produces an :class:`ArtifactEnvelope`. ``link_envelopes``
turns an ordered sequence of envelopes into a chain of plain dicts::

    {
        "schema_version": "subnet.artifact-envelope.v1",
        "sha256": "<payload digest>",
        "size_bytes": 11,
        "media_type": "application/json",
        "storage_uri": "hippius://bucket/obj",
        "prev_envelope_sha256": None,           # or the previous link's digest
        "envelope_sha256": "<digest of this link>",
    }

``envelope_sha256`` is the SHA-256 of the canonical JSON encoding (sorted keys,
compact separators, UTF-8) of every other field of the link, including
``prev_envelope_sha256``. Changing, removing, inserting or reordering any step
therefore breaks every later link, which ``verify_envelope_chain`` detects.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence

from .envelope import ArtifactEnvelope

ENVELOPE_FIELDS = ("schema_version", "sha256", "size_bytes", "media_type", "storage_uri")
LINK_FIELDS = ENVELOPE_FIELDS + ("prev_envelope_sha256", "envelope_sha256")

_HEX_DIGITS = frozenset("0123456789abcdef")


def _is_digest(value: Any) -> bool:
    """Return True if ``value`` is a lowercase 64-character hex digest."""
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX_DIGITS


def _field_errors(fields: Mapping[str, Any], where: str) -> list[str]:
    """Validate the ArtifactEnvelope fields of ``fields``; messages never echo values."""
    errors: list[str] = []
    for name in ("schema_version", "media_type", "storage_uri"):
        value = fields.get(name)
        if not isinstance(value, str) or not value:
            errors.append(f"{where}.{name}: must be a non-empty string")
    if not _is_digest(fields.get("sha256")):
        errors.append(f"{where}.sha256: must be a lowercase 64-character hex digest")
    size = fields.get("size_bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        errors.append(f"{where}.size_bytes: must be a non-negative integer")
    return errors


def _envelope_fields(envelope: Any, where: str) -> dict[str, Any]:
    """Extract and validate the envelope fields of an ArtifactEnvelope or mapping."""
    if isinstance(envelope, ArtifactEnvelope):
        fields = {name: getattr(envelope, name) for name in ENVELOPE_FIELDS}
    elif isinstance(envelope, Mapping):
        missing = [name for name in ENVELOPE_FIELDS if name not in envelope]
        if missing:
            raise ValueError(f"{where}: missing fields {', '.join(missing)}")
        fields = {name: envelope[name] for name in ENVELOPE_FIELDS}
    else:
        raise TypeError(f"{where}: must be an ArtifactEnvelope or a mapping")
    errors = _field_errors(fields, where)
    if errors:
        raise ValueError("; ".join(errors))
    return fields


def _link_digest(link: Mapping[str, Any]) -> str:
    """Return the SHA-256 of the canonical JSON of ``link`` without ``envelope_sha256``."""
    body = {name: link[name] for name in LINK_FIELDS if name != "envelope_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def link_envelopes(envelopes: Iterable[ArtifactEnvelope | Mapping[str, Any]]) -> list[dict]:
    """Link ``envelopes`` in order, each pointing at its predecessor's digest.

    Accepts ArtifactEnvelope instances or mappings carrying the same fields
    (extra keys are ignored). The first link has ``prev_envelope_sha256`` set
    to None. An empty input yields an empty chain.

    Raises TypeError for a non-envelope item and ValueError for missing or
    malformed envelope fields.
    """
    if isinstance(envelopes, (str, bytes, bytearray, Mapping)):
        raise TypeError("envelopes must be an iterable of envelopes")
    chain: list[dict] = []
    prev: str | None = None
    for index, envelope in enumerate(envelopes):
        link: dict[str, Any] = _envelope_fields(envelope, f"envelopes[{index}]")
        link["prev_envelope_sha256"] = prev
        link["envelope_sha256"] = _link_digest(link)
        prev = link["envelope_sha256"]
        chain.append(link)
    return chain


def verify_envelope_chain(chain: Sequence[Mapping[str, Any]]) -> dict:
    """Check that ``chain`` is an intact, correctly linked envelope chain.

    Returns a dict with ``valid`` (bool), ``length`` (number of links),
    ``head_sha256`` (the last link's ``envelope_sha256`` when valid, else
    None) and human-readable ``errors`` in chain order. An empty chain is
    valid. Each link is checked for well-formed envelope fields, a
    ``prev_envelope_sha256`` matching the previous link's ``envelope_sha256``
    (None for the first link), and an ``envelope_sha256`` matching its
    recomputed digest.

    Raises TypeError if ``chain`` is not a list or tuple; malformed links are
    reported in ``errors`` rather than raised.
    """
    if not isinstance(chain, (list, tuple)):
        raise TypeError("chain must be a list or tuple of links")
    errors: list[str] = []
    prev: str | None = None
    for index, link in enumerate(chain):
        where = f"chain[{index}]"
        if not isinstance(link, Mapping):
            errors.append(f"{where}: must be a mapping")
            prev = None
            continue
        missing = [name for name in LINK_FIELDS if name not in link]
        if missing:
            errors.append(f"{where}: missing fields {', '.join(missing)}")
            prev = link.get("envelope_sha256")
            continue
        errors.extend(_field_errors(link, where))
        expected_prev = None if index == 0 else prev
        if link["prev_envelope_sha256"] != expected_prev:
            if index == 0:
                errors.append(f"{where}.prev_envelope_sha256: first link must be None")
            else:
                errors.append(
                    f"{where}.prev_envelope_sha256: does not match chain[{index - 1}].envelope_sha256"
                )
        try:
            recomputed = _link_digest(link)
        except (TypeError, ValueError):
            recomputed = None
        if link["envelope_sha256"] != recomputed:
            errors.append(f"{where}.envelope_sha256: does not match recomputed digest")
        prev = link["envelope_sha256"]

    valid = not errors
    return {
        "valid": valid,
        "length": len(chain),
        "head_sha256": chain[-1]["envelope_sha256"] if valid and chain else None,
        "errors": errors,
    }
