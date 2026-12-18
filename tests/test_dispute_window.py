"""Deterministic tests for the dispute-window evaluation contract."""

from datetime import date, datetime, timedelta, timezone

import pytest

from subnet_contracts.dispute_window import evaluate_dispute_window

OPENED = datetime(2026, 5, 20, 12, 0, 0, tzinfo=timezone.utc)
OPENED_ISO = "2026-05-20T12:00:00Z"
BASE_ISO = "2026-05-20T13:00:00Z"
EXTENDED_ISO = "2026-05-20T14:00:00Z"

EXPECTED_KEYS = [
    "opened_at_utc",
    "now_utc",
    "window_seconds",
    "extensions",
    "max_extensions",
    "base_deadline_utc",
    "extended_deadline_utc",
    "remaining_seconds",
    "state",
]


def evaluate(opened=OPENED_ISO, now=OPENED_ISO, **overrides):
    return evaluate_dispute_window(opened, now, **overrides)


# --- exact full-dict results --------------------------------------------


def test_default_open_window_full_result():
    result = evaluate(now="2026-05-20T12:30:00Z")

    assert result == {
        "opened_at_utc": "2026-05-20T12:00:00Z",
        "now_utc": "2026-05-20T12:30:00Z",
        "window_seconds": 3600,
        "extensions": 0,
        "max_extensions": 2,
        "base_deadline_utc": "2026-05-20T13:00:00Z",
        "extended_deadline_utc": "2026-05-20T13:00:00Z",
        "remaining_seconds": 1800,
        "state": "open",
    }


def test_extended_window_full_result():
    result = evaluate(now="2026-05-20T13:30:00Z", extensions=1)

    assert result == {
        "opened_at_utc": "2026-05-20T12:00:00Z",
        "now_utc": "2026-05-20T13:30:00Z",
        "window_seconds": 3600,
        "extensions": 1,
        "max_extensions": 2,
        "base_deadline_utc": "2026-05-20T13:00:00Z",
        "extended_deadline_utc": "2026-05-20T14:00:00Z",
        "remaining_seconds": 1800,
        "state": "extended",
    }


def test_expired_window_full_result():
    result = evaluate(now="2026-05-20T14:00:01Z", extensions=1)

    assert result == {
        "opened_at_utc": "2026-05-20T12:00:00Z",
        "now_utc": "2026-05-20T14:00:01Z",
        "window_seconds": 3600,
        "extensions": 1,
        "max_extensions": 2,
        "base_deadline_utc": "2026-05-20T13:00:00Z",
        "extended_deadline_utc": "2026-05-20T14:00:00Z",
        "remaining_seconds": 0,
        "state": "expired",
    }


# --- states and remaining_seconds ---------------------------------------


def test_open_state_and_remaining_seconds():
    result = evaluate(now="2026-05-20T12:59:59Z")

    assert result["state"] == "open"
    assert result["remaining_seconds"] == 1


def test_extended_state_and_remaining_seconds():
    result = evaluate(now="2026-05-20T13:15:00Z", extensions=1)

    assert result["state"] == "extended"
    assert result["remaining_seconds"] == 2700


def test_expired_state_and_remaining_seconds():
    result = evaluate(now="2026-05-20T15:00:00Z")

    assert result["state"] == "expired"
    assert result["remaining_seconds"] == 0


# --- extension arithmetic -----------------------------------------------


def test_zero_extensions_extended_deadline_equals_base_deadline():
    result = evaluate(now="2026-05-20T12:30:00Z", extensions=0)

    assert result["extended_deadline_utc"] == result["base_deadline_utc"]
    assert result["state"] == "open"


@pytest.mark.parametrize(
    "now",
    [
        "2026-05-20T13:00:00.000001Z",
        "2026-05-20T13:00:01Z",
        "2026-05-20T14:00:00Z",
        "2026-05-21T00:00:00Z",
    ],
)
def test_zero_extensions_never_reports_extended(now):
    result = evaluate(now=now, extensions=0)

    assert result["state"] == "expired"
    assert result["extended_deadline_utc"] == result["base_deadline_utc"]


