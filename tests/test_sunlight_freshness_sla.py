"""Deterministic tests for the source capture freshness SLA audit."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.freshness_sla import TIER_CADENCE_HOURS, evaluate_source_freshness
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

AS_OF = "2026-06-15T12:00:00Z"
AS_OF_DT = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _ago(hours, **extra):
    return _iso(AS_OF_DT - timedelta(hours=hours, **extra))


def _row(report, jurisdiction_id):
    (row,) = [r for r in report["rows"] if r["jurisdiction_id"] == jurisdiction_id]
    return row


def _all_fresh():
    return [{"jurisdiction_id": j.jurisdiction_id, "captured_at": _ago(1)} for j in PILOT_JURISDICTIONS]


# --- cadences and roster coverage ------------------------------------------


def test_tier_cadences():
    assert dict(TIER_CADENCE_HOURS) == {"federal": 24, "state": 24, "local": 168}


def test_every_pilot_jurisdiction_has_a_row_in_roster_order():
    report = evaluate_source_freshness([], as_of=AS_OF)
    assert [r["jurisdiction_id"] for r in report["rows"]] == [j.jurisdiction_id for j in PILOT_JURISDICTIONS]
    for row, jurisdiction in zip(report["rows"], PILOT_JURISDICTIONS):
        assert row["tier"] == jurisdiction.tier
        assert row["name"] == jurisdiction.name
        assert row["cadence_hours"] == TIER_CADENCE_HOURS[jurisdiction.tier]


def test_all_fresh_is_all_ok():
    report = evaluate_source_freshness(_all_fresh(), as_of=AS_OF)
    assert report["counts"] == {"ok": len(PILOT_JURISDICTIONS), "stale": 0, "failing": 0}
    assert report["as_of"] == AS_OF
    assert report["failing_multiplier"] == 2


def test_no_captures_is_all_failing():
    report = evaluate_source_freshness([], as_of=AS_OF)
    assert report["counts"] == {"ok": 0, "stale": 0, "failing": len(PILOT_JURISDICTIONS)}
    for row in report["rows"]:
        assert row["last_success_at"] is None
        assert row["age_hours"] is None
        assert row["failures_since_success"] == 0


# --- classification ----------------------------------------------------------


def test_full_row_shape():
    report = evaluate_source_freshness(
        [{"jurisdiction_id": "state-ny", "captured_at": _ago(30)}], as_of=AS_OF
    )
    assert _row(report, "state-ny") == {
        "jurisdiction_id": "state-ny",
        "name": "State of New York",
        "tier": "state",
        "cadence_hours": 24,
        "last_success_at": "2026-06-14T06:00:00Z",
        "age_hours": 30.0,
        "failures_since_success": 0,
        "status": "stale",
    }


@pytest.mark.parametrize(
    "jurisdiction_id, hours, status",
    [
        ("state-fl", 24, "ok"),
        ("state-fl", 25, "stale"),
        ("state-fl", 48, "stale"),
        ("state-fl", 49, "failing"),
        ("fed-ruleclock", 23, "ok"),
        ("cd-ny-18", 47, "stale"),
        ("ny-town-tuxedo", 30, "ok"),
        ("ny-town-tuxedo", 168, "ok"),
        ("ny-town-tuxedo", 169, "stale"),
        ("wy-county-teton", 336, "stale"),
        ("wy-county-teton", 337, "failing"),
    ],
)
def test_tier_thresholds(jurisdiction_id, hours, status):
    report = evaluate_source_freshness(
        [{"jurisdiction_id": jurisdiction_id, "captured_at": _ago(hours)}], as_of=AS_OF
    )
    assert _row(report, jurisdiction_id)["status"] == status


def test_one_microsecond_past_cadence_is_stale():
    captured = _ago(24, microseconds=1)
    report = evaluate_source_freshness([{"jurisdiction_id": "state-sc", "captured_at": captured}], as_of=AS_OF)
    assert _row(report, "state-sc")["status"] == "stale"


def test_capture_at_as_of_is_ok_with_zero_age():
    report = evaluate_source_freshness([{"jurisdiction_id": "state-wy", "captured_at": AS_OF}], as_of=AS_OF)
    row = _row(report, "state-wy")
    assert row["age_hours"] == 0.0
    assert row["status"] == "ok"


def test_latest_success_wins_regardless_of_input_order():
    captures = [
        {"jurisdiction_id": "cd-sc-01", "captured_at": _ago(2)},
        {"jurisdiction_id": "cd-sc-01", "captured_at": _ago(100)},
    ]
    forward = evaluate_source_freshness(captures, as_of=AS_OF)
    backward = evaluate_source_freshness(list(reversed(captures)), as_of=AS_OF)
    assert forward == backward
    assert _row(forward, "cd-sc-01")["age_hours"] == 2.0


def test_failed_attempts_do_not_refresh_and_are_counted():
    captures = [
        {"jurisdiction_id": "state-ny", "captured_at": _ago(60)},
        {"jurisdiction_id": "state-ny", "captured_at": _ago(70), "success": False},
        {"jurisdiction_id": "state-ny", "captured_at": _ago(30), "success": False},
        {"jurisdiction_id": "state-ny", "captured_at": _ago(1), "success": False},
    ]
    row = _row(evaluate_source_freshness(captures, as_of=AS_OF), "state-ny")
    assert row["age_hours"] == 60.0
    assert row["failures_since_success"] == 2
    assert row["status"] == "failing"


def test_only_failed_attempts_is_failing():
    captures = [{"jurisdiction_id": "sc-town-bluffton", "captured_at": _ago(1), "success": False}]
    row = _row(evaluate_source_freshness(captures, as_of=AS_OF), "sc-town-bluffton")
    assert row["status"] == "failing"
    assert row["last_success_at"] is None
    assert row["failures_since_success"] == 1


def test_custom_failing_multiplier():
    captures = [{"jurisdiction_id": "state-ny", "captured_at": _ago(30)}]
    assert _row(evaluate_source_freshness(captures, as_of=AS_OF, failing_multiplier=1), "state-ny")["status"] == "failing"
    assert _row(evaluate_source_freshness(captures, as_of=AS_OF, failing_multiplier=1.25), "state-ny")["status"] == "stale"


def test_timezone_offsets_are_normalized():
    captures = [{"jurisdiction_id": "state-fl", "captured_at": "2026-06-15T06:00:00-04:00"}]
    report = evaluate_source_freshness(captures, as_of=AS_OF_DT.astimezone(timezone(timedelta(hours=5))))
    row = _row(report, "state-fl")
    assert report["as_of"] == AS_OF
    assert row["last_success_at"] == "2026-06-15T10:00:00Z"
    assert row["age_hours"] == 2.0


def test_mixed_counts():
    captures = _all_fresh()
    captures[0]["captured_at"] = _ago(200)  # local, stale
    captures[-1]["captured_at"] = _ago(100)  # federal, failing
    report = evaluate_source_freshness(captures, as_of=AS_OF)
    assert report["counts"] == {"ok": len(PILOT_JURISDICTIONS) - 2, "stale": 1, "failing": 1}


# --- table -------------------------------------------------------------------


def test_table_lists_every_source_with_status():
    captures = [{"jurisdiction_id": "state-ny", "captured_at": _ago(30, minutes=30)}]
    table = evaluate_source_freshness(captures, as_of=AS_OF)["table"]
    lines = table.splitlines()
    assert lines[0].split() == ["JURISDICTION", "TIER", "CADENCE_H", "LAST_SUCCESS", "AGE_H", "FAILURES", "STATUS"]
    assert len(lines) == len(PILOT_JURISDICTIONS) + 1
    (ny_line,) = [line for line in lines if line.startswith("state-ny ")]
    assert ny_line.split() == ["state-ny", "state", "24", "2026-06-14T05:30:00Z", "30.50", "0", "stale"]
    (never_line,) = [line for line in lines if line.startswith("state-fl ")]
    assert never_line.split() == ["state-fl", "state", "24", "-", "-", "0", "failing"]


def test_table_columns_are_aligned():
    lines = evaluate_source_freshness(_all_fresh(), as_of=AS_OF)["table"].splitlines()
    status_column = lines[0].index("STATUS")
    assert all(line[status_column:].strip() in {"STATUS", "ok"} for line in lines)


# --- determinism and input handling -----------------------------------------


def test_deterministic_and_does_not_mutate_input():
    captures = _all_fresh()
    snapshot = copy.deepcopy(captures)
    first = evaluate_source_freshness(captures, as_of=AS_OF)
    second = evaluate_source_freshness(iter(captures), as_of=AS_OF)
    assert first == second
    assert captures == snapshot


def test_unknown_jurisdiction_raises_key_error():
    with pytest.raises(KeyError):
        evaluate_source_freshness([{"jurisdiction_id": "xx-nowhere", "captured_at": AS_OF}], as_of=AS_OF)


def test_capture_after_as_of_rejected():
    with pytest.raises(ValueError, match="later than as_of"):
        evaluate_source_freshness([{"jurisdiction_id": "state-ny", "captured_at": _ago(-1)}], as_of=AS_OF)


@pytest.mark.parametrize(
    "captured_at, error",
    [
        ("2026-06-15T10:00:00", ValueError),
        ("not-a-date", ValueError),
        (1_750_000_000, TypeError),
    ],
)
def test_bad_captured_at(captured_at, error):
    with pytest.raises(error):
        evaluate_source_freshness([{"jurisdiction_id": "state-ny", "captured_at": captured_at}], as_of=AS_OF)


def test_naive_as_of_rejected():
    with pytest.raises(ValueError, match="timezone"):
        evaluate_source_freshness([], as_of="2026-06-15T12:00:00")


@pytest.mark.parametrize("captures", [{"jurisdiction_id": "state-ny"}, "state-ny", b"x"])
def test_captures_must_be_iterable_of_mappings(captures):
    with pytest.raises(TypeError):
        evaluate_source_freshness(captures, as_of=AS_OF)


def test_non_mapping_capture_rejected():
    with pytest.raises(TypeError, match="capture 0"):
        evaluate_source_freshness([("state-ny", AS_OF)], as_of=AS_OF)


@pytest.mark.parametrize("missing", ["jurisdiction_id", "captured_at"])
def test_missing_key_rejected(missing):
    capture = {"jurisdiction_id": "state-ny", "captured_at": AS_OF}
    del capture[missing]
    with pytest.raises(ValueError, match=missing):
        evaluate_source_freshness([capture], as_of=AS_OF)


def test_non_bool_success_rejected():
    with pytest.raises(TypeError, match="success"):
        evaluate_source_freshness(
            [{"jurisdiction_id": "state-ny", "captured_at": AS_OF, "success": "yes"}], as_of=AS_OF
        )


@pytest.mark.parametrize(
    "multiplier, error",
    [(0.5, ValueError), (float("inf"), ValueError), (float("nan"), ValueError), (True, TypeError), ("2", TypeError)],
)
def test_bad_failing_multiplier(multiplier, error):
    with pytest.raises(error):
        evaluate_source_freshness([], as_of=AS_OF, failing_multiplier=multiplier)
