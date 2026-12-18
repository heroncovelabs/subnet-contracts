"""Sunlight adapter for New York State Open Legislation bill payloads.

Accepts the JSON shape returned by the Open Legislation API v3 bill endpoint,
either wrapped in its ``{"success": ..., "result": {...}}`` envelope or bare,
and produces a canonical, JSON-compatible state-bill record:

- identity: session year, base print number, active print number, chamber;
- ``status``: current status type, description, action date and committee;
- ``amendments``: one entry per amendment version with its print number,
  publish date, same-as print numbers and official URL;
- ``actions``: status actions ordered by sequence number;
- ``committee_agendas`` and ``calendars``: committee-calendar references;
- ``urls``: official public and API URLs.

Sponsor, co-sponsor and vote member lists are deliberately not carried over,
so records describe the public record without personal names.

``diff_ny_bills`` compares two observations of the same bill and reports
field-level ``added``/``removed``/``changed`` entries in a deterministic order.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

__all__ = ["normalize_ny_bill", "diff_ny_bills"]

SCHEMA = "sunlight.ny_state_bill.v1"
DIFF_SCHEMA = "sunlight.ny_state_bill_diff.v1"
JURISDICTION = "US-NY"

_PUBLIC_BASE = "https://www.nysenate.gov/legislation/bills"
_API_BASE = "https://legislation.nysenate.gov/api/3/bills"

# Open Legislation bill-type prefixes and the chamber that originates them.
_PREFIX_CHAMBER = {
    "S": "senate", "J": "senate", "B": "senate", "R": "senate",
    "A": "assembly", "E": "assembly", "C": "assembly", "K": "assembly", "L": "assembly",
}
_PRINT_NO = re.compile(r"^([A-Z])(\d{1,5})([A-Z]?)$")


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    return value


def _text(value: Any, label: str, required: bool = False) -> str | None:
    if value is None or value == "":
        if required:
            raise ValueError(f"{label}: is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    cleaned = " ".join(value.split())
    if required and not cleaned:
        raise ValueError(f"{label}: is required")
    return cleaned or None


def _integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: must be a non-negative integer")
    return value


def _date(value: Any, label: str) -> str | None:
    text = _text(value, label)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise ValueError(f"{label}: must be an ISO date") from None


def _items(container: Any, label: str) -> list[Any]:
    """Return the ``items`` of an Open Legislation list wrapper (or a bare list)."""
    if container is None:
        return []
    if isinstance(container, Mapping):
        container = container.get("items", [])
    if isinstance(container, Mapping):
        return list(container.values())
    if not isinstance(container, list):
        raise ValueError(f"{label}: must be a list")
    return container


def _print_no(value: Any, label: str) -> tuple[str, str, str]:
    """Return ``(print_no, base_print_no, version)`` for a print number."""
    text = _text(value, label, required=True).replace(" ", "").upper()
    match = _PRINT_NO.match(text)
    if match is None or match.group(1) not in _PREFIX_CHAMBER:
        raise ValueError(f"{label}: invalid print number {text!r}")
    prefix, number, version = match.groups()
    base = f"{prefix}{int(number)}"
    return base + version, base, version


def _chamber(value: Any, label: str) -> str:
    text = _text(value, label, required=True).lower()
    if text not in ("senate", "assembly"):
        raise ValueError(f"{label}: must be SENATE or ASSEMBLY")
    return text


def _bill_url(session: int, base: str, version: str | None = None) -> str:
    url = f"{_PUBLIC_BASE}/{session}/{base}"
    return f"{url}/amendment/{version or 'original'}" if version is not None else url


def _amendment(raw: Any, session: int, base: str, index: int) -> dict[str, Any]:
    label = f"amendments[{index}]"
    item = _mapping(raw, label)
    print_no, item_base, version = _print_no(item.get("printNo"), f"{label}.printNo")
    if item_base != base:
        raise ValueError(f"{label}.printNo: {print_no} does not belong to {base}")
    declared = _text(item.get("version"), f"{label}.version") if "version" in item else version
    if (declared or "").upper() != version:
        raise ValueError(f"{label}.version: does not match print number {print_no}")
    same_as = sorted(
        _print_no(entry.get("printNo") if isinstance(entry, Mapping) else entry,
                  f"{label}.sameAs")[0]
        for entry in _items(item.get("sameAs"), f"{label}.sameAs")
    )
    return {
        "version": version,
        "print_no": print_no,
        "publish_date": _date(item.get("publishDate"), f"{label}.publishDate"),
        "same_as": same_as,
        "url": _bill_url(session, base, version),
    }


def _action(raw: Any, base: str, index: int) -> dict[str, Any]:
    label = f"actions[{index}]"
    item = _mapping(raw, label)
    bill_id = item.get("billId")
    print_no = None
    if bill_id is not None:
        print_no, action_base, _ = _print_no(
            _mapping(bill_id, f"{label}.billId").get("printNo"), f"{label}.billId.printNo"
        )
        if action_base != base:
            raise ValueError(f"{label}.billId: {print_no} does not belong to {base}")
    return {
        "sequence_no": _integer(item.get("sequenceNo"), f"{label}.sequenceNo"),
        "date": _date(item.get("date"), f"{label}.date"),
        "chamber": _chamber(item.get("chamber"), f"{label}.chamber"),
        "print_no": print_no,
        "text": _text(item.get("text"), f"{label}.text", required=True),
    }


def _committee_agenda(raw: Any, index: int) -> dict[str, Any]:
    label = f"committee_agendas[{index}]"
    item = _mapping(raw, label)
    agenda_id = _mapping(item.get("agendaId"), f"{label}.agendaId")
    committee_id = _mapping(item.get("committeeId"), f"{label}.committeeId")
    return {
        "year": _integer(agenda_id.get("year"), f"{label}.agendaId.year"),
        "agenda_no": _integer(agenda_id.get("number"), f"{label}.agendaId.number"),
        "chamber": _chamber(committee_id.get("chamber"), f"{label}.committeeId.chamber"),
        "committee": _text(committee_id.get("name"), f"{label}.committeeId.name", required=True),
    }


def _calendar(raw: Any, index: int) -> dict[str, Any]:
    label = f"calendars[{index}]"
    item = _mapping(raw, label)
    return {
        "year": _integer(item.get("year"), f"{label}.year"),
        "calendar_no": _integer(item.get("calendarNumber"), f"{label}.calendarNumber"),
    }


def _unique(records: list[dict[str, Any]], key, label: str) -> list[dict[str, Any]]:
    keyed: dict[Any, dict[str, Any]] = {}
    for record in records:
        k = key(record)
        if k in keyed and keyed[k] != record:
            raise ValueError(f"{label}: conflicting entries for {k!r}")
        keyed[k] = record
    return [keyed[k] for k in sorted(keyed)]


def normalize_ny_bill(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise an Open Legislation bill payload into a canonical record."""
    bill = _mapping(payload, "payload")
    if "result" in bill:
        if bill.get("success") is False:
            raise ValueError("payload: API response reports failure")
        bill = _mapping(bill["result"], "result")

    session = _integer(bill.get("session"), "session")
    _, base, _ = _print_no(bill.get("basePrintNo"), "basePrintNo")
    chamber = _PREFIX_CHAMBER[base[0]]
    bill_type = bill.get("billType")
    if bill_type is not None:
        declared = _chamber(_mapping(bill_type, "billType").get("chamber"), "billType.chamber")
        if declared != chamber:
            raise ValueError(f"billType.chamber: {declared} conflicts with print number {base}")

    amendments = _unique(
        [_amendment(raw, session, base, i)
         for i, raw in enumerate(_items(bill.get("amendments"), "amendments"))],
        lambda record: record["version"], "amendments",
    )
    versions = {record["version"] for record in amendments}
    active_version = (_text(bill.get("activeVersion"), "activeVersion") or "").upper()
    if amendments and active_version not in versions:
        raise ValueError(f"activeVersion: {active_version!r} is not a known amendment")

    status = _mapping(bill.get("status") or {}, "status")
    return {
        "schema": SCHEMA,
        "jurisdiction": JURISDICTION,
        "session": session,
        "base_print_no": base,
        "print_no": base + active_version,
        "active_version": active_version,
        "chamber": chamber,
        "title": _text(bill.get("title"), "title"),
        "status": {
            "type": _text(status.get("statusType"), "status.statusType"),
            "description": _text(status.get("statusDesc"), "status.statusDesc"),
            "action_date": _date(status.get("actionDate"), "status.actionDate"),
            "committee": _text(status.get("committeeName"), "status.committeeName"),
        },
        "amendments": amendments,
        "actions": _unique(
            [_action(raw, base, i)
             for i, raw in enumerate(_items(bill.get("actions"), "actions"))],
            lambda record: record["sequence_no"], "actions",
        ),
        "committee_agendas": _unique(
            [_committee_agenda(raw, i)
             for i, raw in enumerate(_items(bill.get("committeeAgendas"), "committeeAgendas"))],
            lambda record: (record["year"], record["agenda_no"], record["chamber"],
                            record["committee"]),
            "committee_agendas",
        ),
        "calendars": _unique(
            [_calendar(raw, i)
             for i, raw in enumerate(_items(bill.get("calendars"), "calendars"))],
            lambda record: (record["year"], record["calendar_no"]), "calendars",
        ),
        "urls": {
            "official": _bill_url(session, base),
            "api": f"{_API_BASE}/{session}/{base}",
        },
    }


