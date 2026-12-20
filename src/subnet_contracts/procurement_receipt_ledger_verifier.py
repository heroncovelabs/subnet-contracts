"""Verify a multi-milestone procurement acceptance-receipt ledger.

Each :class:`LedgerEntry` records one acceptance receipt for a milestone, the
Gamma amount it releases and the 64-character lowercase hex digest of the
receipt document.  :func:`verify_ledger` checks the ledger and returns a
:class:`LedgerResult`:

* ``duplicates`` lists every ``receipt_id`` that appears more than once,
  sorted and without repetition;
* ``total_gamma`` is the sum of all entry amounts rounded to 2 decimals
  (half-up, computed with :mod:`decimal` to avoid float drift);
* ``issues`` holds ``bad_digest:<receipt_id>`` for each malformed digest in
  ledger order, followed by ``total_mismatch:<milestone_id>`` for each
  milestone whose 2-decimal total differs from ``expected_totals``, sorted by
  milestone id.  A milestone missing from either side counts as a total of 0;
* ``ok`` is True only when ``duplicates`` and ``issues`` are both empty.

The module uses only the Python standard library and performs no I/O.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

__all__ = ["LedgerEntry", "LedgerResult", "verify_ledger"]

_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_CENT = Decimal("0.01")


@dataclass(frozen=True)
class LedgerEntry:
    milestone_id: str
    receipt_id: str
    gamma_amount: float
    digest: str


@dataclass(frozen=True)
class LedgerResult:
    ok: bool
    duplicates: tuple[str, ...]
    total_gamma: float
    issues: tuple[str, ...]


def _to_cents(amount: float | int | str | Decimal) -> Decimal:
    """Return ``amount`` as a Decimal rounded half-up to 2 decimals."""
    return Decimal(str(amount)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST_RE.fullmatch(value) is not None


def verify_ledger(
    entries: Iterable[LedgerEntry],
    expected_totals: Mapping[str, float] | None = None,
) -> LedgerResult:
    """Verify ``entries`` and optionally compare milestone totals.

    ``expected_totals`` maps milestone ids to their expected Gamma totals;
    both sides are rounded to 2 decimals before comparison.
    """
    entries = list(entries)

    counts = Counter(entry.receipt_id for entry in entries)
    duplicates = tuple(sorted(rid for rid, count in counts.items() if count > 1))

    issues = [
        f"bad_digest:{entry.receipt_id}"
        for entry in entries
        if not _is_digest(entry.digest)
    ]

    milestone_totals: dict[str, Decimal] = {}
    for entry in entries:
        amount = Decimal(str(entry.gamma_amount))
        milestone_totals[entry.milestone_id] = (
            milestone_totals.get(entry.milestone_id, Decimal(0)) + amount
        )

    if expected_totals is not None:
        for milestone_id in sorted(set(milestone_totals) | set(expected_totals)):
            actual = _to_cents(milestone_totals.get(milestone_id, 0))
            expected = _to_cents(expected_totals.get(milestone_id, 0))
            if actual != expected:
                issues.append(f"total_mismatch:{milestone_id}")

    total_gamma = float(_to_cents(sum(milestone_totals.values(), Decimal(0))))
    return LedgerResult(
        ok=not duplicates and not issues,
        duplicates=duplicates,
        total_gamma=total_gamma,
        issues=tuple(issues),
    )
