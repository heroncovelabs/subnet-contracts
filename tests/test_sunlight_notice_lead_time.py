"""Deterministic tests for open-meetings notice lead time measurement."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.notice_lead_time import (
    evaluate_notice_lead_time,
    summarize_notice_compliance,
)

START = "2026-03-10T18:00:00Z"


# --- evaluate_notice_lead_time ------------------------------------------


def test_met_with_more_than_minimum():
    result = evaluate_notice_lead_time("2026-03-08T12:00:00Z", START, minimum_hours=24, meeting_id="m-1")
    assert result == {
        "meeting_id": "m-1",
        "published_at": "2026-03-08T12:00:00Z",
        "meeting_start": "2026-03-10T18:00:00Z",
        "minimum_hours": 24,
        "lead_time_hours": 54.0,
        "shortfall_hours": 0.0,
        "status": "met",
    }


def test_exactly_minimum_is_met():
    result = evaluate_notice_lead_time("2026-03-09T18:00:00Z", START, minimum_hours=24)
    assert result["lead_time_hours"] == 24.0
    assert result["status"] == "met"


def test_one_microsecond_short_is_late():
    result = evaluate_notice_lead_time("2026-03-09T18:00:00.000001Z", START, minimum_hours=24)
    assert result["status"] == "late"
    assert result["shortfall_hours"] == pytest.approx(1 / 3_600_000_000)


def test_late_reports_shortfall():
    result = evaluate_notice_lead_time("2026-03-09T06:00:00Z", START, minimum_hours=48)
    assert result["status"] == "late"
    assert result["lead_time_hours"] == 36.0
    assert result["shortfall_hours"] == 12.0


@pytest.mark.parametrize(
    ("minimum", "expected"),
    [(24, "met"), (48, "met"), (72, "late")],
)
def test_configurable_statutory_minimums(minimum, expected):
    result = evaluate_notice_lead_time("2026-03-08T18:00:00Z", START, minimum_hours=minimum)
    assert result["lead_time_hours"] == 48.0
    assert result["status"] == expected


def test_published_after_start_is_post_hoc():
    result = evaluate_notice_lead_time("2026-03-10T20:30:00Z", START, minimum_hours=24)
    assert result["status"] == "post_hoc"
    assert result["lead_time_hours"] == -2.5
    assert result["shortfall_hours"] == 26.5


def test_published_at_start_is_late_not_post_hoc():
    result = evaluate_notice_lead_time(START, START, minimum_hours=24)
    assert result["status"] == "late"
    assert result["lead_time_hours"] == 0.0


def test_zero_minimum_at_start_is_met():
    assert evaluate_notice_lead_time(START, START, minimum_hours=0)["status"] == "met"


def test_fractional_minimum_hours():
    result = evaluate_notice_lead_time("2026-03-10T05:30:00Z", START, minimum_hours=12.5)
    assert result["lead_time_hours"] == 12.5
    assert result["status"] == "met"


def test_timezone_offsets_are_normalized_to_utc():
    result = evaluate_notice_lead_time("2026-03-09T13:00:00-05:00", "2026-03-10T19:00:00+01:00")
    assert result["published_at"] == "2026-03-09T18:00:00Z"
    assert result["meeting_start"] == "2026-03-10T18:00:00Z"
    assert result["lead_time_hours"] == 24.0
    assert result["status"] == "met"


def test_dst_transition_uses_elapsed_time():
    eastern_standard = timezone(timedelta(hours=-5))
    eastern_daylight = timezone(timedelta(hours=-4))
    published = datetime(2026, 3, 7, 18, 0, tzinfo=eastern_standard)
    start = datetime(2026, 3, 8, 18, 0, tzinfo=eastern_daylight)
    result = evaluate_notice_lead_time(published, start, minimum_hours=24)
    assert result["lead_time_hours"] == 23.0
    assert result["status"] == "late"


def test_aware_datetimes_and_lowercase_z_accepted():
    published = datetime(2026, 3, 9, 18, 0, tzinfo=timezone.utc)
    result = evaluate_notice_lead_time(published, "2026-03-10T18:00:00z")
    assert result["lead_time_hours"] == 24.0


def test_default_minimum_is_24_hours():
    result = evaluate_notice_lead_time("2026-03-09T19:00:00Z", START)
    assert result["minimum_hours"] == 24
    assert result["status"] == "late"


def test_microseconds_preserved_in_output():
    result = evaluate_notice_lead_time("2026-03-09T18:00:00.250000Z", START, minimum_hours=1)
    assert result["published_at"] == "2026-03-09T18:00:00.250000Z"


def test_long_lead_time_is_exact():
    result = evaluate_notice_lead_time("2025-03-10T18:00:00Z", START, minimum_hours=72)
    assert result["lead_time_hours"] == 365 * 24.0
    assert result["status"] == "met"


def test_deterministic_repeated_calls():
    first = evaluate_notice_lead_time("2026-03-09T07:15:00Z", START, minimum_hours=48)
    second = evaluate_notice_lead_time("2026-03-09T07:15:00Z", START, minimum_hours=48)
    assert first == second


@pytest.mark.parametrize("value", ["2026-03-09T18:00:00", datetime(2026, 3, 9, 18, 0)])
def test_naive_timestamps_rejected(value):
    with pytest.raises(ValueError, match="timezone"):
        evaluate_notice_lead_time(value, START)


@pytest.mark.parametrize("value", ["", "not a date", "2026-13-01T00:00:00Z"])
def test_unparseable_timestamps_rejected(value):
    with pytest.raises(ValueError, match="ISO-8601"):
        evaluate_notice_lead_time(START, value)


@pytest.mark.parametrize("value", [None, 1773165600, b"2026-03-10T18:00:00Z"])
def test_wrong_timestamp_types_rejected(value):
    with pytest.raises(TypeError):
        evaluate_notice_lead_time(value, START)


@pytest.mark.parametrize("value", [True, "24", None])
def test_minimum_hours_type_rejected(value):
    with pytest.raises(TypeError):
        evaluate_notice_lead_time("2026-03-09T18:00:00Z", START, minimum_hours=value)


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf")])
def test_minimum_hours_value_rejected(value):
    with pytest.raises(ValueError):
        evaluate_notice_lead_time("2026-03-09T18:00:00Z", START, minimum_hours=value)


# --- summarize_notice_compliance ----------------------------------------


RECORDS = [
    {"meeting_id": "a", "published_at": "2026-03-07T18:00:00Z", "meeting_start": START},
    {"meeting_id": "b", "published_at": "2026-03-10T06:00:00Z", "meeting_start": START},
    {"meeting_id": "c", "published_at": "2026-03-10T19:00:00Z", "meeting_start": START},
    {
        "meeting_id": "d",
        "published_at": "2026-03-08T18:00:00Z",
        "meeting_start": START,
        "minimum_hours": 72,
    },
]


def test_summary_counts_and_rate():
    summary = summarize_notice_compliance(RECORDS, minimum_hours=24)
    assert summary["total"] == 4
    assert summary["counts"] == {"met": 1, "late": 2, "post_hoc": 1}
    assert summary["compliance_rate"] == 0.25
    assert summary["min_lead_time_hours"] == -1.0
    assert summary["max_lead_time_hours"] == 72.0
    assert [r["meeting_id"] for r in summary["results"]] == ["a", "b", "c", "d"]
    assert [r["status"] for r in summary["results"]] == ["met", "late", "post_hoc", "late"]
    assert summary["results"][3]["minimum_hours"] == 72


def test_summary_default_minimum_applies():
    summary = summarize_notice_compliance(RECORDS[:2], minimum_hours=12)
    assert summary["counts"] == {"met": 2, "late": 0, "post_hoc": 0}
    assert summary["compliance_rate"] == 1.0


def test_summary_rate_rounded():
    records = [RECORDS[0], RECORDS[1], RECORDS[2]]
    assert summarize_notice_compliance(records)["compliance_rate"] == 0.333333


def test_summary_empty():
    assert summarize_notice_compliance([]) == {
        "total": 0,
        "counts": {"met": 0, "late": 0, "post_hoc": 0},
        "compliance_rate": None,
        "min_lead_time_hours": None,
        "max_lead_time_hours": None,
        "results": [],
    }


def test_summary_accepts_generator_and_missing_id():
    records = ({"published_at": "2026-03-09T18:00:00Z", "meeting_start": START} for _ in range(2))
    summary = summarize_notice_compliance(records)
    assert summary["total"] == 2
    assert all(r["meeting_id"] is None for r in summary["results"])


def test_summary_does_not_mutate_input():
    records = copy.deepcopy(RECORDS)
    summarize_notice_compliance(records)
    assert records == RECORDS


def test_summary_deterministic():
    assert summarize_notice_compliance(RECORDS) == summarize_notice_compliance(copy.deepcopy(RECORDS))


@pytest.mark.parametrize("records", ["abc", b"abc", {"published_at": START, "meeting_start": START}])
def test_summary_rejects_non_iterable_of_records(records):
    with pytest.raises(TypeError):
        summarize_notice_compliance(records)


def test_summary_rejects_non_mapping_record():
    with pytest.raises(TypeError, match="record 1"):
        summarize_notice_compliance([RECORDS[0], ("2026-03-09T18:00:00Z", START)])


def test_summary_rejects_missing_field():
    with pytest.raises(ValueError, match="meeting_start"):
        summarize_notice_compliance([{"published_at": START}])
