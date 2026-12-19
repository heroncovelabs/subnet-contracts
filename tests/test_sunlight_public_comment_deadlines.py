from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.public_comment_deadlines import (
    SOURCES,
    URGENT_THRESHOLD_SECONDS,
    CommentWindow,
    evaluate_comment_deadlines,
    sort_urgent_deadlines,
)

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-12-18T12:00:00Z"


def _window(window_id="FR-1", source="federal_register", remaining=timedelta(days=5), **overrides):
    fields = {
        "window_id": window_id,
        "source": source,
        "title": "Coastal Water Quality Standards",
        "jurisdiction": "US",
        "closes_at": (NOW + remaining).isoformat(),
        "submission_url": f"https://www.regulations.gov/commenton/{window_id}",
    }
    fields.update(overrides)
    return CommentWindow(**fields)


def _evaluate_one(window):
    (entry,) = evaluate_comment_deadlines([window], now_iso=NOW_ISO)
    return entry


def test_constants():
    assert SOURCES == {"municipal_hearing", "state_rulemaking", "federal_register"}
    assert URGENT_THRESHOLD_SECONDS == 72 * 3_600


def test_open_window_reports_exact_remaining_and_url():
    entry = _evaluate_one(_window(remaining=timedelta(days=5, hours=7, minutes=30)))
    assert entry == {
        "window_id": "FR-1",
        "source": "federal_register",
        "title": "Coastal Water Quality Standards",
        "jurisdiction": "US",
        "closes_at": "2026-12-23T19:30:00Z",
        "submission_url": "https://www.regulations.gov/commenton/FR-1",
        "status": "open",
        "seconds_remaining": 5 * 86_400 + 7 * 3_600 + 30 * 60,
        "days_remaining": 5,
        "hours_remaining": 7,
        "total_hours_remaining": 127,
    }


def test_all_three_sources_evaluate_in_input_order():
    windows = [
        _window("H-1", "municipal_hearing", timedelta(hours=10),
                jurisdiction="Springfield, IL",
                submission_url="https://springfield.example.gov/hearings/H-1"),
        _window("NY-7", "state_rulemaking", timedelta(days=10), jurisdiction="NY",
                submission_url="https://dos.ny.gov/rulemaking/NY-7"),
        _window("FR-2", "federal_register", -timedelta(days=1)),
    ]
    result = evaluate_comment_deadlines(windows, now_iso=NOW_ISO)
    assert [(e["source"], e["window_id"], e["status"]) for e in result] == [
        ("municipal_hearing", "H-1", "urgent"),
        ("state_rulemaking", "NY-7", "open"),
        ("federal_register", "FR-2", "closed"),
    ]
    assert result[0]["submission_url"] == "https://springfield.example.gov/hearings/H-1"


def test_urgent_threshold_boundary():
    just_under = _evaluate_one(_window(remaining=timedelta(hours=72) - timedelta(seconds=1)))
    exactly = _evaluate_one(_window(remaining=timedelta(hours=72)))
    assert just_under["status"] == "urgent"
    assert just_under["days_remaining"] == 2
    assert just_under["hours_remaining"] == 23
    assert just_under["total_hours_remaining"] == 71
    assert exactly["status"] == "open"
    assert exactly["days_remaining"] == 3
    assert exactly["hours_remaining"] == 0


def test_closed_at_exact_deadline_and_after():
    at_deadline = _evaluate_one(_window(remaining=timedelta(0)))
    one_second_left = _evaluate_one(_window(remaining=timedelta(seconds=1)))
    past = _evaluate_one(_window(remaining=-timedelta(hours=5)))
    assert at_deadline["status"] == "closed"
    assert one_second_left["status"] == "urgent"
    assert past["status"] == "closed"
    assert past["seconds_remaining"] == -5 * 3_600
    assert (past["days_remaining"], past["hours_remaining"], past["total_hours_remaining"]) == (0, 0, 0)


