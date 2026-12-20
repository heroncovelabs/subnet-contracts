"""Audit public-records request response times against a statutory limit.

The public entry points are :class:`RecordsRequest` and
:func:`audit_records_response_times`.  A request records the date the
custodian received it (``received_iso``), the date the statutory response
period ends (``due_iso``) and, once the records have been produced, the date
the request was fulfilled (``fulfilled_iso``).  Every request is measured
against the supplied statutory limit in *calendar* days, counted from the
receipt date; the day of receipt is never counted.

Statuses
--------
``"met"``
    The request was fulfilled on or before the statutory due date.
``"late"``
    The request was fulfilled after the statutory due date (late-fulfilled).
``"open"``
    The request has no fulfilment date yet and no reference date shows it
    past due.
``"overdue"``
    The request has no fulfilment date yet and the reference date
    (``as_of_iso``) falls after its statutory due date.

Only recorded dates are measured; no judgement about the agency, the
requester or any individual is made.  All dates are ``YYYY-MM-DD`` strings
(:class:`datetime.date` values are accepted as input as well).  No wall-clock
time or network access is consulted: ``as_of_iso`` is supplied by the caller.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

__all__ = [
    "STATUSES",
    "STATUS_LATE",
    "STATUS_MET",
    "STATUS_OPEN",
    "STATUS_OVERDUE",
    "RecordsRequest",
    "audit_records_response_times",
    "render_summary",
]

STATUS_MET = "met"
STATUS_LATE = "late"
STATUS_OPEN = "open"
STATUS_OVERDUE = "overdue"
STATUSES = (STATUS_MET, STATUS_LATE, STATUS_OPEN, STATUS_OVERDUE)


@dataclass(frozen=True)
class RecordsRequest:
    """One public-records request and the response dates recorded for it.

    ``received_iso`` is the date the agency received the request and
    ``due_iso`` the statutory due date for its response; both are required.
    ``fulfilled_iso`` is the date the records were produced and is ``None``
    while the request is still pending.
    """

    request_id: str
    received_iso: str
    due_iso: str
    fulfilled_iso: str | None = None


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label}: must be a YYYY-MM-DD date string, got {value!r}")


def _validate_limit_days(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("limit_days must be an int")
    if value < 0:
        raise ValueError("limit_days must be zero or positive")
    return value


def _normalize_request(
    request: Any, *, index: int
) -> tuple[str, str, str, str | None]:
    if isinstance(request, RecordsRequest):
        request_id = request.request_id
        received_raw = request.received_iso
        due_raw = request.due_iso
        fulfilled_raw = request.fulfilled_iso
    elif isinstance(request, Mapping):
        for key in ("request_id", "received_iso", "due_iso"):
            if key not in request:
                raise ValueError(f"request {index} is missing required key {key!r}")
        request_id = request["request_id"]
        received_raw = request["received_iso"]
        due_raw = request["due_iso"]
        fulfilled_raw = request.get("fulfilled_iso")
    else:
        raise TypeError(
            f"request {index} must be a RecordsRequest or mapping, "
            f"got {type(request).__name__}"
        )

    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError(f"request {index} request_id: must be a non-empty string")
    label = f"request {index} ({request_id!r})"
    received = _parse_date(received_raw, f"{label} received_iso")
    due = _parse_date(due_raw, f"{label} due_iso")
    if due < received:
        raise ValueError(f"{label}: due_iso must not be before received_iso")
    fulfilled = None
    if fulfilled_raw is not None:
        fulfilled = _parse_date(fulfilled_raw, f"{label} fulfilled_iso")
        if fulfilled < received:
            raise ValueError(f"{label}: fulfilled_iso must not be before received_iso")
    return (
        request_id,
        received.isoformat(),
        due.isoformat(),
        None if fulfilled is None else fulfilled.isoformat(),
    )


def _audit_one(
    request: Any,
    *,
    index: int,
    limit_days: int,
    as_of: date | None,
) -> dict[str, Any]:
    request_id, received_iso, due_iso, fulfilled_iso = _normalize_request(request, index=index)
    received = date.fromisoformat(received_iso)
    due = date.fromisoformat(due_iso)

    statutory_due = received + timedelta(days=limit_days)
    within_limit = due <= statutory_due

    fulfilled = None if fulfilled_iso is None else date.fromisoformat(fulfilled_iso)
    if fulfilled is not None:
        elapsed = (fulfilled - received).days
        if fulfilled <= due:
            status = STATUS_MET
            days_past_due = 0
        else:
            status = STATUS_LATE
            days_past_due = (fulfilled - due).days
    else:
        elapsed = None if as_of is None else (as_of - received).days
        if as_of is not None and as_of > due:
            status = STATUS_OVERDUE
            days_past_due = (as_of - due).days
        else:
            status = STATUS_OPEN
            days_past_due = 0

    return {
        "request_id": request_id,
        "received_iso": received_iso,
        "due_iso": due_iso,
        "statutory_due_iso": statutory_due.isoformat(),
        "fulfilled_iso": fulfilled_iso,
        "elapsed_days": elapsed,
        "days_past_due": days_past_due,
        "within_statutory_limit": within_limit,
        "late_fulfilled": status == STATUS_LATE,
        "overdue": status == STATUS_OVERDUE,
        "status": status,
    }


def _format_percent(fraction: float) -> str:
    """Format a 0..1 fraction as a percentage with one decimal place."""
    tenths = round(1000 * fraction)
    return f"{tenths // 10}.{tenths % 10}%"


def render_summary(audit: Mapping[str, Any]) -> str:
    """Render an audit result as a deterministic plain-text summary.

    The summary is a fixed set of lines: a header line, the statutory limit,
    one line of counts per status, the overdue and late-fulfilled counts, the
    share of evaluated requests that met the limit and one line per flagged
    request (``late`` or ``overdue``) in input order.  When ``audit`` is the
    result dictionary of :func:`audit_records_response_times` the summary
    equals its ``summary`` field.
    """
    limit_days = audit["limit_days"]
    counts = audit["counts"]
    results = audit["results"]
    total = audit["total"]

    lines = [
        "Public records response time audit",
        f"Statutory limit: {limit_days} days",
        "Requests reviewed: {}".format(total),
    ]
    for status in STATUSES:
        lines.append(f"{status.capitalize()}: {counts[status]}")
    lines.append(f"Within statutory limit: {audit['within_limit_count']}")
    lines.append(f"Overdue: {audit['overdue_count']}")
    lines.append(f"Late-fulfilled: {audit['late_fulfilled_count']}")
    rate = audit["within_limit_rate"]
    lines.append("Within-limit rate: " + ("n/a" if rate is None else _format_percent(rate)))
    flagged = [result for result in results if result["status"] in (STATUS_LATE, STATUS_OVERDUE)]
    if flagged:
        lines.append("Flagged requests:")
        for result in flagged:
            if result["status"] == STATUS_LATE:
                lines.append(
                    f"- {result['request_id']}: late-fulfilled on {result['fulfilled_iso']} "
                    f"(due {result['due_iso']}, {result['days_past_due']} day(s) past due)"
                )
            else:
                lines.append(
                    f"- {result['request_id']}: overdue as of {audit['as_of_iso']} "
                    f"(due {result['due_iso']}, {result['days_past_due']} day(s) past due)"
                )
    else:
        lines.append("Flagged requests: none")
    return "\n".join(lines)


def audit_records_response_times(
    requests: Iterable[RecordsRequest | Mapping[str, Any]],
    *,
    limit_days: int,
    as_of_iso: Any = None,
) -> dict[str, Any]:
    """Audit public-records response times against ``limit_days`` calendar days.

    ``requests`` may hold :class:`RecordsRequest` instances or mappings with
    ``request_id``, ``received_iso``, ``due_iso`` and an optional
    ``fulfilled_iso`` key.  Results keep the input order.  ``as_of_iso`` is an
    optional reference date used only to decide whether a request without a
    ``fulfilled_iso`` is ``"overdue"``; it defaults to ``None``, which leaves
    pending requests ``"open"``.

    Returns a dictionary with the normalized ``as_of_iso``, ``limit_days``,
    ``total``, per-status ``counts`` (``met``, ``late``, ``open``,
    ``overdue``), ``within_limit_count`` (requests whose recorded due date is
    within ``received_iso + limit_days``), ``within_limit_rate`` (that count
    over ``total`` rounded to six decimals, or ``None`` when there are no
    requests; rendered as a percentage in ``summary``), ``days_since_receipt``
    (receipt to fulfilment, or to ``as_of_iso`` while pending, in input
    order), ``overdue_count``,
    ``overdue_request_ids``, ``late_fulfilled_count``,
    ``late_fulfilled_request_ids``, ``flagged_request_ids`` (late then
    overdue, each in input order), one ``results`` entry per request and
    ``summary``, a plain-text summary also available from
    :func:`render_summary`.

    Raises :class:`TypeError` for a non-integer ``limit_days`` or non-mapping
    request items, and :class:`ValueError` for malformed dates, empty request
    ids, duplicate request ids, due dates before receipt, fulfilment dates
    before receipt or a ``limit_days`` below zero.
    """
    limit = _validate_limit_days(limit_days)
    if isinstance(requests, (Mapping, str, bytes, bytearray)):
        raise TypeError("requests must be an iterable of RecordsRequest items")
    as_of = None if as_of_iso is None else _parse_date(as_of_iso, "as_of_iso")

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, request in enumerate(requests):
        result = _audit_one(request, index=index, limit_days=limit, as_of=as_of)
        if result["request_id"] in seen:
            raise ValueError(f"request {result['request_id']!r}: duplicate request_id")
        seen.add(result["request_id"])
        results.append(result)

    counts = {status: 0 for status in STATUSES}
    for result in results:
        counts[result["status"]] += 1
    overdue_ids = [r["request_id"] for r in results if r["status"] == STATUS_OVERDUE]
    late_ids = [r["request_id"] for r in results if r["status"] == STATUS_LATE]
    within_limit_count = sum(1 for result in results if result["within_statutory_limit"])
    total = len(results)

    audit: dict[str, Any] = {
        "as_of_iso": None if as_of is None else as_of.isoformat(),
        "limit_days": limit,
        "total": total,
        "counts": counts,
        "within_limit_count": within_limit_count,
        "within_limit_rate": round(within_limit_count / total, 6) if total else None,
        "days_since_receipt": [result["elapsed_days"] for result in results],
        "overdue_count": len(overdue_ids),
        "overdue_request_ids": overdue_ids,
        "late_fulfilled_count": len(late_ids),
        "late_fulfilled_request_ids": late_ids,
        "flagged_request_ids": late_ids + overdue_ids,
        "results": results,
    }
    audit["summary"] = render_summary(audit)
    return audit
