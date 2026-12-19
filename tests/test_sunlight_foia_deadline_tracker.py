import json
from dataclasses import FrozenInstanceError
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.foia_deadline_tracker import (
    EXTENSION_DAYS,
    STATUTORY_RESPONSE_DAYS,
    STATUS_DUE,
    STATUS_OVERDUE,
    STATUS_PENDING,
    FoiaDeadline,
    FoiaStatusTable,
    track_foia_deadlines,
)

# 2026-03-02 is a Monday.
# 5 U.S.C. s. 552(a)(6)(A)(i): 20 working days -> 2026-03-30 (Monday).


def _row(table, request_id):
    return next(row for row in table.rows if row["request_id"] == request_id)


# ---------------------------------------------------------------------------
# Constants and dataclass basics
# ---------------------------------------------------------------------------


def test_statutory_constants():
    assert STATUTORY_RESPONSE_DAYS == 20
    assert EXTENSION_DAYS == 10
    assert (STATUS_PENDING, STATUS_DUE, STATUS_OVERDUE) == ("pending", "due", "overdue")


def test_deadline_normalizes_iso_strings_to_dates():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-10")
    assert deadline.request_id == "R-1"
    assert deadline.received == date(2026, 3, 2)
    assert deadline.extension_notice == date(2026, 3, 10)


def test_deadline_accepts_date_objects():
    deadline = FoiaDeadline("R-1", date(2026, 3, 2), date(2026, 3, 10))
    assert deadline.received == date(2026, 3, 2)
    assert deadline.extension_notice == date(2026, 3, 10)


def test_deadline_strips_and_collapses_request_id_whitespace():
    deadline = FoiaDeadline("  R-1 \t ", "2026-03-02")
    assert deadline.request_id == "R-1"


def test_deadline_is_frozen():
    deadline = FoiaDeadline("R-1", "2026-03-02")
    with pytest.raises(FrozenInstanceError):
        deadline.request_id = "R-2"  # type: ignore[misc]


def test_status_table_is_frozen():
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-10")
    with pytest.raises(FrozenInstanceError):
        table.as_of = date(2026, 3, 11)  # type: ignore[misc]


def test_deadline_extension_notice_optional():
    assert FoiaDeadline("R-1", "2026-03-02").extension_notice is None


def test_deadline_equality_and_hash_by_normalized_values():
    first = FoiaDeadline("R-1", "2026-03-02", "2026-03-10")
    second = FoiaDeadline("R-1", date(2026, 3, 2), date(2026, 3, 10))
    assert first == second
    assert hash(first) == hash(second)
    assert len({first, second}) == 1


def test_deadline_accepts_trimmed_iso_date_string():
    assert FoiaDeadline("R-1", " 2026-03-02 ").received == date(2026, 3, 2)


# ---------------------------------------------------------------------------
# Business-day counting
# ---------------------------------------------------------------------------


def test_twenty_working_days_from_monday():
    deadline = FoiaDeadline("R-1", "2026-03-02")
    assert deadline.unextended_deadline == date(2026, 3, 30)
    assert deadline.effective_deadline == date(2026, 3, 30)


def test_receipt_day_is_not_counted():
    # 20 working days after Monday 2026-03-02 lands on Monday 2026-03-30,
    # not Friday 2026-03-27 (which would be the count if receipt were day 1).
    assert FoiaDeadline("R-1", "2026-03-02").unextended_deadline == date(2026, 3, 30)


def test_weekends_are_skipped():
    deadline = FoiaDeadline("R-1", "2026-03-06")  # Friday
    # 2026-03-06 Fri, then 20 working days: 4 full weeks from Mon 03-09.
    assert deadline.unextended_deadline == date(2026, 4, 3)  # Friday


def test_receipt_on_weekend_counts_from_following_monday():
    # Friday, Saturday and Sunday receipts all start counting on 2026-03-09
    # (the weekend days after receipt are not working days), so they share
    # the same deadline.
    friday = FoiaDeadline("F", "2026-03-06").unextended_deadline
    saturday = FoiaDeadline("S", "2026-03-07").unextended_deadline
    sunday = FoiaDeadline("U", "2026-03-08").unextended_deadline
    assert friday == saturday == sunday == date(2026, 4, 3)


