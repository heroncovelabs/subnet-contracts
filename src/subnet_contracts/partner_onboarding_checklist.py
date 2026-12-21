"""Deterministic partner integration readiness checklist evaluator.

:func:`evaluate_partner_checklist` checks four items from caller-supplied
data: API key scoping, webhook health, dry-run quote success and live
receipt verification.  No clock, network or randomness is used and inputs
are never mutated.  Items are always reported in :data:`CHECK_ORDER`.
"""
from __future__ import annotations

from typing import Any, Mapping

CHECK_ORDER = ("api_key_scoping", "webhook_health", "dry_run_quote", "live_receipt")
REQUIRED_SCOPES = frozenset({"quote:create", "receipt:read"})
FORBIDDEN_SCOPES = frozenset({"admin", "*"})
MIN_WEBHOOK_SUCCESS_RATE = 0.95
MIN_WEBHOOK_DELIVERIES = 10


def _result(name: str, passed: bool, reasons: list) -> dict:
    return {"check": name, "passed": passed, "reasons": sorted(reasons)}


def _section(data: Mapping, key: str) -> Mapping:
    value = data.get(key)
    return value if isinstance(value, Mapping) else {}


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check_api_key_scoping(section: Mapping) -> dict:
    reasons = []
    scopes = section.get("scopes")
    if not isinstance(scopes, (list, tuple, set, frozenset)) or not all(
        isinstance(s, str) for s in scopes
    ):
        return _result("api_key_scoping", False, ["scopes_missing"])
    granted = set(scopes)
    for s in sorted(REQUIRED_SCOPES - granted):
        reasons.append("missing_scope:" + s)
    for s in sorted(FORBIDDEN_SCOPES & granted):
        reasons.append("forbidden_scope:" + s)
    if section.get("revoked") is True:
        reasons.append("key_revoked")
    return _result("api_key_scoping", not reasons, reasons)


def check_webhook_health(section: Mapping) -> dict:
    reasons = []
    url = section.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        reasons.append("url_not_https")
    if section.get("signature_verified") is not True:
        reasons.append("signature_unverified")
    delivered = section.get("delivered")
    total = section.get("total")
    if not (_is_int(delivered) and _is_int(total)) or total < 0 or not 0 <= delivered <= total:
        reasons.append("delivery_counts_invalid")
    elif total < MIN_WEBHOOK_DELIVERIES:
        reasons.append("insufficient_deliveries")
    elif delivered / total < MIN_WEBHOOK_SUCCESS_RATE:
        reasons.append("success_rate_low")
    return _result("webhook_health", not reasons, reasons)


def check_dry_run_quote(section: Mapping) -> dict:
    reasons = []
    if section.get("status") != "success":
        reasons.append("status_not_success")
    if section.get("dry_run") is not True:
        reasons.append("not_marked_dry_run")
    amount = section.get("amount")
    if not _is_num(amount) or amount <= 0:
        reasons.append("amount_invalid")
    return _result("dry_run_quote", not reasons, reasons)


def check_live_receipt(section: Mapping) -> dict:
    reasons = []
    rid = section.get("receipt_id")
    if not isinstance(rid, str) or not rid.strip():
        reasons.append("receipt_id_missing")
    if section.get("verified") is not True:
        reasons.append("receipt_unverified")
    if section.get("dry_run") is True:
        reasons.append("receipt_is_dry_run")
    return _result("live_receipt", not reasons, reasons)


_CHECKS = {
    "api_key_scoping": check_api_key_scoping,
    "webhook_health": check_webhook_health,
    "dry_run_quote": check_dry_run_quote,
    "live_receipt": check_live_receipt,
}


def evaluate_partner_checklist(data: Mapping) -> dict:
    """Evaluate all checklist items; ``ready`` is true only if all pass."""
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping")
    checks = [_CHECKS[n](_section(data, n)) for n in CHECK_ORDER]
    failed = [c["check"] for c in checks if not c["passed"]]
    return {
        "ready": not failed,
        "status": "ready" if not failed else "not_ready",
        "checks": checks,
        "failed": failed,
        "passed_count": len(checks) - len(failed),
        "total_count": len(checks),
    }
