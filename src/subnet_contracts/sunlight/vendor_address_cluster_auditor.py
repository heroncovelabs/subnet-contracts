"""Cluster vendor records that share a normalized address.

The public entry points are :class:`AddressCluster` and
:func:`auditVendorAddressClusters`.  The caller supplies the vendor records;
nothing is fetched, so the result depends only on the inputs.  The auditor
reports objective shared-address facts and makes no judgement about any vendor.

Vendors
-------
``vendors`` is an iterable of mappings with a required ``name`` (aliases:
``vendor``, ``vendor_name``) and a required ``address`` (aliases:
``street``, ``street_address``).  Optional fields are ``vendor_id`` (aliases:
``id``), ``city``, ``state``, ``zip`` (aliases: ``zip_code``, ``postal_code``),
and the follow-on factors ``phone``, ``contact`` (aliases: ``owner``,
``principal``, ``officer``) and ``email``.  Vendor ids are unique when supplied.

Matching
--------
Addresses (street plus city, state and ZIP when given) are normalized by NFKC
folding, case folding, dropping punctuation, expanding street-type and
directional abbreviations (``St`` -> ``street``) and removing unit designators
(``Suite 4``, ``#12``), so units at one building cluster together.  Every
normalized address held by two or more vendors forms one cluster.  Inside a
cluster, follow-on factors held by two or more of its vendors are reported as
``shared_factors``; the ``severity`` is ``high`` with two or more shared
factors, ``medium`` with one and ``low`` with none.

Clusters are ordered by descending size then normalized address; indices,
ids and names keep input order.  Malformed input raises :class:`TypeError` or
:class:`ValueError`.  Inputs are never mutated.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "AddressCluster",
    "auditVendorAddressClusters",
]

_NAME_FIELDS = ("name", "vendor", "vendor_name")
_ADDRESS_FIELDS = ("address", "street", "street_address")
_ID_FIELDS = ("vendor_id", "id")
_ZIP_FIELDS = ("zip", "zip_code", "postal_code")
_CONTACT_FIELDS = ("contact", "owner", "principal", "officer")
_FACTORS = ("phone", "contact", "email")

_ABBREVIATIONS = {
    "st": "street",
    "str": "street",
    "ave": "avenue",
    "av": "avenue",
    "blvd": "boulevard",
    "rd": "road",
    "dr": "drive",
    "ln": "lane",
    "ct": "court",
    "pl": "place",
    "hwy": "highway",
    "pkwy": "parkway",
    "cir": "circle",
    "ter": "terrace",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
    "ne": "northeast",
    "nw": "northwest",
    "se": "southeast",
    "sw": "southwest",
}
_UNIT_WORDS = frozenset(
    {"suite", "ste", "unit", "apt", "apartment", "room", "rm", "floor", "fl", "bldg", "building", "#"}
)
_NON_ALNUM = re.compile(r"[^0-9a-z#]+")
_NON_DIGIT = re.compile(r"\D+")


@dataclass(frozen=True)
class AddressCluster:
    """Vendors sharing one normalized address.

    ``indices`` are 0-based input positions; ``vendor_ids`` lists supplied ids
    (vendors without one are skipped); ``vendor_names`` the names; and
    ``shared_factors`` pairs each follow-on factor held by two or more vendors
    with the sorted normalized values they share.
    """

    normalized_address: str
    indices: tuple[int, ...]
    vendor_ids: tuple[str, ...]
    vendor_names: tuple[str, ...]
    shared_factors: tuple[tuple[str, tuple[str, ...]], ...]
    severity: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "normalized_address": self.normalized_address,
            "indices": list(self.indices),
            "vendor_ids": list(self.vendor_ids),
            "vendor_names": list(self.vendor_names),
            "shared_factors": {k: list(v) for k, v in self.shared_factors},
            "severity": self.severity,
        }


def _first_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping and mapping[name] is not None:
            return name, mapping[name]
    return None, None


def _clean_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{field} must not contain control characters")
    return text


def _clean_id(value: Any, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{field} must be a string or integer identifier")
    text = _clean_text(str(value), field)
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _words(text: str) -> list[str]:
    folded = text.casefold().replace("#", " # ")
    return _NON_ALNUM.sub(" ", folded).split()


def _normalize_street(text: str) -> str:
    out: list[str] = []
    skip_next = False
    for word in _words(text):
        if skip_next:
            skip_next = False
            continue
        if word in _UNIT_WORDS:
            skip_next = True  # drop the designator and its unit identifier
            continue
        out.append(_ABBREVIATIONS.get(word, word))
    return " ".join(out)


def _normalize_zip(text: str) -> str:
    return _NON_DIGIT.sub("", text)[:5]


def _optional_text(record: Mapping[str, Any], fields: tuple[str, ...]) -> str:
    field, value = _first_present(record, fields)
    return "" if field is None else _clean_text(value, field)


def _factors(record: Mapping[str, Any]) -> dict[str, str]:
    factors: dict[str, str] = {}
    digits = _NON_DIGIT.sub("", _optional_text(record, ("phone",)))
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if digits:
        factors["phone"] = digits
    contact = " ".join(_words(_optional_text(record, _CONTACT_FIELDS)))
    if contact:
        factors["contact"] = contact
    email = _optional_text(record, ("email",)).casefold()
    if email:
        factors["email"] = email
    return factors


def auditVendorAddressClusters(vendors: Iterable[Mapping[str, Any]]) -> tuple[AddressCluster, ...]:
    """Return one :class:`AddressCluster` per address shared by 2+ vendors."""
    if isinstance(vendors, (str, bytes, Mapping)) or not isinstance(vendors, Iterable):
        raise TypeError("vendors must be an iterable of mappings")

    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, record in enumerate(vendors):
        if not isinstance(record, Mapping):
            raise TypeError(f"vendors[{index}] must be a mapping")
        name_field, raw_name = _first_present(record, _NAME_FIELDS)
        if name_field is None:
            raise ValueError(f"vendors[{index}] is missing a name")
        name = _clean_text(raw_name, name_field)
        if not name:
            raise ValueError(f"vendors[{index}] name must not be blank")
        addr_field, raw_addr = _first_present(record, _ADDRESS_FIELDS)
        if addr_field is None:
            raise ValueError(f"vendors[{index}] is missing an address")
        street = _normalize_street(_clean_text(raw_addr, addr_field))
        if not street:
            raise ValueError(f"vendors[{index}] address must not be blank")

        parts = [
            street,
            " ".join(_words(_optional_text(record, ("city",)))),
            " ".join(_words(_optional_text(record, ("state",)))),
            _normalize_zip(_optional_text(record, _ZIP_FIELDS)),
        ]
        address = ", ".join(p for p in parts if p)

        id_field, raw_id = _first_present(record, _ID_FIELDS)
        vendor_id = None
        if id_field is not None:
            vendor_id = _clean_id(raw_id, id_field)
            if vendor_id in seen_ids:
                raise ValueError(f"duplicate vendor id {vendor_id!r}")
            seen_ids.add(vendor_id)

        entries.append(
            {
                "index": index,
                "name": name,
                "id": vendor_id,
                "address": address,
                "factors": _factors(record),
            }
        )

    groups: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        groups.setdefault(entry["address"], []).append(entry)

    clusters: list[AddressCluster] = []
    for address, members in groups.items():
        if len(members) < 2:
            continue
        shared: list[tuple[str, tuple[str, ...]]] = []
        for factor in _FACTORS:
            counts: dict[str, int] = {}
            for member in members:
                value = member["factors"].get(factor)
                if value is not None:
                    counts[value] = counts.get(value, 0) + 1
            values = tuple(sorted(v for v, c in counts.items() if c >= 2))
            if values:
                shared.append((factor, values))
        severity = "high" if len(shared) >= 2 else "medium" if shared else "low"
        clusters.append(
            AddressCluster(
                normalized_address=address,
                indices=tuple(m["index"] for m in members),
                vendor_ids=tuple(m["id"] for m in members if m["id"] is not None),
                vendor_names=tuple(m["name"] for m in members),
                shared_factors=tuple(shared),
                severity=severity,
            )
        )
    clusters.sort(key=lambda c: (-len(c.indices), c.normalized_address))
    return tuple(clusters)
