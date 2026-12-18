"""Deterministic normalization and diffs of municipal zoning docket records.

The public entry points are :func:`normalize_zoning_case` and
:func:`diff_zoning_dockets`.  They cover zoning/land-use variance, site-plan
and special-permit cases as published on municipal dockets (for example
Tuxedo NY, East Hampton NY, Bluffton SC and Jackson WY).

Only public-record facts about a case are kept: its identifier, jurisdiction,
case type, status, parcel, address, zoning district, key dates, conditions and
source URL.  Fields naming people (applicants, owners, agents, board members)
are never copied into the normalized output, and no commentary is produced.

Normalized cases
----------------
``normalize_zoning_case`` returns a JSON-compatible ``dict`` with every key in
:data:`CASE_FIELDS`.  Missing optional values are ``None`` (``[]`` for
``conditions``).  Dates are reported as ``YYYY-MM-DD`` strings and accept ISO
dates, ISO datetimes, ``MM/DD/YYYY`` strings and :class:`datetime.date` values.

Docket diffs
------------
``diff_zoning_dockets`` keys cases by ``(jurisdiction, case_id)`` and reports
``added``, ``removed`` and ``changed`` cases, each sorted by that key, plus a
``summary`` with counts and ``status_transitions`` (``"old->new"`` counts).
Duplicate keys within one docket are rejected because they make the diff
ambiguous.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Iterable, Mapping

__all__ = ["CASE_FIELDS", "normalize_zoning_case", "diff_zoning_dockets"]

CASE_FIELDS = (
    "case_id",
    "jurisdiction",
    "case_type",
    "status",
    "parcel_id",
    "address",
    "zoning_district",
    "filed_date",
    "hearing_date",
    "decision_date",
    "conditions",
    "source_url",
)

_FIELD_ALIASES = {
    "case_id": ("case_id", "case_number", "docket_number", "application_id", "file_number", "id"),
    "jurisdiction": ("jurisdiction", "municipality", "town"),
    "case_type": ("case_type", "application_type", "type"),
    "status": ("status", "case_status", "decision"),
    "parcel_id": ("parcel_id", "sctm", "tax_map_id", "pin", "parcel_number"),
    "address": ("address", "site_address", "location"),
    "zoning_district": ("zoning_district", "district", "zone"),
    "filed_date": ("filed_date", "application_date", "submitted_date"),
    "hearing_date": ("hearing_date", "public_hearing_date", "meeting_date"),
    "decision_date": ("decision_date", "determination_date"),
    "conditions": ("conditions", "conditions_of_approval"),
    "source_url": ("source_url", "url", "link"),
}

_JURISDICTIONS = {
    "tuxedo": "tuxedo-ny",
    "east-hampton": "east-hampton-ny",
    "bluffton": "bluffton-sc",
    "jackson": "jackson-wy",
    "jackson-teton": "jackson-wy",
}

_CASE_TYPES = (
    ("variance", ("variance", "zba", "dimensional relief")),
    ("special_permit", ("special permit", "special use", "special exception", "conditional use")),
    ("site_plan", ("site plan", "development plan", "development permit")),
)

_STATUSES = (
    ("withdrawn", ("withdrawn", "withdraw")),
    ("approved_with_conditions", ("approved with conditions", "conditionally approved", "approved w/ conditions")),
    ("denied", ("denied", "disapproved", "rejected")),
    ("approved", ("approved", "granted")),
    ("tabled", ("tabled", "adjourned", "continued", "postponed")),
    ("hearing_scheduled", ("hearing scheduled", "scheduled", "noticed")),
    ("under_review", ("under review", "in review", "pending", "review")),
    ("filed", ("filed", "submitted", "received", "application")),
)

_SPACE = re.compile(r"\s+")
_SLUG = re.compile(r"[^a-z0-9]+")
_US_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def _first(record: Mapping[str, Any], field: str) -> Any:
    for alias in _FIELD_ALIASES[field]:
        value = record.get(alias)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return value
    return None


def _text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    return _SPACE.sub(" ", str(value)).strip() or None


def _slug(text: str) -> str:
    return _SLUG.sub("-", text.lower()).strip("-")


def _classify(text: str | None, table: tuple[tuple[str, tuple[str, ...]], ...]) -> str | None:
    if text is None:
        return None
    lowered = text.lower().replace("-", " ").replace("_", " ")
    for label, needles in table:
        if any(needle in lowered for needle in needles):
            return label
    return _slug(text).replace("-", "_") or None


def _jurisdiction(value: Any) -> str | None:
    text = _text(value, "jurisdiction")
    if text is None:
        return None
    slug = _slug(text).removeprefix("town-of-")
    return _JURISDICTIONS.get(slug, slug)


def _date(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a date or string, got {type(value).__name__}")
    text = value.strip()
    match = _US_DATE.match(text)
    try:
        if match:
            month, day, year = (int(part) for part in match.groups())
            return date(year, month, day).isoformat()
        if len(text) == 10:
            return date.fromisoformat(text).isoformat()
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        raise ValueError(f"{field} is not a recognized date: {value!r}") from None


def _conditions(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise TypeError("conditions must be a string or a list of strings")
    cleaned = {_text(item, "conditions") for item in value}
    return sorted(item for item in cleaned if item)


def normalize_zoning_case(record: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize one zoning docket record into a stable, name-free mapping."""
    if not isinstance(record, Mapping):
        raise TypeError(f"record must be a mapping, got {type(record).__name__}")
    case_id = _text(_first(record, "case_id"), "case_id")
    if case_id is None:
        raise ValueError("record is missing a case identifier")
    parcel_id = _text(_first(record, "parcel_id"), "parcel_id")
    district = _text(_first(record, "zoning_district"), "zoning_district")
    return {
        "case_id": case_id.upper(),
        "jurisdiction": _jurisdiction(_first(record, "jurisdiction")),
        "case_type": _classify(_text(_first(record, "case_type"), "case_type"), _CASE_TYPES),
        "status": _classify(_text(_first(record, "status"), "status"), _STATUSES),
        "parcel_id": parcel_id.upper() if parcel_id else None,
        "address": _text(_first(record, "address"), "address"),
        "zoning_district": district.upper() if district else None,
        "filed_date": _date(_first(record, "filed_date"), "filed_date"),
        "hearing_date": _date(_first(record, "hearing_date"), "hearing_date"),
        "decision_date": _date(_first(record, "decision_date"), "decision_date"),
        "conditions": _conditions(_first(record, "conditions")),
        "source_url": _text(_first(record, "source_url"), "source_url"),
    }


