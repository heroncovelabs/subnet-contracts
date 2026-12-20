from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.change_order_frequency_analyzer import (
    ChangeOrderFrequencyReport,
    analyzeChangeOrderFrequency,
)


def _orders(contract_id, count, start=1):
    return [
        {"contract_id": contract_id, "change_order_id": f"CO-{n}"}
        for n in range(start, start + count)
    ]


def _by_id(reports):
    return {report.contract_id: report for report in reports}


def test_empty_input_returns_empty_tuple():
    assert analyzeChangeOrderFrequency([]) == ()


def test_counts_shares_and_sorting():
    orders = _orders("C-2", 3) + _orders("C-1", 1)
    reports = analyzeChangeOrderFrequency(orders)

    assert all(isinstance(report, ChangeOrderFrequencyReport) for report in reports)
    assert [report.contract_id for report in reports] == ["C-1", "C-2"]
    assert [report.change_order_count for report in reports] == [1, 3]
    assert [report.share_pct for report in reports] == ["25.00", "75.00"]


def test_share_pct_rounds_half_up():
    reports = _by_id(analyzeChangeOrderFrequency(_orders("A", 1) + _orders("B", 2)))
    assert reports["A"].share_pct == "33.33"
    assert reports["B"].share_pct == "66.67"


def test_interleaved_orders_are_grouped():
    orders = [
        {"contract_id": "A"},
        {"contract_id": "B"},
        {"contract_id": "A"},
    ]
    reports = _by_id(analyzeChangeOrderFrequency(orders))
    assert reports["A"].change_order_count == 2
    assert reports["B"].change_order_count == 1


@pytest.mark.parametrize(
    ("count", "band"),
    [(1, "low"), (2, "low"), (3, "moderate"), (5, "moderate"), (6, "high"), (10, "high")],
)
def test_frequency_band_boundaries(count, band):
    (report,) = analyzeChangeOrderFrequency(_orders("C", count))
    assert report.frequency_band == band


def test_single_contract_is_never_outlier():
    (report,) = analyzeChangeOrderFrequency(_orders("C", 50))
    assert report.median_count == "50"
    assert report.is_outlier is False


def test_outlier_strictly_above_twice_median():
    orders = _orders("A", 2) + _orders("B", 2) + _orders("C", 4) + _orders("D", 5)
    reports = _by_id(analyzeChangeOrderFrequency(orders))
    # Median of [2, 2, 4, 5] is 3; the limit is 6, so nobody is flagged.
    assert reports["A"].median_count == "3"
    assert not any(report.is_outlier for report in reports.values())

    orders = _orders("A", 1) + _orders("B", 2) + _orders("C", 3) + _orders("D", 7)
    reports = _by_id(analyzeChangeOrderFrequency(orders))
    # Median of [1, 2, 3, 7] is 2.5; 7 exceeds 5 but 3 does not.
    assert reports["D"].median_count == "2.5"
    assert reports["D"].is_outlier is True
    assert [r.is_outlier for r in reports.values()] == [False, False, False, True]


def test_count_equal_to_outlier_limit_is_not_flagged():
    orders = _orders("A", 2) + _orders("B", 2) + _orders("C", 4)
    reports = _by_id(analyzeChangeOrderFrequency(orders))
    assert reports["C"].is_outlier is False

    orders = _orders("A", 2) + _orders("B", 2) + _orders("C", 5)
    reports = _by_id(analyzeChangeOrderFrequency(orders))
    assert reports["C"].is_outlier is True


def test_first_and_last_dates():
    orders = [
        {"contract_id": "A", "effective_date": "2024-03-01"},
        {"contract_id": "A", "date": date(2023, 12, 15)},
        {"contract_id": "A", "effective_date": None},
        {"contract_id": "B"},
    ]
    reports = _by_id(analyzeChangeOrderFrequency(orders))
    assert reports["A"].first_date == "2023-12-15"
    assert reports["A"].last_date == "2024-03-01"
    assert reports["A"].change_order_count == 3
    assert reports["B"].first_date is None
    assert reports["B"].last_date is None


def test_identifiers_are_normalized():
    orders = [{"contract_id": 42}, {"contract_id": " 42 "}]
    (report,) = analyzeChangeOrderFrequency(orders)
    assert report.contract_id == "42"
    assert report.change_order_count == 2


def test_same_order_id_allowed_across_contracts():
    orders = _orders("A", 2) + _orders("B", 2)
    reports = analyzeChangeOrderFrequency(orders)
    assert [report.change_order_count for report in reports] == [2, 2]


def test_duplicate_order_id_within_contract_rejected():
    orders = [
        {"contract_id": "A", "change_order_id": "CO-1"},
        {"contract_id": "A", "id": "CO-1"},
    ]
    with pytest.raises(ValueError, match="duplicate"):
        analyzeChangeOrderFrequency(orders)


def test_result_is_deterministic_and_input_not_mutated():
    orders = _orders("B", 3) + _orders("A", 1) + _orders("C", 8)
    snapshot = [dict(order) for order in orders]
    first = analyzeChangeOrderFrequency(orders)
    second = analyzeChangeOrderFrequency(list(reversed(orders)))
    assert first == second
    assert orders == snapshot


def test_to_dict():
    (report,) = analyzeChangeOrderFrequency(
        [{"contract_id": "A", "effective_date": "2024-01-02"}]
    )
    assert report.to_dict() == {
        "contract_id": "A",
        "change_order_count": 1,
        "share_pct": "100.00",
        "first_date": "2024-01-02",
        "last_date": "2024-01-02",
        "frequency_band": "low",
        "median_count": "1",
        "is_outlier": False,
    }


def test_accepts_generator():
    reports = analyzeChangeOrderFrequency(order for order in _orders("A", 2))
    assert reports[0].change_order_count == 2


@pytest.mark.parametrize("bad", [None, "orders", {"contract_id": "A"}, 5])
def test_rejects_non_iterable_input(bad):
    with pytest.raises(TypeError):
        analyzeChangeOrderFrequency(bad)


def test_rejects_non_mapping_order():
    with pytest.raises(TypeError, match=r"changeOrders\[0\]"):
        analyzeChangeOrderFrequency(["A"])


@pytest.mark.parametrize(
    ("order", "error"),
    [
        ({}, ValueError),
        ({"contract_id": None}, ValueError),
        ({"contract_id": "  "}, ValueError),
        ({"contract_id": "A\nB"}, ValueError),
        ({"contract_id": True}, TypeError),
        ({"contract_id": 1.5}, TypeError),
        ({"contract_id": "A", "change_order_id": ""}, ValueError),
        ({"contract_id": "A", "effective_date": "2024-13-01"}, ValueError),
        ({"contract_id": "A", "effective_date": datetime(2024, 1, 1)}, TypeError),
        ({"contract_id": "A", "date": 20240101}, TypeError),
    ],
)
def test_rejects_malformed_orders(order, error):
    with pytest.raises(error):
        analyzeChangeOrderFrequency([order])
