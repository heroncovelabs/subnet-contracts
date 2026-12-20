"""Read-only public-infrastructure change-order justification auditor."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class ChangeOrder:
    order_id: str
    base_gamma: float
    requested_gamma: float
    justification: str
    has_scope_evidence: bool


@dataclass(frozen=True)
class AuditRow:
    order_id: str
    cost_delta_pct: float
    severity: str
    justified: bool


def _num(value: object, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name} must be a number")
    d = Decimal(str(value))
    if not d.is_finite():
        raise ValueError(f"{name} must be finite")
    return d


def audit_order(order: ChangeOrder) -> AuditRow:
    base = _num(order.base_gamma, "base_gamma")
    requested = _num(order.requested_gamma, "requested_gamma")
    if base <= 0:
        raise ValueError("base_gamma must be positive")
    if requested < 0:
        raise ValueError("requested_gamma must not be negative")
    if not isinstance(order.justification, str) or not order.justification.strip():
        raise ValueError("justification must not be blank")
    if not order.has_scope_evidence:
        raise ValueError("scope evidence is required")

    pct = ((requested - base) / base * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if pct > 15:
        severity = "major"
    elif pct >= 5:
        severity = "minor"
    else:
        severity = "acceptable"
    return AuditRow(
        order_id=order.order_id,
        cost_delta_pct=float(pct),
        severity=severity,
        justified=True,
    )
