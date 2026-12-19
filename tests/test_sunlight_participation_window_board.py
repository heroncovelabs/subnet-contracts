import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.participation_window_board import (
    PANEL_TITLE,
    build_participation_board,
    render_board_html,
    render_board_json,
)

REF = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def _comment(**overrides):
    base = {
        "kind": "comment_window",
        "id": "EPA-HQ-OW-2026-0101-0001",
        "title": "Water Quality Standards for Coastal Waters",
        "jurisdiction": "US",
        "body": "Environmental Protection Agency",
        "opens_at": "2026-11-01T00:00:00Z",
        "closes_at": "2026-12-22T04:59:59Z",
        "submission_url": "https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001",
    }
    base.update(overrides)
    return base


def _hearing(**overrides):
    base = {
        "kind": "public_hearing",
        "id": "AB-1234-2026",
        "title": "Assembly Hearing on Groundwater Recharge",
        "jurisdiction": "ca",
        "body": "Assembly Water, Parks and Wildlife Committee",
        "location": "State Capitol, Room 444",
        "closes_at": "2026-12-19T09:30:00-08:00",
        "submission_url": "https://calegislation.example.gov/testify/AB-1234",
    }
    base.update(overrides)
    return base


def test_sorts_open_items_by_soonest_close():
    board = build_participation_board(
        [
            _comment(),
            _hearing(),
            _comment(id="TX-2026-77", jurisdiction="TX", closes_at="2026-12-18T18:00:00-06:00"),
        ],
        REF,
    )
    assert [e["id"] for e in board["entries"]] == [
        "TX-2026-77",
        "AB-1234-2026",
        "EPA-HQ-OW-2026-0101-0001",
    ]
    assert board["title"] == PANEL_TITLE
    assert board["reference_utc"] == "2026-12-18T12:00:00Z"
    assert board["entry_count"] == 3
    assert board["by_kind"] == {"public_hearing": 1, "comment_window": 2}
    assert board["by_level"] == {"federal": 1, "state": 2}
    assert board["missing_submission_url"] == 0
    assert board["excluded"] == {"closed": 0, "not_yet_open": 0}


def test_entry_fields_are_normalized():
    (entry,) = build_participation_board([_hearing(title="  Groundwater\n Hearing ")], REF)[
        "entries"
    ]
    assert entry == {
        "kind": "public_hearing",
        "id": "AB-1234-2026",
        "title": "Groundwater Hearing",
        "jurisdiction": "CA",
        "level": "state",
        "body": "Assembly Water, Parks and Wildlife Committee",
        "location": "State Capitol, Room 444",
        "closes_utc": "2026-12-19T17:30:00Z",
        "seconds_remaining": 29 * 3600 + 1800,
        "days_remaining": 1,
        "submission_url": "https://calegislation.example.gov/testify/AB-1234",
    }


def test_excludes_closed_and_not_yet_open_items():
    board = build_participation_board(
        [
            _comment(id="closed", closes_at="2026-12-18T11:59:59Z"),
            _comment(id="closes-now", closes_at="2026-12-18T12:00:00Z"),
            _comment(id="future", opens_at="2026-12-18T12:00:01Z"),
            _comment(id="opens-now", opens_at="2026-12-18T12:00:00Z"),
        ],
        REF,
    )
    assert [e["id"] for e in board["entries"]] == ["opens-now"]
    assert board["excluded"] == {"closed": 2, "not_yet_open": 1}


def test_ties_break_by_kind_jurisdiction_and_id():
    close = "2026-12-20T00:00:00Z"
    board = build_participation_board(
        [
            _hearing(id="b", jurisdiction="NY", closes_at=close),
            _hearing(id="a", jurisdiction="NY", closes_at=close),
            _hearing(id="z", jurisdiction="AK", closes_at=close),
            _comment(id="c", closes_at=close),
        ],
        REF,
    )
    assert [(e["kind"], e["jurisdiction"], e["id"]) for e in board["entries"]] == [
        ("comment_window", "US", "c"),
        ("public_hearing", "AK", "z"),
        ("public_hearing", "NY", "a"),
        ("public_hearing", "NY", "b"),
    ]


def test_order_of_input_does_not_change_output():
    items = [_comment(), _hearing(), _comment(id="x", jurisdiction="WA")]
    forward = render_board_json(build_participation_board(items, REF))
    backward = render_board_json(build_participation_board(list(reversed(items)), REF))
    assert forward == backward


