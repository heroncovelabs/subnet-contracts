"""Deterministic tests for the rolling client spend-cap enforcer."""

import pytest

from subnet_contracts.client_spend_cap_window import (
    PRIVATE_REPO,
    PUBLIC_REPO,
    SpendCapWindow,
)

T0 = 1_000_000


def make(hourly=100, daily=300):
    return SpendCapWindow(hourly, daily)


def test_allowed_hold_reports_remaining():
    w = make()
    d = w.quote_hold("a", PUBLIC_REPO, 40, T0)
    assert d.allowed and d.reason == "ok"
    assert (d.hourly_used, d.daily_used) == (40, 40)
    assert (d.hourly_remaining, d.daily_remaining) == (60, 260)


def test_hourly_cap_boundary_is_inclusive():
    w = make()
    assert w.quote_hold("a", PUBLIC_REPO, 100, T0).allowed
    d = w.quote_hold("b", PRIVATE_REPO, 1, T0 + 1)
    assert not d.allowed and d.reason == "hourly cap exceeded"
    assert [e.task_id for e in w.entries()] == ["a"]


def test_daily_cap_exceeded_across_hours():
    w = make(100, 150)
    assert w.quote_hold("a", PUBLIC_REPO, 100, T0).allowed
    d = w.quote_hold("b", PRIVATE_REPO, 60, T0 + 3601)
    assert not d.allowed and d.reason == "daily cap exceeded"
    assert w.quote_hold("c", PRIVATE_REPO, 50, T0 + 3601).allowed


def test_hourly_window_rolls_off_exactly_at_one_hour():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 100, T0)
    assert not w.quote_hold("b", PUBLIC_REPO, 1, T0 + 3599).allowed
    assert w.quote_hold("c", PUBLIC_REPO, 100, T0 + 3600).allowed


def test_daily_window_rolls_off_and_prunes():
    w = make(100, 100)
    w.quote_hold("a", PUBLIC_REPO, 100, T0)
    assert not w.quote_hold("b", PUBLIC_REPO, 1, T0 + 86399).allowed
    assert w.quote_hold("c", PUBLIC_REPO, 100, T0 + 86400).allowed
    assert [e.task_id for e in w.entries()] == ["c"]


def test_settle_below_hold_frees_capacity():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 100, T0)
    e = w.settle("a", 30, T0 + 10)
    assert e.state == "settled" and e.effective_amount == 30
    assert w.quote_hold("b", PRIVATE_REPO, 70, T0 + 11).allowed


def test_settle_above_hold_consumes_more():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 50, T0)
    w.settle("a", 90, T0 + 1)
    assert w.usage(T0 + 2)["hourly_used"] == 90
    assert not w.quote_hold("b", PUBLIC_REPO, 11, T0 + 2).allowed


def test_settled_entry_stays_in_window_by_quote_time():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 100, T0)
    w.settle("a", 100, T0 + 3000)
    assert not w.quote_hold("b", PUBLIC_REPO, 1, T0 + 3599).allowed
    assert w.quote_hold("b", PUBLIC_REPO, 1, T0 + 3600).allowed


def test_release_frees_hold():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 100, T0)
    assert w.release("a", T0 + 1).task_id == "a"
    assert w.quote_hold("b", PUBLIC_REPO, 100, T0 + 2).allowed


def test_usage_snapshot_splits_held_settled_and_repo():
    w = make()
    w.quote_hold("b", PRIVATE_REPO, 20, T0)
    w.quote_hold("a", PUBLIC_REPO, 30, T0 + 1)
    w.settle("a", 25, T0 + 2)
    u = w.usage(T0 + 3)
    assert u["held_total"] == 20 and u["settled_total"] == 25
    assert u["daily_by_repo"] == {PUBLIC_REPO: 25, PRIVATE_REPO: 20}
    assert u["tasks"] == ["a", "b"]
    assert u["hourly_remaining"] == 55 and u["daily_remaining"] == 255


def test_usage_hourly_less_than_daily():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 10, T0)
    u = w.usage(T0 + 4000)
    assert u["hourly_used"] == 0 and u["daily_used"] == 10


def test_zero_amount_hold_allowed():
    assert make().quote_hold("a", PUBLIC_REPO, 0, T0).allowed


def test_zero_caps_deny_positive_holds():
    w = SpendCapWindow(0, 0)
    assert not w.quote_hold("a", PUBLIC_REPO, 1, T0).allowed


def test_deterministic_replay():
    def run():
        w = make()
        w.quote_hold("a", PUBLIC_REPO, 40, T0)
        w.quote_hold("b", PRIVATE_REPO, 50, T0 + 5)
        w.settle("a", 45, T0 + 6)
        return w.usage(T0 + 7), w.entries()

    assert run() == run()


def test_entries_sorted():
    w = make()
    w.quote_hold("z", PUBLIC_REPO, 1, T0)
    w.quote_hold("a", PUBLIC_REPO, 1, T0)
    w.quote_hold("m", PUBLIC_REPO, 1, T0)
    assert [e.task_id for e in w.entries()] == ["a", "m", "z"]


@pytest.mark.parametrize("hourly,daily", [(-1, 10), (10, -1), (11, 10)])
def test_constructor_value_errors(hourly, daily):
    with pytest.raises(ValueError):
        SpendCapWindow(hourly, daily)


@pytest.mark.parametrize("hourly,daily", [(True, 10), (1.5, 10), ("1", 10), (1, None)])
def test_constructor_type_errors(hourly, daily):
    with pytest.raises(TypeError):
        SpendCapWindow(hourly, daily)


def test_quote_input_validation():
    w = make()
    with pytest.raises(TypeError):
        w.quote_hold(1, PUBLIC_REPO, 1, T0)
    with pytest.raises(ValueError):
        w.quote_hold(" ", PUBLIC_REPO, 1, T0)
    with pytest.raises(TypeError):
        w.quote_hold("a", None, 1, T0)
    with pytest.raises(ValueError):
        w.quote_hold("a", "other", 1, T0)
    with pytest.raises(TypeError):
        w.quote_hold("a", PUBLIC_REPO, True, T0)
    with pytest.raises(ValueError):
        w.quote_hold("a", PUBLIC_REPO, -1, T0)
    with pytest.raises(TypeError):
        w.quote_hold("a", PUBLIC_REPO, 1, "now")
    with pytest.raises(TypeError):
        w.quote_hold("a", PUBLIC_REPO, 1, True)
    with pytest.raises(ValueError):
        w.quote_hold("a", PUBLIC_REPO, 1, float("nan"))
    with pytest.raises(ValueError):
        w.quote_hold("a", PUBLIC_REPO, 1, float("inf"))
    assert w.entries() == []


def test_duplicate_unknown_and_double_settle():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 1, T0)
    with pytest.raises(ValueError):
        w.quote_hold("a", PUBLIC_REPO, 1, T0)
    with pytest.raises(ValueError):
        w.settle("nope", 1, T0)
    with pytest.raises(ValueError):
        w.release("nope", T0)
    w.settle("a", 1, T0)
    with pytest.raises(ValueError):
        w.settle("a", 1, T0)
    with pytest.raises(ValueError):
        w.release("a", T0)
    with pytest.raises(ValueError):
        w.settle("a", -1, T0)


def test_clock_cannot_move_backwards():
    w = make()
    w.quote_hold("a", PUBLIC_REPO, 1, T0)
    with pytest.raises(ValueError):
        w.usage(T0 - 1)
    assert w.usage(T0)["daily_used"] == 1
