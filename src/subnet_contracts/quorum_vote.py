"""Deterministic stake-weighted governance vote tallying (stdlib only).

Votes are ``(voter, choice, stake)`` triples where ``choice`` is one of
``"yes"``, ``"no"`` or ``"abstain"``. Stakes are non-negative numbers; they are
converted to ``Decimal`` (via ``str`` for floats) so all arithmetic is exact.

Rules:
- turnout   = participating stake (yes + no + abstain) / total_stake
- quorum    = turnout >= quorum_fraction
- approval  = yes / (yes + no)            (abstentions do not count as decisive)
- passed    = quorum met AND yes+no > 0 AND approval >= pass_fraction

Duplicate voters are rejected with ``ValueError``.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Iterable, Mapping, Tuple, Union

__all__ = ["tally_stake_votes"]

_CHOICES = ("yes", "no", "abstain")
_DEFAULT_QUORUM = Decimal("0.5")
_DEFAULT_PASS = Decimal("0.667")

Number = Union[int, float, str, Decimal]


def _to_decimal(value: Number, name: str) -> Decimal:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, not bool")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, (int, str)):
        try:
            d = Decimal(value)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"{name} is not a valid number: {value!r}") from exc
    elif isinstance(value, float):
        d = Decimal(str(value))
    else:
        raise TypeError(f"{name} must be a number, got {type(value).__name__}")
    if not d.is_finite():
        raise ValueError(f"{name} must be finite")
    return d


def _fraction(value: Number, name: str) -> Decimal:
    d = _to_decimal(value, name)
    if d < 0 or d > 1:
        raise ValueError(f"{name} must be within [0, 1]")
    return d


def tally_stake_votes(
    votes: Iterable[Tuple[str, str, Number]],
    *,
    total_stake: Number,
    quorum_fraction: Number = _DEFAULT_QUORUM,
    pass_fraction: Number = _DEFAULT_PASS,
) -> dict:
    """Tally stake-weighted votes and return a deterministic result dict."""
    total = _to_decimal(total_stake, "total_stake")
    if total <= 0:
        raise ValueError("total_stake must be positive")
    quorum = _fraction(quorum_fraction, "quorum_fraction")
    passing = _fraction(pass_fraction, "pass_fraction")

    sums = {choice: Decimal(0) for choice in _CHOICES}
    seen = set()
    count = 0
    for entry in votes:
        try:
            voter, choice, stake = entry
        except (TypeError, ValueError) as exc:
            raise ValueError("each vote must be a (voter, choice, stake) triple") from exc
        if voter in seen:
            raise ValueError(f"duplicate voter: {voter!r}")
        seen.add(voter)
        if choice not in sums:
            raise ValueError(f"invalid choice for {voter!r}: {choice!r}")
        amount = _to_decimal(stake, f"stake for {voter!r}")
        if amount < 0:
            raise ValueError(f"stake for {voter!r} must be non-negative")
        sums[choice] += amount
        count += 1

    yes, no, abstain = sums["yes"], sums["no"], sums["abstain"]
    participating = yes + no + abstain
    if participating > total:
        raise ValueError("participating stake exceeds total_stake")

    turnout = participating / total
    decisive = yes + no
    approval = yes / decisive if decisive > 0 else Decimal(0)
    quorum_met = turnout >= quorum
    passed = quorum_met and decisive > 0 and approval >= passing

    return {
        "voters": count,
        "yes": yes,
        "no": no,
        "abstain": abstain,
        "participating": participating,
        "total_stake": total,
        "turnout": turnout,
        "approval": approval,
        "quorum_met": quorum_met,
        "passed": passed,
    }
