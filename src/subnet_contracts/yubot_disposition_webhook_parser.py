"""Strict parser for Graded disposition webhook payloads.

A payload is a JSON object with exactly these fields::

    event_id        str   1-128 chars of [A-Za-z0-9._:-], starts alphanumeric
    event_type      str   must be "graded.disposition"
    schema_version  int   must be 1
    occurred_at_s   int   unix seconds, >= 0
    submission_id   str   same character rules as event_id
    repo_kind       str   "public repo" or "private repo"
    disposition     str   "accepted", "rejected", "needs_changes" or "deferred"
    note            str   optional, at most 500 chars

Unknown fields, wrong types (booleans are not integers), duplicate JSON keys
and non-finite numbers are rejected with :class:`DispositionParseError`.
The ``event_id`` is the idempotency key: :func:`extract_event_id` returns it
and :class:`SeenEventIds` lets a receiver drop redeliveries.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DISPOSITIONS",
    "EVENT_TYPE",
    "REPO_KINDS",
    "SCHEMA_VERSION",
    "DispositionEvent",
    "DispositionParseError",
    "SeenEventIds",
    "extract_event_id",
    "parse_disposition_webhook",
]

EVENT_TYPE = "graded.disposition"
SCHEMA_VERSION = 1
REPO_KINDS = ("public repo", "private repo")
DISPOSITIONS = ("accepted", "rejected", "needs_changes", "deferred")
MAX_NOTE_CHARS = 500
MAX_BODY_BYTES = 65536

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}")
_REQUIRED = (
    "event_id",
    "event_type",
    "schema_version",
    "occurred_at_s",
    "submission_id",
    "repo_kind",
    "disposition",
)
_ALLOWED = frozenset(_REQUIRED) | {"note"}


class DispositionParseError(ValueError):
    """Raised for any invalid payload; ``reason`` is a stable code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


@dataclass(frozen=True)
class DispositionEvent:
    event_id: str
    event_type: str
    schema_version: int
    occurred_at_s: int
    submission_id: str
    repo_kind: str
    disposition: str
    note: str | None = None


def _pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DispositionParseError("duplicate_key", key)
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise DispositionParseError("invalid_json", f"non-finite number {name}")


def _load(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, (bytes, bytearray, memoryview)):
        raw = bytes(payload)
        if len(raw) > MAX_BODY_BYTES:
            raise DispositionParseError("payload_too_large")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise DispositionParseError("invalid_encoding") from None
    elif isinstance(payload, str):
        text = payload
        if len(text.encode("utf-8", "surrogatepass")) > MAX_BODY_BYTES:
            raise DispositionParseError("payload_too_large")
    else:
        raise DispositionParseError("invalid_payload_type", type(payload).__name__)
    try:
        data = json.loads(text, object_pairs_hook=_pairs_hook, parse_constant=_reject_constant)
    except DispositionParseError:
        raise
    except (ValueError, RecursionError):
        raise DispositionParseError("invalid_json") from None
    if not isinstance(data, dict):
        raise DispositionParseError("not_an_object")
    return data


def _string_id(data: dict[str, Any], key: str) -> str:
    value = data[key]
    if not isinstance(value, str):
        raise DispositionParseError("invalid_type", key)
    if not _ID.fullmatch(value):
        raise DispositionParseError("invalid_value", key)
    return value


def _int(data: dict[str, Any], key: str) -> int:
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise DispositionParseError("invalid_type", key)
    return value


def _choice(data: dict[str, Any], key: str, choices: tuple[str, ...]) -> str:
    value = data[key]
    if not isinstance(value, str):
        raise DispositionParseError("invalid_type", key)
    if value not in choices:
        raise DispositionParseError("invalid_value", key)
    return value


def parse_disposition_webhook(payload: bytes | str | dict[str, Any]) -> DispositionEvent:
    """Validate ``payload`` and return a :class:`DispositionEvent`."""
    data = _load(payload)
    missing = [key for key in _REQUIRED if key not in data]
    if missing:
        raise DispositionParseError("missing_field", ",".join(missing))
    unknown = sorted(str(key) for key in data if key not in _ALLOWED)
    if unknown:
        raise DispositionParseError("unknown_field", ",".join(unknown))

    event_id = _string_id(data, "event_id")
    event_type = _choice(data, "event_type", (EVENT_TYPE,))
    if _int(data, "schema_version") != SCHEMA_VERSION:
        raise DispositionParseError("invalid_value", "schema_version")
    occurred_at_s = _int(data, "occurred_at_s")
    if occurred_at_s < 0:
        raise DispositionParseError("invalid_value", "occurred_at_s")
    submission_id = _string_id(data, "submission_id")
    repo_kind = _choice(data, "repo_kind", REPO_KINDS)
    disposition = _choice(data, "disposition", DISPOSITIONS)

    note: str | None = None
    if "note" in data:
        note = data["note"]
        if not isinstance(note, str):
            raise DispositionParseError("invalid_type", "note")
        if len(note) > MAX_NOTE_CHARS:
            raise DispositionParseError("invalid_value", "note")

    return DispositionEvent(
        event_id=event_id,
        event_type=event_type,
        schema_version=SCHEMA_VERSION,
        occurred_at_s=occurred_at_s,
        submission_id=submission_id,
        repo_kind=repo_kind,
        disposition=disposition,
        note=note,
    )


def extract_event_id(payload: bytes | str | dict[str, Any]) -> str:
    """Return the validated idempotency key of ``payload``."""
    return parse_disposition_webhook(payload).event_id


class SeenEventIds:
    """In-memory idempotency tracker keyed by event ID."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def __len__(self) -> int:
        return len(self._seen)

    def __contains__(self, event_id: object) -> bool:
        return event_id in self._seen

    def accept(self, payload: bytes | str | dict[str, Any]) -> DispositionEvent | None:
        """Return the parsed event the first time its ID is seen, else ``None``.

        Invalid payloads raise and are not recorded.
        """
        event = parse_disposition_webhook(payload)
        if event.event_id in self._seen:
            return None
        self._seen.add(event.event_id)
        return event