def test_federal_holidays_are_skipped_over_year_end():
    # Christmas (12-25), New Year's Day (01-01) and MLK Day (01-19) fall in
    # the period from 2026-12-18 to the 20th working day.
    deadline = FoiaDeadline("R-1", "2026-12-18")
    assert deadline.unextended_deadline == date(2027, 1, 20)


def test_holiday_observed_on_friday_when_on_saturday():
    # Independence Day 2026-07-04 is a Saturday, observed Friday 2026-07-03.
    deadline = FoiaDeadline("R-1", "2026-07-01")
    assert deadline.unextended_deadline == date(2026, 7, 30)


def test_holiday_observed_on_monday_when_on_sunday():
    # Independence Day 2027-07-04 is a Sunday, observed Monday 2027-07-05.
    deadline = FoiaDeadline("R-1", "2027-06-28")
    # 20 working days skipping 2027-07-05.
    assert deadline.unextended_deadline == date(2027, 7, 27)


def test_thanksgiving_and_juneteenth_are_skipped():
    # Receipt 2026-05-22 Fri: skips Memorial Day 05-25, Juneteenth 06-19.
    deadline = FoiaDeadline("R-1", "2026-05-22")
    assert deadline.unextended_deadline == date(2026, 6, 23)


def test_saturday_holiday_observed_previous_year():
    # 2022-01-01 is a Saturday, observed Friday 2021-12-31.
    deadline = FoiaDeadline("R-1", "2021-12-27")
    assert deadline.unextended_deadline == date(2022, 1, 26)


def test_veterans_day_is_skipped():
    # 2026-11-11 (Wednesday) is Veterans Day.
    assert FoiaDeadline("R-1", "2026-11-05").unextended_deadline == date(2026, 12, 7)


def test_columbus_day_is_skipped():
    # 2026-10-12 (Monday) is Columbus Day.
    assert FoiaDeadline("R-1", "2026-10-09").unextended_deadline == date(2026, 11, 9)


def test_mlk_day_is_skipped():
    # 2026-01-19 (Monday) is Martin Luther King Jr. Day.
    assert FoiaDeadline("R-1", "2026-01-02").unextended_deadline == date(2026, 2, 2)


def test_juneteenth_is_skipped():
    # 2026-06-19 (Friday) is Juneteenth National Independence Day.
    assert FoiaDeadline("R-1", "2026-06-18").unextended_deadline == date(2026, 7, 20)


def test_extension_landing_across_new_year_skips_holidays():
    # Receipt 2026-12-01 -> unextended 2026-12-30; with an extension notice
    # the deadline is 30 working days after receipt, skipping Christmas,
    # New Year's Day and Martin Luther King Jr. Day.
    deadline = FoiaDeadline("R-1", "2026-12-01", date(2026, 12, 15))
    assert deadline.unextended_deadline == date(2026, 12, 30)
    assert deadline.effective_deadline == date(2027, 1, 14)


# ---------------------------------------------------------------------------
# Extension notice
# ---------------------------------------------------------------------------


def test_extension_within_period_adds_ten_working_days():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-10")
    assert deadline.extension_permitted is True
    assert deadline.unextended_deadline == date(2026, 3, 30)
    assert deadline.effective_deadline == date(2026, 4, 13)


def test_no_extension_notice_keeps_unextended_deadline():
    deadline = FoiaDeadline("R-1", "2026-03-02")
    assert deadline.extension_permitted is False
    assert deadline.effective_deadline == deadline.unextended_deadline


def test_extension_notice_on_unextended_deadline_is_permitted():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-30")
    assert deadline.extension_permitted is True
    assert deadline.effective_deadline == date(2026, 4, 13)


def test_extension_notice_on_receipt_day_is_permitted():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-02")
    assert deadline.extension_permitted is True


def test_extension_notice_after_deadline_is_not_permitted():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-31")
    assert deadline.extension_permitted is False
    assert deadline.effective_deadline == date(2026, 3, 30)


def test_extension_notice_before_receipt_raises():
    with pytest.raises(ValueError):
        FoiaDeadline("R-1", "2026-03-10", "2026-03-09")


