from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.agency_spend_concentration_index import (
    AgencySpendConcentration,
    computeAgencySpendConcentration,
)


def award(agency, vendor, amount):
    return {"agency": agency, "vendor": vendor, "amount": amount}


def test_single_agency_metrics():
    [record] = computeAgencySpendConcentration(
        [
            award("Parks", "Acme", 50),
            award("Parks", "Bolt", 30),
            award("Parks", "Crane", 20),
        ]
    )

    assert isinstance(record, AgencySpendConcentration)
    assert record.agency == "Parks"
    assert record.award_count == 3
    assert record.vendor_count == 3
    assert record.total_spend == 100.0
    assert record.hhi == pytest.approx(50**2 + 30**2 + 20**2)
    assert record.top_vendor == "Acme"
    assert record.top_vendor_spend == 50.0
    assert record.top_vendor_share == pytest.approx(0.5)
    assert record.concentration_level == "highly_concentrated"


def test_awards_to_same_vendor_are_combined():
    [record] = computeAgencySpendConcentration(
        [
            award("Parks", "Acme", 10),
            award("Parks", "Bolt", 20),
            award("Parks", "Acme", 50),
        ]
    )

    assert record.award_count == 3
    assert record.vendor_count == 2
    assert record.top_vendor == "Acme"
    assert record.top_vendor_spend == 60.0
    assert record.hhi == pytest.approx(75**2 + 25**2)


def test_multiple_agencies_sorted_by_name():
    records = computeAgencySpendConcentration(
        [
            award("Water", "Acme", 100),
            award("Fire", "Bolt", 40),
            award("Fire", "Crane", 60),
        ]
    )

    assert [r.agency for r in records] == ["Fire", "Water"]
    assert records[0].top_vendor == "Crane"
    assert records[0].top_vendor_share == pytest.approx(0.6)
    assert records[1].hhi == pytest.approx(10000.0)
    assert records[1].top_vendor_share == 1.0


def test_single_vendor_is_maximally_concentrated():
    [record] = computeAgencySpendConcentration([award("Parks", "Acme", 7)])

    assert record.hhi == pytest.approx(10000.0)
    assert record.concentration_level == "highly_concentrated"


def test_unconcentrated_spend():
    awards = [award("Parks", f"Vendor {i:02d}", 10) for i in range(10)]

    [record] = computeAgencySpendConcentration(awards)

    assert record.vendor_count == 10
    assert record.hhi == pytest.approx(1000.0)
    assert record.top_vendor == "Vendor 00"
    assert record.top_vendor_share == pytest.approx(0.1)
    assert record.concentration_level == "unconcentrated"


@pytest.mark.parametrize(
    ("vendors", "level"),
    [
        (4, "moderately_concentrated"),  # HHI 2500
        (5, "moderately_concentrated"),  # HHI 2000
        (6, "moderately_concentrated"),  # HHI ~1666.7
        (7, "unconcentrated"),  # HHI ~1428.6
        (3, "highly_concentrated"),  # HHI ~3333.3
    ],
)
def test_concentration_level_thresholds(vendors, level):
    awards = [award("Parks", f"V{i}", 1) for i in range(vendors)]

    [record] = computeAgencySpendConcentration(awards)

    assert record.concentration_level == level


def test_top_vendor_tie_broken_by_name():
    [record] = computeAgencySpendConcentration(
        [award("Parks", "Zephyr", 50), award("Parks", "Alpha", 50)]
    )

    assert record.top_vendor == "Alpha"
    assert record.top_vendor_share == pytest.approx(0.5)


def test_result_independent_of_award_order():
    awards = [
        award("Parks", "Acme", 0.1),
        award("Parks", "Bolt", 0.2),
        award("Parks", "Acme", 0.3),
        award("Roads", "Crane", 1e16),
        award("Roads", "Crane", 1.0),
        award("Roads", "Drift", -0.0),
    ]

    assert computeAgencySpendConcentration(awards) == computeAgencySpendConcentration(
        list(reversed(awards))
    )


def test_empty_awards():
    assert computeAgencySpendConcentration([]) == []


def test_zero_total_spend_has_no_share_metrics():
    [record] = computeAgencySpendConcentration(
        [award("Parks", "Acme", 0), award("Parks", "Bolt", 0)]
    )

    assert record.award_count == 2
    assert record.vendor_count == 2
    assert record.total_spend == 0.0
    assert record.hhi is None
    assert record.top_vendor is None
    assert record.top_vendor_spend is None
    assert record.top_vendor_share is None
    assert record.concentration_level is None


def test_zero_amount_vendor_counted_but_not_concentrated():
    [record] = computeAgencySpendConcentration(
        [award("Parks", "Acme", 100), award("Parks", "Bolt", 0)]
    )

    assert record.vendor_count == 2
    assert record.hhi == pytest.approx(10000.0)


def test_names_are_stripped_before_grouping():
    [record] = computeAgencySpendConcentration(
        [award(" Parks ", "Acme", 1), award("Parks", " Acme", 3)]
    )

    assert record.agency == "Parks"
    assert record.vendor_count == 1
    assert record.total_spend == 4.0


def test_accepts_decimal_and_generator_input():
    records = computeAgencySpendConcentration(
        award("Parks", v, Decimal(a)) for v, a in [("Acme", "1.5"), ("Bolt", "0.5")]
    )

    assert records[0].total_spend == 2.0
    assert records[0].top_vendor_share == pytest.approx(0.75)


def test_records_are_frozen():
    [record] = computeAgencySpendConcentration([award("Parks", "Acme", 1)])

    with pytest.raises(FrozenInstanceError):
        record.hhi = 0.0


@pytest.mark.parametrize("awards", [None, "awards", {"agency": "Parks"}, 5])
def test_rejects_non_iterable_awards(awards):
    with pytest.raises(TypeError):
        computeAgencySpendConcentration(awards)


def test_rejects_non_mapping_award():
    with pytest.raises(TypeError, match=r"awards\[0\]"):
        computeAgencySpendConcentration([("Parks", "Acme", 1)])


@pytest.mark.parametrize("key", ["agency", "vendor", "amount"])
def test_rejects_missing_keys(key):
    entry = award("Parks", "Acme", 1)
    del entry[key]

    with pytest.raises(ValueError, match=key):
        computeAgencySpendConcentration([entry])


@pytest.mark.parametrize(
    ("entry", "error"),
    [
        (award("", "Acme", 1), ValueError),
        (award("Parks", "   ", 1), ValueError),
        (award(None, "Acme", 1), TypeError),
        (award("Parks", 42, 1), TypeError),
        (award("Parks", "Acme", True), TypeError),
        (award("Parks", "Acme", "100"), TypeError),
        (award("Parks", "Acme", -1), ValueError),
        (award("Parks", "Acme", float("nan")), ValueError),
        (award("Parks", "Acme", float("inf")), ValueError),
    ],
)
def test_rejects_invalid_fields(entry, error):
    with pytest.raises(error):
        computeAgencySpendConcentration([entry])
