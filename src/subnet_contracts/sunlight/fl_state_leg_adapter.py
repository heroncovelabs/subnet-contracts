"""Florida Legislature adapter for canonical state-legislation records.

:func:`normalize_fl_bill` turns a Florida Legislature bill payload, plus its
committee-reference and floor-calendar entries, into one canonical record:

- ``bill_id`` is stable across committee substitutes and formatting noise,
  e.g. ``"CS/CS/HB 0007"`` in session ``2024`` becomes ``"us-fl:2024:HB7"``;
- ``official_url`` is the payload URL when it is an HTTPS link on an official
  Florida Legislature host, otherwise the Florida Senate bill page;
- committee references are ordered by referral sequence and floor-calendar
  entries by date, so the same input always yields an identical record.

Committee-reference and floor-calendar entries may come embedded in the bill
payload or as separate payloads; entries carrying a ``bill_number`` for a
different bill are skipped, so whole committee or calendar listings can be
passed as-is. Sponsor and other person-identifying fields are never copied:
records describe public actions on bills, not people.

:func:`diff_fl_bills` compares two collections of normalized records by
``bill_id``. Only the standard library is used and output is JSON-compatible.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "BILL_TYPES",
    "COMMITTEE_STATUSES",
    "OFFICIAL_HOSTS",
    "normalize_fl_bill",
    "diff_fl_bills",
]

JURISDICTION = "us-fl"
BILL_TYPES = ("B", "CR", "JR", "M", "R")
COMMITTEE_STATUSES = (
    "favorable",
    "favorable_with_cs",
    "not_considered",
    "referred",
    "temporarily_postponed",
    "unfavorable",
    "withdrawn",
)
OFFICIAL_HOSTS = frozenset({
    "flsenate.gov",
    "www.flsenate.gov",
    "myfloridahouse.gov",
    "www.myfloridahouse.gov",
    "leg.state.fl.us",
    "www.leg.state.fl.us",
})
_FAVORABLE = frozenset({"favorable", "favorable_with_cs"})
_STATUS_ALIASES = {
    "fav": "favorable",
    "fav_cs": "favorable_with_cs",
    "favorable_cs": "favorable_with_cs",
    "unfav": "unfavorable",
    "tp": "temporarily_postponed",
    "nc": "not_considered",
}
_CHAMBERS = {"h": "house", "house": "house", "s": "senate", "senate": "senate"}
_BILL_NUMBER = re.compile(r"^((?:CS/)*)([HS])(B|CR|JR|M|R)\s*0*([1-9]\d{0,4})$")
_SESSION = re.compile(r"^\d{4}[A-Z]?$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_US_DATE = re.compile(r"^\d{2}/\d{2}/\d{4}$")


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _parse_bill_number(value: Any, label: str = "bill_number") -> dict[str, Any]:
    text = _text(value, label).upper()
    match = _BILL_NUMBER.match(text)
    if not match:
        raise ValueError(f"{label}: unrecognized Florida bill number {text!r}")
    prefixes, chamber, kind, number = match.groups()
    return {
        "chamber": _CHAMBERS[chamber.lower()],
        "bill_type": chamber + kind,
        "bill_number": int(number),
        "committee_substitute_count": prefixes.count("CS/"),
    }


def _same_bill(value: Any, bill: Mapping[str, Any], label: str) -> bool:
    other = _parse_bill_number(value, label)
    return (other["bill_type"], other["bill_number"]) == (bill["bill_type"], bill["bill_number"])


def _chamber(value: Any, label: str) -> str:
    chamber = _CHAMBERS.get(_text(value, label).lower())
    if chamber is None:
        raise ValueError(f"{label}: must be House or Senate")
    return chamber


def _date(value: Any, label: str) -> str:
    text = _text(value, label)
    try:
        if _ISO_DATE.match(text):
            return date.fromisoformat(text).isoformat()
        if _US_DATE.match(text):
            return datetime.strptime(text, "%m/%d/%Y").date().isoformat()
    except ValueError:
        pass
    raise ValueError(f"{label}: must be a YYYY-MM-DD or MM/DD/YYYY date")


def _status(value: Any, label: str) -> str:
    if value is None:
        return "referred"
    key = re.sub(r"[^a-z0-9]+", "_", _text(value, label).lower()).strip("_")
    status = _STATUS_ALIASES.get(key, key)
    if status not in COMMITTEE_STATUSES:
        raise ValueError(f"{label}: unsupported committee status {value!r}")
    return status


def _official_url(value: Any, session: str, number: int) -> str:
    if value is None:
        return f"https://www.flsenate.gov/Session/Bill/{session}/{number}"
    url = _text(value, "url")
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "") not in OFFICIAL_HOSTS:
        raise ValueError("url: must be an https URL on an official Florida Legislature host")
    return url


def _entries(value: Any, label: str) -> list[tuple[str, Mapping[str, Any]]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{label}: must be a list of objects")
    entries = []
    for index, entry in enumerate(value):
        entry_label = f"{label}[{index}]"
        if not isinstance(entry, Mapping):
            raise ValueError(f"{entry_label}: must be an object")
        entries.append((entry_label, entry))
    return entries


def _committee_references(value: Any, bill: Mapping[str, Any]) -> list[dict[str, Any]]:
    references = []
    seen_sequences = set()
    for position, (label, entry) in enumerate(_entries(value, "committee_references"), start=1):
        if "bill_number" in entry and not _same_bill(entry["bill_number"], bill, f"{label}.bill_number"):
            continue
        sequence = entry.get("sequence", position)
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise ValueError(f"{label}.sequence: must be a positive integer")
        if sequence in seen_sequences:
            raise ValueError(f"{label}.sequence: duplicate referral sequence {sequence}")
        seen_sequences.add(sequence)
        references.append({
            "sequence": sequence,
            "committee": _text(entry.get("committee"), f"{label}.committee"),
            "chamber": _chamber(entry.get("chamber"), f"{label}.chamber"),
            "status": _status(entry.get("status"), f"{label}.status"),
        })
    return sorted(references, key=lambda reference: reference["sequence"])


def _floor_calendar(value: Any, bill: Mapping[str, Any]) -> list[dict[str, str]]:
    entries = {}
    for label, entry in _entries(value, "floor_calendar"):
        if "bill_number" in entry and not _same_bill(entry["bill_number"], bill, f"{label}.bill_number"):
            continue
        item = {
            "date": _date(entry.get("date"), f"{label}.date"),
            "chamber": _chamber(entry.get("chamber"), f"{label}.chamber"),
            "calendar": _text(entry.get("calendar"), f"{label}.calendar"),
        }
        entries[(item["date"], item["chamber"], item["calendar"])] = item
    return [entries[key] for key in sorted(entries)]


def normalize_fl_bill(
    payload: Mapping[str, Any],
    *,
    committee_references: Sequence[Mapping[str, Any]] | None = None,
    floor_calendar: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize a Florida Legislature bill payload into a canonical record.

    ``payload`` needs ``session`` (e.g. ``"2024"`` or ``"2023C"``),
    ``bill_number`` (e.g. ``"CS/HB 7"``) and ``title``; ``url``,
    ``committee_references`` and ``floor_calendar`` are optional. The keyword
    arguments, when given, replace the corresponding payload entries.
    """
    if not isinstance(payload, Mapping):
        raise TypeError("payload: must be an object")
    session = _text(payload.get("session"), "session").upper()
    if not _SESSION.match(session):
        raise ValueError("session: must be a year with an optional special-session letter")
    bill = _parse_bill_number(payload.get("bill_number"))
    if committee_references is None:
        committee_references = payload.get("committee_references")
    if floor_calendar is None:
        floor_calendar = payload.get("floor_calendar")
    references = _committee_references(committee_references, bill)
    calendar = _floor_calendar(floor_calendar, bill)
    return {
        "bill_id": f"{JURISDICTION}:{session}:{bill['bill_type']}{bill['bill_number']}",
        "jurisdiction": JURISDICTION,
        "session": session,
        **bill,
        "display_number": f"{bill['bill_type']} {bill['bill_number']}",
        "title": _text(payload.get("title"), "title"),
        "official_url": _official_url(payload.get("url"), session, bill["bill_number"]),
        "committee_references": references,
        "floor_calendar": calendar,
        "metrics": {
            "committee_reference_count": len(references),
            "committee_references_acted_on": sum(r["status"] != "referred" for r in references),
            "favorable_report_count": sum(r["status"] in _FAVORABLE for r in references),
            "floor_calendar_count": len(calendar),
            "first_floor_date": calendar[0]["date"] if calendar else None,
            "last_floor_date": calendar[-1]["date"] if calendar else None,
        },
    }


