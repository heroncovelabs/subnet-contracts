import pytest

from subnet_contracts.foia_backlog_deadline_tracker import (
    FoiaRequest,
    summarize_backlog,
)


def test_age_math_open_and_closed():
    s = summarize_backlog(
        [FoiaRequest("a", 10), FoiaRequest("b", 10, closed_day=15)], 40
    )
    ages = {r.request_id: r.age_days for r in s.rows}
    assert ages == {"a": 30, "b": 5}


def test_overdue_boundary():
    s = summarize_backlog([FoiaRequest("a", 0), FoiaRequest("b", 0)], 20)
    assert s.overdue_count == 0
    s = summarize_backlog([FoiaRequest("a", 0)], 21)
    assert s.overdue_count == 1 and s.rows[0].overdue


def test_custom_statutory_days():
    s = summarize_backlog([FoiaRequest("a", 0, statutory_days=5)], 6)
    assert s.overdue_count == 1


def test_closed_excluded_from_counts():
    s = summarize_backlog(
        [FoiaRequest("a", 0, closed_day=100), FoiaRequest("b", 90)], 100
    )
    assert s.open_count == 1
    assert s.overdue_count == 0
    assert s.oldest_open_age_days == 10
    assert not s.rows[0].overdue and s.rows[0].closed


def test_empty_and_all_closed():
    s = summarize_backlog([], 5)
    assert (s.open_count, s.overdue_count, s.oldest_open_age_days, s.rows) == (0, 0, None, ())
    s = summarize_backlog([FoiaRequest("a", 0, closed_day=3)], 5)
    assert s.oldest_open_age_days is None


def test_ordering():
    s = summarize_backlog(
        [FoiaRequest("c", 5), FoiaRequest("b", 5), FoiaRequest("z", 0), FoiaRequest("a", 8)],
        10,
    )
    assert [r.request_id for r in s.rows] == ["z", "b", "c", "a"]


def test_input_not_mutated():
    reqs = [FoiaRequest("b", 1), FoiaRequest("a", 0)]
    summarize_backlog(reqs, 5)
    assert [r.request_id for r in reqs] == ["b", "a"]


@pytest.mark.parametrize(
    "reqs,as_of,exc",
    [
        ([FoiaRequest("a", 0), FoiaRequest("a", 1)], 5, ValueError),
        ([FoiaRequest("", 0)], 5, ValueError),
        ([FoiaRequest("a", 6)], 5, ValueError),
        ([FoiaRequest("a", 5, closed_day=4)], 5, ValueError),
        ([FoiaRequest("a", 0, statutory_days=-1)], 5, ValueError),
        ([FoiaRequest("a", 0.5)], 5, TypeError),
        ([FoiaRequest("a", True)], 5, TypeError),
        ([FoiaRequest("a", 0, closed_day="x")], 5, TypeError),
        ([{"request_id": "a"}], 5, TypeError),
        ([], "5", TypeError),
        ("abc", 5, TypeError),
    ],
)
def test_invalid_input(reqs, as_of, exc):
    with pytest.raises(exc):
        summarize_backlog(reqs, as_of)