def test_extension_skips_holidays():
    # Deadline 2026-03-30; +10 working days skips nothing until 04-13.
    assert FoiaDeadline("R-1", "2026-03-02", "2026-03-10").effective_deadline == date(2026, 4, 13)
    # From 2026-12-18, extended by 10 working days skips New Year and MLK.
    assert FoiaDeadline("R-1", "2026-12-18", "2027-01-05").effective_deadline == date(
        2027, 2, 3
    )


# ---------------------------------------------------------------------------
# Status relative to as_of
# ---------------------------------------------------------------------------


def test_status_pending_before_deadline():
    assert FoiaDeadline("R-1", "2026-03-02").status(date(2026, 3, 29)) == STATUS_PENDING
    assert FoiaDeadline("R-1", "2026-03-02").status(date(2026, 3, 2)) == STATUS_PENDING


def test_status_due_on_deadline():
    assert FoiaDeadline("R-1", "2026-03-02").status(date(2026, 3, 30)) == STATUS_DUE


def test_status_overdue_after_deadline():
    assert FoiaDeadline("R-1", "2026-03-02").status(date(2026, 3, 31)) == STATUS_OVERDUE


def test_status_uses_effective_deadline_when_extension_permitted():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-10")
    assert deadline.status(date(2026, 3, 31)) == STATUS_PENDING
    assert deadline.status(date(2026, 4, 12)) == STATUS_PENDING
    assert deadline.status(date(2026, 4, 13)) == STATUS_DUE
    assert deadline.status(date(2026, 4, 14)) == STATUS_OVERDUE


def test_status_ignores_impermissible_extension():
    deadline = FoiaDeadline("R-1", "2026-03-02", "2026-03-31")
    assert deadline.status(date(2026, 3, 31)) == STATUS_OVERDUE


def test_status_accepts_iso_string_as_of():
    deadline = FoiaDeadline("R-1", "2026-03-02")
    assert deadline.status("2026-03-29") == STATUS_PENDING
    assert deadline.status("2026-03-30") == STATUS_DUE
    assert deadline.status("2026-03-31") == STATUS_OVERDUE


def test_status_rejects_invalid_as_of():
    with pytest.raises(ValueError):
        FoiaDeadline("R-1", "2026-03-02").status("not-a-date")


# ---------------------------------------------------------------------------
# track_foia_deadlines: rows, sorting, overhead
# ---------------------------------------------------------------------------


def test_track_returns_status_table_type():
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-10")
    assert isinstance(table, FoiaStatusTable)
    assert table.as_of == date(2026, 3, 10)


def test_track_row_fields_and_types():
    table = track_foia_deadlines(
        [FoiaDeadline("R-1", "2026-03-02", "2026-03-10")], as_of="2026-03-20"
    )
    assert table.rows == (
        {
            "request_id": "R-1",
            "received": "2026-03-02",
            "deadline": "2026-04-13",
            "extension_notice": "2026-03-10",
            "extension_permitted": True,
            "status": "pending",
            "business_days_remaining": 16,
        },
    )
    json.dumps(table.rows)


def test_track_rows_expose_extension_notice_none_when_absent():
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-10")
    row = table.rows[0]
    assert row["extension_notice"] is None
    assert row["extension_permitted"] is False


def test_track_business_days_remaining_zero_on_deadline():
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-30")
    assert table.rows[0]["business_days_remaining"] == 0
    assert table.rows[0]["status"] == STATUS_DUE


def test_track_business_days_remaining_negative_when_overdue():
    # 2026-04-02 is 3 working days after 2026-03-30.
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-04-02")
    assert table.rows[0]["business_days_remaining"] == -3
    assert table.rows[0]["status"] == STATUS_OVERDUE


def test_track_weekend_as_of_adds_no_business_days():
    # The deadline is Monday 2026-03-30.  Working days after it: 03-31, 04-01,
    # 04-02 and 04-03 (4).  Friday 04-03, Saturday 04-04 and Sunday 04-05 all
    # report the same count because the weekend adds no working days.
    friday = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-04-03")
    saturday = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-04-04")
    sunday = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-04-05")
    assert friday.rows[0]["business_days_remaining"] == -4
    assert saturday.rows[0]["business_days_remaining"] == -4
    assert sunday.rows[0]["business_days_remaining"] == -4
    assert saturday.rows[0]["status"] == STATUS_OVERDUE