def _by_bill_id(records: Any, label: str) -> dict[str, Mapping[str, Any]]:
    if isinstance(records, (str, bytes, Mapping)) or not isinstance(records, Iterable):
        raise TypeError(f"{label}: must be an iterable of normalized bill records")
    indexed = {}
    for index, record in enumerate(records):
        if not isinstance(record, Mapping) or not isinstance(record.get("bill_id"), str):
            raise ValueError(f"{label}[{index}]: must be a normalized bill record")
        if record["bill_id"] in indexed:
            raise ValueError(f"{label}[{index}]: duplicate bill_id {record['bill_id']!r}")
        indexed[record["bill_id"]] = record
    return indexed


def diff_fl_bills(
    before: Iterable[Mapping[str, Any]],
    after: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare two collections of normalized records keyed by ``bill_id``.

    Returns sorted ``added`` and ``removed`` bill IDs, ``changed`` entries
    listing each differing top-level field with its old and new value, and
    an ``unchanged_count``.
    """
    old = _by_bill_id(before, "before")
    new = _by_bill_id(after, "after")
    changed = []
    for bill_id in sorted(old.keys() & new.keys()):
        fields = sorted((old[bill_id].keys() | new[bill_id].keys()) - {"bill_id"})
        changes = [
            {"field": field, "before": old[bill_id].get(field), "after": new[bill_id].get(field)}
            for field in fields
            if old[bill_id].get(field) != new[bill_id].get(field)
        ]
        if changes:
            changed.append({"bill_id": bill_id, "changes": changes})
    common = len(old.keys() & new.keys())
    return {
        "added": sorted(new.keys() - old.keys()),
        "removed": sorted(old.keys() - new.keys()),
        "changed": changed,
        "unchanged_count": common - len(changed),
    }
