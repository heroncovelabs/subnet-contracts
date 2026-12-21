"""Idempotent SN76 Gamma credit top-up and settlement reconciliation.

The public entry point is :func:`reconcile_topups`.  It matches chain
transfer receipts (deposits observed on chain) against client account
balance deltas (credits already applied in the account ledger) and reports,
per transfer, whether the account was credited correctly.  For every
confirmed transfer that has not been credited yet it plans exactly one
top-up delta whose id is derived from the transfer hash, so applying the
plan and reconciling again yields a fully settled report instead of a
double credit.

Inputs
------
Receipts and deltas may be given as :class:`TransferReceipt` /
:class:`BalanceDelta` instances or as plain mappings with the same field
names.  Identifiers are stripped; transfer hashes are also lower-cased so
``"0xAB"`` and ``"0xab"`` refer to the same transfer.

* Replaying an identical receipt (same ``tx_hash``) or delta (same
  ``delta_id``) is a no-op, which makes reconciliation idempotent under
  at-least-once delivery.
* Two receipts sharing a ``tx_hash``, or two deltas sharing a
  ``delta_id``, with different contents raise :class:`ValueError`.
* Amounts must be positive integers (bools rejected); block numbers must
  be non-negative integers no greater than ``head_block``.

Wrong types raise :class:`TypeError` and invalid values raise
:class:`ValueError`; messages are prefixed with the offending field.

Statuses
--------
A receipt has ``confirmations = head_block - block_number + 1`` and is
confirmed when that reaches ``min_confirmations``.  Each transfer hash is
classified as exactly one of:

* ``"matched"``: confirmed, one delta, same account, expected amount.
* ``"missing_credit"``: confirmed with no delta; a top-up is planned.
* ``"pending"``: not yet confirmed and not credited.
* ``"premature_credit"``: credited before reaching confirmation.
* ``"duplicate_credit"``: more than one distinct delta for the transfer.
* ``"account_mismatch"``: the delta credits a different account.
* ``"amount_mismatch"``: the delta amount differs from the expected
  ``amount_rao * credits_per_rao``.
* ``"orphan_credit"``: deltas reference a transfer with no receipt.

The report is deterministic: entries are sorted by ``tx_hash``, planned
top-ups by ``tx_hash`` and account settlements by ``account_id``.  Only the
Python standard library is used and inputs are never mutated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Union

__all__ = [
    "AccountSettlement",
    "BalanceDelta",
    "ReconciliationEntry",
    "ReconciliationReport",
    "TransferReceipt",
    "TOPUP_DELTA_PREFIX",
    "reconcile_topups",
]

TOPUP_DELTA_PREFIX = "topup:"

_SETTLED_STATUSES = frozenset({"matched", "pending"})


@dataclass(frozen=True)
class TransferReceipt:
    """A chain transfer that deposits ``amount_rao`` for ``account_id``."""

    tx_hash: str
    account_id: str
    amount_rao: int
    block_number: int


@dataclass(frozen=True)
class BalanceDelta:
    """A credit applied to ``account_id`` for the transfer ``tx_hash``."""

    delta_id: str
    account_id: str
    amount_credits: int
    tx_hash: str


@dataclass(frozen=True)
class ReconciliationEntry:
    """The reconciliation outcome for one transfer hash."""

    tx_hash: str
    status: str
    account_id: str
    expected_credits: int
    credited: int
    delta_ids: tuple[str, ...]
    confirmations: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "tx_hash": self.tx_hash,
            "status": self.status,
            "account_id": self.account_id,
            "expected_credits": self.expected_credits,
            "credited": self.credited,
            "delta_ids": list(self.delta_ids),
            "confirmations": self.confirmations,
        }


@dataclass(frozen=True)
class AccountSettlement:
    """Per-account totals over confirmed receipts and applied deltas."""

    account_id: str
    received_rao: int
    expected_credits: int
    credited: int

    @property
    def outstanding_credits(self) -> int:
        """Credits still owed (negative when the account is over-credited)."""

        return self.expected_credits - self.credited

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "received_rao": self.received_rao,
            "expected_credits": self.expected_credits,
            "credited": self.credited,
            "outstanding_credits": self.outstanding_credits,
        }


@dataclass(frozen=True)
class ReconciliationReport:
    """Deterministic result of :func:`reconcile_topups`."""

    entries: tuple[ReconciliationEntry, ...]
    topups: tuple[BalanceDelta, ...]
    accounts: tuple[AccountSettlement, ...]

    @property
    def is_settled(self) -> bool:
        """True when every transfer is matched or still pending."""

        return all(entry.status in _SETTLED_STATUSES for entry in self.entries)

    def to_dict(self) -> dict[str, Any]:
        return {
            "settled": self.is_settled,
            "entries": [entry.to_dict() for entry in self.entries],
            "topups": [asdict(delta) for delta in self.topups],
            "accounts": [account.to_dict() for account in self.accounts],
        }


ReceiptLike = Union[TransferReceipt, Mapping[str, Any]]
DeltaLike = Union[BalanceDelta, Mapping[str, Any]]


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{field}: must not be empty")
    if any(char.isspace() for char in text):
        raise ValueError(f"{field}: must not contain whitespace")
    return text


def _tx_hash(value: Any, field: str) -> str:
    return _identifier(value, field).lower()


def _integer(value: Any, field: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < minimum:
        raise ValueError(f"{field}: must be >= {minimum}")
    return value


def _field(record: Any, name: str, label: str) -> Any:
    if isinstance(record, Mapping):
        if name not in record:
            raise ValueError(f"{label}.{name}: is required")
        return record[name]
    return getattr(record, name)


def _parse_receipt(record: Any, index: int) -> TransferReceipt:
    label = f"receipts[{index}]"
    if not isinstance(record, (TransferReceipt, Mapping)):
        raise TypeError(f"{label}: must be a TransferReceipt or mapping")
    return TransferReceipt(
        tx_hash=_tx_hash(_field(record, "tx_hash", label), f"{label}.tx_hash"),
        account_id=_identifier(
            _field(record, "account_id", label), f"{label}.account_id"
        ),
        amount_rao=_integer(
            _field(record, "amount_rao", label), f"{label}.amount_rao", minimum=1
        ),
        block_number=_integer(
            _field(record, "block_number", label),
            f"{label}.block_number",
            minimum=0,
        ),
    )


def _parse_delta(record: Any, index: int) -> BalanceDelta:
    label = f"deltas[{index}]"
    if not isinstance(record, (BalanceDelta, Mapping)):
        raise TypeError(f"{label}: must be a BalanceDelta or mapping")
    return BalanceDelta(
        delta_id=_identifier(_field(record, "delta_id", label), f"{label}.delta_id"),
        account_id=_identifier(
            _field(record, "account_id", label), f"{label}.account_id"
        ),
        amount_credits=_integer(
            _field(record, "amount_credits", label),
            f"{label}.amount_credits",
            minimum=1,
        ),
        tx_hash=_tx_hash(_field(record, "tx_hash", label), f"{label}.tx_hash"),
    )


def _records(value: Any, field: str) -> list[Any]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise TypeError(f"{field}: must be an iterable of records")
    return list(value)


def _dedupe_receipts(raw: Any, head_block: int) -> dict[str, TransferReceipt]:
    receipts: dict[str, TransferReceipt] = {}
    for index, record in enumerate(_records(raw, "receipts")):
        receipt = _parse_receipt(record, index)
        if receipt.block_number > head_block:
            raise ValueError(
                f"receipts[{index}].block_number: must be <= head_block"
            )
        existing = receipts.get(receipt.tx_hash)
        if existing is not None and existing != receipt:
            raise ValueError(
                f"receipts[{index}]: conflicting replay of tx_hash "
                f"{receipt.tx_hash!r}"
            )
        receipts[receipt.tx_hash] = receipt
    return receipts


def _dedupe_deltas(raw: Any) -> dict[str, BalanceDelta]:
    deltas: dict[str, BalanceDelta] = {}
    for index, record in enumerate(_records(raw, "deltas")):
        delta = _parse_delta(record, index)
        existing = deltas.get(delta.delta_id)
        if existing is not None and existing != delta:
            raise ValueError(
                f"deltas[{index}]: conflicting replay of delta_id "
                f"{delta.delta_id!r}"
            )
        deltas[delta.delta_id] = delta
    return deltas


def _classify(
    receipt: TransferReceipt,
    deltas: list[BalanceDelta],
    expected: int,
    confirmed: bool,
) -> str:
    if not deltas:
        return "missing_credit" if confirmed else "pending"
    if not confirmed:
        return "premature_credit"
    if len(deltas) > 1:
        return "duplicate_credit"
    if deltas[0].account_id != receipt.account_id:
        return "account_mismatch"
    if deltas[0].amount_credits != expected:
        return "amount_mismatch"
    return "matched"


def reconcile_topups(
    receipts: Iterable[ReceiptLike],
    deltas: Iterable[DeltaLike],
    *,
    head_block: int,
    min_confirmations: int = 1,
    credits_per_rao: int = 1,
) -> ReconciliationReport:
    """Reconcile chain transfer receipts against account balance deltas.

    See the module docstring for input forms, replay rules, confirmation
    arithmetic and status semantics.  Planned top-ups use the delta id
    ``TOPUP_DELTA_PREFIX + tx_hash`` so re-planning the same transfer always
    produces the same id.
    """

    head_block = _integer(head_block, "head_block", minimum=0)
    min_confirmations = _integer(min_confirmations, "min_confirmations", minimum=1)
    credits_per_rao = _integer(credits_per_rao, "credits_per_rao", minimum=1)

    receipt_map = _dedupe_receipts(receipts, head_block)
    deltas_by_tx: dict[str, list[BalanceDelta]] = {}
    for delta in _dedupe_deltas(deltas).values():
        deltas_by_tx.setdefault(delta.tx_hash, []).append(delta)

    entries: list[ReconciliationEntry] = []
    topups: list[BalanceDelta] = []
    totals: dict[str, list[int]] = {}

    def account_totals(account_id: str) -> list[int]:
        return totals.setdefault(account_id, [0, 0, 0])

    for tx_hash in sorted(set(receipt_map) | set(deltas_by_tx)):
        matched = sorted(deltas_by_tx.get(tx_hash, []), key=lambda d: d.delta_id)
        credited = sum(delta.amount_credits for delta in matched)
        for delta in matched:
            account_totals(delta.account_id)[2] += delta.amount_credits

        receipt = receipt_map.get(tx_hash)
        if receipt is None:
            entries.append(
                ReconciliationEntry(
                    tx_hash=tx_hash,
                    status="orphan_credit",
                    account_id=matched[0].account_id,
                    expected_credits=0,
                    credited=credited,
                    delta_ids=tuple(delta.delta_id for delta in matched),
                    confirmations=0,
                )
            )
            continue

        confirmations = head_block - receipt.block_number + 1
        confirmed = confirmations >= min_confirmations
        expected = receipt.amount_rao * credits_per_rao
        status = _classify(receipt, matched, expected, confirmed)
        if confirmed:
            account = account_totals(receipt.account_id)
            account[0] += receipt.amount_rao
            account[1] += expected
        if status == "missing_credit":
            topups.append(
                BalanceDelta(
                    delta_id=TOPUP_DELTA_PREFIX + tx_hash,
                    account_id=receipt.account_id,
                    amount_credits=expected,
                    tx_hash=tx_hash,
                )
            )
        entries.append(
            ReconciliationEntry(
                tx_hash=tx_hash,
                status=status,
                account_id=receipt.account_id,
                expected_credits=expected,
                credited=credited,
                delta_ids=tuple(delta.delta_id for delta in matched),
                confirmations=confirmations,
            )
        )

    accounts = tuple(
        AccountSettlement(
            account_id=account_id,
            received_rao=received,
            expected_credits=expected,
            credited=credited,
        )
        for account_id, (received, expected, credited) in sorted(totals.items())
    )
    return ReconciliationReport(
        entries=tuple(entries), topups=tuple(topups), accounts=accounts
    )
