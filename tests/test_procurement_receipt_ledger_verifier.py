"""Deterministic tests for the procurement acceptance-receipt ledger verifier."""

from subnet_contracts.procurement_receipt_ledger_verifier import (
    LedgerEntry,
    LedgerResult,
    verify_ledger,
)

DIGEST_A = "a" * 64
DIGEST_B = "0123456789abcdef" * 4


def _entry(milestone_id, receipt_id, gamma_amount, digest=DIGEST_A):
    return LedgerEntry(milestone_id, receipt_id, gamma_amount, digest)


def test_clean_ledger_is_ok():
    entries = [
        _entry("M1", "R1", 100.0),
        _entry("M1", "R2", 50.25, DIGEST_B),
        _entry("M2", "R3", 10),
    ]
    result = verify_ledger(entries, expected_totals={"M1": 150.25, "M2": 10})
    assert result == LedgerResult(
        ok=True, duplicates=(), total_gamma=160.25, issues=()
    )


def test_empty_ledger_is_ok():
    assert verify_ledger([]) == LedgerResult(
        ok=True, duplicates=(), total_gamma=0.0, issues=()
    )


def test_duplicates_are_sorted_and_unique():
    entries = [
        _entry("M1", "R9", 1),
        _entry("M1", "R2", 1),
        _entry("M2", "R9", 1),
        _entry("M2", "R2", 1),
        _entry("M2", "R2", 1),
        _entry("M3", "R5", 1),
    ]
    result = verify_ledger(entries)
    assert result.duplicates == ("R2", "R9")
    assert result.issues == ()
    assert result.ok is False


def test_bad_digests_are_reported():
    entries = [
        _entry("M1", "R1", 1, "A" * 64),
        _entry("M1", "R2", 1, "a" * 63),
        _entry("M1", "R3", 1, "g" * 64),
        _entry("M1", "R4", 1, None),
        _entry("M1", "R5", 1, DIGEST_B),
    ]
    result = verify_ledger(entries)
    assert result.issues == (
        "bad_digest:R1",
        "bad_digest:R2",
        "bad_digest:R3",
        "bad_digest:R4",
    )
    assert result.duplicates == ()
    assert result.ok is False


def test_expected_total_mismatches_are_flagged():
    entries = [
        _entry("M1", "R1", 10),
        _entry("M2", "R2", 20),
        _entry("M3", "R3", 30),
    ]
    result = verify_ledger(
        entries, expected_totals={"M1": 10, "M2": 25, "M4": 5}
    )
    assert result.issues == (
        "total_mismatch:M2",
        "total_mismatch:M3",
        "total_mismatch:M4",
    )
    assert result.ok is False


def test_expected_totals_compare_at_two_decimals():
    entries = [_entry("M1", "R1", 0.1), _entry("M1", "R2", 0.2)]
    assert verify_ledger(entries, expected_totals={"M1": 0.3}).ok is True
    assert verify_ledger(entries, expected_totals={"M1": 0.301}).ok is True
    assert verify_ledger(entries, expected_totals={"M1": 0.31}).issues == (
        "total_mismatch:M1",
    )


def test_total_gamma_is_rounded_to_two_decimals():
    assert verify_ledger(
        [_entry("M1", "R1", 0.1), _entry("M1", "R2", 0.2)]
    ).total_gamma == 0.3
    assert verify_ledger([_entry("M1", "R1", 1.005)]).total_gamma == 1.01
    assert verify_ledger([_entry("M1", "R1", 2.344)]).total_gamma == 2.34
    assert verify_ledger(
        [_entry("M1", "R1", 0.004), _entry("M2", "R2", 0.004)]
    ).total_gamma == 0.01


def test_issue_ordering_digests_then_sorted_mismatches():
    entries = [
        _entry("M2", "R7", 5, "bad"),
        _entry("M1", "R3", 5),
        _entry("M1", "R1", 5, "BAD"),
        _entry("M1", "R3", 5),
    ]
    result = verify_ledger(entries, expected_totals={"M2": 1, "M1": 1})
    assert result.issues == (
        "bad_digest:R7",
        "bad_digest:R1",
        "total_mismatch:M1",
        "total_mismatch:M2",
    )
    assert result.duplicates == ("R3",)
    assert result.total_gamma == 20.0
    assert result.ok is False


def test_result_is_deterministic_and_accepts_generators():
    entries = [_entry("M1", "R2", 3, "x"), _entry("M1", "R1", 4)]
    first = verify_ledger(iter(entries), expected_totals={"M1": 1})
    second = verify_ledger(list(entries), expected_totals={"M1": 1})
    assert first == second
