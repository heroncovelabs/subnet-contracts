"""Deterministic audit of public meeting notice lead times, in whole days.

The public entry point is :func:`auditPublicMeetingNoticeLeadTime`.  It
compares, for each public meeting notice, the number of calendar days between
the date the notice was published and the date of the meeting against a
required lead-time policy, and emits a stable, sorted list of
:class:`NoticeLeadTimeFinding` values.  Notices that comply produce no
finding.  Only the recorded dates are measured; no judgement about the body or
its members is made.

Notice
------
A notice is a mapping with these keys:

``notice_id`` (required, non-empty string)
    Stable identifier of the notice.  Must be unique within a batch.
``published_on`` (required)
    Date the notice was published (a :class:`datetime.date` or
    ``YYYY-MM-DD`` string).
``meeting_date`` (required)
    Date of the meeting (same formats as ``published_on``).
``meeting_type`` (optional, string)
    Kind of meeting, for example ``"regular"`` or ``"special"``; used to pick
    a per-type minimum from the policy.

Policy
------
The policy is a mapping with ``minimum_days`` (required non-negative integer)
and optional ``meeting_type_minimums`` (a mapping from meeting type to a
non-negative integer that overrides ``minimum_days`` for that type).  A
malformed policy raises ``TypeError``/``ValueError``; problems in individual
notices become findings instead, so one bad notice never hides the rest.

Findings
--------
The lead time is ``meeting_date - published_on`` in days.  A notice whose lead
time is at least the required number of days complies.  Otherwise the codes
are:

* ``"published_after_meeting"`` -- the notice was published after the meeting;
* ``"insufficient_lead_time"`` -- published on or before the meeting date, but
  with fewer days than required;
* ``"missing_field"`` / ``"invalid_field"`` -- a required value is absent or
  unusable;
* ``"duplicate_notice_id"`` -- a batch-level finding (``notice_id=None``) for
  an identifier that appears more than once.

Findings are sorted by ``(notice_id or "", code, field, message)``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

__all__ = [
    "FINDING_MISSING_FIELD",
    "FINDING_INVALID_FIELD",
    "FINDING_INSUFFICIENT_LEAD_TIME",
    "FINDING_PUBLISHED_AFTER_MEETING",
    "FINDING_DUPLICATE_NOTICE_ID",
    "FINDING_CODES",
    "NoticeLeadTimeFinding",
    "auditPublicMeetingNoticeLeadTime",
]

FINDING_MISSING_FIELD = "missing_field"
FINDING_INVALID_FIELD = "invalid_field"
FINDING_INSUFFICIENT_LEAD_TIME = "insufficient_lead_time"
FINDING_PUBLISHED_AFTER_MEETING = "published_after_meeting"
FINDING_DUPLICATE_NOTICE_ID = "duplicate_notice_id"
FINDING_CODES = (
    FINDING_MISSING_FIELD,
    FINDING_INVALID_FIELD,
    FINDING_INSUFFICIENT_LEAD_TIME,
    FINDING_PUBLISHED_AFTER_MEETING,
    FINDING_DUPLICATE_NOTICE_ID,
)


@dataclass(frozen=True)
class NoticeLeadTimeFinding:
    """One deterministic observation about a notice or the batch.

    ``lead_days`` and ``required_days`` are set for lead-time findings and
    ``None`` otherwise; ``lead_days`` is negative when the notice was
    published after the meeting.
    """

    code: str
    field: str
    message: str
    notice_id: str | None = None
    lead_days: int | None = None
    required_days: int | None = None


def _parse_date(value: Any) -> date | None:
    """Return a date for a ``date`` or ``YYYY-MM-DD`` string, else ``None``."""
    if isinstance(value, datetime):
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            try:
                return date.fromisoformat(text)
            except ValueError:
                return None
    return None


def _absent(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _validate_days(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer number of days")
    if value < 0:
        raise ValueError(f"{label} must not be negative")
    return value


def _normalize_policy(policy: Any) -> tuple[int, dict[str, int]]:
    if not isinstance(policy, Mapping):
        raise TypeError("policy must be a mapping")
    if "minimum_days" not in policy:
        raise ValueError("policy is missing 'minimum_days'")
    default = _validate_days(policy["minimum_days"], "policy.minimum_days")
    overrides = policy.get("meeting_type_minimums") or {}
    if not isinstance(overrides, Mapping):
        raise TypeError("policy.meeting_type_minimums must be a mapping")
    by_type: dict[str, int] = {}
    for meeting_type, days in overrides.items():
        if not isinstance(meeting_type, str) or not meeting_type.strip():
            raise ValueError("policy.meeting_type_minimums keys must be non-empty strings")
        label = f"policy.meeting_type_minimums[{meeting_type!r}]"
        by_type[meeting_type.strip()] = _validate_days(days, label)
    return default, by_type


def _audit_notice(
    notice: Mapping[str, Any], default_days: int, by_type: Mapping[str, int]
) -> list[NoticeLeadTimeFinding]:
    findings: list[NoticeLeadTimeFinding] = []
    raw_id = notice.get("notice_id")
    notice_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None
    if _absent(raw_id):
        findings.append(
            NoticeLeadTimeFinding(FINDING_MISSING_FIELD, "notice_id", "notice_id is required")
        )
    elif notice_id is None:
        findings.append(
            NoticeLeadTimeFinding(
                FINDING_INVALID_FIELD, "notice_id", f"notice_id must be a string, got {raw_id!r}"
            )
        )

    dates: dict[str, date] = {}
    for field in ("published_on", "meeting_date"):
        value = notice.get(field)
        if _absent(value):
            findings.append(
                NoticeLeadTimeFinding(
                    FINDING_MISSING_FIELD, field, f"{field} is required", notice_id
                )
            )
            continue
        parsed = _parse_date(value)
        if parsed is None:
            findings.append(
                NoticeLeadTimeFinding(
                    FINDING_INVALID_FIELD,
                    field,
                    f"{field} must be a YYYY-MM-DD date, got {value!r}",
                    notice_id,
                )
            )
        else:
            dates[field] = parsed

    required_days = default_days
    meeting_type = notice.get("meeting_type")
    if not _absent(meeting_type):
        if isinstance(meeting_type, str):
            required_days = by_type.get(meeting_type.strip(), default_days)
        else:
            findings.append(
                NoticeLeadTimeFinding(
                    FINDING_INVALID_FIELD,
                    "meeting_type",
                    f"meeting_type must be a string, got {meeting_type!r}",
                    notice_id,
                )
            )

    if len(dates) == 2:
        published, meeting = dates["published_on"], dates["meeting_date"]
        lead_days = (meeting - published).days
        if lead_days < 0:
            findings.append(
                NoticeLeadTimeFinding(
                    FINDING_PUBLISHED_AFTER_MEETING,
                    "published_on",
                    f"notice published on {published.isoformat()}, {-lead_days} day(s) after "
                    f"the meeting on {meeting.isoformat()}; {required_days} day(s) required",
                    notice_id,
                    lead_days,
                    required_days,
                )
            )
        elif lead_days < required_days:
            findings.append(
                NoticeLeadTimeFinding(
                    FINDING_INSUFFICIENT_LEAD_TIME,
                    "published_on",
                    f"notice published on {published.isoformat()} gave {lead_days} day(s) "
                    f"before the meeting on {meeting.isoformat()}; "
                    f"{required_days} day(s) required",
                    notice_id,
                    lead_days,
                    required_days,
                )
            )
    return findings


def _sort_key(finding: NoticeLeadTimeFinding) -> tuple[str, str, str, str]:
    return (finding.notice_id or "", finding.code, finding.field, finding.message)


def auditPublicMeetingNoticeLeadTime(
    notices: Iterable[Mapping[str, Any]], policy: Mapping[str, Any]
) -> list[NoticeLeadTimeFinding]:
    """Audit ``notices`` against the lead-time ``policy``.

    Returns the findings sorted by ``(notice_id, code, field, message)``; an
    empty list means every notice complies.  The inputs are never mutated.
    """
    default_days, by_type = _normalize_policy(policy)
    if isinstance(notices, (str, bytes, Mapping)):
        raise TypeError("notices must be an iterable of mappings")

    findings: list[NoticeLeadTimeFinding] = []
    counts: dict[str, int] = {}
    for index, notice in enumerate(notices):
        if not isinstance(notice, Mapping):
            raise TypeError(f"notice {index} must be a mapping, got {type(notice).__name__}")
        raw_id = notice.get("notice_id")
        if isinstance(raw_id, str) and raw_id.strip():
            counts[raw_id.strip()] = counts.get(raw_id.strip(), 0) + 1
        findings.extend(_audit_notice(notice, default_days, by_type))

    for notice_id, count in sorted(counts.items()):
        if count > 1:
            findings.append(
                NoticeLeadTimeFinding(
                    FINDING_DUPLICATE_NOTICE_ID,
                    "notice_id",
                    f"notice_id {notice_id!r} appears {count} times; identifiers must be unique",
                )
            )

    findings.sort(key=_sort_key)
    return findings
