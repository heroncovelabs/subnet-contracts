"""Normalize Congress.gov API v3 bill, action and committee-hearing payloads.

Records are reduced to objective, public procedural facts: identifiers, dates,
titles, action text, committee codes and the states and districts that sponsor
records are attributed to. Member names, member identifiers and party labels
are never copied into normalized records.

States and districts are tagged against the pilot jurisdictions. A House
sponsor at district ``0`` (or ``"AL"``) is the at-large seat, e.g. ``WY-AL``;
a sponsor without a district (a Senator) tags only the state.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date
from typing import Any

__all__ = [
    "PILOT_DISTRICTS",
    "PILOT_STATES",
    "normalize_congress_bill",
    "diff_congress_bills",
]

PILOT_DISTRICTS = frozenset({"NY-18", "NY-01", "NY-12", "SC-01", "WY-AL"})
PILOT_STATES = frozenset({"NY", "SC", "FL", "WY"})

_BILL_TYPES = frozenset(
    {"HR", "S", "HJRES", "SJRES", "HCONRES", "SCONRES", "HRES", "SRES"}
)
_CHAMBERS = {"house": "House", "senate": "Senate", "joint": "Joint"}
_STATE = re.compile(r"[A-Z]{2}")
_DIGITS = re.compile(r"[0-9]+")


def _unwrap(payload: Any, key: str, label: str) -> Mapping:
    if isinstance(payload, Mapping) and isinstance(payload.get(key), Mapping):
        payload = payload[key]
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label}: must be an object")
    return payload


def _entries(payload: Any, key: str, label: str) -> list:
    if payload is None:
        return []
    if isinstance(payload, Mapping):
        payload = payload.get(key)
    if not isinstance(payload, list):
        raise ValueError(f"{label}: must be a list or an object with {key!r}")
    return payload


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _positive_int(value: Any, label: str) -> int:
    if isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}: must be a positive integer")
    return value


def _date(value: Any, label: str) -> str:
    text = _text(value, label)
    try:
        return date.fromisoformat(text[:10]).isoformat() + text[10:]
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _optional_date(value: Any, label: str) -> str | None:
    return None if value is None else _date(value, label)


def _chamber(value: Any, label: str) -> str:
    chamber = _CHAMBERS.get(_text(value, label).lower())
    if chamber is None:
        raise ValueError(f"{label}: must be House, Senate or Joint")
    return chamber


def _committees(value: Any, label: str) -> list[dict]:
    committees = {}
    for committee in _entries(value, "item", label):
        if not isinstance(committee, Mapping):
            raise ValueError(f"{label}: entries must be objects")
        code = _text(committee.get("systemCode"), f"{label}.systemCode").lower()
        committees[code] = {
            "code": code,
            "name": _optional_text(committee.get("name"), f"{label}.name"),
        }
    return [committees[code] for code in sorted(committees)]


def _jurisdiction(sponsor: Any) -> tuple[str, str | None]:
    if not isinstance(sponsor, Mapping):
        raise ValueError("bill.sponsors: entries must be objects")
    state = _text(sponsor.get("state"), "bill.sponsors.state").upper()
    if _STATE.fullmatch(state) is None:
        raise ValueError("bill.sponsors.state: must be a two-letter code")
    district = sponsor.get("district")
    if district is None:
        return state, None
    if isinstance(district, str) and district.strip().upper() == "AL":
        return state, f"{state}-AL"
    if isinstance(district, str) and _DIGITS.fullmatch(district.strip()):
        district = int(district.strip())
    if isinstance(district, bool) or not isinstance(district, int) or district < 0:
        raise ValueError("bill.sponsors.district: must be a non-negative integer")
    return state, f"{state}-AL" if district == 0 else f"{state}-{district:02d}"


def _action(action: Any) -> dict:
    if not isinstance(action, Mapping):
        raise ValueError("actions: entries must be objects")
    source = action.get("sourceSystem")
    if source is not None and not isinstance(source, Mapping):
        raise ValueError("actions.sourceSystem: must be an object")
    return {
        "date": _date(action.get("actionDate"), "actions.actionDate")[:10],
        "time": _optional_text(action.get("actionTime"), "actions.actionTime"),
        "code": _optional_text(action.get("actionCode"), "actions.actionCode"),
        "type": _optional_text(action.get("type"), "actions.type"),
        "source": _optional_text(
            (source or {}).get("name"), "actions.sourceSystem.name"
        ),
        "text": _text(action.get("text"), "actions.text"),
        "committees": [
            committee["code"]
            for committee in _committees(action.get("committees", []), "actions.committees")
        ],
    }


def _hearing(payload: Any) -> dict:
    hearing = _unwrap(payload, "hearing", "hearings")
    congress = _positive_int(hearing.get("congress"), "hearings.congress")
    chamber = _chamber(hearing.get("chamber"), "hearings.chamber")
    jacket = _positive_int(hearing.get("jacketNumber"), "hearings.jacketNumber")
    number = hearing.get("number")
    part = hearing.get("part")
    dates = set()
    for entry in _entries(hearing.get("dates", []), "item", "hearings.dates"):
        if not isinstance(entry, Mapping):
            raise ValueError("hearings.dates: entries must be objects")
        dates.add(_date(entry.get("date"), "hearings.dates.date")[:10])
    formats = set()
    for entry in _entries(hearing.get("formats", []), "item", "hearings.formats"):
        if not isinstance(entry, Mapping):
            raise ValueError("hearings.formats: entries must be objects")
        formats.add((
            _text(entry.get("type"), "hearings.formats.type"),
            _text(entry.get("url"), "hearings.formats.url"),
        ))
    return {
        "hearing_id": f"{congress}-{chamber.lower()}-{jacket}",
        "congress": congress,
        "chamber": chamber,
        "jacket_number": jacket,
        "number": None if number is None else _positive_int(number, "hearings.number"),
        "part": None if part is None else _positive_int(part, "hearings.part"),
        "title": _text(hearing.get("title"), "hearings.title"),
        "dates": sorted(dates),
        "committees": _committees(hearing.get("committees", []), "hearings.committees"),
        "formats": [{"type": kind, "url": url} for kind, url in sorted(formats)],
    }


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def normalize_congress_bill(
    bill: Any,
    *,
    actions: Any = None,
    hearings: Any = None,
) -> dict:
    """Return a JSON-compatible, deterministically ordered bill record.

    ``bill`` is a ``/bill/{congress}/{type}/{number}`` response or its ``bill``
    object. ``actions`` is an ``/actions`` response or its list, and
    ``hearings`` is a list of ``/hearing/...`` responses or hearing objects.
    Actions are de-duplicated and sorted chronologically; hearings are keyed
    by congress, chamber and jacket number.
    """
    record = _unwrap(bill, "bill", "bill")
    congress = _positive_int(record.get("congress"), "bill.congress")
    bill_type = _text(record.get("type"), "bill.type").upper()
    if bill_type not in _BILL_TYPES:
        raise ValueError("bill.type: unsupported bill type")
    number = _positive_int(record.get("number"), "bill.number")

    latest = record.get("latestAction")
    if latest is not None:
        if not isinstance(latest, Mapping):
            raise ValueError("bill.latestAction: must be an object")
        latest = {
            "date": _date(latest.get("actionDate"), "bill.latestAction.actionDate")[:10],
            "text": _text(latest.get("text"), "bill.latestAction.text"),
        }
    policy_area = record.get("policyArea")
    if policy_area is not None:
        if not isinstance(policy_area, Mapping):
            raise ValueError("bill.policyArea: must be an object")
        policy_area = _optional_text(policy_area.get("name"), "bill.policyArea.name")
    cosponsors = record.get("cosponsors")
    cosponsor_count = None
    if cosponsors is not None:
        if not isinstance(cosponsors, Mapping):
            raise ValueError("bill.cosponsors: must be an object")
        count = cosponsors.get("count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("bill.cosponsors.count: must be a non-negative integer")
        cosponsor_count = count

    states, districts = set(), set()
    for sponsor in _entries(record.get("sponsors", []), "item", "bill.sponsors"):
        state, district = _jurisdiction(sponsor)
        states.add(state)
        if district is not None:
            districts.add(district)

    normalized_actions = {}
    for action in _entries(actions, "actions", "actions"):
        entry = _action(action)
        normalized_actions[_canonical(entry)] = entry
    normalized_hearings = {}
    for payload in _entries(hearings, "hearings", "hearings"):
        entry = _hearing(payload)
        if entry["hearing_id"] in normalized_hearings:
            raise ValueError("hearings: duplicate hearing identity")
        normalized_hearings[entry["hearing_id"]] = entry

    return {
        "record_id": f"{congress}-{bill_type.lower()}-{number}",
        "congress": congress,
        "bill_type": bill_type,
        "number": number,
        "title": _text(record.get("title"), "bill.title"),
        "origin_chamber": None if record.get("originChamber") is None
        else _chamber(record["originChamber"], "bill.originChamber"),
        "introduced_date": _optional_date(record.get("introducedDate"), "bill.introducedDate"),
        "update_date": _optional_date(record.get("updateDate"), "bill.updateDate"),
        "policy_area": policy_area,
        "latest_action": latest,
        "cosponsor_count": cosponsor_count,
        "states": sorted(states),
        "districts": sorted(districts),
        "pilot_states": sorted(states & PILOT_STATES),
        "pilot_districts": sorted(districts & PILOT_DISTRICTS),
        "actions": sorted(
            normalized_actions.values(),
            key=lambda entry: (entry["date"], entry["time"] or "", _canonical(entry)),
        ),
        "hearings": [normalized_hearings[key] for key in sorted(normalized_hearings)],
    }


def _keyed(record: Mapping, field: str) -> dict[str, Any]:
    if field == "hearings":
        return {entry["hearing_id"]: entry for entry in record.get(field, [])}
    return {_canonical(entry): entry for entry in record.get(field, [])}


def _check_json(value: Any) -> None:
    try:
        _canonical(value)
    except (TypeError, ValueError):
        raise ValueError("records: must contain only finite JSON values") from None


def diff_congress_bills(before: Any, after: Any) -> list[dict]:
    """Compare two normalized records of the same bill.

    Scalar and list fields yield ``modified`` changes. Actions and hearings
    are compared as keyed collections: actions by their full content, hearings
    by ``hearing_id``. Each change is ``{"record_id", "kind", "field", "key",
    "before", "after"}``; ``key`` is ``None`` for whole-field changes. Changes
    are sorted by field and key, so equal inputs always yield equal output.
    """
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        raise ValueError("records: must be normalized bill objects")
    _check_json(dict(before))
    _check_json(dict(after))
    record_id = _text(before.get("record_id"), "before.record_id")
    if after.get("record_id") != record_id:
        raise ValueError("records: must describe the same bill")

    changes = []

    def add(kind: str, field: str, key: str | None, was: Any, now: Any) -> None:
        changes.append({
            "record_id": record_id,
            "kind": kind,
            "field": field,
            "key": key,
            "before": was,
            "after": now,
        })

    for field in sorted(before.keys() | after.keys()):
        if field in ("actions", "hearings"):
            old, new = _keyed(before, field), _keyed(after, field)
            for key in sorted(old.keys() | new.keys()):
                if key not in new:
                    add("removed", field, key, old[key], None)
                elif key not in old:
                    add("added", field, key, None, new[key])
                elif _canonical(old[key]) != _canonical(new[key]):
                    add("modified", field, key, old[key], new[key])
        elif _canonical(before.get(field)) != _canonical(after.get(field)):
            add("modified", field, None, before.get(field), after.get(field))
    return changes
