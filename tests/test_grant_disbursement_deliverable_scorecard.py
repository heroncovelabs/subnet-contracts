"""Deterministic tests for the deliverable scorecard."""

import pytest

from subnet_contracts.grant_disbursement_deliverable_scorecard import (
    Deliverable,
    Scorecard,
    score_deliverables,
)


def test_partial_scoring():
    card = score_deliverables([Deliverable("a", 3, True), Deliverable("b", 1, False)])
    assert card == Scorecard(3, 4, 75.0, "partial")


def test_rounding():
    card = score_deliverables([Deliverable("a", 1, True), Deliverable("b", 2, False)])
    assert card.score_pct == 33.33
    assert card.status == "partial"


def test_verified():
    card = score_deliverables([Deliverable("a", 2, True), Deliverable("b", 3, True)])
    assert card.score_pct == 100.0
    assert card.status == "verified"


def test_unverified():
    card = score_deliverables([Deliverable("a", 2, False)])
    assert card.score_pct == 0.0
    assert card.status == "unverified"


def test_near_complete_is_partial():
    card = score_deliverables([Deliverable("a", 100000, True), Deliverable("b", 1, False)])
    assert card.score_pct == 100.0
    assert card.status == "partial"


def test_negative_weight_raises():
    with pytest.raises(ValueError):
        score_deliverables([Deliverable("a", -1, True)])


def test_non_finite_weight_raises():
    with pytest.raises(ValueError):
        score_deliverables([Deliverable("a", float("nan"), True)])


def test_empty():
    assert score_deliverables([]) == Scorecard(0, 0, 0.0, "unverified")


def test_zero_weights():
    card = score_deliverables([Deliverable("a", 0, True)])
    assert card.score_pct == 0.0
    assert card.status == "unverified"
