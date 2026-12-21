"""Deterministic tests for the Graded receipt reconciler."""

import json
from decimal import Decimal

import pytest

from subnet_contracts.client_receipt_reconcile_cli import (
    main,
    reconcile_receipts,
    render_report,
)


def sub(digest, at=None):
    return {"digest": digest} if at is None else {"digest": digest, "submitted_at": at}


def rec(digest, status="accepted", settled=None):
    data = {"digest": digest, "status": status}
    if settled is not None:
        data["settled_usd"] = settled
    return data


def test_matching_and_total():
    out = reconcile_receipts(
        [sub("b"), sub("a")], [rec("a", settled="1.5"), rec("b", settled=2)]
    )
    assert out["matched"] == ["a", "b"]
    assert out["settled_total_usd"] == Decimal("3.5")
    assert out["needs_attention"] is False


def test_normalizes_digest_and_status():
    out = reconcile_receipts([sub(" AbC ")], [rec("abc", " REJECTED ")])
    assert out["matched"] == ["abc"]
    assert out["unpaid_rejections"] == ["abc"]


def test_unpaid_rejection_flagged_but_paid_not():
    out = reconcile_receipts(
        [sub("a"), sub("b"), sub("c")],
        [rec("a", "rejected"), rec("b", "rejected", "0.00"), rec("c", "rejected", "1")],
    )
    assert out["unpaid_rejections"] == ["a", "b"]
    assert out["needs_attention"] is True


def test_pending_then_overdue():
    subs = [sub("a", 100)]
    assert reconcile_receipts(subs, [], now=100 + 86400)["pending"] == ["a"]
    late = reconcile_receipts(subs, [], now=100 + 86401)
    assert late["overdue"] == ["a"] and late["pending"] == []
    assert late["needs_attention"] is True
    assert reconcile_receipts(subs, [])["pending"] == ["a"]
    assert reconcile_receipts(subs, [], now=500, window_s=10)["overdue"] == ["a"]


def test_orphan_receipt():
    out = reconcile_receipts([], [rec("z", settled=1)])
    assert out["orphan_receipts"] == ["z"]
    assert out["needs_attention"] is True


def test_order_independent_and_inputs_unchanged():
    subs = [sub("a"), sub("b")]
    recs = [rec("b", "rejected"), rec("a")]
    before = json.dumps([subs, recs])
    first = reconcile_receipts(subs, recs)
    second = reconcile_receipts(subs[::-1], recs[::-1])
    assert first == second
    assert json.dumps([subs, recs]) == before


@pytest.mark.parametrize(
    "subs,recs,exc",
    [
        ("abc", [], TypeError),
        ([], {"a": 1}, TypeError),
        (None, [], TypeError),
        (["a"], [], TypeError),
        ([{}], [], ValueError),
        ([{"digest": 1}], [], TypeError),
        ([{"digest": "  "}], [], ValueError),
        ([sub("a"), sub("A")], [], ValueError),
        ([{"digest": "a", "submitted_at": True}], [], TypeError),
        ([{"digest": "a", "submitted_at": -1}], [], ValueError),
        ([], [{"digest": "a"}], ValueError),
        ([], [rec("a", "")], ValueError),
        ([], [rec("a"), rec("a")], ValueError),
        ([], [rec("a", settled=1.5)], TypeError),
        ([], [rec("a", settled="x")], ValueError),
        ([], [rec("a", settled="-1")], ValueError),
        ([], [rec("a", settled="NaN")], ValueError),
        ([], [rec("a", settled=True)], TypeError),
    ],
)
def test_invalid_inputs(subs, recs, exc):
    with pytest.raises(exc):
        reconcile_receipts(subs, recs)


def test_invalid_now_and_window():
    with pytest.raises(TypeError):
        reconcile_receipts([], [], now="1")
    with pytest.raises(ValueError):
        reconcile_receipts([], [], window_s=-1)


def test_report_text():
    out = reconcile_receipts([sub("a")], [rec("a", "rejected"), rec("q", settled=2)])
    text = render_report(out)
    assert text.startswith("# Graded receipt reconciliation")
    assert "- Unpaid rejections: 1" in text
    assert "- Settled total (USD): 2" in text
    assert text.rstrip().endswith("The Ormas team")


def test_main_exit_codes(tmp_path, capsys):
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"submissions": [sub("a")], "receipts": [rec("a")]}))
    assert main([str(ok)]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps({"submissions": [sub("a")], "receipts": [rec("a", "rejected")]})
    )
    assert main([str(bad)]) == 1
    assert "Unpaid rejections: 1" in capsys.readouterr().out
    broken = tmp_path / "broken.json"
    broken.write_text("[1]")
    assert main([str(broken)]) == 2
    assert main([str(tmp_path / "missing.json")]) == 2
    floaty = tmp_path / "f.json"
    floaty.write_text('{"receipts": [{"digest": "a", "status": "x", "settled_usd": 1.5}]}')
    assert main([str(floaty)]) == 1
