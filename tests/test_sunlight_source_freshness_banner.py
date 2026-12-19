"""Deterministic tests for the source freshness and coverage banners."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.source_freshness_banner import (
    STATE_NEW_POSTINGS,
    STATE_STALE,
    STATE_UNAVAILABLE,
    STATE_VERIFIED_NO_NEW_POSTINGS,
    STATES,
    render_coverage_banner,
    render_freshness_banner,
)

AS_OF = "2026-06-15T12:00:00Z"
AS_OF_DT = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)
NOT_INACTIVITY = "do not indicate inactivity"


def _ago(hours):
    return (AS_OF_DT - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def _source(source_id="council", **fields):
    record = {"source_id": source_id}
    record.update(fields)
    return record


# --- single-source classification ------------------------------------------


def test_fresh_success_with_postings_reports_new_postings():
    banner = render_freshness_banner(
        _source(label="City Council", last_success_at=_ago(2), new_postings=3), as_of=AS_OF
    )
    assert banner.state == STATE_NEW_POSTINGS
    assert banner.severity == "info"
    assert banner.headline == "City Council: 3 new postings."
    assert banner.last_success_at == "2026-06-15T10:00:00Z"
    assert banner.new_postings == 3
    assert NOT_INACTIVITY not in banner.text


def test_single_posting_is_singular():
    banner = render_freshness_banner(_source(last_success_at=_ago(1), new_postings=1), as_of=AS_OF)
    assert banner.headline == "council: 1 new posting."


def test_fresh_success_with_zero_postings_is_verified_no_new_postings():
    banner = render_freshness_banner(_source(last_success_at=_ago(1), new_postings=0), as_of=AS_OF)
    assert banner.state == STATE_VERIFIED_NO_NEW_POSTINGS
    assert banner.severity == "info"
    assert "verified no new postings" in banner.headline
    assert "2026-06-15T11:00:00Z" in banner.detail
    assert banner.text.startswith("[INFO] council: verified no new postings.")


def test_never_fetched_is_unavailable_not_inactive():
    banner = render_freshness_banner(_source(), as_of=AS_OF)
    assert banner.state == STATE_UNAVAILABLE
    assert banner.severity == "error"
    assert "unavailable" in banner.headline
    assert "no new postings" not in banner.text
    assert NOT_INACTIVITY in banner.detail
    assert banner.last_success_at is None
    assert banner.new_postings is None


def test_only_failures_is_unavailable():
    banner = render_freshness_banner(_source(last_failure_at=_ago(1)), as_of=AS_OF)
    assert banner.state == STATE_UNAVAILABLE
    assert banner.last_failure_at == "2026-06-15T11:00:00Z"


def test_latest_attempt_failed_overrides_fresh_empty_success():
    banner = render_freshness_banner(
        _source(last_success_at=_ago(3), last_failure_at=_ago(1), new_postings=0), as_of=AS_OF
    )
    assert banner.state == STATE_UNAVAILABLE
    assert "latest fetch failed at 2026-06-15T11:00:00Z" in banner.detail
    assert "2026-06-15T09:00:00Z" in banner.detail
    assert NOT_INACTIVITY in banner.detail


def test_older_failure_does_not_block_verification():
    banner = render_freshness_banner(
        _source(last_success_at=_ago(1), last_failure_at=_ago(5), new_postings=0), as_of=AS_OF
    )
    assert banner.state == STATE_VERIFIED_NO_NEW_POSTINGS


def test_failure_at_same_instant_as_success_is_not_latest():
    banner = render_freshness_banner(
        _source(last_success_at=_ago(1), last_failure_at=_ago(1), new_postings=0), as_of=AS_OF
    )
    assert banner.state == STATE_VERIFIED_NO_NEW_POSTINGS


def test_old_success_is_stale_even_with_zero_postings():
    banner = render_freshness_banner(_source(last_success_at=_ago(30), new_postings=0), as_of=AS_OF)
    assert banner.state == STATE_STALE
    assert banner.severity == "warning"
    assert "30 hours ago" in banner.detail
    assert "no new postings" not in banner.text
    assert NOT_INACTIVITY in banner.detail


def test_stale_age_reported_in_days():
    banner = render_freshness_banner(_source(last_success_at=_ago(24 * 9 + 5), new_postings=2), as_of=AS_OF)
    assert banner.state == STATE_STALE
    assert "9 days ago" in banner.detail


def test_stale_age_less_than_one_hour_with_tiny_window():
    banner = render_freshness_banner(
        _source(last_success_at=_ago(0.5), new_postings=0), as_of=AS_OF, max_age_hours=0.25
    )
    assert banner.state == STATE_STALE
    assert "less than 1 hour ago" in banner.detail


def test_age_exactly_at_window_is_fresh_and_just_past_is_stale():
    at_limit = render_freshness_banner(_source(last_success_at=_ago(24), new_postings=0), as_of=AS_OF)
    assert at_limit.state == STATE_VERIFIED_NO_NEW_POSTINGS
    past = (AS_OF_DT - timedelta(hours=24, microseconds=1)).isoformat()
    assert render_freshness_banner(_source(last_success_at=past, new_postings=0), as_of=AS_OF).state == STATE_STALE


def test_custom_max_age_widens_window():
    banner = render_freshness_banner(
        _source(last_success_at=_ago(100), new_postings=0), as_of=AS_OF, max_age_hours=168
    )
    assert banner.state == STATE_VERIFIED_NO_NEW_POSTINGS


def test_offsets_and_datetimes_are_normalized_to_utc():
    as_of = datetime(2026, 6, 15, 8, tzinfo=timezone(timedelta(hours=-4)))
    banner = render_freshness_banner(
        _source(last_success_at="2026-06-15T13:00:00+02:00", new_postings=0), as_of=as_of
    )
    assert banner.last_success_at == "2026-06-15T11:00:00Z"
    assert banner.state == STATE_VERIFIED_NO_NEW_POSTINGS


def test_input_is_not_mutated_and_output_is_deterministic():
    source = _source(last_success_at=_ago(2), new_postings=0)
    snapshot = copy.deepcopy(source)
    first = render_freshness_banner(source, as_of=AS_OF)
    second = render_freshness_banner(source, as_of=AS_OF)
    assert source == snapshot
    assert first == second


# --- validation ------------------------------------------------------------


@pytest.mark.parametrize(
    "source, error",
    [
        ({}, ValueError),
        ({"source_id": ""}, ValueError),
        ({"source_id": 7}, ValueError),
        (_source(label=" "), ValueError),
        (_source(last_success_at=_ago(1)), TypeError),
        (_source(last_success_at=_ago(1), new_postings=True), TypeError),
        (_source(last_success_at=_ago(1), new_postings="2"), TypeError),
        (_source(last_success_at=_ago(1), new_postings=-1), ValueError),
        (_source(new_postings=0), ValueError),
        (_source(last_success_at="2026-06-15T10:00:00", new_postings=0), ValueError),
        (_source(last_success_at="yesterday", new_postings=0), ValueError),
        (_source(last_success_at=12345, new_postings=0), TypeError),
        (_source(last_success_at="2026-06-15T13:00:00Z", new_postings=0), ValueError),
        (_source(last_failure_at="2026-06-16T00:00:00Z"), ValueError),
        ("council", TypeError),
    ],
)
def test_invalid_sources_are_rejected(source, error):
    with pytest.raises(error):
        render_freshness_banner(source, as_of=AS_OF)


@pytest.mark.parametrize(
    "max_age, error",
    [(0, ValueError), (-1, ValueError), (float("inf"), ValueError), (float("nan"), ValueError),
     (True, TypeError), ("24", TypeError)],
)
def test_invalid_max_age_is_rejected(max_age, error):
    with pytest.raises(error):
        render_freshness_banner(_source(), as_of=AS_OF, max_age_hours=max_age)


def test_naive_as_of_is_rejected():
    with pytest.raises(ValueError):
        render_freshness_banner(_source(), as_of=datetime(2026, 6, 15, 12))


# --- coverage banner -------------------------------------------------------


def _mixed_sources():
    return [
        _source("zoning", last_success_at=_ago(1), new_postings=4),
        _source("budget", last_success_at=_ago(2), new_postings=0),
        _source("parks", last_success_at=_ago(72), new_postings=0),
        _source("council", last_failure_at=_ago(1)),
    ]


def test_coverage_counts_every_state_and_orders_by_source_id():
    coverage = render_coverage_banner(_mixed_sources(), as_of=AS_OF)
    assert coverage.total == 4
    assert dict(coverage.counts) == {
        STATE_NEW_POSTINGS: 1,
        STATE_VERIFIED_NO_NEW_POSTINGS: 1,
        STATE_STALE: 1,
        STATE_UNAVAILABLE: 1,
    }
    assert tuple(coverage.counts) == STATES
    assert [b.source_id for b in coverage.banners] == ["budget", "council", "parks", "zoning"]
    assert coverage.severity == "error"
    assert coverage.headline == "Coverage: 2 of 4 sources verified current."
    assert coverage.detail.startswith(
        "1 with new postings; 1 verified no new postings; 1 stale; 1 unavailable."
    )
    assert NOT_INACTIVITY in coverage.detail


def test_coverage_text_lists_each_source():
    text = render_coverage_banner(_mixed_sources(), as_of=AS_OF).text
    lines = text.splitlines()
    assert lines[0].startswith("[ERROR] Coverage: 2 of 4 sources verified current.")
    assert lines[1].startswith("- [INFO] budget: verified no new postings.")
    assert lines[2].startswith("- [ERROR] council: source fetch unavailable.")
    assert lines[3].startswith("- [WARNING] parks: data is stale.")
    assert lines[4].startswith("- [INFO] zoning: 4 new postings.")


def test_coverage_all_verified_is_info_without_caveat():
    coverage = render_coverage_banner(
        [_source("a", last_success_at=_ago(1), new_postings=0)], as_of=AS_OF
    )
    assert coverage.severity == "info"
    assert coverage.headline == "Coverage: 1 of 1 source verified current."
    assert NOT_INACTIVITY not in coverage.detail


def test_coverage_stale_only_is_warning():
    coverage = render_coverage_banner(
        [
            _source("a", last_success_at=_ago(1), new_postings=0),
            _source("b", last_success_at=_ago(48), new_postings=0),
        ],
        as_of=AS_OF,
    )
    assert coverage.severity == "warning"
    assert NOT_INACTIVITY in coverage.detail


def test_coverage_with_no_sources_is_error_not_quiet():
    coverage = render_coverage_banner([], as_of=AS_OF)
    assert coverage.total == 0
    assert coverage.severity == "error"
    assert coverage.banners == ()
    assert "does not indicate inactivity" in coverage.detail


def test_coverage_is_independent_of_input_order():
    sources = _mixed_sources()
    assert render_coverage_banner(sources, as_of=AS_OF) == render_coverage_banner(
        list(reversed(sources)), as_of=AS_OF
    )


def test_coverage_counts_are_read_only():
    coverage = render_coverage_banner(_mixed_sources(), as_of=AS_OF)
    with pytest.raises(TypeError):
        coverage.counts[STATE_STALE] = 0


def test_coverage_rejects_duplicate_ids():
    with pytest.raises(ValueError, match="duplicate"):
        render_coverage_banner([_source("a"), _source("a")], as_of=AS_OF)


def test_coverage_error_names_offending_index():
    with pytest.raises(ValueError, match="source 1"):
        render_coverage_banner([_source("a"), {"source_id": ""}], as_of=AS_OF)


@pytest.mark.parametrize("sources", [{"source_id": "a"}, "abc", b"abc"])
def test_coverage_rejects_non_iterable_of_mappings(sources):
    with pytest.raises(TypeError):
        render_coverage_banner(sources, as_of=AS_OF)
