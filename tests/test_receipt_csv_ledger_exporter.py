"""Deterministic tests for the Graded receipt ledger exporter."""

import json
from datetime import date
from decimal import Decimal

import pytest

from subnet_contracts.receipt_csv_ledger_exporter import (
    build_ledger_rows,
    export_ledger_csv,
    export_ledger_json,
)


def rc(rid, tier="gold", usd="1.00", at="2026-03-01T12:00:00Z", status="settled", **extra):
    return {
        "receipt_id": rid,
        "tier": tier,
        "status": status,
        "settled_at": at,
        "settled_usd": usd,
        **extra,
    }


SAMPLE = [
    rc("b", "silver", "2.50", "2026-03-02T00:00:00Z"),
    rc("a", "gold", "1.25", "2026-03-01T12:00:00Z"),
    rc("c", "gold", "0.10", "2026-03-03T23:59:59Z"),
    rc("p", "gold", "9", status="pending"),
]


def test_csv_sorted_and_header():
    out = export_ledger_csv(SAMPLE)
    assert out == (
        "receipt_id,tier,settled_at,settled_usd\n"
        "a,gold,2026-03-01T12:00:00Z,1.25\n"
        "b,silver,2026-03-02T00:00:00Z,2.50\n"
        "c,gold,2026-03-03T23:59:59Z,0.10\n"
    )


def test_order_independent():
    assert export_ledger_csv(SAMPLE) == export_ledger_csv(reversed(SAMPLE))
    assert export_ledger_json(SAMPLE) == export_ledger_json(list(reversed(SAMPLE)))


def test_json_totals():
    doc = json.loads(export_ledger_json(SAMPLE))
    assert doc["row_count"] == 3
    assert doc["total_usd"] == "3.85"
    assert doc["tier_totals_usd"] == {"gold": "1.35", "silver": "2.50"}
    assert doc["rows"][0]["settled_usd"] == "1.25"


def test_empty_export():
    assert export_ledger_csv([]) == "receipt_id,tier,settled_at,settled_usd\n"
    assert json.loads(export_ledger_json([]))["total_usd"] == "0"


def test_date_range_inclusive_whole_end_day():
    rows = build_ledger_rows(SAMPLE, start="2026-03-02", end="2026-03-03")
    assert [r["receipt_id"] for r in rows] == ["b", "c"]
    rows = build_ledger_rows(SAMPLE, end=date(2026, 3, 1))
    assert [r["receipt_id"] for r in rows] == ["a"]


def test_datetime_bounds_exact():
    rows = build_ledger_rows(
        SAMPLE, start="2026-03-01T12:00:00Z", end="2026-03-02T00:00:00Z"
    )
    assert [r["receipt_id"] for r in rows] == ["a", "b"]


def test_timezone_offsets_normalized():
    rows = build_ledger_rows([rc("x", at="2026-03-01T01:00:00+02:00")])
    assert rows[0]["settled_at"] == "2026-02-28T23:00:00Z"


def test_naive_is_utc():
    rows = build_ledger_rows([rc("x", at="2026-03-01")])
    assert rows[0]["settled_at"] == "2026-03-01T00:00:00Z"


def test_tier_filter():
    rows = build_ledger_rows(SAMPLE, tiers=["GOLD"])
    assert [r["receipt_id"] for r in rows] == ["a", "c"]
    assert build_ledger_rows(SAMPLE, tiers=[]) == []


def test_unsettled_not_validated_for_amounts():
    assert build_ledger_rows([{"status": "pending"}]) == []


def test_extra_keys_not_copied():
    out = export_ledger_json([rc("a", note="private repo detail")])
    assert "private repo detail" not in out


def test_input_not_mutated():
    data = [rc("a")]
    snapshot = [dict(d) for d in data]
    export_ledger_csv(data)
    assert data == snapshot


def test_decimal_and_int_amounts():
    rows = build_ledger_rows([rc("a", usd=Decimal("1.5")), rc("b", usd=3)])
    assert [r["settled_usd"] for r in rows] == [Decimal("1.5"), Decimal(3)]


@pytest.mark.parametrize(
    "bad,exc",
    [
        (rc("a", usd=1.5), TypeError),
        (rc("a", usd=True), TypeError),
        (rc("a", usd="-1"), ValueError),
        (rc("a", usd="abc"), ValueError),
        (rc("a", usd="NaN"), ValueError),
        (rc("a", usd="Infinity"), ValueError),
        (rc("a", usd=None), ValueError),
        (rc("a", at="not a date"), ValueError),
        (rc("a", at=None), ValueError),
        (rc("a", at=5), TypeError),
        (rc("=cmd"), ValueError),
        (rc(""), ValueError),
        (rc(None), ValueError),
        (rc("a", tier="Bad Tier"), ValueError),
        (rc("a", tier=None), ValueError),
        (rc("a", status=None), ValueError),
        (rc("a", status="  "), ValueError),
        ("nope", TypeError),
    ],
)
def test_invalid_receipts(bad, exc):
    with pytest.raises(exc):
        build_ledger_rows([bad])


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError):
        build_ledger_rows([rc("a"), rc("a")])


def test_invalid_arguments():
    with pytest.raises(TypeError):
        build_ledger_rows("abc")
    with pytest.raises(TypeError):
        build_ledger_rows({"a": 1})
    with pytest.raises(TypeError):
        build_ledger_rows([], tiers="gold")
    with pytest.raises(TypeError):
        build_ledger_rows([], tiers=[1])
    with pytest.raises(ValueError):
        build_ledger_rows([], tiers=["bad tier"])
    with pytest.raises(ValueError):
        build_ledger_rows([], start="2026-03-05", end="2026-03-01")
    with pytest.raises(ValueError):
        build_ledger_rows([], start="garbage")
