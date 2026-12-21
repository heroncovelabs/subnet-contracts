"""Deterministic project-wave synchronization state for Arbos project waves.

An Arbos project wave connects the local backlog of a *public repo* to jobs
submitted by *Graded*, the remote job settlement service.  This module tracks,
for every local backlog item, the remote Graded job it maps to, the contract
digest the job was graded under and the settlement state Graded reported.

The public entry points are :func:`validate_entry`, :func:`validate_state`,
:func:`next_sync_state` and :func:`summarize_sync_state`.  Everything is
pure Python standard library (`>=3.10`): no I/O, no wall clock, no mutation
of inputs, and identical input always produces identical output.

Entry shape
-----------
A synchronization entry records one local backlog item of a public repo:

``backlog_id``
    Required non-empty string or ``int`` (not ``bool``) naming the item,
    unique within the wave.  Surrounding and repeated whitespace is
    collapsed; ids compare exactly, so ids differing only by case are
    distinct items.
``graded_job_id``
    The remote Graded job id, or ``None`` when the job has not been
    submitted.  When present it is a non-empty string or ``int`` (not
    ``bool``), normalized like ``backlog_id``.  Each remote Graded job id is
    unique within the wave.
``contract_digest``
    Canonical lowercase 64-character SHA-256 hex digest of the graded
    contract, or ``None`` when no contract is attached.  Upper-case hex and
    an optional ``0x`` prefix are accepted and folded to the canonical form.
``settlement_state``
    One of :data:`SETTLEMENT_STATES`, matched after stripping whitespace and
    case-folding: ``"pending"`` (no settlement recorded yet), ``"accepted"``
    (Graded accepted the settlement), ``"rejected"`` (Graded rejected it) and
    ``"withdrawn"`` (the item was withdrawn before Graded settled it).

``settlement_state`` defaults to ``"pending"`` when omitted or ``None``.
Entries may be supplied as mappings, :class:`SyncEntry` instances, or any
object exposing those four attributes.  Only the four canonical fields are
read; any other mapping key is ignored.  Inputs are never mutated.

Consistency rules
-----------------
* A ``contract_digest`` requires a remote Graded job id: a contract can only
  be graded once the job exists.
* A non-``"pending"`` settlement state requires both a ``graded_job_id`` and
  a ``contract_digest``: Graded can only record a settlement for a job that
  exists and whose contract digest is known.
* A ``"pending"`` entry may carry a remote Graded job id and contract digest
  (the job was submitted and recorded) or neither (the backlog item is still
  an unsubmitted gap of the public repo).

State shape
-----------
A sync state is a JSON-compatible mapping as returned by
:func:`next_sync_state`::

    {
        "schema_version": 1,
        "wave_id": "wave-2026-01",
        "entries": [
            {
                "backlog_id": "backlog-1",
                "graded_job_id": "job-1",
                "contract_digest": "<64 lowercase hex>",
                "settlement_state": "accepted",
            },
        ],
        "counts": {"total": 1, "settled": 1},
    }

``schema_version`` is the integer :data:`SYNC_STATE_SCHEMA_VERSION`.
``wave_id`` is a non-empty string label or ``None``.  ``entries`` is sorted
by ``backlog_id`` in plain code-point order, so the state does not depend on
input order.  ``counts`` reports ``total`` entries and ``settled`` entries
whose settlement state is not ``"pending"``.

Transitions
-----------
:func:`next_sync_state` takes the previous sync state (``None`` for a fresh
wave) and the entries recorded for the wave, and returns the next state.

* A fresh wave accepts any valid, duplicate-free entries.
* Re-recording a backlog item with the same remote Graded job id and the
  same contract digest accepts the new entry: a ``"pending"`` item may move
  to a recorded settlement state, and a repeated settled state is accepted
  unchanged.
* A recorded remote Graded job id is kept verbatim: a different
  ``graded_job_id``, or omitting it, is rejected.  A remote Graded job id
  recorded without a contract digest may gain a digest while the item is
  still ``"pending"``; once a contract digest is recorded it is kept
  verbatim, so a different digest or omitting it is rejected.
* A backlog item already settled (state other than ``"pending"``) cannot
  change settlement state or move to a different remote Graded job id or
  contract digest.
* Every backlog item from the previous state must be carried into the next
  state; a previous entry cannot be silently dropped.
* ``wave_id`` given on a transition must match the previous state's
  ``wave_id``; when omitted, the previous ``wave_id`` is preserved.  A wave
  with no previous state uses the given ``wave_id`` or ``None``.

Summary
-------
:func:`summarize_sync_state` returns deterministic per-wave statistics for
any iterable of entries: the number of backlogs still waiting for a remote
Graded job, the number of entries without a contract digest and the number
of entries in each settlement state, always listed in
:data:`SETTLEMENT_STATES` order.

Errors and precedence
---------------------
Within an entry the fields are validated in the order ``backlog_id``,
``graded_job_id``, ``contract_digest``, ``settlement_state``, and the
consistency rules are checked after the field types.  Entries are validated
one at a time in input order, so the first malformed entry is reported.
Within :func:`next_sync_state` the previous state, the wave id, the entries
and finally the carried-over backlog ids are validated in that order.

Malformed input raises :class:`TypeError` for a wrong container or value
type (including ``bool`` and ``float`` where an int is expected) and
:class:`ValueError` for a missing or blank required field, an invalid
contract digest, an unknown settlement state, an inconsistent entry, a
duplicate backlog id or remote Graded job id, an invalid wave id or a
rejected transition.  The first problem found is reported.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ACCEPTED",
    "DEFAULT_SETTLEMENT_STATE",
    "PENDING",
    "REJECTED",
    "SETTLEMENT_STATES",
    "SYNC_STATE_SCHEMA_VERSION",
    "SyncEntry",
    "WITHDRAWN",
    "next_sync_state",
    "summarize_sync_state",
    "validate_entry",
    "validate_state",
]

SYNC_STATE_SCHEMA_VERSION = 1

PENDING = "pending"
ACCEPTED = "accepted"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"

#: Settlement states in their fixed reporting order.
SETTLEMENT_STATES = (PENDING, ACCEPTED, REJECTED, WITHDRAWN)

#: Settlement state assumed when an entry omits the field.
DEFAULT_SETTLEMENT_STATE = PENDING

_STATE_KEYS = frozenset({"schema_version", "wave_id", "entries", "counts"})
_ENTRY_KEYS = ("backlog_id", "graded_job_id", "contract_digest", "settlement_state")
_HEX64_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class SyncEntry:
    """One local backlog item mapped to its remote Graded job.

    ``backlog_id`` is the normalized local backlog id, ``graded_job_id`` the
    normalized remote Graded job id or ``None``, ``contract_digest`` the
    canonical lowercase SHA-256 hex digest or ``None`` and
    ``settlement_state`` one of :data:`SETTLEMENT_STATES`.
    """

    backlog_id: str
    graded_job_id: str | None
    contract_digest: str | None
    settlement_state: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible dictionary view of the entry."""
        return {
            "backlog_id": self.backlog_id,
            "graded_job_id": self.graded_job_id,
            "contract_digest": self.contract_digest,
            "settlement_state": self.settlement_state,
        }


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label} must be a non-empty string")
    return text


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label} must be a string or int, got {type(value).__name__}")
    return _text(str(value), label)


