"""Deterministic tests for the SN76 Gamma credit top-up reconciler."""

import json

import pytest

from subnet_contracts.gamma_topup_reconciliation import (
    TOPUP_DELTA_PREFIX,
    BalanceDelta,
    TransferReceipt,
    reconcile_topups,
)

HEAD = 100


def receipt(tx="0xaa", account="acct-public-repo", amount=500, block=90):
    return {
        "tx_hash": tx,
        "account_id": account,
        "amount_rao": amount,
        "block_number": block,
    }


def delta(delta_id="d-1", account="acct-public-repo", amount=500, tx="0xaa"):
    return {
        "delta_id": delta_id,
        "account_id": account,
        "amount_credits": amount,
        "tx_hash": tx,
    }


def reconcile(receipts=(), deltas=(), **overrides):
    overrides.setdefault("head_block", HEAD)
    return reconcile_topups(list(receipts), list(deltas), **overrides)


def statuses(report):
    return {entry.tx_hash: entry.status for entry in report.entries}


def test_matched_receipt_and_delta_is_settled():
    report = reconcile([receipt()], [delta()])
    assert statuses(report) == {"0xaa": "matched"}
    assert report.topups == ()
    assert report.is_settled is True
    entry = report.entries[0]
    assert entry.confirmations == 11
    assert entry.delta_ids == ("d-1",)
    assert report.accounts[0].outstanding_credits == 0


def test_missing_credit_plans_deterministic_topup():
    report = reconcile([receipt()], [])
    assert statuses(report) == {"0xaa": "missing_credit"}
    assert report.is_settled is False
    assert report.topups == (
        BalanceDelta(
            delta_id=TOPUP_DELTA_PREFIX + "0xaa",
            account_id="acct-public-repo",
            amount_credits=500,
            tx_hash="0xaa",
        ),
    )
    assert report.accounts[0].outstanding_credits == 500


def test_applying_planned_topups_settles_and_is_idempotent():
    receipts = [receipt("0xaa"), receipt("0xbb", account="acct-private-repo")]
    first = reconcile(receipts, [])
    assert len(first.topups) == 2

    second = reconcile(receipts, list(first.topups))
    assert second.is_settled is True
    assert second.topups == ()

    replayed = reconcile(receipts, list(first.topups) * 2)
    assert replayed == second


def test_identical_replays_are_noops():
    once = reconcile([receipt()], [delta()])
    twice = reconcile([receipt(), receipt()], [delta(), delta()])
    assert once == twice


def test_dataclass_and_mapping_inputs_are_equivalent():
    from_mappings = reconcile([receipt()], [delta()])
    from_dataclasses = reconcile(
        [TransferReceipt("0xaa", "acct-public-repo", 500, 90)],
        [BalanceDelta("d-1", "acct-public-repo", 500, "0xaa")],
    )
    assert from_mappings == from_dataclasses


def test_tx_hash_is_normalized():
    report = reconcile([receipt(tx=" 0xAA ")], [delta(tx="0xaa")])
    assert statuses(report) == {"0xaa": "matched"}


def test_pending_and_premature_credit():
    report = reconcile(
        [receipt("0xaa", block=100), receipt("0xbb", block=99)],
        [delta("d-b", tx="0xbb")],
        min_confirmations=3,
    )
    assert statuses(report) == {"0xaa": "pending", "0xbb": "premature_credit"}
    assert report.topups == ()
    assert report.is_settled is False
    account = report.accounts[0]
    assert account.received_rao == 0
    assert account.outstanding_credits == -500


def test_confirmation_boundary_is_inclusive():
    report = reconcile([receipt(block=98)], [], min_confirmations=3)
    assert report.entries[0].confirmations == 3
    assert report.entries[0].status == "missing_credit"


def test_pending_only_report_is_settled():
    report = reconcile([receipt(block=HEAD)], [], min_confirmations=2)
    assert statuses(report) == {"0xaa": "pending"}
    assert report.is_settled is True
    assert report.accounts == ()


def test_mismatch_statuses():
    report = reconcile(
        [receipt("0xaa"), receipt("0xbb"), receipt("0xcc")],
        [
            delta("d-a", amount=499, tx="0xaa"),
            delta("d-b", account="acct-private-repo", tx="0xbb"),
            delta("d-c1", tx="0xcc"),
            delta("d-c2", tx="0xcc"),
        ],
    )
    assert statuses(report) == {
        "0xaa": "amount_mismatch",
        "0xbb": "account_mismatch",
        "0xcc": "duplicate_credit",
    }
    assert report.entries[2].delta_ids == ("d-c1", "d-c2")
    assert report.entries[2].credited == 1000
    assert report.topups == ()


def test_orphan_credit():
    report = reconcile([], [delta(tx="0xdd")])
    entry = report.entries[0]
    assert entry.status == "orphan_credit"
    assert entry.expected_credits == 0
    assert entry.credited == 500
    assert report.accounts[0].outstanding_credits == -500


