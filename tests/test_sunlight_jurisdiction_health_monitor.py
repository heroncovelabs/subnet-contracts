"""Deterministic tests for the pilot feed fetcher health monitor."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.jurisdiction_health_monitor import (
    HEALTH_LEVELS,
    STATUS_CLASSES,
    monitor_jurisdiction_health,
)
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

AS_OF = "2026-06-15T12:00:00Z"
AS_OF_DT = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _ago(hours):
    return _iso(AS_OF_DT - timedelta(hours=hours))


def _fetch(jurisdiction_id, hours_ago, http_status=200, **extra):
    return {"jurisdiction_id": jurisdiction_id, "fetched_at": _ago(hours_ago), "http_status": http_status, **extra}


def _feed(report, jurisdiction_id):
    (feed,) = [f for f in report["feeds"] if f["jurisdiction_id"] == jurisdiction_id]
    return feed


def _all_fresh():
    return [_fetch(j.jurisdiction_id, 1) for j in PILOT_JURISDICTIONS]


# --- roster coverage ---------------------------------------------------------


def test_covers_all_twenty_locked_pilot_feeds_in_roster_order():
    report = monitor_jurisdiction_health([], as_of=AS_OF)
    ids = [f["jurisdiction_id"] for f in report["feeds"]]
    assert len(ids) == 20
    assert ids == [j.jurisdiction_id for j in PILOT_JURISDICTIONS]
    assert {f["state"] for f in report["feeds"]} == {"NY", "SC", "FL", "WY", None}
    for feed, jurisdiction in zip(report["feeds"], PILOT_JURISDICTIONS):
        assert feed["name"] == jurisdiction.name
        assert feed["tier"] == jurisdiction.tier
        assert feed["cadence_hours"] == (168 if jurisdiction.tier == "local" else 24)


def test_all_fresh_clean_fetches_are_healthy():
    report = monitor_jurisdiction_health(_all_fresh(), as_of=AS_OF)
    assert report["counts"] == {"healthy": 20, "degraded": 0, "down": 0}
    assert report["as_of"] == AS_OF
    assert report["failing_multiplier"] == 2
    assert report["history_limit"] == 10
    for feed in report["feeds"]:
        assert feed["health"] == "healthy"
        assert feed["reasons"] == []
        assert feed["freshness"] == "ok"
        assert feed["status_history"] == [200]
        assert feed["age_hours"] == 1.0
        assert feed["last_fetch_at"] == feed["last_success_at"] == _ago(1)


def test_no_fetches_is_all_down():
    report = monitor_jurisdiction_health([], as_of=AS_OF)
    assert report["counts"] == {"healthy": 0, "degraded": 0, "down": 20}
    feed = report["feeds"][0]
    assert feed["last_fetch_at"] is None
    assert feed["last_success_at"] is None
    assert feed["age_hours"] is None
    assert feed["freshness"] == "failing"
    assert feed["fetch_count"] == 0
    assert feed["status_history"] == []
    assert feed["status_counts"] == {c: 0 for c in STATUS_CLASSES}
    assert feed["reasons"] == ["no successful fetch"]


def test_public_constants():
    assert HEALTH_LEVELS == ("healthy", "degraded", "down")
    assert STATUS_CLASSES == ("1xx", "2xx", "3xx", "4xx", "5xx", "network_error")


# --- freshness ---------------------------------------------------------------


def test_freshness_boundaries_for_daily_feed():
    at_cadence = monitor_jurisdiction_health([_fetch("state-fl", 24)], as_of=AS_OF)
    assert _feed(at_cadence, "state-fl")["freshness"] == "ok"

    stale = monitor_jurisdiction_health([_fetch("state-fl", 25)], as_of=AS_OF)
    feed = _feed(stale, "state-fl")
    assert feed["freshness"] == "stale"
    assert feed["health"] == "degraded"
    assert feed["reasons"] == ["freshness stale"]

    at_limit = monitor_jurisdiction_health([_fetch("state-fl", 48)], as_of=AS_OF)
    assert _feed(at_limit, "state-fl")["freshness"] == "stale"

    failing = monitor_jurisdiction_health([_fetch("state-fl", 49)], as_of=AS_OF)
    feed = _feed(failing, "state-fl")
    assert feed["freshness"] == "failing"
    assert feed["health"] == "down"
    assert feed["reasons"] == ["freshness failing"]


def test_local_feeds_use_weekly_cadence():
    report = monitor_jurisdiction_health([_fetch("wy-town-jackson", 100)], as_of=AS_OF)
    assert _feed(report, "wy-town-jackson")["freshness"] == "ok"


def test_failing_multiplier_widens_stale_window():
    report = monitor_jurisdiction_health([_fetch("fed-ruleclock", 60)], as_of=AS_OF, failing_multiplier=3)
    assert _feed(report, "fed-ruleclock")["freshness"] == "stale"
    report = monitor_jurisdiction_health([_fetch("fed-ruleclock", 60)], as_of=AS_OF, failing_multiplier=2.5)
    assert _feed(report, "fed-ruleclock")["freshness"] == "stale"
    report = monitor_jurisdiction_health([_fetch("fed-ruleclock", 61)], as_of=AS_OF, failing_multiplier=2.5)
    assert _feed(report, "fed-ruleclock")["freshness"] == "failing"


def test_freshness_uses_last_successful_fetch_only():
    fetches = [_fetch("state-ny", 30), _fetch("state-ny", 1, 503)]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "state-ny")
    assert feed["last_fetch_at"] == _ago(1)
    assert feed["last_success_at"] == _ago(30)
    assert feed["age_hours"] == 30.0
    assert feed["freshness"] == "stale"
    assert feed["health"] == "degraded"
    assert feed["reasons"] == ["freshness stale", "1 consecutive failed fetch(es)"]


# --- HTTP status history -----------------------------------------------------


def test_status_history_is_chronological_and_classified():
    fetches = [
        _fetch("cd-sc-01", 2, 503),
        _fetch("cd-sc-01", 5, 200),
        _fetch("cd-sc-01", 1, None),
        _fetch("cd-sc-01", 4, 301),
        _fetch("cd-sc-01", 3, 404),
    ]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "cd-sc-01")
    assert feed["status_history"] == [200, 301, 404, 503, None]
    assert feed["fetch_count"] == 5
    assert feed["status_counts"] == {"1xx": 0, "2xx": 1, "3xx": 1, "4xx": 1, "5xx": 1, "network_error": 1}
    assert feed["consecutive_failures"] == 4
    assert feed["health"] == "degraded"


def test_recovery_resets_consecutive_failures():
    fetches = [_fetch("state-sc", 3, 500), _fetch("state-sc", 2, 500), _fetch("state-sc", 1, 204)]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "state-sc")
    assert feed["consecutive_failures"] == 0
    assert feed["health"] == "healthy"


def test_history_limit_keeps_most_recent_statuses():
    fetches = [_fetch("cd-ny-12", hours, 200 if hours % 2 else 500) for hours in range(20, 0, -1)]
    report = monitor_jurisdiction_health(fetches, as_of=AS_OF, history_limit=3)
    feed = _feed(report, "cd-ny-12")
    assert report["history_limit"] == 3
    assert feed["status_history"] == [200, 500, 200]
    assert feed["fetch_count"] == 20
    assert feed["status_counts"]["2xx"] == 10
    assert feed["status_counts"]["5xx"] == 10


def test_same_timestamp_keeps_input_order():
    fetches = [_fetch("cd-wy-al", 1, 200), _fetch("cd-wy-al", 1, 502)]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "cd-wy-al")
    assert feed["status_history"] == [200, 502]
    assert feed["consecutive_failures"] == 1


def test_only_failures_is_down():
    fetches = [_fetch("fed-contracttrail", 2, 429), _fetch("fed-contracttrail", 1, None)]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "fed-contracttrail")
    assert feed["health"] == "down"
    assert feed["last_fetch_at"] == _ago(1)
    assert feed["last_success_at"] is None
    assert feed["reasons"] == ["no successful fetch", "2 consecutive failed fetch(es)"]


# --- parser drift ------------------------------------------------------------


def test_parser_drift_on_latest_success_degrades_feed():
    fetches = [
        _fetch("ny-county-suffolk", 3),
        _fetch("ny-county-suffolk", 2, parser_warnings=["missing field: agenda_url"]),
        _fetch("ny-county-suffolk", 1, parser_warnings=["missing field: agenda_url", "unknown column: Item"]),
    ]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "ny-county-suffolk")
    assert feed["drift_warnings"] == ["missing field: agenda_url", "unknown column: Item"]
    assert feed["drift_streak"] == 2
    assert feed["health"] == "degraded"
    assert feed["reasons"] == ["parser drift on 2 consecutive successful fetch(es)"]


def test_clean_latest_success_clears_drift():
    fetches = [
        _fetch("ny-town-tuxedo", 2, parser_warnings=["unexpected table layout"]),
        _fetch("ny-town-tuxedo", 1),
    ]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "ny-town-tuxedo")
    assert feed["drift_warnings"] == []
    assert feed["drift_streak"] == 0
    assert feed["health"] == "healthy"


def test_drift_ignores_warnings_on_failed_fetches():
    fetches = [
        _fetch("sc-town-bluffton", 2, parser_warnings=["selector not found"]),
        _fetch("sc-town-bluffton", 1, 500, parser_warnings=["empty body"]),
    ]
    feed = _feed(monitor_jurisdiction_health(fetches, as_of=AS_OF), "sc-town-bluffton")
    assert feed["drift_warnings"] == ["selector not found"]
    assert feed["drift_streak"] == 1
    assert feed["reasons"] == [
        "1 consecutive failed fetch(es)",
        "parser drift on 1 consecutive successful fetch(es)",
    ]


# --- inputs and determinism --------------------------------------------------


def test_accepts_datetimes_and_offsets():
    fetch = {
        "jurisdiction_id": "state-wy",
        "fetched_at": datetime(2026, 6, 15, 7, tzinfo=timezone(timedelta(hours=-4))),
        "http_status": 200,
    }
    report = monitor_jurisdiction_health([fetch], as_of=AS_OF_DT)
    feed = _feed(report, "state-wy")
    assert report["as_of"] == AS_OF
    assert feed["last_success_at"] == "2026-06-15T11:00:00Z"
    assert feed["age_hours"] == 1.0


def test_inputs_are_not_mutated_and_output_is_deterministic():
    fetches = _all_fresh() + [_fetch("state-ny", 2, 500, parser_warnings=["x"])]
    snapshot = copy.deepcopy(fetches)
    first = monitor_jurisdiction_health(fetches, as_of=AS_OF)
    second = monitor_jurisdiction_health(list(reversed(fetches)), as_of=AS_OF)
    assert fetches == snapshot
    assert first == second


def test_accepts_generator_input():
    report = monitor_jurisdiction_health((f for f in _all_fresh()), as_of=AS_OF)
    assert report["counts"]["healthy"] == 20


@pytest.mark.parametrize(
    "fetches, error",
    [
        ({"jurisdiction_id": "state-ny"}, TypeError),
        ("state-ny", TypeError),
        (None, TypeError),
        (["not a mapping"], TypeError),
        ([{"fetched_at": AS_OF, "http_status": 200}], ValueError),
        ([{"jurisdiction_id": "state-ny", "http_status": 200}], ValueError),
        ([{"jurisdiction_id": "state-ny", "fetched_at": AS_OF}], ValueError),
        ([_fetch("ca-city-nowhere", 1)], KeyError),
        ([_fetch("state-ny", 1, True)], TypeError),
        ([_fetch("state-ny", 1, "200")], TypeError),
        ([_fetch("state-ny", 1, 99)], ValueError),
        ([_fetch("state-ny", 1, 600)], ValueError),
        ([_fetch("state-ny", 1, parser_warnings="drift")], TypeError),
        ([_fetch("state-ny", 1, parser_warnings=[1])], TypeError),
        ([_fetch("state-ny", -1)], ValueError),
        ([{"jurisdiction_id": "state-ny", "fetched_at": "2026-06-15T10:00:00", "http_status": 200}], ValueError),
        ([{"jurisdiction_id": "state-ny", "fetched_at": "yesterday", "http_status": 200}], ValueError),
        ([{"jurisdiction_id": "state-ny", "fetched_at": 1718000000, "http_status": 200}], TypeError),
    ],
)
def test_rejects_invalid_fetches(fetches, error):
    with pytest.raises(error):
        monitor_jurisdiction_health(fetches, as_of=AS_OF)


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"failing_multiplier": True}, TypeError),
        ({"failing_multiplier": "2"}, TypeError),
        ({"failing_multiplier": 0.5}, ValueError),
        ({"failing_multiplier": float("inf")}, ValueError),
        ({"history_limit": 0}, ValueError),
        ({"history_limit": 2.0}, TypeError),
        ({"history_limit": False}, TypeError),
    ],
)
def test_rejects_invalid_options(kwargs, error):
    with pytest.raises(error):
        monitor_jurisdiction_health([], as_of=AS_OF, **kwargs)


def test_rejects_naive_as_of():
    with pytest.raises(ValueError):
        monitor_jurisdiction_health([], as_of="2026-06-15T12:00:00")
