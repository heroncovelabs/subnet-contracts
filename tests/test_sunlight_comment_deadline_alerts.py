from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.comment_deadline_alerts import (
    ALERT_WINDOWS,
    compute_deadline_alerts,
)

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def _item(item_id="R-1", kind="rule", remaining=timedelta(days=5), **overrides):
    base = {
        "kind": kind,
        "id": item_id,
        "title": "Coastal Water Quality Standards",
        "deadline": (NOW + remaining).isoformat(),
        "comment_url": f"https://www.regulations.gov/commenton/{item_id}",
    }
    base.update(overrides)
    return base


def test_alert_windows_are_seven_three_and_one_day():
    assert ALERT_WINDOWS == (("7d", 604_800), ("3d", 259_200), ("24h", 86_400))


def test_first_check_reports_narrowest_window_with_exact_counts():
    result = compute_deadline_alerts([_item(remaining=timedelta(days=2, hours=5, minutes=30))], NOW)
    assert result["alert_count"] == 1
    alert = result["alerts"][0]
    assert alert == {
        "kind": "rule",
        "id": "R-1",
        "title": "Coastal Water Quality Standards",
        "comment_url": "https://www.regulations.gov/commenton/R-1",
        "deadline_utc": "2026-12-20T17:30:00Z",
        "window": "3d",
        "crossed_windows": ["7d", "3d"],
        "seconds_remaining": 2 * 86_400 + 5 * 3_600 + 30 * 60,
        "days_remaining": 2,
        "hours_remaining": 5,
    }
    assert result["by_window"] == {"7d": 0, "3d": 1, "24h": 0}
    assert result["now_utc"] == "2026-12-18T12:00:00Z"
    assert result["previous_check_utc"] is None


def test_rules_and_hearings_sorted_soonest_first():
    items = [
        _item("R-1", remaining=timedelta(days=6)),
        _item("H-9", kind="hearing", remaining=timedelta(hours=20),
              comment_url="https://council.example.gov/hearings/H-9/comment"),
        _item("R-2", remaining=timedelta(days=3)),
    ]
    result = compute_deadline_alerts(items, NOW)
    assert [(a["kind"], a["id"], a["window"]) for a in result["alerts"]] == [
        ("hearing", "H-9", "24h"),
        ("rule", "R-2", "3d"),
        ("rule", "R-1", "7d"),
    ]
    assert result["alerts"][0]["days_remaining"] == 0
    assert result["alerts"][0]["hours_remaining"] == 20
    assert result["alerts"][0]["comment_url"] == "https://council.example.gov/hearings/H-9/comment"
    assert result["by_window"] == {"7d": 1, "3d": 1, "24h": 1}


@pytest.mark.parametrize(
    "remaining, window",
    [
        (timedelta(days=7), "7d"),
        (timedelta(days=3), "3d"),
        (timedelta(days=1), "24h"),
        (timedelta(0), "24h"),
    ],
)
def test_window_boundaries_are_inclusive(remaining, window):
    result = compute_deadline_alerts([_item(remaining=remaining)], NOW)
    assert result["alerts"][0]["window"] == window


def test_just_outside_seven_days_is_not_alerted():
    result = compute_deadline_alerts([_item(remaining=timedelta(days=7, seconds=1))], NOW)
    assert result["alerts"] == []
    assert result["excluded"] == {"closed": 0, "outside_windows": 1, "already_alerted": 0}


def test_closed_deadline_is_excluded():
    result = compute_deadline_alerts([_item(remaining=-timedelta(seconds=1))], NOW)
    assert result["alert_count"] == 0
    assert result["excluded"]["closed"] == 1


def test_previous_check_only_reports_new_crossings():
    previous = NOW - timedelta(hours=6)
    items = [
        _item("R-1", remaining=timedelta(days=2, hours=20)),  # 3d crossed since previous
        _item("R-2", remaining=timedelta(days=5)),  # already inside 7d before
        _item("R-3", remaining=timedelta(hours=23)),  # 24h crossed
    ]
    result = compute_deadline_alerts(items, NOW, previous_check_utc=previous)
    assert [(a["id"], a["window"], a["crossed_windows"]) for a in result["alerts"]] == [
        ("R-3", "24h", ["24h"]),
        ("R-1", "3d", ["3d"]),
    ]
    assert result["excluded"]["already_alerted"] == 1
    assert result["previous_check_utc"] == "2026-12-18T06:00:00Z"


def test_long_gap_crosses_several_windows_at_once():
    previous = NOW - timedelta(days=10)
    result = compute_deadline_alerts(
        [_item(remaining=timedelta(hours=10))], NOW, previous_check_utc=previous
    )
    alert = result["alerts"][0]
    assert alert["crossed_windows"] == ["7d", "3d", "24h"]
    assert alert["window"] == "24h"


def test_accepts_offsets_and_z_suffix():
    items = [
        _item("R-1", deadline="2026-12-19T07:00:00-05:00"),
        _item("R-2", deadline="2026-12-21T12:00:00Z"),
    ]
    result = compute_deadline_alerts(items, "2026-12-18T12:00:00Z")
    by_id = {a["id"]: a for a in result["alerts"]}
    assert by_id["R-1"]["deadline_utc"] == "2026-12-19T12:00:00Z"
    assert by_id["R-1"]["days_remaining"] == 1
    assert by_id["R-1"]["window"] == "24h"
    assert by_id["R-2"]["days_remaining"] == 3
    assert by_id["R-2"]["window"] == "3d"


def test_identical_duplicates_collapse_and_conflicts_raise():
    result = compute_deadline_alerts([_item(), _item()], NOW)
    assert result["alert_count"] == 1
    with pytest.raises(ValueError, match="conflicting items for rule:R-1"):
        compute_deadline_alerts([_item(), _item(title="Different")], NOW)


def test_same_id_different_kind_is_distinct():
    result = compute_deadline_alerts([_item("X-1"), _item("X-1", kind="hearing")], NOW)
    assert [a["kind"] for a in result["alerts"]] == ["hearing", "rule"]


def test_is_deterministic():
    items = [_item("R-2"), _item("R-1", remaining=timedelta(days=1))]
    assert compute_deadline_alerts(items, NOW) == compute_deadline_alerts(list(reversed(items)), NOW)


def test_empty_input():
    result = compute_deadline_alerts([], NOW)
    assert result["alert_count"] == 0
    assert result["alerts"] == []


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"kind": "meeting"}, "kind"),
        ({"id": " "}, "id"),
        ({"title": None}, "title"),
        ({"deadline": "next week"}, "deadline: must be an ISO 8601 timestamp"),
        ({"deadline": "2026-12-20T12:00:00"}, "deadline: must include a UTC offset"),
        ({"comment_url": "http://example.gov/comment"}, "comment_url: must be an https:// URL"),
        ({"comment_url": None}, "comment_url"),
    ],
)
def test_invalid_items_raise(overrides, message):
    with pytest.raises(ValueError, match=message):
        compute_deadline_alerts([_item(**overrides)], NOW)


def test_invalid_arguments_raise():
    with pytest.raises(ValueError, match="items"):
        compute_deadline_alerts(_item(), NOW)
    with pytest.raises(ValueError, match="item: must be an object"):
        compute_deadline_alerts(["R-1"], NOW)
    with pytest.raises(ValueError, match="now_utc: must include a UTC offset"):
        compute_deadline_alerts([], datetime(2026, 12, 18))
    with pytest.raises(ValueError, match="previous_check_utc: must not be after now_utc"):
        compute_deadline_alerts([], NOW, previous_check_utc=NOW + timedelta(seconds=1))
