import dataclasses

import pytest

from subnet_contracts.sunlight.vendor_address_cluster_auditor import (
    AddressCluster,
    auditVendorAddressClusters,
)


def test_shared_address_forms_cluster():
    result = auditVendorAddressClusters(
        [
            {"vendor_id": "V1", "name": "Acme", "address": "123 Main St"},
            {"vendor_id": "V2", "name": "Beta", "address": "123 main street"},
            {"vendor_id": "V3", "name": "Solo", "address": "9 Elm Rd"},
        ]
    )
    assert result == (
        AddressCluster(
            normalized_address="123 main street",
            indices=(0, 1),
            vendor_ids=("V1", "V2"),
            vendor_names=("Acme", "Beta"),
            shared_factors=(),
            severity="low",
        ),
    )


def test_units_directionals_and_punctuation_are_normalized():
    result = auditVendorAddressClusters(
        [
            {"name": "A", "address": "123 N. Main St., Suite 4"},
            {"name": "B", "address": "123 North Main Street #12"},
            {"name": "C", "address": "123 NORTH MAIN ST Apt 3B"},
        ]
    )
    assert len(result) == 1
    assert result[0].normalized_address == "123 north main street"
    assert result[0].indices == (0, 1, 2)
    assert result[0].vendor_ids == ()


def test_city_state_zip_distinguish_addresses():
    result = auditVendorAddressClusters(
        [
            {"name": "A", "address": "1 Main St", "city": "Bluffton", "state": "SC", "zip": "29910-1234"},
            {"name": "B", "address": "1 Main St", "city": "bluffton", "state": "sc", "zip_code": "29910"},
            {"name": "C", "address": "1 Main St", "city": "Austin", "state": "TX", "zip": "73301"},
        ]
    )
    assert len(result) == 1
    assert result[0].normalized_address == "1 main street, bluffton, sc, 29910"
    assert result[0].indices == (0, 1)


def test_shared_factors_and_severity():
    result = auditVendorAddressClusters(
        [
            {"name": "A", "address": "5 Oak Ave", "phone": "(843) 555-0100", "owner": "Jane Doe"},
            {"name": "B", "address": "5 Oak Avenue", "phone": "1-843-555-0100", "owner": "jane  DOE"},
            {"name": "C", "address": "7 Pine Ln", "phone": "843-555-0100", "owner": "Jane Doe"},
            {"name": "D", "address": "7 Pine Lane", "email": "x@y.com"},
            {"name": "E", "address": "7 Pine Lane", "phone": "843-555-0100", "email": "X@Y.com"},
        ]
    )
    by_addr = {c.normalized_address: c for c in result}
    oak = by_addr["5 oak avenue"]
    assert oak.shared_factors == (("phone", ("8435550100",)), ("contact", ("jane doe",)))
    assert oak.severity == "high"
    pine = by_addr["7 pine lane"]
    assert pine.shared_factors == (("phone", ("8435550100",)), ("email", ("x@y.com",)))
    assert pine.severity == "high"


def test_ordering_by_size_then_address():
    result = auditVendorAddressClusters(
        [
            {"name": "A", "address": "2 B St"},
            {"name": "B", "address": "2 B St"},
            {"name": "C", "address": "1 A St"},
            {"name": "D", "address": "1 A St"},
            {"name": "E", "address": "3 C St"},
            {"name": "F", "address": "3 C St"},
            {"name": "G", "address": "3 C St"},
        ]
    )
    assert [c.normalized_address for c in result] == ["3 c street", "1 a street", "2 b street"]


def test_empty_and_no_clusters():
    assert auditVendorAddressClusters([]) == ()
    assert auditVendorAddressClusters([{"name": "A", "address": "1 X St"}]) == ()
    assert auditVendorAddressClusters(iter([])) == ()


def test_deterministic_and_inputs_not_mutated():
    vendors = [
        {"vendor_id": 1, "name": "A", "address": "1 X St", "phone": "555-1234"},
        {"vendor_id": 2, "name": "B", "address": "1 X St", "phone": "555-1234"},
    ]
    snapshot = [dict(v) for v in vendors]
    assert auditVendorAddressClusters(vendors) == auditVendorAddressClusters(vendors)
    assert vendors == snapshot
    assert auditVendorAddressClusters(vendors)[0].vendor_ids == ("1", "2")


def test_to_dict_and_frozen():
    cluster = auditVendorAddressClusters(
        [
            {"name": "A", "address": "1 X St", "email": "a@b.c"},
            {"name": "B", "address": "1 X St", "email": "a@b.c"},
        ]
    )[0]
    assert cluster.to_dict() == {
        "normalized_address": "1 x street",
        "indices": [0, 1],
        "vendor_ids": [],
        "vendor_names": ["A", "B"],
        "shared_factors": {"email": ["a@b.c"]},
        "severity": "medium",
    }
    with pytest.raises(dataclasses.FrozenInstanceError):
        cluster.severity = "low"  # type: ignore[misc]


@pytest.mark.parametrize(
    "bad, exc",
    [
        ("abc", TypeError),
        ({"name": "A"}, TypeError),
        (5, TypeError),
        ([5], TypeError),
        ([{"address": "1 X St"}], ValueError),
        ([{"name": "A"}], ValueError),
        ([{"name": "  ", "address": "1 X St"}], ValueError),
        ([{"name": "A", "address": "  "}], ValueError),
        ([{"name": "A", "address": 12}], TypeError),
        ([{"name": "A", "address": "1 X\x00St"}], ValueError),
        ([{"name": "A", "address": "1 X St", "vendor_id": True}], TypeError),
        ([{"name": "A", "address": "1 X St", "vendor_id": " "}], ValueError),
        (
            [
                {"name": "A", "address": "1 X St", "vendor_id": "V"},
                {"name": "B", "address": "2 X St", "vendor_id": "V"},
            ],
            ValueError,
        ),
    ],
)
def test_malformed_input_raises(bad, exc):
    with pytest.raises(exc):
        auditVendorAddressClusters(bad)