def test_credits_per_rao_scales_expected_amount():
    report = reconcile([receipt(amount=7)], [delta(amount=21)], credits_per_rao=3)
    assert statuses(report) == {"0xaa": "matched"}
    assert report.accounts[0].expected_credits == 21


def test_account_settlements_are_sorted_and_summed():
    report = reconcile(
        [
            receipt("0x02", account="acct-b", amount=10),
            receipt("0x01", account="acct-a", amount=20),
            receipt("0x03", account="acct-a", amount=5),
        ],
        [delta("d-1", account="acct-a", amount=20, tx="0x01")],
    )
    assert [a.to_dict() for a in report.accounts] == [
        {
            "account_id": "acct-a",
            "received_rao": 25,
            "expected_credits": 25,
            "credited": 20,
            "outstanding_credits": 5,
        },
        {
            "account_id": "acct-b",
            "received_rao": 10,
            "expected_credits": 10,
            "credited": 0,
            "outstanding_credits": 10,
        },
    ]
    assert [entry.tx_hash for entry in report.entries] == ["0x01", "0x02", "0x03"]
    assert [topup.tx_hash for topup in report.topups] == ["0x02", "0x03"]


def test_output_is_order_independent_and_json_serializable():
    receipts = [receipt("0xaa"), receipt("0xbb", amount=9)]
    deltas = [delta("d-1"), delta("d-2", amount=9, tx="0xbb")]
    forward = reconcile(receipts, deltas)
    backward = reconcile(reversed(receipts), reversed(deltas))
    assert forward == backward
    assert json.dumps(forward.to_dict(), sort_keys=True) == json.dumps(
        backward.to_dict(), sort_keys=True
    )
    assert list(forward.to_dict()) == ["settled", "entries", "topups", "accounts"]


def test_inputs_are_not_mutated():
    receipts = [receipt()]
    deltas = [delta()]
    snapshot = json.dumps([receipts, deltas])
    reconcile(receipts, deltas)
    assert json.dumps([receipts, deltas]) == snapshot


def test_empty_inputs():
    report = reconcile()
    assert report.entries == () and report.topups == () and report.accounts == ()
    assert report.is_settled is True


def test_conflicting_receipt_replay_rejected():
    with pytest.raises(ValueError, match="conflicting replay of tx_hash"):
        reconcile([receipt(), receipt(amount=501)])


def test_conflicting_delta_replay_rejected():
    with pytest.raises(ValueError, match="conflicting replay of delta_id"):
        reconcile([receipt()], [delta(), delta(amount=1)])


def test_receipt_beyond_head_block_rejected():
    with pytest.raises(ValueError, match=r"receipts\[0\].block_number"):
        reconcile([receipt(block=HEAD + 1)])


@pytest.mark.parametrize(
    "overrides, error, match",
    [
        ({"head_block": -1}, ValueError, "head_block"),
        ({"head_block": True}, TypeError, "head_block"),
        ({"head_block": 1.5}, TypeError, "head_block"),
        ({"min_confirmations": 0}, ValueError, "min_confirmations"),
        ({"credits_per_rao": 0}, ValueError, "credits_per_rao"),
        ({"credits_per_rao": "1"}, TypeError, "credits_per_rao"),
    ],
)
def test_invalid_parameters(overrides, error, match):
    with pytest.raises(error, match=match):
        reconcile(**overrides)


@pytest.mark.parametrize(
    "record, error, match",
    [
        (receipt(amount=0), ValueError, "amount_rao"),
        (receipt(amount=True), TypeError, "amount_rao"),
        (receipt(block=-1), ValueError, "block_number"),
        (receipt(tx=""), ValueError, "tx_hash"),
        (receipt(tx="0x a"), ValueError, "tx_hash"),
        (receipt(account=7), TypeError, "account_id"),
        ({"tx_hash": "0xaa"}, ValueError, "account_id: is required"),
        ("0xaa", TypeError, r"receipts\[0\]"),
    ],
)
def test_invalid_receipts(record, error, match):
    with pytest.raises(error, match=match):
        reconcile([record])


@pytest.mark.parametrize(
    "record, error, match",
    [
        (delta(amount=-5), ValueError, "amount_credits"),
        (delta(delta_id="  "), ValueError, "delta_id"),
        (delta(tx=None), TypeError, "tx_hash"),
        (42, TypeError, r"deltas\[0\]"),
    ],
)
def test_invalid_deltas(record, error, match):
    with pytest.raises(error, match=match):
        reconcile([], [record])


@pytest.mark.parametrize("bad", ["0xaa", b"0xaa", {"tx_hash": "0xaa"}, 5])
def test_record_collections_must_be_iterables(bad):
    with pytest.raises(TypeError, match="receipts"):
        reconcile_topups(bad, [], head_block=HEAD)
    with pytest.raises(TypeError, match="deltas"):
        reconcile_topups([], bad, head_block=HEAD)