def _as_record(bill: Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(bill, Mapping) and bill.get("schema") == SCHEMA:
        return dict(bill)
    return normalize_ny_bill(bill)


def _compare(path: str, old: Any, new: Any, changes: list[dict[str, Any]]) -> None:
    if old == new:
        return
    if old is None:
        changes.append({"kind": "added", "path": path, "old": None, "new": new})
    elif new is None:
        changes.append({"kind": "removed", "path": path, "old": old, "new": None})
    else:
        changes.append({"kind": "changed", "path": path, "old": old, "new": new})


def _compare_collection(name: str, key, old: list, new: list,
                        changes: list[dict[str, Any]]) -> None:
    old_by_key = {key(record): record for record in old}
    new_by_key = {key(record): record for record in new}
    for k in sorted(old_by_key.keys() | new_by_key.keys()):
        before, after = old_by_key.get(k), new_by_key.get(k)
        path = f"{name}[{'/'.join(str(part) for part in k)}]"
        if before is None or after is None:
            _compare(path, before, after, changes)
            continue
        for field in sorted(before.keys() | after.keys()):
            _compare(f"{path}.{field}", before.get(field), after.get(field), changes)


def diff_ny_bills(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """Diff two observations (raw payloads or normalised records) of one bill."""
    before, after = _as_record(old), _as_record(new)
    for field in ("session", "base_print_no"):
        if before[field] != after[field]:
            raise ValueError(f"{field}: cannot diff different bills "
                             f"({before[field]!r} vs {after[field]!r})")

    changes: list[dict[str, Any]] = []
    for field in ("print_no", "active_version", "chamber", "title"):
        _compare(field, before[field], after[field], changes)
    for field in sorted(before["status"].keys() | after["status"].keys()):
        _compare(f"status.{field}", before["status"].get(field),
                 after["status"].get(field), changes)
    _compare_collection("amendments", lambda r: (r["version"] or "original",),
                        before["amendments"], after["amendments"], changes)
    _compare_collection("actions", lambda r: (r["sequence_no"],),
                        before["actions"], after["actions"], changes)
    _compare_collection("committee_agendas",
                        lambda r: (r["year"], r["agenda_no"], r["chamber"], r["committee"]),
                        before["committee_agendas"], after["committee_agendas"], changes)
    _compare_collection("calendars", lambda r: (r["year"], r["calendar_no"]),
                        before["calendars"], after["calendars"], changes)

    return {
        "schema": DIFF_SCHEMA,
        "jurisdiction": JURISDICTION,
        "session": after["session"],
        "base_print_no": after["base_print_no"],
        "print_no": {"old": before["print_no"], "new": after["print_no"]},
        "chamber": after["chamber"],
        "urls": after["urls"],
        "change_count": len(changes),
        "changes": changes,
    }
