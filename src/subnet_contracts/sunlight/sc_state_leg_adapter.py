"""Sunlight adapter for South Carolina General Assembly public records.

Raw bill, journal and committee-meeting payloads are normalised into canonical
state-legislation records: JSON-compatible dicts whose content does not depend
on input key order or on the order of list entries.

Every record carries the General Assembly session number (for example ``126``
for 2025-2026), the session's calendar years and an official
``scstatehouse.gov`` URL derived from the record's identifiers.  Bill IDs use
the canonical ``"<H|S> <number>"`` form.

Records describe documents only.  Sponsor lists are reduced to a count and no
free-text field other than titles, statuses, action descriptions and committee
names is carried over, so records contain no personal names.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

__all__ = [
    "normalize_sc_bill",
    "normalize_sc_journal",
    "normalize_sc_committee_meeting",
    "normalize_sc_record",
    "diff_sc_bills",
]

JURISDICTION = "SC"
OFFICIAL_BASE_URL = "https://www.scstatehouse.gov"

# The 1st General Assembly convened in 1775; each assembly spans two years,
# so assembly N starts in 1773 + 2 * N (the 126th covers 2025-2026).
_SESSION_YEAR_OFFSET = 1773
_MIN_SESSION = 100

_CHAMBERS = {"H": "house", "S": "senate"}
_CHAMBER_ALIASES = {
    "h": "H", "house": "H",
    "s": "S", "senate": "S",
}
_MEETING_CHAMBERS = {"H": "house", "S": "senate", "J": "joint"}
_MEETING_ALIASES = {**_CHAMBER_ALIASES, "j": "J", "joint": "J"}

_BILL_ID_RE = re.compile(r"^\s*([HhSs])\s*\.?\s*0*(\d{1,5})\s*$")

_BILL_DIFF_FIELDS = (
    "title",
    "status",
    "introduced_date",
    "last_action_date",
    "action_count",
    "sponsor_count",
)


def _session(value: Any) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("session: must be an integer General Assembly number")
    if value < _MIN_SESSION:
        raise ValueError(f"session: must be at least {_MIN_SESSION}")
    return value


def _session_years(session: int) -> tuple[int, int]:
    start = _SESSION_YEAR_OFFSET + 2 * session
    return start, start + 1


def _session_dir(session: int) -> str:
    start, end = _session_years(session)
    return f"sess{session}_{start}-{end}"


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}: must not be empty")
    return text


def _date(value: Any, label: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be an ISO date string")
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        raise ValueError(f"{label}: invalid ISO date {value!r}") from None


def _date_in_session(value: Any, label: str, session: int, allow_prefile: bool = False) -> date:
    """Parse a date within the session years; bills may be prefiled in the prior December."""
    parsed = _date(value, label)
    start, end = _session_years(session)
    first = date(start - 1, 12, 1) if allow_prefile else date(start, 1, 1)
    if not first <= parsed <= date(end, 12, 31):
        raise ValueError(f"{label}: {parsed.isoformat()} is outside session {session} ({start}-{end})")
    return parsed


def _chamber_code(value: Any, label: str, aliases: Mapping[str, str]) -> str:
    if not isinstance(value, str) or value.strip().lower() not in aliases:
        raise ValueError(f"{label}: unknown chamber {value!r}")
    return aliases[value.strip().lower()]


def _parse_bill_id(value: Any, chamber: Any = None) -> tuple[str, int]:
    """Return ``(chamber_code, number)`` from ``"H.3001"``, ``"S 1"`` or ``3001`` plus chamber."""
    if isinstance(value, int) and not isinstance(value, bool):
        if chamber is None:
            raise ValueError("bill_number: chamber is required for a bare number")
        value = f"{_chamber_code(chamber, 'chamber', _CHAMBER_ALIASES)}{value}"
    elif isinstance(value, str) and value.strip().isdigit():
        if chamber is None:
            raise ValueError("bill_number: chamber is required for a bare number")
        value = f"{_chamber_code(chamber, 'chamber', _CHAMBER_ALIASES)}{value.strip()}"
    match = _BILL_ID_RE.match(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError(f"bill_number: unrecognised bill id {value!r}")
    code, number = match.group(1).upper(), int(match.group(2))
    if number == 0:
        raise ValueError("bill_number: must be positive")
    if chamber is not None and _chamber_code(chamber, "chamber", _CHAMBER_ALIASES) != code:
        raise ValueError(f"bill_number: {value!r} does not match chamber {chamber!r}")
    return code, number


def _bill_id(value: Any) -> str:
    code, number = _parse_bill_id(value)
    return f"{code} {number}"


def _bill_id_list(values: Any, label: str) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        raise ValueError(f"{label}: must be a list of bill ids")
    ids = {_bill_id(value) for value in values}
    return sorted(ids, key=_bill_sort_key)


def _bill_sort_key(bill_id: str) -> tuple[str, int]:
    code, number = bill_id.split(" ")
    return code, int(number)


def _require(payload: Any, keys: Iterable[str], kind: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError(f"{kind}: payload must be a mapping")
    missing = sorted(key for key in keys if key not in payload)
    if missing:
        raise ValueError(f"{kind}: missing required fields {missing}")
    return payload


def _actions(values: Any, session: int) -> list[dict[str, str]]:
    if values is None:
        return []
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise ValueError("actions: must be a list of mappings")
    actions = []
    for index, action in enumerate(values):
        label = f"actions[{index}]"
        _require(action, ("date", "chamber", "description"), label)
        actions.append({
            "date": _date_in_session(action["date"], f"{label}.date", session, allow_prefile=True).isoformat(),
            "chamber": _CHAMBERS[_chamber_code(action["chamber"], f"{label}.chamber", _CHAMBER_ALIASES)],
            "description": _text(action["description"], f"{label}.description"),
        })
    actions.sort(key=lambda item: (item["date"], item["chamber"], item["description"]))
    return actions


def _sponsor_count(values: Any) -> int:
    if values is None:
        return 0
    if isinstance(values, int) and not isinstance(values, bool):
        if values < 0:
            raise ValueError("sponsors: count must be non-negative")
        return values
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise ValueError("sponsors: must be a list or a count")
    return len(list(values))


def _base(record_type: str, session: int) -> dict[str, Any]:
    start, end = _session_years(session)
    return {
        "record_type": record_type,
        "jurisdiction": JURISDICTION,
        "session": session,
        "session_years": [start, end],
    }


def normalize_sc_bill(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise a South Carolina bill payload into a canonical record.

    Required fields: ``session``, ``bill_number`` and ``title``.  ``bill_number``
    may be ``"H.3001"``, ``"S 1"`` or a bare number combined with ``chamber``.
    Optional fields: ``chamber``, ``status``, ``introduced_date``, ``actions``
    (mappings with ``date``, ``chamber`` and ``description``) and ``sponsors``
    (a list, reduced to its length, or a count).
    """
    _require(payload, ("session", "bill_number", "title"), "bill")
    session = _session(payload["session"])
    code, number = _parse_bill_id(payload["bill_number"], payload.get("chamber"))
    actions = _actions(payload.get("actions"), session)

    introduced = payload.get("introduced_date")
    if introduced is not None:
        introduced = _date_in_session(introduced, "introduced_date", session, allow_prefile=True).isoformat()
    elif actions:
        introduced = actions[0]["date"]

    status = payload.get("status")
    status = _text(status, "status") if status is not None else (
        actions[-1]["description"] if actions else "Introduced"
    )

    record = _base("bill", session)
    record.update({
        "bill_id": f"{code} {number}",
        "chamber": _CHAMBERS[code],
        "bill_number": number,
        "title": _text(payload["title"], "title"),
        "status": status,
        "introduced_date": introduced,
        "last_action_date": actions[-1]["date"] if actions else introduced,
        "action_count": len(actions),
        "actions": actions,
        "sponsor_count": _sponsor_count(payload.get("sponsors")),
        "official_url": f"{OFFICIAL_BASE_URL}/{_session_dir(session)}/bills/{number}.htm",
    })
    return record


