"""Deterministic linkage validation for spend approvals, contracts and receipts.

The public entry point is :func:`validate_approval_receipt_links`.  It checks
that every human spend-approval grant, every prepared Graded contract and
every final settled receipt form a consistent chain::

    grant_id  -->  contract_digest  -->  receipt_id

Record shapes
-------------
Each record is a mapping.  Extra keys are ignored and never copied into the
result.

* Approval: ``{"grant_id": str, "contract_digest": str}`` -- the digest of
  the prepared Graded contract a human approved spend for.
* Prepared contract: ``{"contract_digest": str, "grant_id": str}`` -- the
  grant the prepared contract claims to be authorised by.
* Receipt: ``{"receipt_id": str, "contract_digest": str, "grant_id": str,
  "status": str}`` -- ``status`` is compared case-insensitively after
  stripping whitespace and must be ``"settled"`` for a final receipt.

Identifiers (``grant_id`` and ``receipt_id``) are 1-128 characters from
``[A-Za-z0-9._:-]`` starting with a letter or digit.  ``contract_digest`` is
a lowercase 64-character hex SHA-256 digest.  Malformed records raise
:class:`TypeError` (wrong type) or :class:`ValueError` (bad value); error
messages name the offending field, e.g. ``receipts[2].receipt_id``.

Linkage rules
-------------
Well-formed records that do not link up are reported as issues, never
raised.  Issue codes:

* ``duplicate_grant_id`` / ``duplicate_contract_digest`` /
  ``duplicate_receipt_id`` -- a key repeats; only the first record is linked.
* ``digest_mismatch`` -- an approval names a digest whose prepared contract
  claims a different grant.
* ``contract_without_grant`` -- a prepared contract's grant has no approval.
* ``contract_not_approved`` -- a prepared contract's grant approved a
  different digest.
* ``receipt_without_contract`` -- a receipt names an unknown digest.
* ``receipt_grant_mismatch`` -- a receipt's grant differs from its contract's.
* ``receipt_not_settled`` -- a receipt's status is not ``"settled"``.
* ``contract_settled_twice`` -- more than one settled receipt for a digest.

Each approval yields one link whose ``state`` is ``"settled"`` (approved,
prepared and settled), ``"prepared"`` (approved and prepared, not yet
settled) or ``"unprepared"`` (approved only, or the contract claims another
grant).  A settled link carries the smallest settled ``receipt_id``.  Links
are sorted by ``grant_id`` and issues by ``(code, subject, detail)``, so the
report depends only on the record contents, not on input order.  Inputs are
never mutated and only the Python standard library is used.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "LinkIssue",
    "LinkReport",
    "SETTLED_STATUS",
    "SpendLink",
    "validate_approval_receipt_links",
]

SETTLED_STATUS = "settled"

_IDENTIFIER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class SpendLink:
    """One approval and the contract and receipt it resolves to."""

    grant_id: str
    contract_digest: str
    receipt_id: str | None
    state: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "contract_digest": self.contract_digest,
            "receipt_id": self.receipt_id,
            "state": self.state,
        }


@dataclass(frozen=True)
class LinkIssue:
    """A linkage problem found between well-formed records."""

    code: str
    subject: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "subject": self.subject, "detail": self.detail}


@dataclass(frozen=True)
class LinkReport:
    """Result of :func:`validate_approval_receipt_links`."""

    links: tuple[SpendLink, ...]
    issues: tuple[LinkIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "links": [link.to_dict() for link in self.links],
            "issues": [issue.to_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class _Approval:
    grant_id: str
    contract_digest: str


@dataclass(frozen=True)
class _Contract:
    contract_digest: str
    grant_id: str


@dataclass(frozen=True)
class _Receipt:
    receipt_id: str
    contract_digest: str
    grant_id: str
    settled: bool


def _string_field(record: Mapping[str, Any], key: str, where: str) -> str:
    if key not in record:
        raise ValueError(f"{where}.{key}: is required")
    value = record[key]
    if not isinstance(value, str):
        raise TypeError(f"{where}.{key}: must be a string")
    return value


def _identifier(record: Mapping[str, Any], key: str, where: str) -> str:
    value = _string_field(record, key, where)
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(
            f"{where}.{key}: must be 1-128 characters of [A-Za-z0-9._:-] "
            "starting with a letter or digit"
        )
    return value


def _digest(record: Mapping[str, Any], where: str) -> str:
    value = _string_field(record, "contract_digest", where)
    if not _DIGEST_RE.fullmatch(value):
        raise ValueError(
            f"{where}.contract_digest: must be a lowercase 64-character hex digest"
        )
    return value


def _records(values: Iterable[Mapping[str, Any]], label: str) -> list[tuple[str, Mapping[str, Any]]]:
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise TypeError(f"{label}: must be an iterable of mappings")
    records = []
    for index, record in enumerate(values):
        where = f"{label}[{index}]"
        if not isinstance(record, Mapping):
            raise TypeError(f"{where}: must be a mapping")
        records.append((where, record))
    return records


def _parse_approvals(values: Iterable[Mapping[str, Any]]) -> list[_Approval]:
    return [
        _Approval(_identifier(record, "grant_id", where), _digest(record, where))
        for where, record in _records(values, "approvals")
    ]


def _parse_contracts(values: Iterable[Mapping[str, Any]]) -> list[_Contract]:
    return [
        _Contract(_digest(record, where), _identifier(record, "grant_id", where))
        for where, record in _records(values, "contracts")
    ]


def _parse_receipts(values: Iterable[Mapping[str, Any]]) -> list[_Receipt]:
    receipts = []
    for where, record in _records(values, "receipts"):
        receipt_id = _identifier(record, "receipt_id", where)
        digest = _digest(record, where)
        grant_id = _identifier(record, "grant_id", where)
        status = _string_field(record, "status", where).strip().lower()
        if not status:
            raise ValueError(f"{where}.status: must not be empty")
        receipts.append(_Receipt(receipt_id, digest, grant_id, status == SETTLED_STATUS))
    return receipts


def validate_approval_receipt_links(
    approvals: Iterable[Mapping[str, Any]],
    contracts: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
) -> LinkReport:
    """Validate the grant -> Graded contract -> settled receipt chain.

    See the module docstring for record shapes, issue codes and ordering.
    """

    parsed_approvals = _parse_approvals(approvals)
    parsed_contracts = _parse_contracts(contracts)
    parsed_receipts = _parse_receipts(receipts)
    issues: set[LinkIssue] = set()

    approvals_by_grant: dict[str, _Approval] = {}
    for approval in parsed_approvals:
        if approval.grant_id in approvals_by_grant:
            issues.add(LinkIssue("duplicate_grant_id", approval.grant_id, "grant approved more than once"))
            continue
        approvals_by_grant[approval.grant_id] = approval

    contracts_by_digest: dict[str, _Contract] = {}
    for contract in parsed_contracts:
        if contract.contract_digest in contracts_by_digest:
            issues.add(
                LinkIssue("duplicate_contract_digest", contract.contract_digest, "contract prepared more than once")
            )
            continue
        contracts_by_digest[contract.contract_digest] = contract

    settled_by_digest: dict[str, list[str]] = {}
    seen_receipts: set[str] = set()
    for receipt in parsed_receipts:
        subject = receipt.receipt_id
        if subject in seen_receipts:
            issues.add(LinkIssue("duplicate_receipt_id", subject, "receipt recorded more than once"))
            continue
        seen_receipts.add(subject)
        contract = contracts_by_digest.get(receipt.contract_digest)
        if contract is None:
            issues.add(
                LinkIssue("receipt_without_contract", subject, f"no prepared contract {receipt.contract_digest}")
            )
            continue
        if receipt.grant_id != contract.grant_id:
            issues.add(
                LinkIssue(
                    "receipt_grant_mismatch",
                    subject,
                    f"receipt grant {receipt.grant_id} != contract grant {contract.grant_id}",
                )
            )
            continue
        if not receipt.settled:
            issues.add(LinkIssue("receipt_not_settled", subject, "status is not settled"))
            continue
        settled_by_digest.setdefault(receipt.contract_digest, []).append(subject)

    for digest, receipt_ids in settled_by_digest.items():
        if len(receipt_ids) > 1:
            issues.add(
                LinkIssue("contract_settled_twice", digest, "settled by " + ", ".join(sorted(receipt_ids)))
            )

    for contract in contracts_by_digest.values():
        approval = approvals_by_grant.get(contract.grant_id)
        if approval is None:
            issues.add(
                LinkIssue("contract_without_grant", contract.contract_digest, f"no approval for {contract.grant_id}")
            )
        elif approval.contract_digest != contract.contract_digest:
            issues.add(
                LinkIssue(
                    "contract_not_approved",
                    contract.contract_digest,
                    f"grant {contract.grant_id} approved {approval.contract_digest}",
                )
            )

    links = []
    for grant_id in sorted(approvals_by_grant):
        digest = approvals_by_grant[grant_id].contract_digest
        contract = contracts_by_digest.get(digest)
        receipt_id = None
        if contract is None:
            state = "unprepared"
        elif contract.grant_id != grant_id:
            issues.add(
                LinkIssue("digest_mismatch", grant_id, f"contract {digest} claims grant {contract.grant_id}")
            )
            state = "unprepared"
        else:
            receipt_ids = sorted(settled_by_digest.get(digest, []))
            if receipt_ids:
                state = "settled"
                receipt_id = receipt_ids[0]
            else:
                state = "prepared"
        links.append(SpendLink(grant_id, digest, receipt_id, state))

    ordered = tuple(sorted(issues, key=lambda issue: (issue.code, issue.subject, issue.detail)))
    return LinkReport(tuple(links), ordered)