def test_track_business_days_remaining_skips_holidays():
    # Receipt 2026-12-18 -> deadline 2027-01-20.  From 12-24 to 01-20 the
    # working days skipped are Christmas 12-25, New Year's Day 01-01 and
    # MLK Day 01-18, which is why 16 remain rather than a plain weekday count.
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-12-18")], as_of="2026-12-24")
    assert table.rows[0]["deadline"] == "2027-01-20"
    assert table.rows[0]["business_days_remaining"] == 16
    assert table.rows[0]["status"] == STATUS_PENDING


def test_track_sorted_by_effective_deadline_then_request_id():
    table = track_foia_deadlines(
        [
            FoiaDeadline("B", "2026-03-02"),
            FoiaDeadline("A", "2026-03-02"),
            FoiaDeadline("Z", "2026-03-01"),  # Sunday: counting starts 03-02
            FoiaDeadline("D", "2026-03-02", "2026-03-10"),  # extends deadline
        ],
        as_of="2026-03-10",
    )
    # Z (Sunday 03-01) falls due a working day earlier (2026-03-27) than the
    # Monday receipts (2026-03-30); those two tie and break by request_id.
    assert [row["request_id"] for row in table.rows] == ["Z", "A", "B", "D"]
    assert [row["deadline"] for row in table.rows] == [
        "2026-03-27",
        "2026-03-30",
        "2026-03-30",
        "2026-04-13",
    ]


def test_tie_breaks_by_request_id():
    table = track_foia_deadlines(
        [FoiaDeadline("B", "2026-03-02"), FoiaDeadline("A", "2026-03-02")],
        as_of="2026-03-10",
    )
    assert [row["request_id"] for row in table.rows] == ["A", "B"]


def test_track_sorts_sooner_deadline_before_later_ones():
    table = track_foia_deadlines(
        [
            FoiaDeadline("LATE", "2026-04-01"),
            FoiaDeadline("SOON", "2026-03-02"),
        ],
        as_of="2026-04-02",
    )
    assert [row["request_id"] for row in table.rows] == ["SOON", "LATE"]


def test_track_deadlines_tuple_matches_rows_order():
    table = track_foia_deadlines(
        [FoiaDeadline("Z", "2026-03-02"), FoiaDeadline("A", "2026-04-01")],
        as_of="2026-04-02",
    )
    assert [d.request_id for d in table.deadlines] == ["Z", "A"]
    assert [row["request_id"] for row in table.rows] == ["Z", "A"]


def test_track_is_iterable_indexable_and_sized():
    table = track_foia_deadlines(
        [FoiaDeadline("A", "2026-03-02"), FoiaDeadline("B", "2026-03-03")],
        as_of="2026-03-10",
    )
    assert len(table) == 2
    assert table[0]["request_id"] == "A"
    assert [row["request_id"] for row in table] == ["A", "B"]


def test_track_overdue_count():
    table = track_foia_deadlines(
        [
            FoiaDeadline("A", "2026-03-02"),  # due 03-30
            FoiaDeadline("B", "2026-03-02"),  # due 03-30
            FoiaDeadline("C", "2026-03-02", "2026-03-10"),  # due 04-13
        ],
        as_of="2026-03-31",
    )
    assert table.overdue_count == 2


def test_track_empty_requests():
    table = track_foia_deadlines([], as_of="2026-03-10")
    assert table.rows == ()
    assert table.deadlines == ()
    assert table.overdue_count == 0
    assert len(table) == 0
    assert table.rendered.splitlines() == [
        "REQUEST_ID  RECEIVED  DEADLINE  EXTENSION  DAYS_LEFT  STATUS"
    ]


def test_track_accepts_mapping_items():
    table = track_foia_deadlines(
        [{"request_id": "R-1", "received": "2026-03-02", "extension_notice": "2026-03-10"}],
        as_of="2026-03-20",
    )
    assert table.rows[0]["deadline"] == "2026-04-13"
    assert table.rows[0]["extension_notice"] == "2026-03-10"


def test_track_accepts_mapping_without_extension_notice():
    table = track_foia_deadlines(
        [{"request_id": "R-1", "received": "2026-03-02"}], as_of="2026-03-20"
    )
    assert table.rows[0]["deadline"] == "2026-03-30"
    assert table.rows[0]["extension_notice"] is None


def test_track_accepts_date_objects_and_strings_for_as_of():
    by_string = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-30")
    by_date = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of=date(2026, 3, 30))
    assert by_string.rows == by_date.rows