def _optional_identifier(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _identifier(value, label)


def _digest(value: Any, label: str) -> str:
    text = _text(value, label)
    body = text[2:] if text[:2].lower() == "0x" else text
    if _HEX64_RE.fullmatch(body.lower()) is None:
        raise ValueError(f"{label} must be a 64-character hex digest")
    return body.lower()


def _optional_digest(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _digest(value, label)


def _settlement_state(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string, got {type(value).__name__}")
    text = value.strip().casefold()
    if text not in SETTLEMENT_STATES:
        raise ValueError(
            f"{label} must be one of {', '.join(SETTLEMENT_STATES)}: {value!r}"
        )
    return text


def _wave_id(value: Any) -> str | None:
    if value is None:
        return None
    return _text(value, "wave_id")


def validate_entry(entry: Any, *, index: int | None = None) -> SyncEntry:
    """Validate one synchronization entry and return a :class:`SyncEntry`.

    ``entry`` is a mapping, a :class:`SyncEntry`, or any object exposing
    ``backlog_id`` and ``settlement_state`` (with optional ``graded_job_id``
    and ``contract_digest`` attributes).  ``index``, when given, prefixes
    error messages as ``entries[index]``.  Returns the normalized entry;
    raises :class:`TypeError` or :class:`ValueError` for the first invalid
    field.
    """
    label = "entry" if index is None else f"entries[{index}]"
    if isinstance(entry, SyncEntry):
        raw = entry.to_dict()
    elif isinstance(entry, Mapping):
        raw = {key: entry.get(key) for key in _ENTRY_KEYS}
    elif hasattr(entry, "backlog_id") and hasattr(entry, "settlement_state"):
        raw = {key: getattr(entry, key, None) for key in _ENTRY_KEYS}
    else:
        raise TypeError(f"{label} must be a mapping or SyncEntry")

    backlog_id = _identifier(raw["backlog_id"], f"{label}.backlog_id")
    graded_job_id = _optional_identifier(
        raw["graded_job_id"], f"{label}.graded_job_id"
    )
    contract_digest = _optional_digest(
        raw["contract_digest"], f"{label}.contract_digest"
    )
    if raw["settlement_state"] is None:
        settlement_state = DEFAULT_SETTLEMENT_STATE
    else:
        settlement_state = _settlement_state(
            raw["settlement_state"], f"{label}.settlement_state"
        )

    if settlement_state != PENDING:
        missing = []
        if graded_job_id is None:
            missing.append("graded_job_id")
        if contract_digest is None:
            missing.append("contract_digest")
        if missing:
            raise ValueError(
                f"{label}: settlement_state {settlement_state!r} requires "
                + " and ".join(missing)
            )
    elif graded_job_id is None and contract_digest is not None:
        raise ValueError(f"{label}: contract_digest requires a graded_job_id")
    return SyncEntry(
        backlog_id=backlog_id,
        graded_job_id=graded_job_id,
        contract_digest=contract_digest,
        settlement_state=settlement_state,
    )


def _collect(entries: Any, label: str = "entries") -> list[SyncEntry]:
    """Validate an iterable of entries and reject duplicate ids."""
    if isinstance(entries, (Mapping, str, bytes, bytearray)) or not isinstance(
        entries, Iterable
    ):
        raise TypeError(f"{label} must be an iterable of entries")
    collected: list[SyncEntry] = []
    seen_backlogs: set[str] = set()
    seen_jobs: set[str] = set()
    for index, raw in enumerate(entries):
        item = validate_entry(raw, index=index)
        where = f"{label}[{index}]"
        if item.backlog_id in seen_backlogs:
            raise ValueError(f"{where}: duplicate backlog_id {item.backlog_id!r}")
        seen_backlogs.add(item.backlog_id)
        if item.graded_job_id is not None:
            if item.graded_job_id in seen_jobs:
                raise ValueError(
                    f"{where}: duplicate graded_job_id {item.graded_job_id!r}"
                )
            seen_jobs.add(item.graded_job_id)
        collected.append(item)
    return collected


def validate_state(state: Any) -> tuple[str | None, list[SyncEntry]]:
    """Validate a sync state and return ``(wave_id, entries)``.

    ``state`` may be a mapping as returned by :func:`next_sync_state` or a
    :class:`SyncState`-shaped object exposing ``schema_version``,
    ``wave_id`` and ``entries``.  The returned entries keep their state
    order; duplicates and inconsistent entries are rejected like they are
    for :func:`next_sync_state`.
    """
    if isinstance(state, Mapping):
        unknown = sorted(set(state) - _STATE_KEYS)
        if unknown:
            raise ValueError(f"state: unknown keys {unknown}")
        version = state.get("schema_version")
        raw_wave_id = state.get("wave_id")
        raw_entries = state.get("entries", ())
    elif hasattr(state, "schema_version") and hasattr(state, "entries"):
        version = state.schema_version
        raw_wave_id = getattr(state, "wave_id", None)
        raw_entries = state.entries
    else:
        raise TypeError("state must be a mapping or None")

    if type(version) is not int:
        raise TypeError(
            f"state.schema_version must be the int {SYNC_STATE_SCHEMA_VERSION}: "
            f"{version!r}"
        )
    if version != SYNC_STATE_SCHEMA_VERSION:
        raise ValueError(
            f"state.schema_version must be {SYNC_STATE_SCHEMA_VERSION}: {version!r}"
        )
    return _wave_id(raw_wave_id), _collect(raw_entries, label="state.entries")


def _advance(prior: SyncEntry, item: SyncEntry, where: str) -> SyncEntry:
    """Validate the transition from ``prior`` to ``item`` for one backlog id.

    A recorded remote Graded job id and contract digest are kept verbatim; a
    remote Graded job id recorded without a contract digest may gain its
    digest later while the entry is still pending.  Once settled, the
    settlement state cannot change.
    """
    if prior.graded_job_id is not None and item.graded_job_id != prior.graded_job_id:
        if item.graded_job_id is None:
            raise ValueError(
                f"{where}: backlog_id {item.backlog_id!r} must keep its "
                f"graded_job_id {prior.graded_job_id!r}"
            )
        raise ValueError(
            f"{where}: backlog_id {item.backlog_id!r} is already mapped to "
            f"graded_job_id {prior.graded_job_id!r}"
        )
    if prior.contract_digest is not None and item.contract_digest is None:
        raise ValueError(
            f"{where}: backlog_id {item.backlog_id!r} must keep its contract_digest"
        )
    if (
        prior.contract_digest is not None
        and item.contract_digest is not None
        and not hmac.compare_digest(item.contract_digest, prior.contract_digest)
    ):
        raise ValueError(
            f"{where}: backlog_id {item.backlog_id!r} is already bound to "
            "a different contract_digest"
        )
    settled_change = (
        prior.settlement_state != PENDING
        and item.settlement_state != prior.settlement_state
    )
    if settled_change:
        raise ValueError(
            f"{where}: backlog_id {item.backlog_id!r} is already "
            f"{prior.settlement_state!r} and cannot change settlement_state"
        )
    return item


def next_sync_state(
    state: Mapping[str, Any] | None,
    entries: Iterable[Any] = (),
    *,
    wave_id: str | None = None,
) -> dict[str, Any]:
    """Return the next synchronization state for one project wave.

    ``state`` is the previous state returned by this function, or ``None``
    for a fresh wave.  ``entries`` records the entries of the wave in any
    order.  ``wave_id``, when given, must match the previous state's wave
    id; when omitted it is preserved from the previous state.  Returns a
    new JSON-compatible dictionary; the previous state and the entries are
    never modified.
    """
    if state is None:
        previous_wave_id: str | None = None
        prior_entries: dict[str, SyncEntry] = {}
    else:
        previous_wave_id, loaded = validate_state(state)
        prior_entries = {item.backlog_id: item for item in loaded}

    requested_wave_id = _wave_id(wave_id)
    if (
        previous_wave_id is not None
        and requested_wave_id is not None
        and requested_wave_id != previous_wave_id
    ):
        raise ValueError(
            f"wave_id {requested_wave_id!r} does not match the previous "
            f"wave_id {previous_wave_id!r}"
        )
    effective_wave_id = (
        requested_wave_id if requested_wave_id is not None else previous_wave_id
    )

    items = _collect(entries)
    current: dict[str, SyncEntry] = {}
    for index, item in enumerate(items):
        where = f"entries[{index}]"
        prior = prior_entries.get(item.backlog_id)
        current[item.backlog_id] = (
            item if prior is None else _advance(prior, item, where)
        )

    for backlog_id in prior_entries:
        if backlog_id not in current:
            raise ValueError(
                f"state: backlog_id {backlog_id!r} must be carried into the next state"
            )

    merged = sorted(current.values(), key=lambda entry: entry.backlog_id)
    settled = sum(1 for entry in merged if entry.settlement_state != PENDING)
    return {
        "schema_version": SYNC_STATE_SCHEMA_VERSION,
        "wave_id": effective_wave_id,
        "entries": [entry.to_dict() for entry in merged],
        "counts": {"total": len(merged), "settled": settled},
    }


def summarize_sync_state(entries: Iterable[Any]) -> dict[str, Any]:
    """Summarize the synchronization entries of a wave.

    Returns a dictionary with:

    ``total``
        Number of entries.
    ``settled``
        Number of entries whose settlement state is not ``"pending"``.
    ``pending_no_job``
        Number of ``"pending"`` entries that have no remote Graded job id.
    ``missing_digest``
        Number of entries without a contract digest.
    ``by_state``
        Mapping of each settlement state in :data:`SETTLEMENT_STATES` order
        to the number of entries recording it.

    Entries are validated and de-duplicated exactly like
    :func:`next_sync_state`; the order of the input does not affect the
    result.
    """
    collected = _collect(entries)
    by_state = {name: 0 for name in SETTLEMENT_STATES}
    for item in collected:
        by_state[item.settlement_state] += 1
    return {
        "total": len(collected),
        "settled": sum(count for name, count in by_state.items() if name != PENDING),
        "pending_no_job": sum(
            1
            for item in collected
            if item.settlement_state == PENDING and item.graded_job_id is None
        ),
        "missing_digest": sum(
            1 for item in collected if item.contract_digest is None
        ),
        "by_state": by_state,
    }
