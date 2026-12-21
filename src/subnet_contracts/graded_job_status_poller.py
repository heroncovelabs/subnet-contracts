"""Deterministic Graded job status tracking over gateway poll snapshots.

A client polls the gateway for the status of its Graded jobs.  Each poll
returns a snapshot carrying a job id, a raw gateway status string, and a
monotonically increasing ``sequence`` number.  Polls can arrive out of
order, repeat the same status many times, or skip intermediate states.
:class:`GradedJobStatusTracker` folds those snapshots into a per-job state
machine and emits one clean :class:`LifecycleNotification` for every real
state change, and nothing for repeats or stale polls.

Lifecycle states
----------------
``queued`` -> ``running`` -> ``grading`` -> one terminal state of
``graded``, ``failed`` or ``cancelled``.

Forward moves may skip states (a job first seen as ``grading`` is fine, as
is ``queued`` straight to ``graded``) because a poller can miss short-lived
states.  Backward moves and any change after a terminal state raise
:class:`InvalidTransitionError`.

Snapshot handling
-----------------
* A snapshot whose ``sequence`` is ``<=`` the last accepted sequence for
  that job is stale and ignored (``observe`` returns ``None``).
* A snapshot that maps to the job's current state advances the stored
  sequence but emits no notification.
* Gateway status strings are matched case-insensitively after stripping
  whitespace; known aliases (for example ``"pending"`` or ``"canceled"``)
  map onto the canonical lifecycle states.  Unknown statuses raise
  :class:`ValueError`.

Validation
----------
``job_id`` must be a non-empty string, ``status`` a string, and
``sequence`` a non-negative integer (bools rejected).  Wrong types raise
:class:`TypeError`; bad values raise :class:`ValueError`.  Messages are
prefixed with the offending field name.

The module uses only the Python standard library, never reads the clock,
and never mutates caller inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping, Optional

__all__ = [
    "GradedJobStatusTracker",
    "InvalidTransitionError",
    "JobState",
    "LifecycleNotification",
    "PollSnapshot",
    "track_snapshots",
]


class JobState(str, Enum):
    """Canonical client-facing lifecycle state of a Graded job."""

    QUEUED = "queued"
    RUNNING = "running"
    GRADING = "grading"
    GRADED = "graded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in _TERMINAL_STATES


_TERMINAL_STATES = frozenset({JobState.GRADED, JobState.FAILED, JobState.CANCELLED})

_STATE_RANK: Dict[JobState, int] = {
    JobState.QUEUED: 0,
    JobState.RUNNING: 1,
    JobState.GRADING: 2,
    JobState.GRADED: 3,
    JobState.FAILED: 3,
    JobState.CANCELLED: 3,
}

_GATEWAY_STATUS: Dict[str, JobState] = {
    "pending": JobState.QUEUED,
    "queued": JobState.QUEUED,
    "assigned": JobState.RUNNING,
    "running": JobState.RUNNING,
    "grading": JobState.GRADING,
    "graded": JobState.GRADED,
    "failed": JobState.FAILED,
    "error": JobState.FAILED,
    "cancelled": JobState.CANCELLED,
    "canceled": JobState.CANCELLED,
}

_EVENTS: Dict[JobState, str] = {
    JobState.QUEUED: "job.queued",
    JobState.RUNNING: "job.started",
    JobState.GRADING: "job.grading",
    JobState.GRADED: "job.graded",
    JobState.FAILED: "job.failed",
    JobState.CANCELLED: "job.cancelled",
}

_MESSAGES: Dict[JobState, str] = {
    JobState.QUEUED: "Graded job {job_id} is queued.",
    JobState.RUNNING: "Graded job {job_id} has started running.",
    JobState.GRADING: "Graded job {job_id} is being graded.",
    JobState.GRADED: "Graded job {job_id} has been graded.",
    JobState.FAILED: "Graded job {job_id} has failed.",
    JobState.CANCELLED: "Graded job {job_id} was cancelled.",
}


class InvalidTransitionError(ValueError):
    """Raised when a snapshot would move a job backwards or out of a terminal state."""


def _validate_job_id(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("job_id: must be a string")
    text = value.strip()
    if not text:
        raise ValueError("job_id: must not be empty")
    return text


def _validate_sequence(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("sequence: must be an integer")
    if value < 0:
        raise ValueError("sequence: must be >= 0")
    return value


def _parse_status(value: Any) -> JobState:
    if not isinstance(value, str):
        raise TypeError("status: must be a string")
    key = value.strip().lower()
    try:
        return _GATEWAY_STATUS[key]
    except KeyError:
        raise ValueError(f"status: unknown gateway status {value!r}") from None


@dataclass(frozen=True)
class PollSnapshot:
    """One validated gateway poll result for a single Graded job."""

    job_id: str
    state: JobState
    sequence: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "job_id", _validate_job_id(self.job_id))
        if not isinstance(self.state, JobState):
            raise TypeError("state: must be a JobState")
        _validate_sequence(self.sequence)

    @classmethod
    def from_gateway(cls, job_id: Any, status: Any, sequence: Any) -> "PollSnapshot":
        """Validate raw gateway fields and normalise the status string."""

        return cls(
            job_id=_validate_job_id(job_id),
            state=_parse_status(status),
            sequence=_validate_sequence(sequence),
        )

    @classmethod
    def from_mapping(cls, data: Any) -> "PollSnapshot":
        """Build a snapshot from a mapping with ``job_id``, ``status`` and ``sequence``."""

        if not isinstance(data, Mapping):
            raise TypeError("snapshot: must be a mapping")
        missing = [key for key in ("job_id", "status", "sequence") if key not in data]
        if missing:
            raise ValueError(f"snapshot: missing keys {', '.join(missing)}")
        return cls.from_gateway(data["job_id"], data["status"], data["sequence"])


@dataclass(frozen=True)
class LifecycleNotification:
    """A client-facing notification for one Graded job state change."""

    job_id: str
    event: str
    previous_state: Optional[JobState]
    state: JobState
    sequence: int
    message: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "event": self.event,
            "previous_state": (
                None if self.previous_state is None else self.previous_state.value
            ),
            "state": self.state.value,
            "sequence": self.sequence,
            "message": self.message,
        }


class GradedJobStatusTracker:
    """Per-job state machine turning gateway poll snapshots into notifications."""

    def __init__(self) -> None:
        self._states: Dict[str, JobState] = {}
        self._sequences: Dict[str, int] = {}

    def state(self, job_id: str) -> Optional[JobState]:
        """Return the current lifecycle state of ``job_id``, or ``None`` if unseen."""

        return self._states.get(_validate_job_id(job_id))

    def is_terminal(self, job_id: str) -> bool:
        """Return whether ``job_id`` has reached a terminal state."""

        current = self.state(job_id)
        return current is not None and current.is_terminal

    def observe(self, snapshot: Any) -> Optional[LifecycleNotification]:
        """Apply one snapshot and return its notification, if any.

        ``snapshot`` may be a :class:`PollSnapshot` or a mapping accepted by
        :meth:`PollSnapshot.from_mapping`.  Returns ``None`` for stale or
        repeated snapshots.
        """

        if not isinstance(snapshot, PollSnapshot):
            snapshot = PollSnapshot.from_mapping(snapshot)

        job_id = snapshot.job_id
        last_sequence = self._sequences.get(job_id)
        if last_sequence is not None and snapshot.sequence <= last_sequence:
            return None

        previous = self._states.get(job_id)
        if previous == snapshot.state:
            self._sequences[job_id] = snapshot.sequence
            return None
        if previous is not None:
            if previous.is_terminal:
                raise InvalidTransitionError(
                    f"job {job_id}: cannot leave terminal state "
                    f"{previous.value} for {snapshot.state.value}"
                )
            if _STATE_RANK[snapshot.state] < _STATE_RANK[previous]:
                raise InvalidTransitionError(
                    f"job {job_id}: cannot move back from "
                    f"{previous.value} to {snapshot.state.value}"
                )

        self._states[job_id] = snapshot.state
        self._sequences[job_id] = snapshot.sequence
        return LifecycleNotification(
            job_id=job_id,
            event=_EVENTS[snapshot.state],
            previous_state=previous,
            state=snapshot.state,
            sequence=snapshot.sequence,
            message=_MESSAGES[snapshot.state].format(job_id=job_id),
        )


def track_snapshots(snapshots: Iterable[Any]) -> List[LifecycleNotification]:
    """Fold ``snapshots`` through a fresh tracker and return all notifications."""

    tracker = GradedJobStatusTracker()
    notifications: List[LifecycleNotification] = []
    for snapshot in snapshots:
        notification = tracker.observe(snapshot)
        if notification is not None:
            notifications.append(notification)
    return notifications
