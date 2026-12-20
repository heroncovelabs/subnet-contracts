"""Deterministic completeness audit of sole-source award justifications.

The public entry point is :func:`checkSoleSourceJustifications`.  A sole-source
award skips competition, so the record is expected to explain why, cite a
recognised basis, show that the market was checked, and carry an independent
approval given before the award.  This module reports every rule a record
fails; it makes no judgement about whether the stated reasons are true.

Awards
------
Each award is a mapping with:

* ``id`` -- required non-empty string or int, unique across the input;
* ``vendor`` -- required non-empty vendor name;
* ``award_date`` -- required :class:`~datetime.date`,
  :class:`~datetime.datetime` or ISO ``YYYY-MM-DD`` string;
* ``justification`` -- narrative explaining why competition was not possible;
* ``basis`` -- the sole-source basis, one of :data:`RECOGNIZED_BASES`
  (matched case-insensitively, with spaces and hyphens read as underscores);
* ``market_research`` -- description of the market research performed (not
  required when the basis is ``emergency``);
* ``requested_by`` -- who requested the award;
* ``approved_by`` -- who approved the justification;
* ``approval_date`` -- date of approval, in the same forms as ``award_date``.

Text fields that are absent, ``None`` or blank count as missing.  Malformed
input (wrong types, unparsable dates, duplicate ids) raises instead of
producing findings.

Rules
-----
* ``MISSING_JUSTIFICATION`` -- no justification narrative;
* ``MISSING_BASIS`` -- no basis given;
* ``UNRECOGNIZED_BASIS`` -- basis is not in :data:`RECOGNIZED_BASES`;
* ``MISSING_MARKET_RESEARCH`` -- no market research for a non-emergency basis;
* ``MISSING_APPROVAL`` -- no approver;
* ``SELF_APPROVED`` -- approver is the requester (names compared
  case-insensitively with whitespace collapsed);
* ``MISSING_APPROVAL_DATE`` -- an approver is named without a date;
* ``APPROVAL_AFTER_AWARD`` -- approval is dated after the award.

Findings are returned sorted by award id and then rule code.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Mapping

__all__ = ["JustificationFinding", "RECOGNIZED_BASES", "checkSoleSourceJustifications"]

RECOGNIZED_BASES = frozenset(
    {
        "compatibility",
        "emergency",
        "follow_on",
        "intellectual_property",
        "single_manufacturer",
        "unique_capability",
    }
)


@dataclass(frozen=True)
class JustificationFinding:
    """One completeness rule that a sole-source award record fails."""

    award_id: str
    vendor: str
    code: str
    message: str


def _parse_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} must be an ISO date: {value!r}") from None
    raise TypeError(f"{field} must be a date or ISO string, got {type(value).__name__}")


def _text(award: Mapping[str, Any], key: str, prefix: str) -> str | None:
    value = award.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{prefix}.{key} must be a string, got {type(value).__name__}")
    value = " ".join(value.split())
    return value or None


def _normalize_basis(basis: str) -> str:
    return basis.casefold().replace("-", " ").replace(" ", "_")


def _check_award(index: int, award: Any) -> tuple[str, list[JustificationFinding]]:
    prefix = f"awards[{index}]"
    if not isinstance(award, Mapping):
        raise TypeError(f"{prefix} must be a mapping")

    award_id = award.get("id")
    if isinstance(award_id, bool) or not isinstance(award_id, (str, int)):
        raise TypeError(f"{prefix}.id must be a string or int")
    award_id = str(award_id).strip()
    if not award_id:
        raise ValueError(f"{prefix}.id must not be empty")
    vendor = _text(award, "vendor", prefix)
    if vendor is None:
        raise ValueError(f"{prefix}.vendor must be a non-empty string")
    if award.get("award_date") is None:
        raise ValueError(f"{prefix} must include 'award_date'")
    award_date = _parse_date(award["award_date"], f"{prefix}.award_date")

    justification = _text(award, "justification", prefix)
    basis = _text(award, "basis", prefix)
    market_research = _text(award, "market_research", prefix)
    requested_by = _text(award, "requested_by", prefix)
    approved_by = _text(award, "approved_by", prefix)
    approval_date = None
    if award.get("approval_date") is not None:
        approval_date = _parse_date(award["approval_date"], f"{prefix}.approval_date")

    problems: list[tuple[str, str]] = []
    if justification is None:
        problems.append(("MISSING_JUSTIFICATION", "no justification narrative"))
    basis_key = None if basis is None else _normalize_basis(basis)
    if basis_key is None:
        problems.append(("MISSING_BASIS", "no sole-source basis given"))
    elif basis_key not in RECOGNIZED_BASES:
        problems.append(("UNRECOGNIZED_BASIS", f"basis {basis!r} is not recognized"))
    if market_research is None and basis_key != "emergency":
        problems.append(("MISSING_MARKET_RESEARCH", "no market research documented"))
    if approved_by is None:
        problems.append(("MISSING_APPROVAL", "no approver named"))
    else:
        if requested_by is not None and approved_by.casefold() == requested_by.casefold():
            problems.append(("SELF_APPROVED", f"approved by the requester {approved_by!r}"))
        if approval_date is None:
            problems.append(("MISSING_APPROVAL_DATE", "approver named without a date"))
    if approval_date is not None and approval_date > award_date:
        days = (approval_date - award_date).days
        message = f"approved {approval_date.isoformat()}, {days} day(s) after award"
        problems.append(("APPROVAL_AFTER_AWARD", message))

    findings = [JustificationFinding(award_id, vendor, code, msg) for code, msg in problems]
    return award_id, findings


def checkSoleSourceJustifications(
    awards: Iterable[Mapping[str, Any]],
) -> list[JustificationFinding]:
    """Audit sole-source award records and return every failed rule."""
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")

    findings: list[JustificationFinding] = []
    seen: set[str] = set()
    for index, award in enumerate(awards):
        award_id, award_findings = _check_award(index, award)
        if award_id in seen:
            raise ValueError(f"duplicate award id: {award_id!r}")
        seen.add(award_id)
        findings.extend(award_findings)
    return sorted(findings, key=lambda finding: (finding.award_id, finding.code))
