"""Client-side Graded receipt reconciler.

Matches submitted contract digests against settled receipts and flags
rejections that were not paid.  Pure standard library and deterministic.

Input shapes
------------
Submission: ``{"digest": "abc", "submitted_at": 1000}`` (``submitted_at`` is
optional integer epoch seconds).

Receipt: ``{"digest": "abc", "status": "accepted", "settled_usd": "1.25"}``
(``settled_usd`` optional; an int, Decimal or decimal string, never a float).

Digests and statuses are stripped and lower-cased.  A receipt whose status is
``"rejected"`` and whose settled amount is missing or zero is an *unpaid
rejection*.  A submission with no receipt is ``pending`` until the acceptance
window (default 86400 seconds) has passed relative to ``now``, then ``overdue``.

Command line: ``python -m subnet_contracts.client_receipt_reconcile_cli FILE
[--now N] [--window-s N]`` where FILE holds JSON with ``submissions`` and
``receipts`` lists.  Exit status is 1 when anything needs attention.

Reports are signed by The Ormas team.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "ACCEPTANCE_WINDOW_S",
    "REJECTED_STATUS",
    "reconcile_receipts",
    "render_report",
    "main",
]

ACCEPTANCE_WINDOW_S = 86400
REJECTED_STATUS = "rejected"


def _records(value: Any, label: str) -> list[Any]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Iterable
    ):
        raise TypeError(f"{label}: must be an iterable of mappings")
    return list(value)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip().lower()
    if not text:
        raise ValueError(f"{label}: must be non-empty")
    return text


def _int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return value


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    try:
        amount = Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation:
        raise ValueError(f"{label}: not a valid decimal string") from None
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must be >= 0")
    return amount.copy_abs()


def reconcile_receipts(
    submissions: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
    *,
    now: int | None = None,
    window_s: int = ACCEPTANCE_WINDOW_S,
) -> dict:
    """Reconcile *submissions* with *receipts*.

    Returns a dict with ``matched`` (digests with a receipt),
    ``pending`` / ``overdue`` (submissions without a receipt),
    ``orphan_receipts`` (receipts without a submission),
    ``unpaid_rejections`` (rejected, nothing settled), ``settled_total_usd``
    and ``needs_attention``.  All lists are sorted by digest.

    Raises ``TypeError`` or ``ValueError`` for invalid input, including
    duplicate digests on either side.
    """
    window = _int(window_s, "window_s")
    if now is not None:
        now = _int(now, "now")

    submitted: dict[str, int | None] = {}
    for index, item in enumerate(_records(submissions, "submissions")):
        label = f"submissions[{index}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        if "digest" not in item:
            raise ValueError(f"{label}: missing digest")
        digest = _text(item["digest"], f"{label}.digest")
        if digest in submitted:
            raise ValueError(f"{label}: duplicate digest {digest!r}")
        at = item.get("submitted_at")
        submitted[digest] = None if at is None else _int(at, f"{label}.submitted_at")

    received: dict[str, tuple[str, Decimal]] = {}
    for index, item in enumerate(_records(receipts, "receipts")):
        label = f"receipts[{index}]"
        if not isinstance(item, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        for key in ("digest", "status"):
            if key not in item:
                raise ValueError(f"{label}: missing {key}")
        digest = _text(item["digest"], f"{label}.digest")
        if digest in received:
            raise ValueError(f"{label}: duplicate digest {digest!r}")
        status = _text(item["status"], f"{label}.status")
        settled = item.get("settled_usd")
        amount = Decimal(0) if settled is None else _amount(
            settled, f"{label}.settled_usd"
        )
        received[digest] = (status, amount)

    matched = sorted(d for d in submitted if d in received)
    pending: list[str] = []
    overdue: list[str] = []
    for digest in sorted(d for d in submitted if d not in received):
        at = submitted[digest]
        if now is not None and at is not None and now - at > window:
            overdue.append(digest)
        else:
            pending.append(digest)
    orphans = sorted(d for d in received if d not in submitted)
    unpaid = sorted(
        d
        for d, (status, amount) in received.items()
        if status == REJECTED_STATUS and amount == 0
    )
    total = sum((amount for _, amount in received.values()), Decimal(0))

    return {
        "matched": matched,
        "pending": pending,
        "overdue": overdue,
        "orphan_receipts": orphans,
        "unpaid_rejections": unpaid,
        "settled_total_usd": total,
        "needs_attention": bool(overdue or orphans or unpaid),
    }


def render_report(result: Mapping[str, Any]) -> str:
    """Render a reconcile result as deterministic Markdown."""
    lines = ["# Graded receipt reconciliation", ""]
    for title, key in (
        ("Matched", "matched"),
        ("Pending", "pending"),
        ("Overdue", "overdue"),
        ("Orphan receipts", "orphan_receipts"),
        ("Unpaid rejections", "unpaid_rejections"),
    ):
        lines.append(f"- {title}: {len(result[key])}")
        for digest in result[key]:
            lines.append(f"  - {digest}")
    lines.append(f"- Settled total (USD): {result['settled_total_usd']}")
    lines.extend(["", "The Ormas team", ""])
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile Graded submissions against settled receipts."
    )
    parser.add_argument("path", help="JSON file with submissions and receipts")
    parser.add_argument("--now", type=int, default=None)
    parser.add_argument("--window-s", type=int, default=ACCEPTANCE_WINDOW_S)
    args = parser.parse_args(argv)
    try:
        with open(args.path, encoding="utf-8") as handle:
            data = json.load(handle, parse_float=Decimal)
        if not isinstance(data, Mapping):
            raise TypeError("input: must be a JSON object")
        result = reconcile_receipts(
            data.get("submissions", []),
            data.get("receipts", []),
            now=args.now,
            window_s=args.window_s,
        )
    except (OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(render_report(result))
    return 1 if result["needs_attention"] else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
