import pytest

from subnet_contracts.graded_job_status_poller import (
    GradedJobStatusTracker,
    InvalidTransitionError,
    JobState,
    LifecycleNotification,
    PollSnapshot,
    track_snapshots,
)


def snap(job_id, status, sequence):
    return {"job_id": job_id, "status": status, "sequence": sequence}


def test_full_lifecycle_emits_one_notification_per_change():
    notes = track_snapshots(
        [
            snap("job-1", "queued", 0),
            snap("job-1", "running", 1),
            snap("job-1", "grading", 2),
            snap("job-1", "graded", 3),
        ]
    )
    assert [n.event for n in notes] == [
        "job.queued",
        "job.started",
        "job.grading",
        "job.graded",
    ]
    assert [n.previous_state for n in notes] == [
        None,
        JobState.QUEUED,
        JobState.RUNNING,
        JobState.GRADING,
    ]
    assert notes[-1].message == "Graded job job-1 has been graded."


def test_repeated_status_is_silent_but_advances_sequence():
    tracker = GradedJobStatusTracker()
    assert tracker.observe(snap("job-1", "running", 1)) is not None
    assert tracker.observe(snap("job-1", "running", 2)) is None
    # Sequence 2 was accepted, so a later-arriving sequence 2 is stale.
    assert tracker.observe(snap("job-1", "grading", 2)) is None
    assert tracker.state("job-1") is JobState.RUNNING


def test_stale_snapshot_is_ignored():
    tracker = GradedJobStatusTracker()
    tracker.observe(snap("job-1", "grading", 5))
    assert tracker.observe(snap("job-1", "queued", 3)) is None
    assert tracker.state("job-1") is JobState.GRADING


def test_forward_skips_are_allowed():
    notes = track_snapshots([snap("job-1", "queued", 0), snap("job-1", "graded", 4)])
    assert [(n.previous_state, n.state) for n in notes] == [
        (None, JobState.QUEUED),
        (JobState.QUEUED, JobState.GRADED),
    ]


def test_first_seen_mid_lifecycle():
    notes = track_snapshots([snap("job-1", "grading", 7)])
    assert notes[0].previous_state is None
    assert notes[0].event == "job.grading"
    assert notes[0].sequence == 7


def test_backward_transition_raises():
    tracker = GradedJobStatusTracker()
    tracker.observe(snap("job-1", "grading", 1))
    with pytest.raises(InvalidTransitionError, match="cannot move back"):
        tracker.observe(snap("job-1", "running", 2))
    assert tracker.state("job-1") is JobState.GRADING


@pytest.mark.parametrize("terminal", ["graded", "failed", "cancelled"])
def test_terminal_state_cannot_change(terminal):
    tracker = GradedJobStatusTracker()
    tracker.observe(snap("job-1", terminal, 1))
    assert tracker.is_terminal("job-1")
    assert tracker.observe(snap("job-1", terminal, 2)) is None
    other = "failed" if terminal != "failed" else "graded"
    with pytest.raises(InvalidTransitionError, match="terminal"):
        tracker.observe(snap("job-1", other, 3))


def test_invalid_transition_is_a_value_error():
    assert issubclass(InvalidTransitionError, ValueError)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("pending", JobState.QUEUED),
        ("  QUEUED ", JobState.QUEUED),
        ("assigned", JobState.RUNNING),
        ("Running", JobState.RUNNING),
        ("error", JobState.FAILED),
        ("canceled", JobState.CANCELLED),
        ("cancelled", JobState.CANCELLED),
    ],
)
def test_gateway_status_aliases(raw, expected):
    assert PollSnapshot.from_gateway("job-1", raw, 0).state is expected


def test_jobs_are_tracked_independently():
    notes = track_snapshots(
        [
            snap("job-a", "queued", 0),
            snap("job-b", "running", 0),
            snap("job-a", "failed", 1),
            snap("job-b", "running", 1),
            snap("job-b", "cancelled", 2),
        ]
    )
    assert [(n.job_id, n.event) for n in notes] == [
        ("job-a", "job.queued"),
        ("job-b", "job.started"),
        ("job-a", "job.failed"),
        ("job-b", "job.cancelled"),
    ]


def test_job_id_is_stripped():
    tracker = GradedJobStatusTracker()
    note = tracker.observe(snap("  job-1 ", "queued", 0))
    assert note.job_id == "job-1"
    assert tracker.state("job-1") is JobState.QUEUED


def test_accepts_poll_snapshot_instances():
    tracker = GradedJobStatusTracker()
    note = tracker.observe(PollSnapshot("job-1", JobState.RUNNING, 3))
    assert note.state is JobState.RUNNING


@pytest.mark.parametrize(
    "args, exc, match",
    [
        (("", JobState.QUEUED, 0), ValueError, "job_id"),
        (("job-1", "queued", 0), TypeError, "state"),
        (("job-1", JobState.QUEUED, -2), ValueError, "sequence"),
    ],
)
def test_poll_snapshot_validates_direct_construction(args, exc, match):
    with pytest.raises(exc, match=match):
        PollSnapshot(*args)


def test_unseen_job_state():
    tracker = GradedJobStatusTracker()
    assert tracker.state("job-x") is None
    assert tracker.is_terminal("job-x") is False


def test_notification_to_dict():
    note = track_snapshots([snap("job-1", "queued", 0), snap("job-1", "running", 1)])[1]
    assert note.to_dict() == {
        "job_id": "job-1",
        "event": "job.started",
        "previous_state": "queued",
        "state": "running",
        "sequence": 1,
        "message": "Graded job job-1 has started running.",
    }
    first = track_snapshots([snap("job-1", "queued", 0)])[0]
    assert first.to_dict()["previous_state"] is None


def test_deterministic_and_inputs_not_mutated():
    snapshots = [snap("job-1", "queued", 0), snap("job-1", "graded", 1)]
    original = [dict(s) for s in snapshots]
    first = track_snapshots(snapshots)
    second = track_snapshots(snapshots)
    assert first == second
    assert all(isinstance(n, LifecycleNotification) for n in first)
    assert snapshots == original


def test_empty_input_yields_no_notifications():
    assert track_snapshots([]) == []


@pytest.mark.parametrize(
    "data, exc, match",
    [
        (["job-1", "queued", 0], TypeError, "snapshot: must be a mapping"),
        ({"job_id": "job-1"}, ValueError, "missing keys status, sequence"),
        (snap(5, "queued", 0), TypeError, "job_id"),
        (snap("   ", "queued", 0), ValueError, "job_id"),
        (snap("job-1", None, 0), TypeError, "status"),
        (snap("job-1", "exploded", 0), ValueError, "unknown gateway status"),
        (snap("job-1", "queued", True), TypeError, "sequence"),
        (snap("job-1", "queued", 1.0), TypeError, "sequence"),
        (snap("job-1", "queued", -1), ValueError, "sequence"),
    ],
)
def test_invalid_snapshots_rejected(data, exc, match):
    tracker = GradedJobStatusTracker()
    with pytest.raises(exc, match=match):
        tracker.observe(data)
    assert tracker.state("job-1") is None
