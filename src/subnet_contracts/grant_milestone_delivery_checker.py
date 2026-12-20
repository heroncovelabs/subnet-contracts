"""Public-goods grant milestone and verifiable-delivery contract checker.

``check_grant_milestones(milestones, min_milestones=2)`` inspects a grant's
milestones and reports which ones still lack verified delivery.  A milestone
is delivered only when it is ``verified`` and lists at least one deliverable;
every other milestone is still waiting and its ``funded_gamma`` is at risk.

The grant passes only when no milestone is waiting and it has at least
``min_milestones`` milestones.  Negative funding and duplicate milestone ids
raise ``ValueError``.  The implementation uses only the Python standard
library.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

__all__ = ["Milestone", "GrantCheck", "check_grant_milestones"]


@dataclass(frozen=True)
class Milestone:
    id: str
    funded_gamma: float
    deliverables: tuple[str, ...]
    verified: bool


@dataclass(frozen=True)
class GrantCheck:
    passed: bool
    missing_delivery: list[str]
    at_risk_gamma: float


def check_grant_milestones(
    milestones: Iterable[Milestone], min_milestones: int = 2
) -> GrantCheck:
    """Check that every milestone has verified deliverables."""
    milestones = list(milestones)
    seen: set[str] = set()
    for milestone in milestones:
        if milestone.funded_gamma < 0:
            raise ValueError(
                f"milestone {milestone.id!r} has negative funded_gamma"
            )
        if milestone.id in seen:
            raise ValueError(f"duplicate milestone id: {milestone.id!r}")
        seen.add(milestone.id)

    waiting = [m for m in milestones if not (m.verified and m.deliverables)]
    missing_delivery = sorted(m.id for m in waiting)
    at_risk_gamma = round(math.fsum(m.funded_gamma for m in waiting), 2)
    passed = not missing_delivery and len(milestones) >= min_milestones
    return GrantCheck(passed, missing_delivery, at_risk_gamma)
