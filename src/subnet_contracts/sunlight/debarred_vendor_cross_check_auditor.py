"""Audit public award recipients against an injected debarred-vendor list.

The public entry points are :class:`DebarredVendorMatch` and
:func:`auditDebarredVendorCrossCheck`.  The caller supplies the awards and the
debarred-vendor records; nothing is fetched and nothing is read from the
clock or the filesystem, so the result depends only on the inputs.  The audit
reports objective, rule-based matches and makes no judgement about the
jurisdiction, the vendor or any official.  Only the Python standard library
is used.

Awards
------
``awards`` is an iterable of mappings (any iterable is accepted; a mapping,
string or bytes object is rejected).  Each mapping describes one award:

* ``vendor`` (required) -- the recipient name.  Aliases, tried in order:
  ``vendor_name``, ``recipient``, ``recipient_name``, ``name``.  The name is
  whitespace-collapsed and recorded as given;
* ``award_id`` (optional) -- string or integer identifier, stripped.  Aliases:
  ``contract_id``, ``id``.  When supplied it must be unique across ``awards``;
* ``vendor_id`` (optional) -- a registry identifier such as a UEI or DUNS
  number.  Aliases: ``uei``, ``duns``, ``cage``.  ``vendor_id`` is recorded as
  given (stripped);
* ``award_date`` (optional) -- a :class:`~datetime.date` or ISO ``YYYY-MM-DD``
  string.  Alias: ``date``.

Debarred-vendor records
-----------------------
``debarred`` is an iterable of mappings in the same sense.  Each mapping
describes one exclusion:

* ``name`` (required) -- the excluded vendor name.  Aliases: ``vendor``,
  ``vendor_name``, ``excluded_name``;
* ``exclusion_id`` (optional) -- string or integer identifier, stripped.
  Aliases: ``record_id``, ``debarment_id``, ``id``.  When supplied it must be
  unique across ``debarred``;
* ``vendor_id`` (optional) -- the excluded vendor's registry identifier,
  same aliases as for an award;
* ``start_date`` (optional) -- first day of the inclusive exclusion window.
  Alias: ``effective_date``.  A missing start date leaves the window open in
  the past;
* ``end_date`` (optional) -- last day of the inclusive exclusion window.
  Alias: ``termination_date``.  A missing end date means the exclusion is
  indefinite;
* ``reason`` (optional, string) -- free text carried into matches,
  whitespace-collapsed (``None`` when omitted or blank).

Matching
--------
An award matches a debarred-vendor record when both carry a ``vendor_id`` and
the identifiers are equal ignoring case, giving ``match_type="vendor_id"``.
When both carry identifiers that differ, the identifiers are authoritative
and the pair never matches, even if the names are identical.  Otherwise the
pair matches when the normalized names are equal, giving ``match_type="name"``.

Names are normalized deterministically by :func:`normalize_vendor_name`:
Unicode NFKC normalization, case folding (so ``ß`` folds to ``ss``), treating
``&`` as ``and`` around spaced tokens, dropping punctuation (dots are removed
without splitting, so ``L.L.C.`` folds to ``llc``), dropping a leading
``the``, and dropping trailing corporate suffixes such as ``Inc``, ``LLC`` or
``Corp``.  A name made only of suffixes or stop words (for example
``"Company"``) keeps its tokens.

Each match records whether the exclusion was ``active`` on the award date,
with an inclusive window: ``True`` when the award date falls inside it (or
on its boundary), ``False`` when it falls outside, and ``None`` when the
award carries no date.

Matches are returned as a tuple in award input order and, for one award, in
debarred-vendor input order.  Malformed input raises :class:`TypeError`
(wrong type) or :class:`ValueError` (invalid value, missing name, duplicate
identifiers, an exclusion window ending before it starts).  Inputs are never
mutated, and the same input always yields equal matches.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

__all__ = [
    "DebarredVendorMatch",
    "auditDebarredVendorCrossCheck",
    "normalize_vendor_name",
]

_AWARD_NAME_FIELDS = ("vendor", "vendor_name", "recipient", "recipient_name", "name")
_AWARD_ID_FIELDS = ("award_id", "contract_id", "id")
_DEBARRED_NAME_FIELDS = ("name", "vendor", "vendor_name", "excluded_name")
_EXCLUSION_ID_FIELDS = ("exclusion_id", "record_id", "debarment_id", "id")
_VENDOR_ID_FIELDS = ("vendor_id", "uei", "duns", "cage")
_AWARD_DATE_FIELDS = ("award_date", "date")
_START_FIELDS = ("start_date", "effective_date")
_END_FIELDS = ("end_date", "termination_date")

#: Lower-case corporate suffixes dropped from the end of a vendor name when it
#: is normalized for comparison.
_CORPORATE_SUFFIXES = frozenset(
    {
        "co",
        "company",
        "corp",
        "corporation",
        "inc",
        "incorporated",
        "limited",
        "llc",
        "llp",
        "lp",
        "ltd",
        "plc",
        "pllc",
    }
)
# Stop words are dropped only from the edges of a name, and only while the
# name has other tokens left to compare.
_LEADING_STOP_WORDS = frozenset({"the"})
_TRAILING_STOP_WORDS = frozenset({"the", "and"})

_AMPERSAND = re.compile(r"&+")
_NON_ALNUM = re.compile(r"[^0-9a-z]+")


@dataclass(frozen=True)
class DebarredVendorMatch:
    """One awarded vendor matched to one debarred-vendor record.

    ``award_index`` and ``exclusion_index`` are the 0-based input positions,
    which always identify the pair even when no identifiers were supplied.
    Dates are ISO ``YYYY-MM-DD`` strings or ``None``.  ``match_type`` is
    ``"vendor_id"`` or ``"name"``.  ``normalized_name`` is the comparison key
    the two names agreed on.  ``active`` says whether the exclusion window
    covered the award date (``None`` when the award is undated).
    """

    award_index: int
    award_id: str | None
    vendor_name: str
    vendor_id: str | None
    award_date: str | None
    exclusion_index: int
    exclusion_id: str | None
    excluded_name: str
    excluded_vendor_id: str | None
    match_type: str
    normalized_name: str
    start_date: str | None
    end_date: str | None
    reason: str | None
    active: bool | None

    def to_dict(self) -> dict[str, Any]:
        """Return a plain, JSON-friendly dict of the match fields."""

        return {
            "award_index": self.award_index,
            "award_id": self.award_id,
            "vendor_name": self.vendor_name,
            "vendor_id": self.vendor_id,
            "award_date": self.award_date,
            "exclusion_index": self.exclusion_index,
            "exclusion_id": self.exclusion_id,
            "excluded_name": self.excluded_name,
            "excluded_vendor_id": self.excluded_vendor_id,
            "match_type": self.match_type,
            "normalized_name": self.normalized_name,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "reason": self.reason,
            "active": self.active,
        }


def normalize_vendor_name(name: str) -> str:
    """Return the deterministic comparison key for a vendor name.

    The name is folded with NFKC and case folding, ``&`` is read as ``and``,
    punctuation is dropped, and leading ``the`` plus trailing ``and`` and
    corporate suffixes are removed unless nothing else would be left.
    """

    if not isinstance(name, str):
        raise TypeError(f"name must be a string, got {type(name).__name__}")
    text = unicodedata.normalize("NFKC", name).casefold()
    text = _AMPERSAND.sub(" and ", text)
    # Dots are dropped rather than split on so "L.L.C." folds to "llc".
    tokens = _NON_ALNUM.sub(" ", text.replace(".", "")).split()
    if not tokens:
        return ""
    kept = list(tokens)
    while len(kept) > 1:
        if kept[0] in _LEADING_STOP_WORDS:
            kept = kept[1:]
        elif kept[-1] in _CORPORATE_SUFFIXES or kept[-1] in _TRAILING_STOP_WORDS:
            kept.pop()
        else:
            break
    # A name made only of suffixes or stop words (for example "Company" or
    # "The") keeps its tokens so it still compares as itself.
    return " ".join(kept)


def _first_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for field in fields:
        if field in mapping and mapping[field] is not None:
            return field, mapping[field]
    return None, None


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _clean_identifier(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field} must not be blank")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{field} must not contain control characters")
    return text


def _clean_name(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = _collapse(value)
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    return _collapse(value) or None


def _parse_date(value: Any, field: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{field} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{field} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _parse_entry(
    raw: Any,
    label: str,
    name_fields: tuple[str, ...],
    id_fields: tuple[str, ...],
    seen_ids: set[str],
) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping, got {type(raw).__name__}")
    for key in raw:
        if not isinstance(key, str):
            raise TypeError(f"{label} keys must be strings, got {type(key).__name__}")

    name_field, name_value = _first_present(raw, name_fields)
    if name_field is None:
        raise ValueError(f"{label} must include a name field: " + ", ".join(name_fields))
    name = _clean_name(name_value, f"{label}.{name_field}")
    normalizable = unicodedata.normalize("NFKC", name)
    normalized = normalize_vendor_name(name)
    if not normalized:
        raise ValueError(
            f"{label}.{name_field} has no letters or digits: {normalizable!r}"
        )

    id_field, id_value = _first_present(raw, id_fields)
    entry_id = None if id_field is None else _clean_identifier(id_value, f"{label}.{id_field}")
    if entry_id is not None:
        if entry_id in seen_ids:
            raise ValueError(f"{label}: duplicate {id_fields[0]} {entry_id!r}")
        seen_ids.add(entry_id)

    vendor_field, vendor_value = _first_present(raw, _VENDOR_ID_FIELDS)
    vendor_id = (
        None
        if vendor_field is None
        else _clean_identifier(vendor_value, f"{label}.{vendor_field}")
    )
    return {
        "id": entry_id,
        "name": name,
        "normalized": normalized,
        "vendor_id": vendor_id,
        "vendor_key": None if vendor_id is None else vendor_id.casefold(),
    }


def _parse_award(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    label = f"awards[{index}]"
    award = _parse_entry(raw, label, _AWARD_NAME_FIELDS, _AWARD_ID_FIELDS, seen_ids)
    date_field, date_value = _first_present(raw, _AWARD_DATE_FIELDS)
    award["award_date"] = (
        None if date_field is None else _parse_date(date_value, f"{label}.{date_field}")
    )
    return award


def _parse_exclusion(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    label = f"debarred[{index}]"
    record = _parse_entry(raw, label, _DEBARRED_NAME_FIELDS, _EXCLUSION_ID_FIELDS, seen_ids)
    start_field, start_value = _first_present(raw, _START_FIELDS)
    end_field, end_value = _first_present(raw, _END_FIELDS)
    start = None if start_field is None else _parse_date(start_value, f"{label}.{start_field}")
    end = None if end_field is None else _parse_date(end_value, f"{label}.{end_field}")
    if start is not None and end is not None and end < start:
        raise ValueError(
            f"{label}: exclusion window ends before it starts "
            f"({_iso(end)} is before {_iso(start)})"
        )
    record["start_date"] = start
    record["end_date"] = end
    record["reason"] = _optional_text(raw.get("reason"), f"{label}.reason")
    return record


def _match_type(award: Mapping[str, Any], record: Mapping[str, Any]) -> str | None:
    if award["vendor_key"] is not None and record["vendor_key"] is not None:
        return "vendor_id" if award["vendor_key"] == record["vendor_key"] else None
    if award["normalized"] == record["normalized"]:
        return "name"
    return None


def _is_active(award_date: date | None, record: Mapping[str, Any]) -> bool | None:
    if award_date is None:
        return None
    start, end = record["start_date"], record["end_date"]
    return (start is None or start <= award_date) and (end is None or award_date <= end)


def _parse_all(items: Any, name: str, parser: Any) -> list[dict[str, Any]]:
    if isinstance(items, (Mapping, str, bytes, bytearray)) or not isinstance(items, Iterable):
        raise TypeError(f"{name} must be an iterable of mappings")
    seen_ids: set[str] = set()
    return [parser(raw, index, seen_ids) for index, raw in enumerate(items)]


def auditDebarredVendorCrossCheck(
    awards: Iterable[Mapping[str, Any]],
    debarred: Iterable[Mapping[str, Any]],
) -> tuple[DebarredVendorMatch, ...]:
    """Cross-check ``awards`` recipients against ``debarred`` vendors.

    Both arguments are iterables of mappings as described in the module
    docstring.  Returns a tuple of :class:`DebarredVendorMatch`, one per
    matching award/debarred-vendor pair, ordered by award input position and
    then debarred-vendor input position.  The tuple is empty when no awarded
    vendor appears on the list.  The inputs are never mutated.
    """

    parsed_awards = _parse_all(awards, "awards", _parse_award)
    parsed_records = _parse_all(debarred, "debarred", _parse_exclusion)

    matches: list[DebarredVendorMatch] = []
    for award_index, award in enumerate(parsed_awards):
        for exclusion_index, record in enumerate(parsed_records):
            match_type = _match_type(award, record)
            if match_type is None:
                continue
            matches.append(
                DebarredVendorMatch(
                    award_index=award_index,
                    award_id=award["id"],
                    vendor_name=award["name"],
                    vendor_id=award["vendor_id"],
                    award_date=_iso(award["award_date"]),
                    exclusion_index=exclusion_index,
                    exclusion_id=record["id"],
                    excluded_name=record["name"],
                    excluded_vendor_id=record["vendor_id"],
                    match_type=match_type,
                    normalized_name=record["normalized"],
                    start_date=_iso(record["start_date"]),
                    end_date=_iso(record["end_date"]),
                    reason=record["reason"],
                    active=_is_active(award["award_date"], record),
                )
            )
    return tuple(matches)