def test_track_is_deterministic_across_runs():
    requests = [
        FoiaDeadline("B", "2026-03-02"),
        FoiaDeadline("A", "2026-03-02", "2026-03-10"),
        FoiaDeadline("C", "2026-02-27"),
    ]
    first = track_foia_deadlines(requests, as_of="2026-03-31")
    second = track_foia_deadlines(requests, as_of="2026-03-31")
    assert first.rows == second.rows
    assert first.rendered == second.rendered


def test_track_does_not_mutate_requests():
    requests = [FoiaDeadline("R-1", "2026-03-02")]
    before = list(requests)
    track_foia_deadlines(requests, as_of="2026-03-31")
    assert requests == before


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def test_rendered_header_and_row_alignment():
    table = track_foia_deadlines(
        [FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-10"
    )
    lines = table.rendered.splitlines()
    assert lines[0].split() == [
        "REQUEST_ID",
        "RECEIVED",
        "DEADLINE",
        "EXTENSION",
        "DAYS_LEFT",
        "STATUS",
    ]
    assert lines[1].split() == ["R-1", "2026-03-02", "2026-03-30", "-", "14", "pending"]


def test_rendered_rows_in_sorted_order():
    table = track_foia_deadlines(
        [
            FoiaDeadline("LATE", "2026-03-02", "2026-03-10"),  # deadline 04-13
            FoiaDeadline("SOON", "2026-03-02"),  # deadline 03-30
        ],
        as_of="2026-03-31",
    )
    body = table.rendered.splitlines()[1:]
    assert [line.split()[0] for line in body] == ["SOON", "LATE"]
    assert [line.split()[-1] for line in body] == ["overdue", "pending"]


def test_rendered_shows_extension_notice_date():
    table = track_foia_deadlines(
        [FoiaDeadline("R-1", "2026-03-02", "2026-03-10")], as_of="2026-03-20"
    )
    assert "2026-03-10" in table.rendered.splitlines()[1]


def test_rendered_table_alias_and_str():
    table = track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="2026-03-10")
    assert table.table == table.rendered
    assert str(table) == table.rendered
    assert "R-1" in str(table)


def test_to_dict_is_json_compatible():
    table = track_foia_deadlines(
        [FoiaDeadline("R-1", "2026-03-02"), FoiaDeadline("R-2", "2026-03-02")],
        as_of="2026-03-31",
    )
    payload = table.to_dict()
    assert payload["as_of"] == "2026-03-31"
    assert payload["overdue_count"] == 2
    assert [row["request_id"] for row in payload["rows"]] == ["R-1", "R-2"]
    assert payload["table"] == table.rendered
    json.dumps(payload)


def test_rendered_is_stable_and_has_no_trailing_whitespace():
    requests = [FoiaDeadline("R-1", "2026-03-02"), FoiaDeadline("R-2", "2026-12-18")]
    first = track_foia_deadlines(requests, as_of="2026-12-20")
    second = track_foia_deadlines(list(reversed(requests)), as_of="2026-12-20")
    assert first.rendered == second.rendered
    for line in first.rendered.splitlines():
        assert line == line.rstrip()


def test_rendered_column_widths_align():
    table = track_foia_deadlines(
        [
            FoiaDeadline("R-1", "2026-03-02"),
            FoiaDeadline("LONG-REQUEST-ID-0001", "2026-12-18", "2027-01-05"),
        ],
        as_of="2027-01-10",
    )
    lines = table.rendered.splitlines()
    header = lines[0]
    # The STATUS column begins at the same offset on every line because the
    # longer request id widens the first column for all rows.
    status_col = header.index("STATUS")
    assert lines[0][status_col:].strip() == "STATUS"
    assert [line[status_col:].strip() for line in lines[1:]] == ["overdue", "pending"]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_invalid_received_string_raises():
    with pytest.raises(ValueError):
        FoiaDeadline("R-1", "2026-13-01")


def test_invalid_received_type_raises():
    with pytest.raises(ValueError):
        FoiaDeadline("R-1", 20260302)  # type: ignore[arg-type]


def test_datetime_received_is_rejected():
    with pytest.raises(ValueError):
        FoiaDeadline("R-1", datetime(2026, 3, 2, 12, 0))  # type: ignore[arg-type]


