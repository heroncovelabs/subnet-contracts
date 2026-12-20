"""Deterministic tests for the FOIA response SLA tracker."""

import copy
from dataclasses import FrozenInstanceError
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.foia_response_sla_tracker import (
    DEFAULT_AT_RISK_BUSINESS_DAYS,
    DEFAULT_SLA_BUSINESS_DAYS,
    SLA_STATUSES,
    STATUS_AT_RISK,
    STATUS_BREACHED,
    STATUS_ON_TIME,
    FoiaSlaRecord,
    trackFoiaResponseSla,
)

# 2026-06-01 is a Monday; 20 business days later is Monday 2026-06-29.
RECEIVED = "2026-06-01"


def _request(request_id="R-1", received_date=RECEIVED, **extra):
    record = {"request_id": request_id, "received_date": received_date}
    record.update(extra)
    return record


def _one(asOf, **extra):
    (record,) = trackFoiaResponseSla([_request(**extra)], asOf)
    return record


# --- constants --------------------------------------------------------------


def test_constants():
    assert SLA_STATUSES == ("on_time", "at_risk", "breached")
    assert (STATUS_ON_TIME, STATUS_AT_RISK, STATUS_BREACHED) == SLA_STATUSES
    assert DEFAULT_SLA_BUSINESS_DAYS == 20
    assert DEFAULT_AT_RISK_BUSINESS_DAYS == 5


# --- statutory clock --------------------------------------------------------


def test_due_date_counts_business_days_after_receipt():
    record = _one("2026-06-01")
    assert record.due_date == date(2026, 6, 29)
    assert record.allowed_business_days == 20
    assert record.business_days_elapsed == 0
    assert record.business_days_remaining == 20
    assert record.status == STATUS_ON_TIME


def test_weekend_receipt_starts_clock_on_next_business_day():
    record = _one("2026-06-06", received_date="2026-06-06")
    assert record.due_date == date(2026, 7, 3)


def test_holidays_push_due_date():
    record = _one("2026-06-01", holidays=["2026-06-19", date(2026, 6, 20)])
    assert record.due_date == date(2026, 6, 30)


def test_extension_adds_business_days():
    record = _one("2026-06-01", extension_business_days=10)
    assert record.allowed_business_days == 30
    assert record.due_date == date(2026, 7, 13)


def test_custom_sla_period():
    record = _one("2026-06-01", sla_business_days=5)
    assert record.due_date == date(2026, 6, 8)


# --- classification ---------------------------------------------------------


def test_open_request_outside_risk_window_is_on_time():
    record = _one("2026-06-19")
    assert record.business_days_elapsed == 14
    assert record.business_days_remaining == 6
    assert record.status == STATUS_ON_TIME
    assert record.days_overdue == 0


def test_open_request_inside_risk_window_is_at_risk():
    record = _one("2026-06-22")
    assert record.business_days_remaining == 5
    assert record.status == STATUS_AT_RISK


def test_open_request_on_due_date_is_at_risk():
    record = _one("2026-06-29")
    assert record.business_days_remaining == 0
    assert record.status == STATUS_AT_RISK
    assert record.days_overdue == 0


def test_custom_at_risk_threshold():
    assert _one("2026-06-22", at_risk_business_days=4).status == STATUS_ON_TIME
    assert _one("2026-06-29", at_risk_business_days=0).status == STATUS_AT_RISK


def test_open_request_past_due_date_is_breached():
    record = _one("2026-07-06")
    assert record.status == STATUS_BREACHED
    assert record.business_days_elapsed == 25
    assert record.business_days_remaining == -5
    assert record.days_overdue == 7


def test_open_request_breached_on_weekend_after_due_date():
    record = _one("2026-06-27", sla_business_days=15)
    assert record.due_date == date(2026, 6, 22)
    assert record.status == STATUS_BREACHED
    assert record.days_overdue == 5


def test_response_on_due_date_is_on_time():
    record = _one("2026-08-01", responded_date="2026-06-29")
    assert record.responded is True
    assert record.status == STATUS_ON_TIME
    assert record.business_days_remaining == 0
    assert record.days_overdue == 0


def test_response_inside_risk_window_is_on_time_not_at_risk():
    record = _one("2026-06-26", responded_date="2026-06-26")
    assert record.business_days_remaining == 1
    assert record.status == STATUS_ON_TIME


def test_late_response_is_breached_regardless_of_asof():
    record = _one("2026-09-01", responded_date="2026-07-04")
    assert record.status == STATUS_BREACHED
    assert record.business_days_elapsed == 24
    assert record.business_days_remaining == -4
    assert record.days_overdue == 5


def test_same_day_response():
    record = _one(RECEIVED, responded_date=RECEIVED)
    assert record.status == STATUS_ON_TIME
    assert record.business_days_elapsed == 0


# --- output -----------------------------------------------------------------


