"""Cross-reference lobbyist disclosure filings against public contract awards.

The public entry points are :class:`LobbyistOverlapMatch` and
:func:`crossReferenceLobbyistDisclosures`.  The caller supplies the disclosure
filings and the contract awards; nothing is fetched, so the result depends only
on the inputs.  The cross-reference reports objective, rule-based overlaps
between lobbying clients and awarded vendors and makes no judgement about the
jurisdiction, the vendor, the lobbyist or any official.

Disclosures
-----------
``disclosures`` is an iterable of mappings, each with a required ``client``
name (aliases: ``client_name``, ``name``) and optional:

* ``filing_id`` (aliases: ``disclosure_id``, ``id``) -- unique when supplied;
* ``registrant`` (aliases: ``lobbyist``, ``firm``) -- the filer's name;
* ``client_id`` (aliases: ``vendor_id``, ``uei``) -- a registry identifier;
* ``agencies`` (alias: ``agency``) -- one agency name or an iterable of them,
  the agencies lobbied;
* ``period_start`` and ``period_end`` -- the inclusive reporting period as
  :class:`~datetime.date` or ISO ``YYYY-MM-DD`` strings; a missing start is
  open-ended in the past and a missing end is open-ended in the future.

Awards
------
``awards`` is an iterable of mappings, each with a required ``vendor`` name
(aliases: ``vendor_name``, ``name``) and optional:

* ``award_id`` (aliases: ``contract_id``, ``id``) -- unique when supplied;
* ``vendor_id`` (aliases: ``uei``, ``client_id``);
* ``agency`` (alias: ``awarding_agency``);
* ``award_date`` (alias: ``date``).

Matching
--------
A disclosure matches an award when both carry a registry identifier and the
identifiers are equal (case-insensitive), giving ``match_type="vendor_id"``.
When both carry identifiers that differ, the identifiers are authoritative
and the pair never matches.  Otherwise the pair matches when the normalized
client and vendor names are equal, giving ``match_type="name"``.  Names are
normalized by Unicode NFKC folding, case folding, treating ``&`` as ``and``,
dropping punctuation, a leading ``the`` and trailing corporate suffixes such
as ``Inc.``, ``LLC`` or ``Corp``.  Agency names are compared after NFKC
folding, case folding and whitespace collapsing.

Each match records:

* ``timing`` -- ``"before"``, ``"during"`` or ``"after"`` the reporting
  period for the award date, or ``None`` when the award is undated;
* ``agency_overlap`` -- ``True`` when the awarding agency is one of the
  lobbied agencies, ``False`` when both sides name agencies that differ, and
  ``None`` when either side names none.

Matches are returned in disclosure input order and, for one disclosure, in
award input order.  Malformed input raises :class:`TypeError` (wrong type) or
:class:`ValueError` (invalid value, missing name, duplicate identifiers,
period ending before it starts).  Inputs are never mutated.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

__all__ = [
    "LobbyistOverlapMatch",
    "crossReferenceLobbyistDisclosures",
]

_CLIENT_NAME_FIELDS = ("client", "client_name", "name")
_FILING_ID_FIELDS = ("filing_id", "disclosure_id", "id")
_REGISTRANT_FIELDS = ("registrant", "lobbyist", "firm")
_CLIENT_ID_FIELDS = ("client_id", "vendor_id", "uei")
_LOBBIED_AGENCY_FIELDS = ("agencies", "agency")
_VENDOR_NAME_FIELDS = ("vendor", "vendor_name", "name")
_AWARD_ID_FIELDS = ("award_id", "contract_id", "id")
_VENDOR_ID_FIELDS = ("vendor_id", "uei", "client_id")
_AWARDING_AGENCY_FIELDS = ("agency", "awarding_agency")
_AWARD_DATE_FIELDS = ("award_date", "date")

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
class LobbyistOverlapMatch:
    """One lobbyist disclosure matched to one contract award.

    ``disclosure_index`` and ``award_index`` are the 0-based input positions,
    which always identify the pair even when no identifiers were supplied.
    Dates are ISO ``YYYY-MM-DD`` strings or ``None``.  ``lobbied_agencies``
    keeps the disclosure's agencies in input order without duplicates.
    """

    disclosure_index: int
    filing_id: str | None
    registrant: str | None
    client_name: str
    client_id: str | None
    lobbied_agencies: tuple[str, ...]
    period_start: str | None
    period_end: str | None
    award_index: int
    award_id: str | None
    vendor_name: str
    vendor_id: str | None
    awarding_agency: str | None
    award_date: str | None
    match_type: str
    normalized_name: str
    timing: str | None
    agency_overlap: bool | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "disclosure_index": self.disclosure_index,
            "filing_id": self.filing_id,
            "registrant": self.registrant,
            "client_name": self.client_name,
            "client_id": self.client_id,
            "lobbied_agencies": list(self.lobbied_agencies),
            "period_start": self.period_start,
            "period_end": self.period_end,
            "award_index": self.award_index,
            "award_id": self.award_id,
            "vendor_name": self.vendor_name,
            "vendor_id": self.vendor_id,
            "awarding_agency": self.awarding_agency,
            "award_date": self.award_date,
            "match_type": self.match_type,
            "normalized_name": self.normalized_name,
            "timing": self.timing,
            "agency_overlap": self.agency_overlap,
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


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    return " ".join(value.split()) or None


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


def _normalize_entity_name(name: str) -> str:
    """Return the comparison key for a client or vendor name (see the module docstring)."""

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


def _agency_key(agency: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", agency).casefold().split())


def _parse_agencies(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    elif isinstance(value, (Mapping, bytes, bytearray)) or not isinstance(value, Iterable):
        raise TypeError(f"{field} must be a string or an iterable of strings")
    agencies: list[str] = []
    seen: set[str] = set()
    for position, item in enumerate(value):
        agency = _optional_text(item, f"{field}[{position}]")
        if agency is None:
            continue
        key = _agency_key(agency)
        if key not in seen:
            seen.add(key)
            agencies.append(agency)
    return tuple(agencies)


def _parse_entry(
    raw: Any,
    label: str,
    name_fields: tuple[str, ...],
    id_fields: tuple[str, ...],
    registry_fields: tuple[str, ...],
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
    normalized = _normalize_entity_name(name)
    if not normalized:
        raise ValueError(f"{label}.{name_field} has no letters or digits: {name_value!r}")

    id_field, id_value = _first_present(raw, id_fields)
    entry_id = None if id_field is None else _clean_identifier(id_value, f"{label}.{id_field}")
    if entry_id is not None:
        if entry_id in seen_ids:
            raise ValueError(f"{label}: duplicate {id_fields[0]} {entry_id!r}")
        seen_ids.add(entry_id)

    registry_field, registry_value = _first_present(raw, registry_fields)
    registry_id = (
        None
        if registry_field is None
        else _clean_identifier(registry_value, f"{label}.{registry_field}")
    )
    return {
        "id": entry_id,
        "name": name,
        "normalized": normalized,
        "registry_id": registry_id,
        "registry_key": None if registry_id is None else registry_id.casefold(),
    }


def _parse_disclosure(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    label = f"disclosures[{index}]"
    disclosure = _parse_entry(
        raw, label, _CLIENT_NAME_FIELDS, _FILING_ID_FIELDS, _CLIENT_ID_FIELDS, seen_ids
    )
    registrant_field, registrant_value = _first_present(raw, _REGISTRANT_FIELDS)
    disclosure["registrant"] = (
        None
        if registrant_field is None
        else _optional_text(registrant_value, f"{label}.{registrant_field}")
    )
    agency_field, agency_value = _first_present(raw, _LOBBIED_AGENCY_FIELDS)
    disclosure["agencies"] = (
        () if agency_field is None else _parse_agencies(agency_value, f"{label}.{agency_field}")
    )
    start = _parse_date(raw.get("period_start"), f"{label}.period_start")
    end = _parse_date(raw.get("period_end"), f"{label}.period_end")
    if start is not None and end is not None and end < start:
        raise ValueError(f"{label}: reporting period ends before it starts")
    disclosure["period_start"] = start
    disclosure["period_end"] = end
    return disclosure


def _parse_award(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    label = f"awards[{index}]"
    award = _parse_entry(
        raw, label, _VENDOR_NAME_FIELDS, _AWARD_ID_FIELDS, _VENDOR_ID_FIELDS, seen_ids
    )
    agency_field, agency_value = _first_present(raw, _AWARDING_AGENCY_FIELDS)
    award["agency"] = (
        None if agency_field is None else _optional_text(agency_value, f"{label}.{agency_field}")
    )
    date_field, date_value = _first_present(raw, _AWARD_DATE_FIELDS)
    award["award_date"] = (
        None if date_field is None else _parse_date(date_value, f"{label}.{date_field}")
    )
    return award


def _match_type(disclosure: Mapping[str, Any], award: Mapping[str, Any]) -> str | None:
    if disclosure["registry_key"] is not None and award["registry_key"] is not None:
        return "vendor_id" if disclosure["registry_key"] == award["registry_key"] else None
    if disclosure["normalized"] == award["normalized"]:
        return "name"
    return None


def _timing(award_date: date | None, disclosure: Mapping[str, Any]) -> str | None:
    if award_date is None:
        return None
    start, end = disclosure["period_start"], disclosure["period_end"]
    if start is not None and award_date < start:
        return "before"
    if end is not None and award_date > end:
        return "after"
    return "during"


def _agency_overlap(agencies: tuple[str, ...], awarding_agency: str | None) -> bool | None:
    if not agencies or awarding_agency is None:
        return None
    awarding_key = _agency_key(awarding_agency)
    return any(_agency_key(agency) == awarding_key for agency in agencies)


def _parse_all(items: Any, name: str, parser: Any) -> list[dict[str, Any]]:
    if isinstance(items, (Mapping, str, bytes, bytearray)) or not isinstance(items, Iterable):
        raise TypeError(f"{name} must be an iterable of mappings")
    seen_ids: set[str] = set()
    return [parser(raw, index, seen_ids) for index, raw in enumerate(items)]


def crossReferenceLobbyistDisclosures(
    disclosures: Iterable[Mapping[str, Any]],
    awards: Iterable[Mapping[str, Any]],
) -> tuple[LobbyistOverlapMatch, ...]:
    """Return every disclosure/award pair whose client is the awarded vendor.

    ``disclosures`` and ``awards`` are iterables of mappings as described in
    the module docstring.  Returns a tuple of :class:`LobbyistOverlapMatch`
    (empty when no lobbying client was awarded a contract), ordered by
    disclosure input position and then award input position.
    """

    parsed_disclosures = _parse_all(disclosures, "disclosures", _parse_disclosure)
    parsed_awards = _parse_all(awards, "awards", _parse_award)

    matches: list[LobbyistOverlapMatch] = []
    for disclosure_index, disclosure in enumerate(parsed_disclosures):
        for award_index, award in enumerate(parsed_awards):
            match_type = _match_type(disclosure, award)
            if match_type is None:
                continue
            matches.append(
                LobbyistOverlapMatch(
                    disclosure_index=disclosure_index,
                    filing_id=disclosure["id"],
                    registrant=disclosure["registrant"],
                    client_name=disclosure["name"],
                    client_id=disclosure["registry_id"],
                    lobbied_agencies=disclosure["agencies"],
                    period_start=_iso(disclosure["period_start"]),
                    period_end=_iso(disclosure["period_end"]),
                    award_index=award_index,
                    award_id=award["id"],
                    vendor_name=award["name"],
                    vendor_id=award["registry_id"],
                    awarding_agency=award["agency"],
                    award_date=_iso(award["award_date"]),
                    match_type=match_type,
                    normalized_name=disclosure["normalized"],
                    timing=_timing(award["award_date"], disclosure),
                    agency_overlap=_agency_overlap(disclosure["agencies"], award["agency"]),
                )
            )
    return tuple(matches)