def test_offsets_are_normalized_to_utc():
    window = _window(closes_at="2026-12-19T09:00:00-05:00")
    assert window.closes_at == "2026-12-19T14:00:00Z"
    entry = _evaluate_one(window)
    assert entry["seconds_remaining"] == 26 * 3_600
    assert entry["status"] == "urgent"


def test_now_iso_with_offset_is_equivalent():
    window = _window(remaining=timedelta(days=4))
    utc = evaluate_comment_deadlines([window], now_iso=NOW_ISO)
    shifted = evaluate_comment_deadlines([window], now_iso="2026-12-18T07:00:00-05:00")
    assert utc == shifted


def test_text_fields_are_trimmed_and_source_lowercased():
    window = _window(window_id="  FR-3 ", source=" Federal_Register ", title="  Air   Rule ")
    assert window.window_id == "FR-3"
    assert window.source == "federal_register"
    assert window.title == "Air Rule"


def test_sort_urgent_deadlines_filters_and_orders():
    windows = [
        _window("FR-1", remaining=timedelta(days=5)),
        _window("FR-2", remaining=timedelta(hours=30)),
        _window("H-1", "municipal_hearing", timedelta(hours=2)),
        _window("NY-1", "state_rulemaking", timedelta(hours=30)),
        _window("FR-3", remaining=-timedelta(hours=1)),
    ]
    evaluated = evaluate_comment_deadlines(windows, now_iso=NOW_ISO)
    urgent = sort_urgent_deadlines(evaluated)
    assert [(e["source"], e["window_id"]) for e in urgent] == [
        ("municipal_hearing", "H-1"),
        ("federal_register", "FR-2"),
        ("state_rulemaking", "NY-1"),
    ]


def test_sort_urgent_deadlines_does_not_mutate_input():
    evaluated = evaluate_comment_deadlines(
        [_window("FR-1", remaining=timedelta(hours=1))], now_iso=NOW_ISO
    )
    urgent = sort_urgent_deadlines(evaluated)
    urgent[0]["status"] = "changed"
    assert evaluated[0]["status"] == "urgent"


def test_empty_inputs():
    assert evaluate_comment_deadlines([], now_iso=NOW_ISO) == []
    assert sort_urgent_deadlines([]) == []


def test_same_id_in_different_sources_is_allowed():
    windows = [_window("X-1"), _window("X-1", "state_rulemaking")]
    assert len(evaluate_comment_deadlines(windows, now_iso=NOW_ISO)) == 2


def test_duplicate_window_rejected():
    with pytest.raises(ValueError, match="duplicate window federal_register:FR-1"):
        evaluate_comment_deadlines([_window(), _window()], now_iso=NOW_ISO)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"source": "county_board"}, "source"),
        ({"submission_url": "http://www.regulations.gov/x"}, "submission_url"),
        ({"submission_url": "https://"}, "submission_url"),
        ({"title": "   "}, "title"),
        ({"jurisdiction": None}, "jurisdiction"),
        ({"window_id": ""}, "window_id"),
        ({"closes_at": "2026-12-20T12:00:00"}, "UTC offset"),
        ({"closes_at": "next tuesday"}, "ISO 8601"),
    ],
)
def test_invalid_window_fields_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        _window(**overrides)


@pytest.mark.parametrize("now_iso", ["2026-12-18T12:00:00", "not-a-date", "", None])
def test_invalid_now_iso_rejected(now_iso):
    with pytest.raises(ValueError, match="now_iso"):
        evaluate_comment_deadlines([_window()], now_iso=now_iso)


def test_non_window_items_rejected():
    with pytest.raises(ValueError, match="CommentWindow"):
        evaluate_comment_deadlines([{"window_id": "FR-1"}], now_iso=NOW_ISO)
    with pytest.raises(ValueError, match="iterable"):
        evaluate_comment_deadlines("FR-1", now_iso=NOW_ISO)


def test_comment_window_is_immutable():
    window = _window()
    with pytest.raises(AttributeError):
        window.title = "Other"
