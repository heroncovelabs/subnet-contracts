import pytest

from subnet_contracts.grant_milestone_delivery_checker import (
    GrantCheck,
    Milestone,
    check_grant_milestones,
)


def _milestone(id, funded_gamma=10.0, deliverables=("report.pdf",), verified=True):
    return Milestone(
        id=id, funded_gamma=funded_gamma, deliverables=deliverables, verified=verified
    )


def test_all_verified_milestones_pass():
    result = check_grant_milestones([_milestone("m1"), _milestone("m2")])
    assert result == GrantCheck(passed=True, missing_delivery=[], at_risk_gamma=0.0)


def test_unverified_milestone_is_missing_delivery():
    result = check_grant_milestones(
        [_milestone("m1"), _milestone("m2", verified=False)]
    )
    assert result.passed is False
    assert result.missing_delivery == ["m2"]


def test_verified_milestone_without_deliverables_is_missing_delivery():
    result = check_grant_milestones([_milestone("m1"), _milestone("m2", deliverables=())])
    assert result.passed is False
    assert result.missing_delivery == ["m2"]


def test_too_few_milestones_fail():
    result = check_grant_milestones([_milestone("m1")])
    assert result == GrantCheck(passed=False, missing_delivery=[], at_risk_gamma=0.0)


def test_min_milestones_is_configurable():
    assert check_grant_milestones([_milestone("m1")], min_milestones=1).passed is True
    assert check_grant_milestones([], min_milestones=0).passed is True
    assert check_grant_milestones([_milestone("m1"), _milestone("m2")], min_milestones=3).passed is False


def test_at_risk_gamma_sums_waiting_funding_to_two_decimals():
    result = check_grant_milestones(
        [
            _milestone("m1", funded_gamma=100.0),
            _milestone("m2", funded_gamma=0.1, verified=False),
            _milestone("m3", funded_gamma=0.2, deliverables=()),
            _milestone("m4", funded_gamma=12.345, verified=False),
        ]
    )
    assert result.at_risk_gamma == 12.65
    assert result.passed is False


def test_missing_delivery_is_sorted():
    result = check_grant_milestones(
        [
            _milestone("m3", verified=False),
            _milestone("m1", deliverables=()),
            _milestone("m2"),
            _milestone("m0", verified=False),
        ]
    )
    assert result.missing_delivery == ["m0", "m1", "m3"]


def test_negative_funding_raises():
    with pytest.raises(ValueError, match="negative"):
        check_grant_milestones([_milestone("m1"), _milestone("m2", funded_gamma=-0.01)])


def test_duplicate_ids_raise():
    with pytest.raises(ValueError, match="duplicate"):
        check_grant_milestones([_milestone("m1"), _milestone("m1")])


def test_zero_funding_is_allowed():
    result = check_grant_milestones(
        [_milestone("m1", funded_gamma=0.0), _milestone("m2", funded_gamma=0, verified=False)]
    )
    assert result.at_risk_gamma == 0.0
    assert result.missing_delivery == ["m2"]