def _index(docket: Iterable[Mapping[str, Any]], label: str) -> dict[tuple[str, str], dict[str, Any]]:
    if isinstance(docket, (str, bytes, Mapping)):
        raise TypeError(f"{label} docket must be an iterable of records")
    cases: dict[tuple[str, str], dict[str, Any]] = {}
    for record in docket:
        case = normalize_zoning_case(record)
        key = (case["jurisdiction"] or "", case["case_id"])
        if key in cases:
            raise ValueError(f"{label} docket has duplicate case {key[1]!r} in {key[0] or 'unknown jurisdiction'!r}")
        cases[key] = case
    return cases


def diff_zoning_dockets(
    before: Iterable[Mapping[str, Any]],
    after: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare two docket snapshots and report added, removed and changed cases."""
    old = _index(before, "before")
    new = _index(after, "after")

    added = [new[key] for key in sorted(new.keys() - old.keys())]
    removed = [old[key] for key in sorted(old.keys() - new.keys())]
    changed = []
    transitions: dict[str, int] = {}
    for key in sorted(old.keys() & new.keys()):
        fields = {
            field: {"before": old[key][field], "after": new[key][field]}
            for field in CASE_FIELDS
            if old[key][field] != new[key][field]
        }
        if not fields:
            continue
        changed.append({"case_id": key[1], "jurisdiction": new[key]["jurisdiction"], "changes": fields})
        if "status" in fields:
            transition = f"{fields['status']['before']}->{fields['status']['after']}"
            transitions[transition] = transitions.get(transition, 0) + 1

    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "summary": {
            "before_total": len(old),
            "after_total": len(new),
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
            "unchanged": len(old.keys() & new.keys()) - len(changed),
            "status_transitions": dict(sorted(transitions.items())),
        },
    }
