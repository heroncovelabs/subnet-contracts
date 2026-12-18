"""Deterministic quorum satisfaction and cancellation counts from official minutes.

The public entry point is :func:`summarize_quorum_records`.  It aggregates
meeting records transcribed from official minutes of a municipal council,
board or commission and reports, per body and overall, how many meetings were
held, how many were cancelled, and how many of the held meetings had a quorum
present.  Only body-level head counts are measured: records carry the number of
seats and the number of members present, never who attended, so no individual
official is identified, scored or ranked.

Records
-------
Each record is a mapping with:

* ``body`` (required): non-empty name of the public body, e.g. ``"Planning Board"``;
* ``status`` (required): ``"held"`` or ``"cancelled"``;
* ``seats`` (required for held meetings): number of filled and vacant seats, a
  positive integer;
* ``members_present`` (required for held meetings): integer between ``0`` and
  ``seats``;
* ``quorum_required`` (optional): integer between ``1`` and ``seats``; defaults
  to a simple majority of seats (``seats // 2 + 1``);
* ``meeting_id`` (optional): passed through unchanged.

A held meeting satisfies quorum when ``members_present >= quorum_required``.
Cancelled meetings are counted but never classified for quorum.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

__all__ = ["summarize_quorum_records"]

STATUS_HELD = "held"
STATUS_CANCELLED = "cancelled"
STATUSES = (STATUS_HELD, STATUS_CANCELLED)


def _require_int(value: Any, field: str, index: int, *, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"record {index} {field} must be an int")
    if value < minimum or (maximum is not None and value > maximum):
        upper = "" if maximum is None else f" and at most {maximum}"
        raise ValueError(f"record {index} {field} must be at least {minimum}{upper}, got {value}")
    return value


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _evaluate_record(record: Any, index: int) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        raise TypeError(f"record {index} must be a mapping")
    for key in ("body", "status"):
        if key not in record:
            raise ValueError(f"record {index} is missing {key!r}")

    body = record["body"]
    if not isinstance(body, str) or not body.strip():
        raise ValueError(f"record {index} body must be a non-empty string")
    status = record["status"]
    if status not in STATUSES:
        raise ValueError(f"record {index} status must be one of {STATUSES}, got {status!r}")

    result: dict[str, Any] = {
        "meeting_id": record.get("meeting_id"),
        "body": body.strip(),
        "status": status,
        "seats": None,
        "members_present": None,
        "quorum_required": None,
        "quorum_met": None,
    }
    if status == STATUS_CANCELLED:
        return result

    for key in ("seats", "members_present"):
        if key not in record:
            raise ValueError(f"record {index} is missing {key!r}")
    seats = _require_int(record["seats"], "seats", index, minimum=1)
    present = _require_int(record["members_present"], "members_present", index, minimum=0, maximum=seats)
    required = record.get("quorum_required")
    if required is None:
        required = seats // 2 + 1
    required = _require_int(required, "quorum_required", index, minimum=1, maximum=seats)

    result.update(
        seats=seats,
        members_present=present,
        quorum_required=required,
        quorum_met=present >= required,
    )
    return result


def _tally(results: list[dict[str, Any]]) -> dict[str, Any]:
    held = [result for result in results if result["status"] == STATUS_HELD]
    met = sum(1 for result in held if result["quorum_met"])
    seats = sum(result["seats"] for result in held)
    present = sum(result["members_present"] for result in held)
    total = len(results)
    return {
        "total": total,
        "held": len(held),
        "cancelled": total - len(held),
        "quorum_met": met,
        "quorum_not_met": len(held) - met,
        "quorum_rate": _rate(met, len(held)),
        "cancellation_rate": _rate(total - len(held), total),
        "seat_attendance_rate": _rate(present, seats),
    }


def summarize_quorum_records(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Classify each meeting record and aggregate quorum and cancellation counts.

    Returns a dictionary with overall counts (``total``, ``held``,
    ``cancelled``, ``quorum_met``, ``quorum_not_met``), rates rounded to six
    decimals (``quorum_rate`` over held meetings, ``cancellation_rate`` over all
    meetings, ``seat_attendance_rate`` as members present over seats across
    held meetings; each ``None`` when its denominator is zero), a ``bodies``
    mapping with the same counts per body sorted by body name, and ``results``
    holding the per-meeting classification in input order.
    """
    if isinstance(records, Mapping) or isinstance(records, (str, bytes, bytearray)):
        raise TypeError("records must be an iterable of mappings")

    results = [_evaluate_record(record, index) for index, record in enumerate(records)]

    by_body: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        by_body.setdefault(result["body"], []).append(result)

    summary = _tally(results)
    summary["bodies"] = {body: _tally(by_body[body]) for body in sorted(by_body)}
    summary["results"] = results
    return summary
