"""Read-only grant-disbursement deliverable-verification scorecard."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Deliverable:
    name: str
    weight: float
    verified: bool


@dataclass(frozen=True)
class Scorecard:
    verified_weight: float
    total_weight: float
    score_pct: float
    status: str


def score_deliverables(deliverables: Iterable[Deliverable]) -> Scorecard:
    """Score weighted deliverables; raises ValueError on invalid weights."""
    items = list(deliverables)
    total = 0
    verified = 0
    for item in items:
        weight = item.weight
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(f"weight for {item.name!r} must be a number")
        if math.isnan(weight) or math.isinf(weight):
            raise ValueError(f"weight for {item.name!r} must be finite")
        if weight < 0:
            raise ValueError(f"weight for {item.name!r} must not be negative")
        total += weight
        if item.verified:
            verified += weight
    if total <= 0 or verified <= 0:
        return Scorecard(verified, total, 0.0, "unverified")
    score = round(verified / total * 100, 2)
    status = "verified" if verified == total else "partial"
    return Scorecard(verified, total, score, status)