def test_empty_request_id_raises():
    with pytest.raises(ValueError):
        FoiaDeadline("   ", "2026-03-02")


def test_non_string_request_id_raises():
    with pytest.raises(ValueError):
        FoiaDeadline(None, "2026-03-02")  # type: ignore[arg-type]


def test_invalid_extension_notice_raises():
    with pytest.raises(ValueError):
        FoiaDeadline("R-1", "2026-03-02", "not-a-date")


def test_duplicate_request_ids_raise():
    with pytest.raises(ValueError):
        track_foia_deadlines(
            [FoiaDeadline("R-1", "2026-03-02"), FoiaDeadline("R-1", "2026-03-03")],
            as_of="2026-03-10",
        )


def test_non_deadline_item_raises():
    with pytest.raises(ValueError):
        track_foia_deadlines(["not-a-deadline"], as_of="2026-03-10")


def test_mapping_missing_request_id_raises():
    with pytest.raises(ValueError):
        track_foia_deadlines([{"received": "2026-03-02"}], as_of="2026-03-10")


def test_mapping_missing_received_raises():
    with pytest.raises(ValueError):
        track_foia_deadlines([{"request_id": "R-1"}], as_of="2026-03-10")


def test_mapping_with_unknown_key_raises():
    with pytest.raises(ValueError):
        track_foia_deadlines(
            [{"request_id": "R-1", "received": "2026-03-02", "extra": "x"}],
            as_of="2026-03-10",
        )


def test_as_of_string_is_required():
    with pytest.raises(TypeError):
        track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")])  # type: ignore[call-arg]


def test_as_of_invalid_date_raises():
    with pytest.raises(ValueError):
        track_foia_deadlines([FoiaDeadline("R-1", "2026-03-02")], as_of="nope")


def test_requests_cannot_be_a_single_mapping():
    with pytest.raises(ValueError):
        track_foia_deadlines(
            {"request_id": "R-1", "received": "2026-03-02"}, as_of="2026-03-10"
        )


def test_requests_cannot_be_a_string():
    with pytest.raises(ValueError):
        track_foia_deadlines("R-1", as_of="2026-03-10")  # type: ignore[arg-type]


def test_generator_of_requests_is_accepted():
    table = track_foia_deadlines(
        (FoiaDeadline(f"R-{i}", "2026-03-02") for i in range(3)),
        as_of="2026-03-10",
    )
    assert [row["request_id"] for row in table.rows] == ["R-0", "R-1", "R-2"]


# ---------------------------------------------------------------------------
# End-to-end scenario
# ---------------------------------------------------------------------------


def test_mixed_batch_scenario():
    table = track_foia_deadlines(
        [
            FoiaDeadline("FOIA-2026-001", "2026-03-02"),  # due 2026-03-30
            FoiaDeadline("FOIA-2026-002", "2026-03-02", "2026-03-20"),  # due 2026-04-13
            FoiaDeadline("FOIA-2026-003", "2026-04-01"),  # due 2026-04-29
            FoiaDeadline("FOIA-2026-004", "2026-02-27"),  # due 2026-03-27
        ],
        as_of="2026-03-31",
    )
    rows = {row["request_id"]: row for row in table.rows}
    assert _row(table, "FOIA-2026-004") == rows["FOIA-2026-004"]
    assert rows["FOIA-2026-004"]["status"] == STATUS_OVERDUE
    assert rows["FOIA-2026-004"]["deadline"] == "2026-03-27"
    assert rows["FOIA-2026-001"]["status"] == STATUS_OVERDUE
    assert rows["FOIA-2026-002"]["status"] == STATUS_PENDING
    assert rows["FOIA-2026-002"]["deadline"] == "2026-04-13"
    assert rows["FOIA-2026-003"]["status"] == STATUS_PENDING
    assert rows["FOIA-2026-003"]["deadline"] == "2026-04-29"
    assert [row["request_id"] for row in table.rows] == [
        "FOIA-2026-004",
        "FOIA-2026-001",
        "FOIA-2026-002",
        "FOIA-2026-003",
    ]
    assert table.overdue_count == 2
    rendered = table.rendered
    assert "FOIA-2026-004" in rendered
    assert rendered.count("overdue") == 2
    assert rendered.count("pending") == 2
