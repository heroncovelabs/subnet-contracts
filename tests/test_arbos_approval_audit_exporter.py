"""Deterministic tests for the Arbos approval audit exporter."""

import csv
import io
import json

import pytest

from subnet_contracts.arbos_approval_audit_exporter import (
    AuditExportError,
    build_audit_report,
    compute_quote_digest,
    correlate,
    export_csv,
    export_json,
)


def D(task, amount=100):
    return compute_quote_digest(task, amount)


def quote(task, amount=100):
    return {"task_id": task, "quote_digest": D(task, amount), "quoted_amount": amount}


def approval(task, limit=150, amount=100):
    return {"task_id": task, "quote_digest": D(task, amount), "approved_limit": limit}


def settlement(task, settled=100, status="settled", amount=100):
    return {
        "task_id": task,
        "quote_digest": D(task, amount),
        "settled_amount": settled,
        "status": status,
    }


def findings(rows, task):
    return next(r for r in rows if r["task_id"] == task)["findings"]


def test_digest_is_deterministic_and_sensitive():
    assert D("t1") == D("t1")
    assert len(D("t1")) == 64
    assert D("t1") != D("t2")
    assert D("t1", 100) != D("t1", 101)
    assert compute_quote_digest("t1", 1, "a") != compute_quote_digest("t1", 1, "b")


def test_clean_task():
    rows = correlate([quote("t1")], [approval("t1")], [settlement("t1")])
    assert rows[0]["outcome"] == "clean"
    assert rows[0]["findings"] == []
    assert rows[0]["approved_limit"] == 150


def test_missing_pieces():
    rows = correlate([quote("a")], [approval("b")], [settlement("c")])
    assert [r["task_id"] for r in rows] == ["a", "b", "c"]
    assert findings(rows, "a") == ["missing_approval", "missing_settlement"]
    assert "missing_quote" in findings(rows, "b")
    assert "missing_settlement" in findings(rows, "b")
    assert "missing_quote" in findings(rows, "c")


def test_digest_mismatch():
    appr = approval("t1")
    appr["quote_digest"] = D("t1", 999)
    sett = settlement("t1")
    sett["quote_digest"] = D("other")
    f = findings(correlate([quote("t1")], [appr], [sett]), "t1")
    assert "approval_digest_mismatch" in f
    assert "settlement_digest_mismatch" in f


def test_limit_violations():
    rows = correlate(
        [quote("t1", 200)],
        [approval("t1", 150, 200)],
        [settlement("t1", 220, amount=200)],
    )
    assert rows[0]["findings"] == [
        "quote_over_limit",
        "settled_over_limit",
        "settled_over_quote",
    ]
    assert rows[0]["outcome"] == "flagged"


def test_limit_boundary_is_allowed():
    rows = correlate([quote("t1")], [approval("t1", 100)], [settlement("t1", 100)])
    assert rows[0]["findings"] == []


def test_failed_with_nonzero_amount():
    rows = correlate([quote("t1")], [approval("t1")], [settlement("t1", 10, "failed")])
    assert rows[0]["findings"] == ["nonzero_amount_on_unsettled"]
    rows = correlate([quote("t1")], [approval("t1")], [settlement("t1", 0, "cancelled")])
    assert rows[0]["findings"] == []


@pytest.mark.parametrize(
    "bad",
    [
        {"task_id": "", "quote_digest": "0" * 64, "quoted_amount": 1},
        {"task_id": "t", "quote_digest": "XYZ", "quoted_amount": 1},
        {"task_id": "t", "quote_digest": "A" * 64, "quoted_amount": 1},
        {"task_id": "t", "quote_digest": "0" * 64, "quoted_amount": -1},
        {"task_id": "t", "quote_digest": "0" * 64, "quoted_amount": 1.5},
        {"task_id": "t", "quote_digest": "0" * 64, "quoted_amount": True},
        {"task_id": "t", "quote_digest": "0" * 64},
    ],
)
def test_invalid_quotes_rejected(bad):
    with pytest.raises(AuditExportError):
        correlate([bad], [], [])


def test_non_mapping_duplicates_status_and_terms():
    with pytest.raises(AuditExportError):
        correlate(["x"], [], [])
    with pytest.raises(AuditExportError):
        correlate([quote("t1"), quote("t1")], [], [])
    with pytest.raises(AuditExportError):
        correlate([], [], [settlement("t1", status="pending")])
    with pytest.raises(AuditExportError):
        compute_quote_digest("t1", -1)
    with pytest.raises(AuditExportError):
        compute_quote_digest("t1", 1, terms=5)


def build():
    return build_audit_report(
        [quote("b"), quote("a")],
        [approval("a"), approval("b", 50)],
        [settlement("a"), settlement("b")],
    )


def test_report_summary_and_digest_stability():
    r1, r2 = build(), build()
    assert r1 == r2
    assert [r["task_id"] for r in r1["rows"]] == ["a", "b"]
    assert r1["summary"] == {
        "total": 2,
        "clean": 1,
        "flagged": 1,
        "findings": {"quote_over_limit": 1, "settled_over_limit": 1},
    }
    assert len(r1["report_digest"]) == 64


def test_report_digest_changes_with_input():
    other = build_audit_report([quote("a")], [approval("a")], [settlement("a")])
    assert other["report_digest"] != build()["report_digest"]


def test_input_order_does_not_matter():
    r1 = build_audit_report(
        [quote("a"), quote("b")],
        [approval("b", 50), approval("a")],
        [settlement("b"), settlement("a")],
    )
    assert r1 == build()


def test_export_json_roundtrip_and_canonical():
    text = export_json(build())
    assert text.endswith("\n")
    assert json.loads(text) == build()
    assert text == export_json(build())
    assert ", " not in text and ": " not in text


def test_export_csv():
    out = export_csv(build())
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0][0] == "task_id" and rows[0][-1] == "findings"
    assert rows[1][0] == "a" and rows[1][-2] == "clean"
    assert rows[2][-1] == "quote_over_limit;settled_over_limit"


def test_csv_blank_for_missing():
    out = export_csv(build_audit_report([quote("a")], [], []))
    row = list(csv.reader(io.StringIO(out)))[1]
    assert row[3] == "" and row[4] == "" and row[5] == ""
