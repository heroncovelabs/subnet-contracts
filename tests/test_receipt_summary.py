"""Deterministic tests for contract receipt summaries."""

import copy
from decimal import Decimal

import pytest

from subnet_contracts.receipt_summary import summarize_contract_receipts


def receipt(status, settled_usd=None, **extra):
    data = {"status": status, **extra}
    if settled_usd is not None:
        data["settled_usd"] = settled_usd
    return data


SUMMARY_KEYS = {
    "receipt_count",
    "status_counts",
    "accepted_count",
    "acceptance_rate",
    "settled_count",
    "settled_total_usd",
    "median_settlement_usd",
    "p95_settlement_usd",
}


# --- happy paths ------------------------------------------------------------


def test_summary_of_mixed_receipts():
    receipts = [
        receipt("accepted", "0.10"),
        receipt("accepted", "0.20"),
        receipt("rejected"),
        receipt("accepted", Decimal("1.05")),
        receipt("pending"),
    ]

    result = summarize_contract_receipts(receipts)

    assert result == {
        "receipt_count": 5,
        "status_counts": {"accepted": 3, "pending": 1, "rejected": 1},
        "accepted_count": 3,
        "acceptance_rate": Decimal("0.6000"),
        "settled_count": 3,
        "settled_total_usd": Decimal("1.35"),
        "median_settlement_usd": Decimal("0.20"),
        "p95_settlement_usd": Decimal("1.05"),
    }
    assert list(result["status_counts"]) == ["accepted", "pending", "rejected"]


def test_totals_are_exact_decimals():
    receipts = [receipt("accepted", "0.1") for _ in range(10)]

    result = summarize_contract_receipts(receipts)

    assert result["settled_total_usd"] == Decimal("1.0")
    assert isinstance(result["settled_total_usd"], Decimal)
    assert str(result["settled_total_usd"]) == "1.0"


def test_accepts_int_decimal_and_string_amounts():
    receipts = [
        receipt("accepted", 2),
        receipt("accepted", Decimal("0.50")),
        receipt("accepted", " 1.25 "),
    ]

    result = summarize_contract_receipts(receipts)

    assert result["settled_total_usd"] == Decimal("3.75")
    assert result["median_settlement_usd"] == Decimal("1.25")


def test_median_averages_two_middle_values_exactly():
    receipts = [receipt("accepted", amount) for amount in ("4", "1", "3", "2")]

    result = summarize_contract_receipts(receipts)

    assert result["median_settlement_usd"] == Decimal("2.5")


def test_median_of_odd_count_is_middle_value():
    receipts = [receipt("accepted", amount) for amount in ("9", "1", "5")]

    assert summarize_contract_receipts(receipts)["median_settlement_usd"] == Decimal("5")


def test_p95_uses_nearest_rank():
    receipts = [receipt("accepted", str(amount)) for amount in range(1, 101)]

    result = summarize_contract_receipts(receipts)

    assert result["p95_settlement_usd"] == Decimal("95")
    assert result["median_settlement_usd"] == Decimal("50.5")


def test_p95_of_small_sample_is_maximum():
    receipts = [receipt("accepted", amount) for amount in ("1", "2", "3")]

    assert summarize_contract_receipts(receipts)["p95_settlement_usd"] == Decimal("3")


def test_p95_with_twenty_samples():
    receipts = [receipt("accepted", str(amount)) for amount in range(1, 21)]

    assert summarize_contract_receipts(receipts)["p95_settlement_usd"] == Decimal("19")


def test_single_settled_receipt():
    result = summarize_contract_receipts([receipt("accepted", "7.77")])

    assert result["median_settlement_usd"] == Decimal("7.77")
    assert result["p95_settlement_usd"] == Decimal("7.77")
    assert result["acceptance_rate"] == Decimal("1.0000")


def test_acceptance_rate_rounds_half_even_to_four_places():
    receipts = [receipt("accepted"), receipt("rejected"), receipt("rejected")]

    assert summarize_contract_receipts(receipts)["acceptance_rate"] == Decimal("0.3333")


def test_acceptance_rate_zero_when_nothing_accepted():
    result = summarize_contract_receipts([receipt("rejected"), receipt("pending")])

    assert result["accepted_count"] == 0
    assert result["acceptance_rate"] == Decimal("0.0000")


def test_status_is_normalized_case_and_whitespace():
    receipts = [receipt("Accepted"), receipt(" ACCEPTED "), receipt("Rejected")]

    result = summarize_contract_receipts(receipts)

    assert result["status_counts"] == {"accepted": 2, "rejected": 1}
    assert result["accepted_count"] == 2