def normalize_sc_journal(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise a House or Senate journal payload.

    Required fields: ``session``, ``chamber`` and ``date``.  Optional:
    ``bills`` (bill ids referenced in the journal) and ``page_count``.
    """
    _require(payload, ("session", "chamber", "date"), "journal")
    session = _session(payload["session"])
    code = _chamber_code(payload["chamber"], "chamber", _CHAMBER_ALIASES)
    journal_date = _date_in_session(payload["date"], "date", session)
    page_count = payload.get("page_count")
    if page_count is not None and (
        isinstance(page_count, bool) or not isinstance(page_count, int) or page_count < 0
    ):
        raise ValueError("page_count: must be a non-negative integer")

    folder = f"{code.lower()}j{journal_date.year % 100:02d}"
    record = _base("journal", session)
    record.update({
        "journal_id": f"{code}J {journal_date.isoformat()}",
        "chamber": _CHAMBERS[code],
        "date": journal_date.isoformat(),
        "bill_ids": _bill_id_list(payload.get("bills"), "bills"),
        "page_count": page_count,
        "official_url": (
            f"{OFFICIAL_BASE_URL}/{_session_dir(session)}/{folder}/"
            f"{journal_date.strftime('%Y%m%d')}.htm"
        ),
    })
    return record


def normalize_sc_committee_meeting(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise a committee-meeting payload.

    Required fields: ``session``, ``chamber`` (house, senate or joint),
    ``committee`` and ``date``.  Optional: ``time`` (``HH:MM``), ``location``
    and ``agenda`` (bill ids scheduled for the meeting).
    """
    _require(payload, ("session", "chamber", "committee", "date"), "committee_meeting")
    session = _session(payload["session"])
    code = _chamber_code(payload["chamber"], "chamber", _MEETING_ALIASES)
    meeting_date = _date_in_session(payload["date"], "date", session)
    committee = _text(payload["committee"], "committee")

    time = payload.get("time")
    if time is not None:
        time = _text(time, "time")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
            raise ValueError(f"time: expected HH:MM, got {time!r}")
    location = payload.get("location")
    if location is not None:
        location = _text(location, "location")

    slug = re.sub(r"[^a-z0-9]+", "-", committee.lower()).strip("-")
    record = _base("committee_meeting", session)
    record.update({
        "meeting_id": f"{code}:{slug}:{meeting_date.isoformat()}" + (f"T{time}" if time else ""),
        "chamber": _MEETING_CHAMBERS[code],
        "committee": committee,
        "date": meeting_date.isoformat(),
        "time": time,
        "location": location,
        "bill_ids": _bill_id_list(payload.get("agenda"), "agenda"),
        "official_url": f"{OFFICIAL_BASE_URL}/meetings.php?chamber={code}",
    })
    return record


_NORMALIZERS = {
    "bill": normalize_sc_bill,
    "journal": normalize_sc_journal,
    "committee_meeting": normalize_sc_committee_meeting,
}


def normalize_sc_record(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Dispatch on ``payload["type"]`` (bill, journal or committee_meeting)."""
    _require(payload, ("type",), "record")
    kind = payload["type"]
    if kind not in _NORMALIZERS:
        raise ValueError(f"type: unknown record type {kind!r}")
    return _NORMALIZERS[kind](payload)


def _bill_index(payloads: Iterable[Mapping[str, Any]], label: str) -> dict[tuple[int, str], dict[str, Any]]:
    index: dict[tuple[int, str], dict[str, Any]] = {}
    for payload in payloads:
        record = normalize_sc_bill(payload)
        key = (record["session"], record["bill_id"])
        if key in index:
            raise ValueError(f"{label}: duplicate bill {record['bill_id']} in session {record['session']}")
        index[key] = record
    return index


def _sort_key(key: tuple[int, str]) -> tuple[int, str, int]:
    return (key[0], *_bill_sort_key(key[1]))


def diff_sc_bills(
    old: Iterable[Mapping[str, Any]],
    new: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare two collections of bill payloads keyed by session and bill id.

    Returns ``added`` and ``removed`` bill keys, a ``changed`` list of
    per-field changes (including actions present only in ``new`` or ``old``),
    and an ``unchanged`` count.  Bill keys are ``"<session>:<bill id>"``.
    """
    before = _bill_index(old, "old")
    after = _bill_index(new, "new")

    def label(key: tuple[int, str]) -> str:
        return f"{key[0]}:{key[1]}"

    added = [label(key) for key in sorted(after.keys() - before.keys(), key=_sort_key)]
    removed = [label(key) for key in sorted(before.keys() - after.keys(), key=_sort_key)]
    changed: list[dict[str, Any]] = []
    unchanged = 0
    for key in sorted(before.keys() & after.keys(), key=_sort_key):
        old_record, new_record = before[key], after[key]
        changes = [
            {"bill": label(key), "field": name, "old": old_record[name], "new": new_record[name]}
            for name in _BILL_DIFF_FIELDS
            if old_record[name] != new_record[name]
        ]
        old_actions = [a for a in old_record["actions"] if a not in new_record["actions"]]
        new_actions = [a for a in new_record["actions"] if a not in old_record["actions"]]
        if old_actions or new_actions:
            changes.append({"bill": label(key), "field": "actions", "old": old_actions, "new": new_actions})
        if changes:
            changed.extend(changes)
        else:
            unchanged += 1

    return {
        "jurisdiction": JURISDICTION,
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
    }
