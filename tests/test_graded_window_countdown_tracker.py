import pytest

from subnet_contracts.graded_window_countdown_tracker import (
    DEFAULT_WINDOW_S,
    CountdownEntry,
    DeliveryRecord,
    build_countdown,
    render_countdown_markdown,
)

NOW = 1_700_000_000


def _record(delivery_id, accepted_at, *, status="accepted", repo_kind="public repo"):
    return DeliveryRecord(
        delivery_id=delivery_id,
        repo_kind=repo_kind,
        status=status,
        accepted_at=accepted_at,
    )


def test_orders_by_nearest_deadline_and_skips_non_accepted():
    deliveries = [
        _record("job-fresh", NOW - 100),
        _record("job-old", NOW - DEFAULT_WINDOW_S + 600, repo_kind="private repo"),
        _record("job-done", NOW - DEFAULT_WINDOW_S + 10, status="disposed"),
        _record("job-closed", NOW - 50, status="closed"),
    ]
    entries = build_countdown(deliveries, NOW)
    assert [entry.delivery_id for entry in entries] == ["job-old", "job-fresh"]
    assert entries[0] == CountdownEntry(
        delivery_id="job-old",
        repo_kind="private repo",
        accepted_at=NOW - DEFAULT_WINDOW_S + 600,
        deadline=NOW + 600,
        remaining_s=600,
        urgency="critical",
    )
    assert entries[1].remaining_s == DEFAULT_WINDOW_S - 100
    assert entries[1].urgency == "ok"


def test_urgency_boundaries_are_inclusive():
    window = 30_000
    deliveries = [
        _record("at-deadline", NOW - window),
        _record("past-deadline", NOW - window - 5),
        _record("critical-edge", NOW - window + 3600),
        _record("warning-edge", NOW - window + 6 * 3600),
        _record("just-ok", NOW - window + 6 * 3600 + 1),
    ]
    entries = build_countdown(deliveries, NOW, window_s=window)
    by_id = {entry.delivery_id: entry for entry in entries}
    assert by_id["at-deadline"].remaining_s == 0
    assert by_id["at-deadline"].urgency == "overdue"
    assert by_id["past-deadline"].remaining_s == 0
    assert by_id["past-deadline"].urgency == "overdue"
    assert by_id["critical-edge"].urgency == "critical"
    assert by_id["warning-edge"].urgency == "warning"
    assert by_id["just-ok"].urgency == "ok"
    assert entries[0].delivery_id == "past-deadline"


def test_ties_break_on_delivery_id_and_output_is_deterministic():
    deliveries = [_record("b", NOW - 10), _record("a", NOW - 10), _record("c", NOW - 10)]
    first = build_countdown(deliveries, NOW)
    second = build_countdown(list(reversed(deliveries)), NOW)
    assert first == second
    assert [entry.delivery_id for entry in first] == ["a", "b", "c"]


def test_does_not_mutate_input_and_accepts_generators():
    deliveries = [_record("x", NOW - 1), _record("y", NOW - 2)]
    snapshot = list(deliveries)
    result = build_countdown((record for record in deliveries), NOW)
    assert deliveries == snapshot
    assert isinstance(result, tuple)
    assert build_countdown([], NOW) == ()


def test_custom_thresholds():
    entries = build_countdown(
        [_record("job", NOW - 50)], NOW, window_s=100, critical_s=10, warning_s=60
    )
    assert entries[0].remaining_s == 50
    assert entries[0].urgency == "warning"


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"delivery_id": 7}, TypeError),
        ({"delivery_id": "  "}, ValueError),
        ({"repo_kind": "shared repo"}, ValueError),
        ({"status": "pending"}, ValueError),
        ({"accepted_at": -1}, ValueError),
        ({"accepted_at": True}, TypeError),
        ({"accepted_at": 1.5}, TypeError),
    ],
)
def test_delivery_record_rejects_invalid_fields(kwargs, error):
    fields = {
        "delivery_id": "job",
        "repo_kind": "public repo",
        "status": "accepted",
        "accepted_at": NOW,
    }
    fields.update(kwargs)
    with pytest.raises(error):
        DeliveryRecord(**fields)


@pytest.mark.parametrize(
    "now, kwargs, error",
    [
        ("now", {}, TypeError),
        (False, {}, TypeError),
        (-5, {}, ValueError),
        (NOW, {"window_s": 0}, ValueError),
        (NOW, {"window_s": 1.0}, TypeError),
        (NOW, {"critical_s": -1}, ValueError),
        (NOW, {"critical_s": 100, "warning_s": 50}, ValueError),
    ],
)
def test_build_countdown_rejects_invalid_arguments(now, kwargs, error):
    with pytest.raises(error):
        build_countdown([], now, **kwargs)


def test_build_countdown_rejects_bad_deliveries():
    with pytest.raises(TypeError):
        build_countdown([{"delivery_id": "job"}], NOW)
    with pytest.raises(ValueError, match="duplicate"):
        build_countdown([_record("dup", NOW - 1), _record("dup", NOW - 2)], NOW)
    with pytest.raises(ValueError, match="later than now"):
        build_countdown([_record("future", NOW + 1)], NOW)


def test_render_markdown_table_and_signature():
    entries = build_countdown(
        [_record("job-1", NOW - DEFAULT_WINDOW_S + 3725, repo_kind="private repo")],
        NOW,
    )
    text = render_countdown_markdown(entries)
    assert text == (
        "# Graded disposition window countdown\n"
        "\n"
        "| Delivery | Repo | Remaining | Urgency |\n"
        "| --- | --- | --- | --- |\n"
        "| job-1 | private repo | 1h 02m 05s | warning |\n"
        "\n"
        "-- The Ormas team\n"
    )


def test_render_markdown_empty_and_invalid():
    text = render_countdown_markdown(())
    assert "No accepted deliveries are awaiting disposition." in text
    assert text.endswith("-- The Ormas team\n")
    with pytest.raises(TypeError):
        render_countdown_markdown(["not an entry"])