def test_multiple_extensions_add_multiple_base_windows():
    result = evaluate(
        now="2026-05-20T14:30:00Z",
        window_seconds=3600,
        extensions=2,
        max_extensions=2,
    )

    assert result["base_deadline_utc"] == "2026-05-20T13:00:00Z"
    assert result["extended_deadline_utc"] == "2026-05-20T15:00:00Z"
    assert result["remaining_seconds"] == 1800
    assert result["state"] == "extended"


def test_extensions_use_custom_base_window_length():
    result = evaluate(
        now="2026-05-20T12:02:30Z",
        window_seconds=60,
        extensions=2,
        max_extensions=2,
    )

    assert result["base_deadline_utc"] == "2026-05-20T12:01:00Z"
    assert result["extended_deadline_utc"] == "2026-05-20T12:03:00Z"
    assert result["remaining_seconds"] == 30
    assert result["state"] == "extended"


# --- inclusive deadline boundaries --------------------------------------


def test_exact_base_deadline_is_open_without_extensions():
    result = evaluate(now=BASE_ISO, extensions=0)

    assert result["state"] == "open"
    assert result["remaining_seconds"] == 0


def test_one_microsecond_past_base_deadline_expires_without_extensions():
    result = evaluate(now="2026-05-20T13:00:00.000001Z", extensions=0)

    assert result["state"] == "expired"
    assert result["remaining_seconds"] == 0


def test_exact_base_deadline_is_open_with_extensions():
    result = evaluate(now=BASE_ISO, extensions=2)

    assert result["state"] == "open"
    assert result["remaining_seconds"] == 7200


def test_one_microsecond_past_base_deadline_is_extended():
    result = evaluate(now="2026-05-20T13:00:00.000001Z", extensions=1)

    assert result["state"] == "extended"
    assert result["remaining_seconds"] == 3599


def test_exact_extended_deadline_is_extended():
    result = evaluate(now=EXTENDED_ISO, extensions=1)

    assert result["state"] == "extended"
    assert result["remaining_seconds"] == 0


def test_one_microsecond_past_extended_deadline_is_expired():
    result = evaluate(now="2026-05-20T14:00:00.000001Z", extensions=1)

    assert result["state"] == "expired"
    assert result["remaining_seconds"] == 0


# --- zero window and now before opened ----------------------------------


def test_zero_window_seconds():
    at_open = evaluate(now=OPENED_ISO, window_seconds=0)
    assert at_open["base_deadline_utc"] == OPENED_ISO
    assert at_open["extended_deadline_utc"] == OPENED_ISO
    assert at_open["remaining_seconds"] == 0
    assert at_open["state"] == "open"

    before_open = evaluate(now="2026-05-20T11:59:59Z", window_seconds=0)
    assert before_open["state"] == "open"
    assert before_open["remaining_seconds"] == 1

    after_open = evaluate(
        now="2026-05-20T12:00:00.000001Z", window_seconds=0
    )
    assert after_open["state"] == "expired"
    assert after_open["remaining_seconds"] == 0


def test_zero_window_with_extensions_still_has_zero_length_windows():
    result = evaluate(
        now="2026-05-20T12:00:01Z",
        window_seconds=0,
        extensions=2,
        max_extensions=2,
    )

    assert result["base_deadline_utc"] == OPENED_ISO
    assert result["extended_deadline_utc"] == OPENED_ISO
    assert result["state"] == "expired"


def test_now_before_opened_at():
    result = evaluate(now="2026-05-20T11:00:00Z")

    assert result["opened_at_utc"] == OPENED_ISO
    assert result["now_utc"] == "2026-05-20T11:00:00Z"
    assert result["base_deadline_utc"] == "2026-05-20T13:00:00Z"
    assert result["remaining_seconds"] == 7200
    assert result["state"] == "open"


# --- accepted timestamp forms -------------------------------------------


def test_naive_datetimes_are_interpreted_as_utc():
    result = evaluate_dispute_window(
        datetime(2026, 5, 20, 12, 0, 0),
        datetime(2026, 5, 20, 12, 30, 0),
    )

    assert result["opened_at_utc"] == OPENED_ISO
    assert result["now_utc"] == "2026-05-20T12:30:00Z"
    assert result["remaining_seconds"] == 1800
    assert result["state"] == "open"


