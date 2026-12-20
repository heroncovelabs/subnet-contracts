"""Detect vendor names shared by campaign-finance records and procurement awards.

The public entry points are :class:`VendorOverlapMatch` and
:func:`detectCampaignVendorOverlap`.  The caller supplies the campaign-finance
records and the awards; nothing is fetched, so the result depends only on the
inputs.  The detector reports objective name overlaps and makes no judgement
about any contributor, vendor, committee or official.

Campaign records
----------------
``campaignRecords`` is an iterable of mappings, each with a required ``name``
(aliases: ``contributor``, ``contributor_name``, ``payee``, ``vendor``) and an
optional ``record_id`` (aliases: ``transaction_id``, ``id``) that is unique
when supplied.

Awards
------
``awards`` is an iterable of mappings, each with a required ``vendor`` name
(aliases: ``vendor_name``, ``name``) and an optional ``award_id`` (aliases:
``contract_id``, ``id``) that is unique when supplied.

Matching
--------
Names are normalized by Unicode NFKC folding, case folding, treating ``&`` as
``and``, dropping punctuation, a leading ``the`` and trailing corporate
suffixes such as ``Inc.``, ``LLC`` or ``Corp``.  One match is reported per
normalized name that occurs on both sides, grouping every campaign record and
every award carrying that name.

Matches are ordered by normalized name; inside a match, indices, identifiers
and distinct original spellings keep input order.  Malformed input raises
:class:`TypeError` (wrong type) or :class:`ValueError` (invalid value, missing
name, duplicate identifiers).  Inputs are never mutated.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "VendorOverlapMatch",
    "detectCampaignVendorOverlap",
]

_CAMPAIGN_NAME_FIELDS = ("name", "contributor", "contributor_name", "payee", "vendor")
_CAMPAIGN_ID_FIELDS = ("record_id", "transaction_id", "id")
_AWARD_NAME_FIELDS = ("vendor", "vendor_name", "name")
_AWARD_ID_FIELDS = ("award_id", "contract_id", "id")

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
_NON_ALNUM = re.compile(r"[^0-9a-z]+")


@dataclass(frozen=True)
class VendorOverlapMatch:
    """One normalized vendor name found in both campaign records and awards.

    ``campaign_indices`` and ``award_indices`` are the 0-based input positions
    of every record carrying the name.  ``campaign_ids`` and ``award_ids``
    list the supplied identifiers of those records (records without one are
    skipped).  ``campaign_names`` and ``award_names`` are the distinct
    whitespace-collapsed spellings seen on each side.
    """

    normalized_name: str
    campaign_indices: tuple[int, ...]
    campaign_ids: tuple[str, ...]
    campaign_names: tuple[str, ...]
    award_indices: tuple[int, ...]
    award_ids: tuple[str, ...]
    award_names: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "normalized_name": self.normalized_name,
            "campaign_indices": list(self.campaign_indices),
            "campaign_ids": list(self.campaign_ids),
            "campaign_names": list(self.campaign_names),
            "award_indices": list(self.award_indices),
            "award_ids": list(self.award_ids),
            "award_names": list(self.award_names),
        }


def _first_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping and mapping[name] is not None:
            return name, mapping[name]
    return None, None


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
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _normalize_vendor_name(name: str) -> str:
    """Return the comparison key for a vendor name (see the module docstring)."""

    text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
    # Dots are dropped rather than split on so "L.L.C." folds to "llc".
    tokens = _NON_ALNUM.sub(" ", text.replace(".", "")).split()
    if len(tokens) > 1 and tokens[0] == "the":
        tokens = tokens[1:]
    stripped = list(tokens)
    while stripped and stripped[-1] in _CORPORATE_SUFFIXES:
        stripped.pop()
    # A name made only of suffixes (for example "Company") keeps its tokens.
    return " ".join(stripped or tokens)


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
    normalized = _normalize_vendor_name(name)
    if not normalized:
        raise ValueError(f"{label}.{name_field} has no letters or digits: {name_value!r}")

    id_field, id_value = _first_present(raw, id_fields)
    entry_id = None if id_field is None else _clean_identifier(id_value, f"{label}.{id_field}")
    if entry_id is not None:
        if entry_id in seen_ids:
            raise ValueError(f"{label}: duplicate {id_fields[0]} {entry_id!r}")
        seen_ids.add(entry_id)
    return {"id": entry_id, "name": name, "normalized": normalized}


def _parse_all(
    items: Any,
    label: str,
    name_fields: tuple[str, ...],
    id_fields: tuple[str, ...],
) -> list[dict[str, Any]]:
    if isinstance(items, (Mapping, str, bytes, bytearray)) or not isinstance(items, Iterable):
        raise TypeError(f"{label} must be an iterable of mappings")
    seen_ids: set[str] = set()
    return [
        _parse_entry(raw, f"{label}[{index}]", name_fields, id_fields, seen_ids)
        for index, raw in enumerate(items)
    ]


def _group_by_name(entries: list[dict[str, Any]]) -> dict[str, list[tuple[int, dict[str, Any]]]]:
    groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, entry in enumerate(entries):
        groups.setdefault(entry["normalized"], []).append((index, entry))
    return groups


def _summarize(
    group: list[tuple[int, dict[str, Any]]],
) -> tuple[tuple[int, ...], tuple[str, ...], tuple[str, ...]]:
    indices = tuple(index for index, _ in group)
    ids = tuple(entry["id"] for _, entry in group if entry["id"] is not None)
    names = tuple(dict.fromkeys(entry["name"] for _, entry in group))
    return indices, ids, names


def detectCampaignVendorOverlap(
    campaignRecords: Iterable[Mapping[str, Any]],
    awards: Iterable[Mapping[str, Any]],
) -> tuple[VendorOverlapMatch, ...]:
    """Return one match per normalized vendor name present on both sides.

    ``campaignRecords`` and ``awards`` are iterables of mappings as described
    in the module docstring.  Returns a tuple of :class:`VendorOverlapMatch`
    (empty when no name overlaps), ordered by normalized name.
    """

    campaign_groups = _group_by_name(
        _parse_all(campaignRecords, "campaignRecords", _CAMPAIGN_NAME_FIELDS, _CAMPAIGN_ID_FIELDS)
    )
    award_groups = _group_by_name(
        _parse_all(awards, "awards", _AWARD_NAME_FIELDS, _AWARD_ID_FIELDS)
    )

    matches: list[VendorOverlapMatch] = []
    for normalized in sorted(campaign_groups.keys() & award_groups.keys()):
        campaign_indices, campaign_ids, campaign_names = _summarize(campaign_groups[normalized])
        award_indices, award_ids, award_names = _summarize(award_groups[normalized])
        matches.append(
            VendorOverlapMatch(
                normalized_name=normalized,
                campaign_indices=campaign_indices,
                campaign_ids=campaign_ids,
                campaign_names=campaign_names,
                award_indices=award_indices,
                award_ids=award_ids,
                award_names=award_names,
            )
        )
    return tuple(matches)
