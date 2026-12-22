from decimal import Decimal

import pytest

from subnet_contracts.sunlight.lobbyist_vendor_cross_reference_validator import (
    VendorMatch,
    validateLobbyistVendorCrossReference as validate,
)


def test_empty_inputs():
    assert validate([], []) == []
    assert validate([{"name": "A"}], []) == []


def test_lobbyist_name_match_aggregates():
    out = validate(
        [{"name": "Jane Doe"}],
        [{"name": "jane doe", "amount": "$1,000.50"}, {"name": "Jane Doe", "amount": 99}],
    )
    assert out == [VendorMatch("Jane Doe", "Jane Doe", "lobbyist", "Jane Doe", 2, "1099.50")]


def test_firm_and_client_with_suffix_normalization():
    out = validate(
        [{"name": "Z", "firm": "Acme, Inc.", "clients": ["Beta LLC", "Gamma"]}],
        [{"name": "ACME", "amount": 5}, {"vendor": "Beta", "amount": Decimal("2.005")}],
    )
    assert [(m.match_role, m.total_amount) for m in out] == [("firm", "5.00"), ("client", "2.01")]


def test_deterministic_order():
    lobbyists = [{"name": "b"}, {"name": "A"}]
    vendors = [{"name": "b", "amount": 1}, {"name": "a", "amount": 2}]
    first = validate(lobbyists, vendors)
    assert first == validate(reversed(lobbyists), reversed(vendors))
    assert [m.lobbyist for m in first] == ["A", "b"]


def test_accounting_negative_and_invalid():
    out = validate([{"name": "x"}], [{"name": "x", "amount": "(10.00)"}])
    assert out[0].total_amount == "-10.00"
    with pytest.raises(TypeError):
        validate([{"name": "x"}], [{"name": "x", "amount": 1.5}])
    with pytest.raises(ValueError):
        validate([{"name": "x"}], [{"name": "x", "amount": "abc"}])


def test_blank_names_ignored_and_frozen():
    assert validate([{"name": " "}], [{"name": "", "amount": 1}]) == []
    m = validate([{"name": "x"}], [{"name": "x", "amount": 1}])[0]
    with pytest.raises(Exception):
        m.vendor = "y"
