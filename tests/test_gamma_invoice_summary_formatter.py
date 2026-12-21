import json
from decimal import Decimal

import pytest

from subnet_contracts.gamma_invoice_summary_formatter import (
    build_summary,
    format_json,
    format_markdown,
)

ITEMS = [
    {"description": "Task A", "repo_kind": "public repo", "quantity": 2,
     "unit_amount_usd": "1.005", "graded": True, "reserve": "9", "margin": "1"},
    {"description": "Task | B", "repo_kind": "private repo", "quantity": 1,
     "unit_amount_usd": Decimal("3")},
]


def test_summary_totals_and_whitelist():
    s = build_summary(ITEMS)
    assert s["total_usd"] == "5.01"
    assert s["items"][0]["line_total_usd"] == "2.01"
    assert s["items"][0]["unit_amount_usd"] == "1.00"
    assert set(s["items"][0]) == {
        "description", "repo", "graded", "quantity", "unit_amount_usd", "line_total_usd"}
    assert s["signed_by"] == "The Ormas team"


def test_markdown():
    md = format_markdown(ITEMS)
    assert "| 1 | Task A | public repo | Graded | 2 | 1.00 | 2.01 |" in md
    assert "Task \\| B" in md
    assert "Pending" in md
    assert md.endswith("Signed, The Ormas team\n")
    assert "reserve" not in md and "margin" not in md
    assert md == format_markdown(ITEMS)


def test_json_roundtrip_deterministic():
    out = format_json(ITEMS)
    assert out == format_json(ITEMS)
    assert json.loads(out)["item_count"] == 2
    assert "reserve" not in out


def test_empty():
    assert build_summary([])["total_usd"] == "0.00"


@pytest.mark.parametrize(
    "patch",
    [
        {"description": " "},
        {"repo_kind": "other"},
        {"quantity": 0},
        {"quantity": True},
        {"quantity": 1.5},
        {"unit_amount_usd": 1.5},
        {"unit_amount_usd": "-1"},
        {"unit_amount_usd": "abc"},
        {"unit_amount_usd": "NaN"},
        {"unit_amount_usd": None},
        {"graded": "yes"},
    ],
)
def test_invalid_items(patch):
    item = {"description": "x", "repo_kind": "public repo", "quantity": 1, "unit_amount_usd": "1"}
    item.update(patch)
    with pytest.raises(ValueError):
        build_summary([item])


def test_invalid_containers():
    with pytest.raises(ValueError):
        build_summary(["x"])
    with pytest.raises(ValueError):
        build_summary("abc")
    with pytest.raises(ValueError):
        build_summary([], title="")