def test_duplicates_collapse_and_conflicts_raise():
    board = build_participation_board([_comment(), _comment()], REF)
    assert board["entry_count"] == 1
    with pytest.raises(ValueError, match="conflicting"):
        build_participation_board([_comment(), _comment(title="Different")], REF)


def test_same_id_in_different_jurisdictions_is_distinct():
    board = build_participation_board(
        [_hearing(id="H-1"), _hearing(id="H-1", jurisdiction="OR")], REF
    )
    assert [e["jurisdiction"] for e in board["entries"]] == ["CA", "OR"]


def test_optional_fields_default_to_none():
    item = _comment()
    for field in ("body", "opens_at", "submission_url"):
        del item[field]
    board = build_participation_board([item], REF)
    (entry,) = board["entries"]
    assert entry["body"] is None and entry["location"] is None
    assert entry["submission_url"] is None
    assert board["missing_submission_url"] == 1


def test_reference_accepts_string_and_other_offsets():
    a = build_participation_board([_comment()], "2026-12-18T07:00:00-05:00")
    b = build_participation_board([_comment()], REF + timedelta(microseconds=999))
    assert a == b == build_participation_board([_comment()], REF)


def test_days_remaining_counts_whole_days():
    board = build_participation_board(
        [
            _comment(id="soon", closes_at="2026-12-19T11:59:59Z"),
            _comment(id="one", closes_at="2026-12-19T12:00:00Z"),
        ],
        REF,
    )
    assert [e["days_remaining"] for e in board["entries"]] == [0, 1]


def test_empty_input_yields_empty_board():
    board = build_participation_board([], REF)
    assert board["entries"] == [] and board["entry_count"] == 0
    assert board["by_kind"] == {"public_hearing": 0, "comment_window": 0}
    assert "No public hearings or comment windows are open right now." in render_board_html(board)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"kind": "town_hall"}, "kind"),
        ({"jurisdiction": "ZZ"}, "jurisdiction"),
        ({"id": "  "}, "id"),
        ({"title": None}, "title"),
        ({"closes_at": None}, "closes_at"),
        ({"closes_at": "2026-12-22T04:59:59"}, "UTC offset"),
        ({"closes_at": "next tuesday"}, "ISO 8601"),
        ({"opens_at": "2026-12-23T00:00:00Z"}, "before closes_at"),
        ({"submission_url": "http://www.regulations.gov/"}, "https"),
        ({"body": 42}, "body"),
    ],
)
def test_invalid_items_raise(overrides, message):
    with pytest.raises(ValueError, match=message):
        build_participation_board([_comment(**overrides)], REF)


@pytest.mark.parametrize("items", ["abc", b"abc", {"kind": "comment_window"}, [["not", "a", "map"]]])
def test_invalid_item_containers_raise(items):
    with pytest.raises(ValueError):
        build_participation_board(items, REF)


def test_naive_reference_raises():
    with pytest.raises(ValueError, match="reference_utc"):
        build_participation_board([], datetime(2026, 12, 18, 12))


def test_json_render_is_stable_and_roundtrips():
    board = build_participation_board([_comment(), _hearing()], REF)
    text = render_board_json(board)
    assert text.endswith("\n")
    assert json.loads(text) == board
    assert text == render_board_json(json.loads(text))


def test_html_lists_entries_in_order_with_links():
    board = build_participation_board([_comment(), _hearing()], REF)
    page = render_board_html(board)
    assert page.startswith('<section class="participation-board"')
    assert f">{PANEL_TITLE}</h2>" in page
    assert page.index("Groundwater Recharge") < page.index("Coastal Waters")
    assert (
        '<a href="https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001" '
        'rel="noopener noreferrer">Submit a comment</a>'
    ) in page
    assert ">Register to testify</a>" in page
    assert '<time datetime="2026-12-19T17:30:00Z">' in page
    assert "(1 day left)" in page and "(3 days left)" in page
    assert "<script" not in page


def test_html_escapes_values_and_flags_missing_link():
    item = _hearing(title='<script>alert("x")</script>', body="Ways & Means")
    del item["submission_url"]
    page = render_board_html(build_participation_board([item], REF))
    assert "<script>" not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in page
    assert "Ways &amp; Means" in page
    assert "No official submission link published" in page
    assert "<a href" not in page


def test_html_reports_last_day():
    board = build_participation_board([_comment(closes_at="2026-12-18T20:00:00Z")], REF)
    assert "(closes within 24 hours)" in render_board_html(board)
