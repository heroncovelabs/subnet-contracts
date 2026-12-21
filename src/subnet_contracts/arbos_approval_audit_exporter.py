"""Arbos spend-approval audit log exporter (stdlib only, deterministic).

Correlates, per task, the quote digest, the approved spend limit and the final
settled outcome, and flags inconsistencies. Amounts are non-negative integers
in the smallest currency unit. Output ordering is by ``task_id``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = "arbos-approval-audit/1"

STATUS_SETTLED = "settled"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
SETTLEMENT_STATUSES = (STATUS_SETTLED, STATUS_FAILED, STATUS_CANCELLED)

FINDING_MISSING_QUOTE = "missing_quote"
FINDING_MISSING_APPROVAL = "missing_approval"
FINDING_MISSING_SETTLEMENT = "missing_settlement"
FINDING_APPROVAL_DIGEST_MISMATCH = "approval_digest_mismatch"
FINDING_SETTLEMENT_DIGEST_MISMATCH = "settlement_digest_mismatch"
FINDING_QUOTE_OVER_LIMIT = "quote_over_limit"
FINDING_SETTLED_OVER_LIMIT = "settled_over_limit"
FINDING_SETTLED_OVER_QUOTE = "settled_over_quote"
FINDING_NONZERO_UNSETTLED = "nonzero_amount_on_unsettled"

CSV_COLUMNS = (
    "task_id",
    "quote_digest",
    "quoted_amount",
    "approved_limit",
    "settled_amount",
    "status",
    "outcome",
    "findings",
)

OUTCOME_CLEAN = "clean"
OUTCOME_FLAGGED = "flagged"


class AuditExportError(ValueError):
    """Raised for malformed or duplicate input records."""


def _dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _check_id(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value:
        raise AuditExportError(f"{name} must be a non-empty string")


def _check_amount(value: Any, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AuditExportError(f"{name} must be a non-negative integer")


def _check_digest(value: Any, name: str) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(c not in "0123456789abcdef" for c in value)
    ):
        raise AuditExportError(f"{name} must be 64 lowercase hex characters")


def compute_quote_digest(task_id: str, quoted_amount: int, terms: str = "") -> str:
    """Return the SHA-256 hex digest binding a task id, amount and terms."""
    _check_id(task_id, "task_id")
    _check_amount(quoted_amount, "quoted_amount")
    if not isinstance(terms, str):
        raise AuditExportError("terms must be a string")
    payload = _dumps({"task_id": task_id, "quoted_amount": quoted_amount, "terms": terms})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _index(
    records: Iterable[Mapping[str, Any]], label: str, amount_key: str
) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    for rec in records:
        if not isinstance(rec, Mapping):
            raise AuditExportError(f"{label} record must be a mapping")
        task_id = rec.get("task_id")
        _check_id(task_id, f"{label}.task_id")
        _check_digest(rec.get("quote_digest"), f"{label}.quote_digest")
        _check_amount(rec.get(amount_key), f"{label}.{amount_key}")
        if task_id in out:
            raise AuditExportError(f"duplicate {label} for task {task_id!r}")
        out[task_id] = rec
    return out


def correlate(
    quotes: Iterable[Mapping[str, Any]],
    approvals: Iterable[Mapping[str, Any]],
    settlements: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Correlate quotes, approvals and settlements into sorted audit rows.

    quotes:      ``task_id``, ``quote_digest``, ``quoted_amount``
    approvals:   ``task_id``, ``quote_digest``, ``approved_limit``
    settlements: ``task_id``, ``quote_digest``, ``settled_amount``, ``status``
    """
    q = _index(quotes, "quote", "quoted_amount")
    a = _index(approvals, "approval", "approved_limit")
    s = _index(settlements, "settlement", "settled_amount")
    for task_id, rec in s.items():
        if rec.get("status") not in SETTLEMENT_STATUSES:
            raise AuditExportError(
                f"settlement status for task {task_id!r} must be one of "
                f"{', '.join(SETTLEMENT_STATUSES)}"
            )

    rows: list[dict[str, Any]] = []
    for task_id in sorted(set(q) | set(a) | set(s)):
        quote, appr, settle = q.get(task_id), a.get(task_id), s.get(task_id)
        findings: list[str] = []
        if quote is None:
            findings.append(FINDING_MISSING_QUOTE)
        if appr is None:
            findings.append(FINDING_MISSING_APPROVAL)
        if settle is None:
            findings.append(FINDING_MISSING_SETTLEMENT)

        digest = (quote or appr or settle)["quote_digest"]
        if quote and appr and appr["quote_digest"] != digest:
            findings.append(FINDING_APPROVAL_DIGEST_MISMATCH)
        if quote and settle and settle["quote_digest"] != digest:
            findings.append(FINDING_SETTLEMENT_DIGEST_MISMATCH)

        quoted = quote["quoted_amount"] if quote else None
        limit = appr["approved_limit"] if appr else None
        settled = settle["settled_amount"] if settle else None
        status = settle["status"] if settle else None

        if quoted is not None and limit is not None and quoted > limit:
            findings.append(FINDING_QUOTE_OVER_LIMIT)
        if settled is not None and limit is not None and settled > limit:
            findings.append(FINDING_SETTLED_OVER_LIMIT)
        if settled is not None and quoted is not None and settled > quoted:
            findings.append(FINDING_SETTLED_OVER_QUOTE)
        if status in (STATUS_FAILED, STATUS_CANCELLED) and settled:
            findings.append(FINDING_NONZERO_UNSETTLED)

        rows.append(
            {
                "task_id": task_id,
                "quote_digest": digest,
                "quoted_amount": quoted,
                "approved_limit": limit,
                "settled_amount": settled,
                "status": status,
                "outcome": OUTCOME_FLAGGED if findings else OUTCOME_CLEAN,
                "findings": findings,
            }
        )
    return rows


def build_audit_report(
    quotes: Iterable[Mapping[str, Any]],
    approvals: Iterable[Mapping[str, Any]],
    settlements: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build the report dict with summary counts and a content digest."""
    rows = correlate(quotes, approvals, settlements)
    flagged = sum(1 for r in rows if r["outcome"] == OUTCOME_FLAGGED)
    counts: dict[str, int] = {}
    for r in rows:
        for f in r["findings"]:
            counts[f] = counts.get(f, 0) + 1
    body: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "rows": rows,
        "summary": {
            "total": len(rows),
            "clean": len(rows) - flagged,
            "flagged": flagged,
            "findings": dict(sorted(counts.items())),
        },
    }
    body["report_digest"] = hashlib.sha256(_dumps(body).encode("utf-8")).hexdigest()
    return body


def export_json(report: Mapping[str, Any]) -> str:
    """Canonical JSON export (sorted keys, compact, trailing newline)."""
    return _dumps(report) + "\n"


def export_csv(report: Mapping[str, Any]) -> str:
    """CSV export with fixed columns; findings joined by ``;``."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in report["rows"]:
        cells = []
        for col in CSV_COLUMNS:
            if col == "findings":
                cells.append(";".join(row[col]))
            elif row[col] is None:
                cells.append("")
            else:
                cells.append(row[col])
        writer.writerow(cells)
    return buf.getvalue()