def test_aware_datetimes_with_non_utc_offset_are_normalized():
    offset = timezone(timedelta(hours=5, minutes=30))
    opened = datetime(2026, 5, 20, 17, 30, 0, tzinfo=offset)
    now = datetime(2026, 5, 20, 18, 0, 0, tzinfo=offset)

    result = evaluate_dispute_window(opened, now)

    assert result["opened_at_utc"] == OPENED_ISO
    assert result["now_utc"] == "2026-05-20T12:30:00Z"
    assert result["base_deadline_utc"] == BASE_ISO
    assert result["remaining_seconds"] == 1800
    assert result["state"] == "open"


def test_dates_are_midnight_utc():
    result = evaluate_dispute_window(date(2026, 5, 20), date(2026, 5, 20))

    assert result["opened_at_utc"] == "2026-05-20T00:00:00Z"
    assert result["now_utc"] == "2026-05-20T00:00:00Z"
    assert result["base_deadline_utc"] == "2026-05-20T01:00:00Z"
    assert result["remaining_seconds"] == 3600
    assert result["state"] == "open"


def test_unix_int_and_float_seconds():
    opened_ts = OPENED.timestamp()

    from_ints = evaluate_dispute_window(
        int(opened_ts), int(opened_ts) + 1800
    )
    from_floats = evaluate_dispute_window(
        float(opened_ts), float(opened_ts) + 1800.0
    )

    assert from_ints == from_floats
    assert from_ints["opened_at_utc"] == OPENED_ISO
    assert from_ints["now_utc"] == "2026-05-20T12:30:00Z"
    assert from_ints["remaining_seconds"] == 1800
    assert from_ints["state"] == "open"


def test_iso_strings_with_z_lowercase_z_and_offsets():
    zulu = evaluate_dispute_window(
        "2026-05-20T12:00:00Z", "2026-05-20T12:30:00Z"
    )
    lower_z = evaluate_dispute_window(
        "2026-05-20T12:00:00z", "2026-05-20T12:30:00z"
    )
    offset = evaluate_dispute_window(
        "2026-05-20T14:00:00+02:00", "2026-05-20T14:30:00+02:00"
    )
    naive_iso = evaluate_dispute_window(
        "2026-05-20T12:00:00", "2026-05-20T12:30:00"
    )

    assert zulu == lower_z == offset == naive_iso
    assert zulu["opened_at_utc"] == OPENED_ISO
    assert zulu["now_utc"] == "2026-05-20T12:30:00Z"


def test_fractional_unix_seconds_keep_microseconds():
    result = evaluate_dispute_window(
        float(OPENED.timestamp()) + 0.5,
        "2026-05-20T12:30:00Z",
    )

    assert result["opened_at_utc"] == "2026-05-20T12:00:00.500000Z"
    assert result["base_deadline_utc"] == "2026-05-20T13:00:00.500000Z"
    assert result["remaining_seconds"] == 1800


# --- invalid timestamps --------------------------------------------------


@pytest.mark.parametrize("bad", [True, False])
def test_bool_timestamps_are_rejected(bad):
    with pytest.raises(TypeError):
        evaluate_dispute_window(bad, OPENED)
    with pytest.raises(TypeError):
        evaluate_dispute_window(OPENED, bad)


@pytest.mark.parametrize(
    "bad",
    [None, object(), b"2026-05-20T12:00:00Z", ["2026-05-20"], 1 + 2j],
)
def test_unsupported_timestamp_types_are_rejected(bad):
    with pytest.raises(TypeError):
        evaluate_dispute_window(bad, OPENED)
    with pytest.raises(TypeError):
        evaluate_dispute_window(OPENED, bad)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "not-a-timestamp",
        "2026-13-40T99:00:00Z",
        "Z",
        "2026-05-20T12:00:00+99:00",
    ],
)
def test_unparseable_timestamp_strings_are_rejected(bad):
    with pytest.raises(ValueError):
        evaluate_dispute_window(bad, OPENED)
    with pytest.raises(ValueError):
        evaluate_dispute_window(OPENED, bad)


def test_out_of_range_unix_timestamps_are_rejected():
    with pytest.raises(ValueError):
        evaluate_dispute_window(10**20, OPENED)
    with pytest.raises(ValueError):
        evaluate_dispute_window(OPENED, float("inf"))