def test_settlement_counted_regardless_of_status():
    receipts = [receipt("disputed", "3"), receipt("accepted", "1")]

    result = summarize_contract_receipts(receipts)

    assert result["settled_count"] == 2
    assert result["settled_total_usd"] == Decimal("4")


def test_none_settlement_is_unsettled():
    result = summarize_contract_receipts([{"status": "pending", "settled_usd": None}])

    assert result["settled_count"] == 0


def test_negative_zero_is_folded():
    result = summarize_contract_receipts([receipt("accepted", "-0.00")])

    assert str(result["settled_total_usd"]) == "0.00"
    assert not result["settled_total_usd"].is_signed()


def test_accepts_generator_input():
    result = summarize_contract_receipts(receipt("accepted", "1") for _ in range(3))

    assert result["receipt_count"] == 3
    assert result["settled_total_usd"] == Decimal("3")


# --- edge cases ---------------------------------------------------------------


def test_empty_input():
    assert summarize_contract_receipts([]) == {
        "receipt_count": 0,
        "status_counts": {},
        "accepted_count": 0,
        "acceptance_rate": None,
        "settled_count": 0,
        "settled_total_usd": Decimal("0"),
        "median_settlement_usd": None,
        "p95_settlement_usd": None,
    }


def test_no_settlements_yields_none_statistics():
    result = summarize_contract_receipts([receipt("pending"), receipt("rejected")])

    assert result["settled_total_usd"] == Decimal("0")
    assert result["median_settlement_usd"] is None
    assert result["p95_settlement_usd"] is None


def test_result_is_independent_of_input_order():
    receipts = [
        receipt("accepted", "1.0"),
        receipt("rejected", "1.00"),
        receipt("accepted", "2"),
        receipt("pending"),
    ]

    forward = summarize_contract_receipts(receipts)
    backward = summarize_contract_receipts(list(reversed(receipts)))

    assert forward == backward
    assert {key: str(value) for key, value in forward.items()} == {
        key: str(value) for key, value in backward.items()
    }


def test_does_not_mutate_input():
    receipts = [receipt("accepted", "1.50", metadata={"note": "x"}), receipt("rejected")]
    snapshot = copy.deepcopy(receipts)

    summarize_contract_receipts(receipts)

    assert receipts == snapshot


def test_does_not_leak_models_or_private_metadata():
    secret = "hunter2"
    receipts = [
        receipt(
            "accepted",
            "2.00",
            model="example-model-7b",
            miner_hotkey="5F" + "x" * 46,
            prompt="classified prompt",
            metadata={"api_key": secret, "customer": "acme"},
        ),
    ]

    result = summarize_contract_receipts(receipts)

    assert set(result) == SUMMARY_KEYS
    rendered = repr(result)
    for private in ("example-model-7b", "5F", "classified", secret, "acme", "model"):
        assert private not in rendered


# --- validation ---------------------------------------------------------------


@pytest.mark.parametrize("receipts", ["accepted", b"x", {"status": "accepted"}, 42, None])
def test_rejects_non_iterable_receipts(receipts):
    with pytest.raises(TypeError, match="receipts"):
        summarize_contract_receipts(receipts)


def test_rejects_non_mapping_receipt():
    with pytest.raises(TypeError, match=r"receipts\[1\]: must be a mapping"):
        summarize_contract_receipts([receipt("accepted"), ["accepted"]])


def test_rejects_missing_status():
    with pytest.raises(ValueError, match=r"receipts\[0\]: missing status"):
        summarize_contract_receipts([{"settled_usd": "1"}])


@pytest.mark.parametrize("status", [None, 1, True])
def test_rejects_non_string_status(status):
    with pytest.raises(TypeError, match=r"receipts\[0\]\.status"):
        summarize_contract_receipts([{"status": status}])


@pytest.mark.parametrize("status", ["", "   "])
def test_rejects_blank_status(status):
    with pytest.raises(ValueError, match=r"receipts\[0\]\.status"):
        summarize_contract_receipts([{"status": status}])


@pytest.mark.parametrize("amount", [1.5, True, [1]])
def test_rejects_inexact_or_wrong_type_amount(amount):
    with pytest.raises(TypeError, match=r"settled_usd"):
        summarize_contract_receipts([receipt("accepted", amount)])


@pytest.mark.parametrize("amount", ["abc", "", "NaN", "Infinity", Decimal("-Infinity")])
def test_rejects_invalid_or_non_finite_amount(amount):
    with pytest.raises(ValueError, match=r"settled_usd"):
        summarize_contract_receipts([receipt("accepted", amount)])


@pytest.mark.parametrize("amount", ["-0.01", -1, Decimal("-5")])
def test_rejects_negative_amount(amount):
    with pytest.raises(ValueError, match=r"settled_usd: must be >= 0"):
        summarize_contract_receipts([receipt("accepted", amount)])
