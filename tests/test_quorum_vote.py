from decimal import Decimal

import pytest

from subnet_contracts.quorum_vote import tally_stake_votes


def test_basic_pass():
    res = tally_stake_votes(
        [("a", "yes", 70), ("b", "no", 10), ("c", "abstain", 20)],
        total_stake=100,
    )
    assert res["yes"] == Decimal(70)
    assert res["no"] == Decimal(10)
    assert res["abstain"] == Decimal(20)
    assert res["participating"] == Decimal(100)
    assert res["turnout"] == Decimal(1)
    assert res["approval"] == Decimal(70) / Decimal(80)
    assert res["quorum_met"] is True
    assert res["passed"] is True
    assert res["voters"] == 3


def test_quorum_not_met_fails():
    res = tally_stake_votes([("a", "yes", 40)], total_stake=100)
    assert res["quorum_met"] is False
    assert res["passed"] is False


def test_quorum_exactly_met():
    res = tally_stake_votes([("a", "yes", 50)], total_stake=100)
    assert res["turnout"] == Decimal("0.5")
    assert res["quorum_met"] is True
    assert res["passed"] is True


def test_below_pass_threshold_fails():
    res = tally_stake_votes(
        [("a", "yes", 60), ("b", "no", 40)], total_stake=100
    )
    assert res["approval"] == Decimal("0.6")
    assert res["passed"] is False


def test_pass_threshold_exact():
    res = tally_stake_votes(
        [("a", "yes", 667), ("b", "no", 333)], total_stake=1000
    )
    assert res["approval"] == Decimal("0.667")
    assert res["passed"] is True


def test_only_abstain_does_not_pass():
    res = tally_stake_votes([("a", "abstain", 90)], total_stake=100)
    assert res["quorum_met"] is True
    assert res["approval"] == Decimal(0)
    assert res["passed"] is False


def test_no_votes():
    res = tally_stake_votes([], total_stake=100)
    assert res["voters"] == 0
    assert res["turnout"] == Decimal(0)
    assert res["quorum_met"] is False
    assert res["passed"] is False


def test_duplicate_voter_rejected():
    with pytest.raises(ValueError, match="duplicate voter"):
        tally_stake_votes(
            [("a", "yes", 10), ("a", "no", 10)], total_stake=100
        )


def test_invalid_choice_rejected():
    with pytest.raises(ValueError, match="invalid choice"):
        tally_stake_votes([("a", "maybe", 10)], total_stake=100)


def test_negative_stake_rejected():
    with pytest.raises(ValueError, match="non-negative"):
        tally_stake_votes([("a", "yes", -1)], total_stake=100)


def test_participating_exceeds_total_rejected():
    with pytest.raises(ValueError, match="exceeds"):
        tally_stake_votes([("a", "yes", 101)], total_stake=100)


def test_non_positive_total_rejected():
    with pytest.raises(ValueError, match="positive"):
        tally_stake_votes([], total_stake=0)


def test_bool_stake_rejected():
    with pytest.raises(TypeError):
        tally_stake_votes([("a", "yes", True)], total_stake=100)


def test_non_finite_rejected():
    with pytest.raises(ValueError, match="finite"):
        tally_stake_votes([("a", "yes", Decimal("NaN"))], total_stake=100)


def test_malformed_triple_rejected():
    with pytest.raises(ValueError, match="triple"):
        tally_stake_votes([("a", "yes")], total_stake=100)


def test_custom_fractions():
    res = tally_stake_votes(
        [("a", "yes", 30), ("b", "no", 20)],
        total_stake=100,
        quorum_fraction=Decimal("0.25"),
        pass_fraction=Decimal("0.5"),
    )
    assert res["quorum_met"] is True
    assert res["passed"] is True


def test_fraction_out_of_range_rejected():
    with pytest.raises(ValueError):
        tally_stake_votes([], total_stake=100, quorum_fraction=Decimal("1.5"))


def test_float_stake_is_exact_decimal():
    res = tally_stake_votes([("a", "yes", 0.1), ("b", "yes", 0.2)], total_stake=1)
    assert res["yes"] == Decimal("0.3")


def test_deterministic_repeat():
    votes = [("x", "yes", 5), ("y", "no", 3), ("z", "abstain", 2)]
    assert tally_stake_votes(votes, total_stake=20) == tally_stake_votes(
        list(votes), total_stake=20
    )


def test_order_independent():
    a = [("a", "yes", 5), ("b", "no", 3), ("c", "abstain", 2)]
    b = list(reversed(a))
    assert tally_stake_votes(a, total_stake=20) == tally_stake_votes(b, total_stake=20)