# --- invalid window/extension arguments ---------------------------------


@pytest.mark.parametrize("bad", [True, False, 1.5, "3600", None])
def test_non_integer_window_seconds_is_rejected(bad):
    with pytest.raises(TypeError):
        evaluate(window_seconds=bad)


@pytest.mark.parametrize("bad", [-1, -3600])
def test_negative_window_seconds_is_rejected(bad):
    with pytest.raises(ValueError):
        evaluate(window_seconds=bad)


@pytest.mark.parametrize("bad", [True, False, 1.5, "0", None])
def test_non_integer_extensions_is_rejected(bad):
    with pytest.raises(TypeError):
        evaluate(extensions=bad)


def test_negative_extensions_is_rejected():
    with pytest.raises(ValueError):
        evaluate(extensions=-1)


@pytest.mark.parametrize("bad", [True, False, 1.5, "2", None])
def test_non_integer_max_extensions_is_rejected(bad):
    with pytest.raises(TypeError):
        evaluate(max_extensions=bad)


def test_negative_max_extensions_is_rejected():
    with pytest.raises(ValueError):
        evaluate(max_extensions=-1)


def test_extensions_greater_than_max_extensions_is_rejected():
    with pytest.raises(ValueError):
        evaluate(extensions=3)
    with pytest.raises(ValueError):
        evaluate(extensions=1, max_extensions=0)


def test_extensions_equal_to_max_extensions_is_allowed():
    result = evaluate(now="2026-05-20T14:30:00Z", extensions=2)

    assert result["extensions"] == 2
    assert result["max_extensions"] == 2
    assert result["extended_deadline_utc"] == "2026-05-20T15:00:00Z"
    assert result["state"] == "extended"


def test_keyword_only_arguments_are_enforced():
    with pytest.raises(TypeError):
        evaluate_dispute_window(OPENED, OPENED, 3600)
    with pytest.raises(TypeError):
        evaluate_dispute_window(OPENED, OPENED, 3600, 1, 2)


# --- determinism, key order, and types ----------------------------------


def test_repeated_calls_are_deterministic():
    args = ("2026-05-20T12:00:00Z", "2026-05-20T13:30:00Z")
    kwargs = {"window_seconds": 3600, "extensions": 1, "max_extensions": 2}

    first = evaluate_dispute_window(*args, **kwargs)
    for _ in range(10):
        assert evaluate_dispute_window(*args, **kwargs) == first


def test_equivalent_timestamp_representations_produce_identical_results():
    from_strings = evaluate_dispute_window(
        "2026-05-20T12:00:00Z",
        "2026-05-20T13:30:00Z",
        extensions=1,
    )
    from_datetimes = evaluate_dispute_window(
        datetime(2026, 5, 20, 8, 0, 0, tzinfo=timezone(timedelta(hours=-4))),
        datetime(2026, 5, 20, 9, 30, 0, tzinfo=timezone(timedelta(hours=-4))),
        extensions=1,
    )
    from_unix = evaluate_dispute_window(
        int(OPENED.timestamp()),
        int(OPENED.timestamp()) + 5400,
        extensions=1,
    )

    assert from_strings == from_datetimes == from_unix


def test_output_key_order_and_types():
    result = evaluate(now="2026-05-20T12:30:00Z")

    assert list(result) == EXPECTED_KEYS
    assert type(result["opened_at_utc"]) is str
    assert type(result["now_utc"]) is str
    assert type(result["window_seconds"]) is int
    assert type(result["extensions"]) is int
    assert type(result["max_extensions"]) is int
    assert type(result["base_deadline_utc"]) is str
    assert type(result["extended_deadline_utc"]) is str
    assert type(result["remaining_seconds"]) is int
    assert type(result["state"]) is str
    assert result["state"] in {"open", "extended", "expired"}

    for key in (
        "opened_at_utc",
        "now_utc",
        "base_deadline_utc",
        "extended_deadline_utc",
    ):
        assert result[key].endswith("Z")


def test_remaining_seconds_truncates_fractional_seconds_toward_zero():
    result = evaluate(now="2026-05-20T12:59:59.500000Z")

    assert result["state"] == "open"
    assert result["remaining_seconds"] == 0
    assert type(result["remaining_seconds"]) is int