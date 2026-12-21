"""Deterministic tests for the partner onboarding checklist."""

import copy

import pytest

from subnet_contracts.partner_onboarding_checklist import (
    CHECK_ORDER,
    evaluate_partner_checklist,
)


def good():
    return {
        "api_key_scoping": {"scopes": ["quote:create", "receipt:read"]},
        "webhook_health": {
            "url": "https://example.com/hook",
            "signature_verified": True,
            "delivered": 20,
            "total": 20,
        },
        "dry_run_quote": {"status": "success", "dry_run": True, "amount": 5},
        "live_receipt": {"receipt_id": "r-1", "verified": True},
    }


def reasons(data, name):
    r = evaluate_partner_checklist(data)
    return next(c for c in r["checks"] if c["check"] == name)["reasons"]


def test_all_pass():
    r = evaluate_partner_checklist(good())
    assert r["ready"] and r["status"] == "ready" and r["failed"] == []
    assert [c["check"] for c in r["checks"]] == list(CHECK_ORDER)
    assert r["passed_count"] == r["total_count"] == 4


def test_deterministic_and_no_mutation():
    d = good()
    snap = copy.deepcopy(d)
    assert evaluate_partner_checklist(d) == evaluate_partner_checklist(d)
    assert d == snap


def test_empty_input_fails_everything():
    r = evaluate_partner_checklist({})
    assert not r["ready"] and r["failed"] == list(CHECK_ORDER)


def test_non_mapping_rejected():
    with pytest.raises(TypeError):
        evaluate_partner_checklist([])


def test_scope_missing_and_forbidden():
    d = good()
    d["api_key_scoping"]["scopes"] = ["admin", "quote:create"]
    assert reasons(d, "api_key_scoping") == [
        "forbidden_scope:admin",
        "missing_scope:receipt:read",
    ]


def test_scopes_invalid_and_revoked():
    d = good()
    d["api_key_scoping"]["scopes"] = "quote:create"
    assert reasons(d, "api_key_scoping") == ["scopes_missing"]
    d = good()
    d["api_key_scoping"]["revoked"] = True
    assert reasons(d, "api_key_scoping") == ["key_revoked"]


def test_webhook_failures():
    d = good()
    d["webhook_health"].update(url="http://x", signature_verified=False, delivered=5, total=20)
    assert reasons(d, "webhook_health") == [
        "signature_unverified",
        "success_rate_low",
        "url_not_https",
    ]


def test_webhook_thresholds():
    d = good()
    d["webhook_health"].update(delivered=19, total=20)
    assert reasons(d, "webhook_health") == []
    d["webhook_health"].update(delivered=3, total=3)
    assert reasons(d, "webhook_health") == ["insufficient_deliveries"]
    d["webhook_health"].update(delivered=21, total=20)
    assert reasons(d, "webhook_health") == ["delivery_counts_invalid"]
    d["webhook_health"].update(delivered=True, total=20)
    assert reasons(d, "webhook_health") == ["delivery_counts_invalid"]


def test_dry_run_quote_failures():
    d = good()
    d["dry_run_quote"] = {"status": "error", "dry_run": False, "amount": 0}
    assert reasons(d, "dry_run_quote") == [
        "amount_invalid",
        "not_marked_dry_run",
        "status_not_success",
    ]
    d["dry_run_quote"] = {"status": "success", "dry_run": True, "amount": True}
    assert reasons(d, "dry_run_quote") == ["amount_invalid"]


def test_live_receipt_failures():
    d = good()
    d["live_receipt"] = {"receipt_id": " ", "verified": False, "dry_run": True}
    assert reasons(d, "live_receipt") == [
        "receipt_id_missing",
        "receipt_is_dry_run",
        "receipt_unverified",
    ]


def test_single_failure_reported():
    d = good()
    d["live_receipt"]["verified"] = False
    r = evaluate_partner_checklist(d)
    assert r["failed"] == ["live_receipt"] and r["passed_count"] == 3
