from __future__ import annotations

import json
from decimal import Decimal

import pytest

from subnet_contracts.shared_vendor_anomaly_exporter import Contract, export_anomalies


def _report(contracts, **kwargs) -> dict:
    return json.loads(export_anomalies(contracts, **kwargs))


def test_selects_shared_vendors_with_totals_and_share():
    report = _report(
        [
            Contract("v1", "Parks", 30),
            Contract("v1", "Water", 45),
            Contract("v2", "Parks", 25),
        ]
    )

    assert report == {
        "schema_version": 1,
        "vendor_count": 1,
        "vendors": [
            {"vendor_id": "v1", "agency_count": 2, "total_gamma": 75.0, "share_pct": 75.0}
        ],
    }


def test_repeat_contracts_and_agency_case_count_once():
    contracts = [
        Contract("v1", "Parks", 1),
        Contract("v1", "  parks ", 2),
        Contract("v1", "PARKS", 3),
    ]

    assert _report(contracts)["vendors"] == []


@pytest.mark.parametrize("threshold, expected", [(1, 1), (2, 1), (3, 1), (4, 0)])
def test_threshold_boundaries(threshold, expected):
    contracts = [Contract("v1", agency, 10) for agency in ("A", "B", "C")]

    assert _report(contracts, agency_threshold=threshold)["vendor_count"] == expected


def test_vendors_sorted_and_output_independent_of_input_order():
    contracts = [
        Contract(vendor, agency, 0.1)
        for vendor in ("zeta", "alpha", "mid")
        for agency in ("B", "A")
    ]
    text = export_anomalies(contracts)

    assert text == export_anomalies(reversed(contracts))
    assert [row["vendor_id"] for row in json.loads(text)["vendors"]] == [
        "alpha",
        "mid",
        "zeta",
    ]


def test_json_round_trip():
    text = export_anomalies([Contract("v1", "A", 1), Contract("v1", "B", 2)])

    assert json.dumps(json.loads(text), sort_keys=True, separators=(",", ":")) == text


def test_amounts_are_summed_exactly_and_rounded_half_up():
    report = _report(
        [
            Contract("v1", "A", 1.0),
            Contract("v1", "B", Decimal("0.005")),
            Contract("v2", "A", 2.0),
        ]
    )

    assert report["vendors"][0]["total_gamma"] == 1.01
    assert report["vendors"][0]["share_pct"] == 33.44


def test_zero_net_total_has_zero_share():
    report = _report([Contract("v1", "A", 5), Contract("v1", "B", -5)])

    assert report["vendors"][0]["total_gamma"] == 0.0
    assert report["vendors"][0]["share_pct"] == 0.0


def test_empty_input():
    assert export_anomalies([]) == '{"schema_version":1,"vendor_count":0,"vendors":[]}'


@pytest.mark.parametrize("threshold, error", [(0, ValueError), (True, TypeError), (2.0, TypeError)])
def test_invalid_threshold_is_rejected(threshold, error):
    with pytest.raises(error):
        export_anomalies([], agency_threshold=threshold)


@pytest.mark.parametrize(
    "fields, error",
    [
        (("", "A", 1), ValueError),
        (("v1", " ", 1), ValueError),
        ((None, "A", 1), TypeError),
        (("v1", "A", "1"), TypeError),
        (("v1", "A", True), TypeError),
        (("v1", "A", float("nan")), ValueError),
        (("v1", "A", Decimal("Infinity")), ValueError),
    ],
)
def test_invalid_contract_is_rejected(fields, error):
    with pytest.raises(error):
        Contract(*fields)


def test_non_contract_item_is_rejected():
    with pytest.raises(TypeError):
        export_anomalies([("v1", "A", 1)])  # type: ignore[list-item]