def test_records_sorted_by_due_date_then_request_id():
    requests = [
        _request("R-3", "2026-06-03"),
        _request("R-2"),
        _request("R-1", extension_business_days=10),
        _request("R-0"),
    ]
    records = trackFoiaResponseSla(requests, "2026-06-10")
    assert [record.request_id for record in records] == ["R-0", "R-2", "R-3", "R-1"]


def test_mixed_batch_is_deterministic_and_does_not_mutate_input():
    requests = [
        _request("open-safe", "2026-06-20"),
        _request("open-risk", agency="  Dept   of  Records "),
        _request("late", "2026-05-01", responded_date="2026-06-20"),
        _request("done", "2026-05-01", responded_date="2026-05-15", holidays=("2026-05-25",)),
    ]
    snapshot = copy.deepcopy(requests)
    first = trackFoiaResponseSla(requests, date(2026, 6, 23))
    second = trackFoiaResponseSla(iter(requests), "2026-06-23")
    assert first == second
    assert requests == snapshot
    statuses = {record.request_id: record.status for record in first}
    assert statuses == {
        "open-safe": STATUS_ON_TIME,
        "open-risk": STATUS_AT_RISK,
        "late": STATUS_BREACHED,
        "done": STATUS_ON_TIME,
    }
    agencies = {record.request_id: record.agency for record in first}
    assert agencies["open-risk"] == "Dept of Records"
    assert agencies["late"] is None


def test_empty_input_returns_empty_list():
    assert trackFoiaResponseSla([], "2026-06-01") == []


def test_to_dict_and_frozen_record():
    record = _one("2026-06-30", agency="DOJ", responded_date="2026-06-30")
    assert isinstance(record, FoiaSlaRecord)
    assert record.to_dict() == {
        "request_id": "R-1",
        "agency": "DOJ",
        "received_date": "2026-06-01",
        "due_date": "2026-06-29",
        "responded_date": "2026-06-30",
        "responded": True,
        "allowed_business_days": 20,
        "business_days_elapsed": 21,
        "business_days_remaining": -1,
        "days_overdue": 1,
        "status": "breached",
    }
    assert _one("2026-06-02").to_dict()["responded_date"] is None
    with pytest.raises(FrozenInstanceError):
        record.status = STATUS_ON_TIME


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("requests", [{"request_id": "R-1"}, "R-1", b"R-1", 42])
def test_rejects_non_iterable_container(requests):
    with pytest.raises(TypeError):
        trackFoiaResponseSla(requests, RECEIVED)


@pytest.mark.parametrize("asOf", [None, 20260601, datetime(2026, 6, 1)])
def test_rejects_bad_asof_type(asOf):
    with pytest.raises(TypeError):
        trackFoiaResponseSla([], asOf)


def test_rejects_bad_asof_string():
    with pytest.raises(ValueError, match="asOf"):
        trackFoiaResponseSla([], "06/01/2026")


def test_rejects_non_mapping_request():
    with pytest.raises(TypeError, match=r"requests\[0\]"):
        trackFoiaResponseSla([("R-1", RECEIVED)], RECEIVED)


@pytest.mark.parametrize("key", ["request_id", "received_date"])
def test_rejects_missing_required_field(key):
    request = _request()
    del request[key]
    with pytest.raises(ValueError, match=key):
        trackFoiaResponseSla([request], RECEIVED)


@pytest.mark.parametrize(
    ("extra", "error"),
    [
        ({"request_id": "   "}, ValueError),
        ({"request_id": 7}, TypeError),
        ({"agency": ""}, ValueError),
        ({"received_date": "2026-13-01"}, ValueError),
        ({"responded_date": 5}, TypeError),
        ({"sla_business_days": 0}, ValueError),
        ({"sla_business_days": True}, TypeError),
        ({"sla_business_days": 20.0}, TypeError),
        ({"extension_business_days": -1}, ValueError),
        ({"at_risk_business_days": -1}, ValueError),
        ({"holidays": "2026-06-19"}, TypeError),
        ({"holidays": ["not-a-date"]}, ValueError),
    ],
)
def test_rejects_malformed_fields(extra, error):
    with pytest.raises(error):
        trackFoiaResponseSla([_request(**extra)], "2026-07-01")


def test_rejects_receipt_after_asof():
    with pytest.raises(ValueError, match="later than asOf"):
        trackFoiaResponseSla([_request()], "2026-05-31")


def test_rejects_response_before_receipt():
    with pytest.raises(ValueError, match="earlier than received_date"):
        trackFoiaResponseSla([_request(responded_date="2026-05-31")], "2026-06-30")


def test_rejects_response_after_asof():
    with pytest.raises(ValueError, match="later than asOf"):
        trackFoiaResponseSla([_request(responded_date="2026-07-01")], "2026-06-30")


def test_rejects_duplicate_request_id():
    with pytest.raises(ValueError, match="duplicate request_id 'R-1'"):
        trackFoiaResponseSla([_request(), _request(" R-1 ")], "2026-06-30")
