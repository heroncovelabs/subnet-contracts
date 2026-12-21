"""Deterministic tests for the post-pilot subnet ROI scorecard."""

import copy
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from subnet_contracts.subnet_pilot_roi_scorecard import (
    ACCEPTED_STATUS,
    SIGNATURE,
    SUBMISSION_BASIS,
    SUMMARY_KEYS,
    render_pilot_roi_scorecard,
    summarize_pilot_deliveries,
)

UTC = timezone.utc


def delivery(status="accepted", submitted_at=None, accepted_at=None, settled_usd=None, **extra):
    data = {"status": status, **extra}
    if submitted_at is not None:
        data["submitted_at"] = submitted_at
    if accepted_at is not None:
        data["accepted_at"] = accepted_at
    if settled_usd is not None:
        data["settled_usd"] = settled_usd
    return data


def accepted(hours, settled_usd=None, **extra):
    """An accepted delivery submitted at a fixed instant and accepted ``hours`` later."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return delivery(
        "accepted",
        submitted_at=start,
        accepted_at=start + timedelta(hours=hours),
        settled_usd=settled_usd,
        **extra,
    )


def rejected(settled_usd=None, **extra):
    return delivery("rejected", settled_usd=settled_usd, **extra)


def scorecard_rows(text):
    """Parse the Metric/Value table rows out of a rendered scorecard."""
    rows = {}
    for line in text.splitlines():
        if line.startswith("| ") and not line.startswith("| Metric"):
            name, _, value = line.strip("|").partition("|")
            if name.strip() == "---":
                continue
            rows[name.strip()] = value.strip()
    return rows


# --- summary basics ---------------------------------------------------------


def test_summary_key_order_and_types():
    summary = summarize_pilot_deliveries(
        [accepted(4, "1.50"), rejected()],
        pilot_budget_usd="2.00",
    )

    assert list(summary) == list(SUMMARY_KEYS)
    assert summary["delivery_count"] == 2
    assert summary["accepted_count"] == 1
    assert summary["accepted_subnet_share_pct"] == Decimal("50.0000")
    assert summary["median_turnaround_hours"] == Decimal("4")
    assert summary["settled_usd"] == Decimal("1.50")
    assert summary["pilot_budget_usd"] == Decimal("2.00")
    assert summary["budget_utilization_pct"] == Decimal("75.00")
    assert summary["under_budget"] is True


def test_empty_deliveries():
    summary = summarize_pilot_deliveries([], pilot_budget_usd="10.00")

    assert summary == {
        "delivery_count": 0,
        "accepted_count": 0,
        "accepted_subnet_share_pct": Decimal("0.0000"),
        "median_turnaround_hours": None,
        "settled_usd": Decimal("0"),
        "pilot_budget_usd": Decimal("10.00"),
        "budget_utilization_pct": Decimal("0.00"),
        "under_budget": True,
    }


def test_no_accepted_deliveries_has_no_median():
    summary = summarize_pilot_deliveries(
        [rejected("0.25"), delivery("pending")],
        pilot_budget_usd="1.00",
    )

    assert summary["accepted_count"] == 0
    assert summary["accepted_subnet_share_pct"] == Decimal("0.0000")
    assert summary["median_turnaround_hours"] is None
    assert summary["settled_usd"] == Decimal("0.25")
    assert summary["budget_utilization_pct"] == Decimal("25.00")


def test_status_is_normalized_case_insensitively_with_whitespace():
    deliveries = [
        delivery("  ACCEPTED ", submitted_at="2026-01-01T00:00:00Z", accepted_at="2026-01-01T02:00:00Z"),
        delivery("Accepted", submitted_at="2026-01-01T00:00:00Z", accepted_at="2026-01-01T04:00:00Z"),
        delivery("Rejected"),
    ]

    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    assert summary["accepted_count"] == 2
    assert summary["accepted_subnet_share_pct"] == Decimal("66.6667")
    assert summary["median_turnaround_hours"] == Decimal("3")
    assert ACCEPTED_STATUS == "accepted"


# --- turnaround / median ----------------------------------------------------


def test_median_turnaround_is_exact_hours_odd_and_even():
    odd = summarize_pilot_deliveries(
        [accepted(2), accepted(10), accepted(24)],
        pilot_budget_usd="1",
    )
    assert odd["median_turnaround_hours"] == Decimal("10")

    even = summarize_pilot_deliveries(
        [accepted(2), accepted(10), accepted(12), accepted(24)],
        pilot_budget_usd="1",
    )
    # (10 + 12) / 2 = 11
    assert even["median_turnaround_hours"] == Decimal("11")


def test_median_turnaround_rounds_half_even_at_integer_hours():
    # Even count whose middle values average 10.5 hours -> half-even to 10
    # (10 is the even integer).
    hours = [10, 11]
    summary = summarize_pilot_deliveries(
        [accepted(h) for h in hours],
        pilot_budget_usd="1",
    )
    assert summary["median_turnaround_hours"] == Decimal("10")


def test_fractional_hours_rounded_once_after_median():
    # Each delivery is 30 minutes; stayed exact during the median, then rounded.
    base = datetime(2026, 3, 1, tzinfo=UTC)
    deliveries = [
        delivery("accepted", submitted_at=base, accepted_at=base + timedelta(minutes=30)),
        delivery("accepted", submitted_at=base, accepted_at=base + timedelta(minutes=90)),
        delivery("accepted", submitted_at=base, accepted_at=base + timedelta(minutes=90)),
    ]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    # Exact turnarounds: 0.5, 1.5, 1.5 hours -> median 1.5 -> half-even 2.
    assert summary["median_turnaround_hours"] == Decimal("2")


def test_zero_hour_turnaround_is_allowed():
    summary = summarize_pilot_deliveries(
        [
            delivery(
                "accepted",
                submitted_at="2026-01-01T00:00:00Z",
                accepted_at="2026-01-01T00:00:00Z",
            )
        ],
        pilot_budget_usd="1",
    )
    assert summary["median_turnaround_hours"] == Decimal("0")


def test_timestamps_accept_offsets_and_normalize_to_utc():
    deliveries = [
        delivery(
            "accepted",
            submitted_at="2026-01-01T00:00:00+00:00",
            accepted_at="2026-01-01T02:00:00+02:00",  # == 00:00Z -> 0 hours
        ),
        delivery(
            "accepted",
            submitted_at="2026-01-01T00:00:00Z",
            accepted_at="2026-01-01T05:00:00+03:00",  # == 02:00Z -> 2 hours
        ),
    ]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    assert summary["median_turnaround_hours"] == Decimal("1")


def test_timestamps_accept_aware_datetimes():
    start = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    end = start + timedelta(hours=7)
    summary = summarize_pilot_deliveries(
        [delivery("accepted", submitted_at=start, accepted_at=end)],
        pilot_budget_usd="1",
    )
    assert summary["median_turnaround_hours"] == Decimal("7")


def test_lowercase_t_and_z_separators_are_accepted():
    summary = summarize_pilot_deliveries(
        [
            delivery(
                "accepted",
                submitted_at="2026-01-01t00:00:00z",
                accepted_at="2026-01-01T06:00:00z",
            )
        ],
        pilot_budget_usd="1",
    )
    assert summary["median_turnaround_hours"] == Decimal("6")


def test_non_accepted_deliveries_ignore_timestamps():
    summary = summarize_pilot_deliveries(
        [delivery("rejected", submitted_at="not a timestamp", accepted_at=object())],
        pilot_budget_usd="1",
    )
    assert summary["accepted_count"] == 0
    assert summary["median_turnaround_hours"] is None


# --- spend vs budget --------------------------------------------------------


def test_settled_spend_sums_exact_decimals_across_statuses():
    summary = summarize_pilot_deliveries(
        [
            accepted(1, "0.10"),
            accepted(1, Decimal("0.20")),
            rejected("1.05"),
            delivery("pending", settled_usd=2),
        ],
        pilot_budget_usd="10.00",
    )
    assert summary["settled_usd"] == Decimal("3.35")
    assert summary["budget_utilization_pct"] == Decimal("33.50")


def test_under_budget_boundary_is_inclusive():
    exact = summarize_pilot_deliveries([accepted(1, "2.00")], pilot_budget_usd="2.00")
    assert exact["under_budget"] is True
    assert exact["budget_utilization_pct"] == Decimal("100.00")

    over = summarize_pilot_deliveries([accepted(1, "2.01")], pilot_budget_usd="2.00")
    assert over["under_budget"] is False
    assert over["budget_utilization_pct"] == Decimal("100.50")


def test_utilization_rounds_half_even_to_two_places():
    summary = summarize_pilot_deliveries([accepted(1, "1.00")], pilot_budget_usd="3.00")
    assert summary["budget_utilization_pct"] == Decimal("33.33")

    # 2/3 of 100 = 66.666... -> 66.67
    summary = summarize_pilot_deliveries([accepted(1, "2.00")], pilot_budget_usd="3.00")
    assert summary["budget_utilization_pct"] == Decimal("66.67")


def test_utilization_exact_half_tie_rounds_half_even():
    # 1 cent against 8 dollars = 0.125% -> 0.12 (2 is even).
    summary = summarize_pilot_deliveries([accepted(1, "0.01")], pilot_budget_usd="8.00")
    assert summary["budget_utilization_pct"] == Decimal("0.12")

    # 1 cent against 2 dollars = 0.5% exactly.
    summary = summarize_pilot_deliveries([accepted(1, "0.01")], pilot_budget_usd="2.00")
    assert summary["budget_utilization_pct"] == Decimal("0.50")

    # 1 cent against 40 cents = 2.5% exactly (trailing zero kept at scale 2).
    summary = summarize_pilot_deliveries([accepted(1, "0.01")], pilot_budget_usd="0.40")
    assert summary["budget_utilization_pct"] == Decimal("2.50")


def test_very_large_amounts_do_not_overflow_decimal_precision():
    big = "9" * 40 + ".99"
    summary = summarize_pilot_deliveries(
        [accepted(1, big)],
        pilot_budget_usd="1.00",
    )
    assert summary["settled_usd"] == Decimal(big)
    assert summary["under_budget"] is False


def test_many_deliveries_with_one_accepted_share_is_exact():
    deliveries = [accepted(1)] + [rejected() for _ in range(998)]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1.00")
    # 1 / 999 * 100 = 0.1001001... -> 0.1001
    assert summary["accepted_subnet_share_pct"] == Decimal("0.1001")


def test_sub_second_turnaround_is_ignored_below_one_hour():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    deliveries = [
        delivery("accepted", submitted_at=start, accepted_at=start + timedelta(milliseconds=500)),
    ]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    assert summary["median_turnaround_hours"] == Decimal("0")


def test_second_level_precision_is_kept_exactly():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    deliveries = [
        delivery("accepted", submitted_at=start, accepted_at=start + timedelta(seconds=5400)),  # 1.5h
    ]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    # 1.5 -> half-even 2
    assert summary["median_turnaround_hours"] == Decimal("2")


def test_negative_zero_amount_is_folded_to_positive_zero():
    summary = summarize_pilot_deliveries(
        [accepted(1, Decimal("-0.00"))],
        pilot_budget_usd="1.00",
    )
    assert summary["settled_usd"] == Decimal("0")
    assert summary["settled_usd"].is_signed() is False


def test_whole_cent_trailing_zeros_are_accepted():
    summary = summarize_pilot_deliveries(
        [accepted(1, "1.500"), accepted(1, "0.010")],
        pilot_budget_usd="1.000",
    )
    assert summary["settled_usd"] == Decimal("1.51")


def test_missing_settled_key_and_none_are_not_settled():
    summary = summarize_pilot_deliveries(
        [accepted(1), delivery("pending", settled_usd=None)],
        pilot_budget_usd="1.00",
    )
    assert summary["settled_usd"] == Decimal("0")


def test_accepted_share_is_rounded_half_even():
    deliveries = [accepted(1)] + [rejected() for _ in range(2)]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    assert summary["accepted_subnet_share_pct"] == Decimal("33.3333")

    deliveries = [accepted(1)] * 2 + [rejected()]
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="1")
    assert summary["accepted_subnet_share_pct"] == Decimal("66.6667")


# --- determinism and immutability ------------------------------------------


def test_input_order_does_not_change_summary_or_rendering():
    deliveries = [
        accepted(4, "0.50"),
        accepted(9, "0.25"),
        rejected("1.00"),
    ]
    forward = render_pilot_roi_scorecard(deliveries, pilot_budget_usd="3.00")
    backward = render_pilot_roi_scorecard(list(reversed(deliveries)), pilot_budget_usd="3.00")
    assert forward == backward


def test_inputs_are_not_mutated():
    deliveries = [accepted(3, "1.00", note="ignored"), rejected()]
    snapshot = copy.deepcopy(deliveries)

    summarize_pilot_deliveries(deliveries, pilot_budget_usd="2.00")
    render_pilot_roi_scorecard(deliveries, pilot_budget_usd="2.00")

    assert deliveries == snapshot


def test_rendering_is_stable_across_repeated_calls():
    deliveries = [accepted(2, "1.25"), accepted(5, "0.75")]
    first = render_pilot_roi_scorecard(deliveries, pilot_budget_usd="5.00")
    second = render_pilot_roi_scorecard(deliveries, pilot_budget_usd="5.00")
    assert first == second


def test_generators_are_consumed_correctly():
    deliveries = (d for d in [accepted(3, "1.00"), rejected()])
    summary = summarize_pilot_deliveries(deliveries, pilot_budget_usd="2.00")
    assert summary["delivery_count"] == 2


# --- rendering --------------------------------------------------------------


def test_render_full_layout():
    text = render_pilot_roi_scorecard(
        [accepted(12, "1.50")],
        pilot_budget_usd="2.00",
    )
    expected = "\n".join(
        [
            "# Subnet Pilot ROI Scorecard",
            "",
            "Post-pilot summary of accepted deliveries, median turnaround and settled "
            "spend against the pilot budget.",
            "",
            "| Metric | Value |",
            "| --- | --- |",
            "| Deliveries | 1 |",
            "| Accepted deliveries | 1 |",
            "| Accepted share | 100.0000% |",
            "| Median turnaround | 12 h |",
            "| Settled spend | $1.5 |",
            "| Pilot budget | $2 |",
            "| Budget utilized | 75.00% |",
            "| Budget position | under budget |",
            "| Basis | public repo, private repo, Graded |",
            "",
            "Read-only informational analytics; verify every value against the "
            "source delivery records before relying on it.",
            "",
            "The Ormas team",
        ]
    )
    assert text == expected
    assert not text.endswith("\n")


def test_render_empty_deliveries():
    text = render_pilot_roi_scorecard([], pilot_budget_usd="10.00")
    rows = scorecard_rows(text)

    assert rows["Deliveries"] == "0"
    assert rows["Accepted deliveries"] == "0"
    assert rows["Accepted share"] == "0.0000%"
    assert rows["Median turnaround"] == "n/a"
    assert rows["Settled spend"] == "$0"
    assert rows["Pilot budget"] == "$10"
    assert rows["Budget utilized"] == "0.00%"
    assert rows["Budget position"] == "under budget"


def test_render_over_budget_position():
    text = render_pilot_roi_scorecard([accepted(1, "3.00")], pilot_budget_usd="2.00")
    rows = scorecard_rows(text)
    assert rows["Budget position"] == "over budget"
    assert rows["Settled spend"] == "$3"
    assert rows["Budget utilized"] == "150.00%"


def test_render_uses_required_terminology_and_signature():
    text = render_pilot_roi_scorecard([accepted(1, "1.00")], pilot_budget_usd="2.00")
    assert "public repo" in text
    assert "private repo" in text
    assert "Graded" in text
    assert text.splitlines()[-1] == "The Ormas team"
    assert SIGNATURE == "The Ormas team"
    assert SUBMISSION_BASIS == "public repo, private repo, Graded"


def test_render_omits_unrelated_extra_fields_and_keeps_counts_only():
    text = render_pilot_roi_scorecard(
        [accepted(5, "1.00", operator="sample-operator-id", model_id="sample-model-id")],
        pilot_budget_usd="2.00",
    )
    assert "sample-operator-id" not in text
    assert "sample-model-id" not in text
    # The rendered body is a fixed template over the summary counts: no
    # delivery-supplied free text ever reaches the output.
    assert text.count("Deliveries |") == 1


def test_summary_does_not_leak_extra_fields():
    summary = summarize_pilot_deliveries(
        [accepted(2, "1.00", hotkey="sample-hotkey", prompt="sample-prompt", note="sample-note")],
        pilot_budget_usd="2.00",
    )
    serialized = json.dumps(summary, default=str)
    assert "sample-hotkey" not in serialized
    assert "sample-prompt" not in serialized
    assert "sample-note" not in serialized


# --- invalid inputs ---------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "   "])
def test_blank_status_rejected(bad):
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([delivery(bad)], pilot_budget_usd="1")


def test_non_string_status_is_type_error():
    with pytest.raises(TypeError):
        summarize_pilot_deliveries([delivery(5)], pilot_budget_usd="1")


def test_missing_status_is_value_error():
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([{"settled_usd": "1.00"}], pilot_budget_usd="1")


def test_missing_timestamps_on_accepted_delivery():
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([delivery("accepted", submitted_at="2026-01-01T00:00:00Z")], pilot_budget_usd="1")
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([delivery("accepted", accepted_at="2026-01-01T00:00:00Z")], pilot_budget_usd="1")


def test_naive_timestamps_are_rejected():
    naive = datetime(2026, 1, 1, 0, 0)
    with pytest.raises(ValueError):
        summarize_pilot_deliveries(
            [delivery("accepted", submitted_at=naive, accepted_at=naive)],
            pilot_budget_usd="1",
        )
    with pytest.raises(ValueError):
        summarize_pilot_deliveries(
            [delivery("accepted", submitted_at="2026-01-01T00:00:00", accepted_at="2026-01-01T01:00:00")],
            pilot_budget_usd="1",
        )


def test_timestamp_without_t_separator_is_rejected():
    with pytest.raises(ValueError):
        summarize_pilot_deliveries(
            [delivery("accepted", submitted_at="2026-01-01", accepted_at="2026-01-02")],
            pilot_budget_usd="1",
        )


def test_accept_before_submit_is_value_error():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        summarize_pilot_deliveries(
            [delivery("accepted", submitted_at=start, accepted_at=start - timedelta(hours=1))],
            pilot_budget_usd="1",
        )


def test_non_timestamp_type_is_type_error():
    with pytest.raises(TypeError):
        summarize_pilot_deliveries(
            [delivery("accepted", submitted_at=123, accepted_at=456)],
            pilot_budget_usd="1",
        )


@pytest.mark.parametrize("bad", [-1, "-0.01", Decimal("-0.01")])
def test_negative_amount_rejected(bad):
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([accepted(1, bad)], pilot_budget_usd="1")


def test_non_cent_amount_rejected():
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([accepted(1, "1.005")], pilot_budget_usd="1")


@pytest.mark.parametrize("bad", [1.5, True, [], {}])
def test_bad_amount_types_are_type_error(bad):
    with pytest.raises(TypeError):
        summarize_pilot_deliveries([accepted(1, bad)], pilot_budget_usd="1")


@pytest.mark.parametrize("bad", ["nan", "Infinity", "-Infinity", "abc"])
def test_non_finite_or_malformed_amount_is_value_error(bad):
    with pytest.raises(ValueError):
        summarize_pilot_deliveries([accepted(1, bad)], pilot_budget_usd="1")


def test_non_positive_budget_rejected():
    for bad in ("0", "0.00", 0, "-1.00"):
        with pytest.raises(ValueError):
            summarize_pilot_deliveries([], pilot_budget_usd=bad)


def test_bad_budget_types_are_type_error():
    for bad in (1.5, True, None, [], {}):
        with pytest.raises(TypeError):
            summarize_pilot_deliveries([], pilot_budget_usd=bad)


def test_deliveries_container_must_not_be_str_or_mapping():
    with pytest.raises(TypeError):
        render_pilot_roi_scorecard("not a list", pilot_budget_usd="1")
    with pytest.raises(TypeError):
        render_pilot_roi_scorecard({"status": "accepted"}, pilot_budget_usd="1")


def test_delivery_item_must_be_mapping():
    with pytest.raises(TypeError):
        summarize_pilot_deliveries([42], pilot_budget_usd="1")


def test_error_messages_name_the_field():
    with pytest.raises(ValueError) as excinfo:
        summarize_pilot_deliveries([accepted(1, "-5.00")], pilot_budget_usd="1")
    assert "deliveries[0].settled_usd" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        summarize_pilot_deliveries([], pilot_budget_usd="0")
    assert "pilot_budget_usd" in str(excinfo.value)


# --- terminology fixtures ---------------------------------------------------


def test_rendered_terminology_is_spelled_exactly():
    text = render_pilot_roi_scorecard([accepted(1, "1.00")], pilot_budget_usd="2.00")
    basis_line = [line for line in text.splitlines() if line.startswith("| Basis |")][0]
    assert basis_line == "| Basis | public repo, private repo, Graded |"
    assert "Graded" in basis_line
    assert "graded" not in basis_line


def test_rendered_table_has_exact_metric_labels():
    text = render_pilot_roi_scorecard([accepted(1, "1.00")], pilot_budget_usd="2.00")
    assert re.search(r"^\| Metric \| Value \|$", text, re.MULTILINE)
    labels = list(scorecard_rows(text))
    assert labels == [
        "Deliveries",
        "Accepted deliveries",
        "Accepted share",
        "Median turnaround",
        "Settled spend",
        "Pilot budget",
        "Budget utilized",
        "Budget position",
        "Basis",
    ]
