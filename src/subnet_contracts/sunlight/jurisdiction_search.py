"""Resolve a ZIP code or place name to every applicable pilot feed.

The public entry point is :func:`lookup_jurisdictions_by_zip_or_name`.  A
query is resolved to one or more pilot *places* (the smallest areas a
resident can live in, such as Montauk or the Upper West Side), and the result
is the union of the roster feeds covering those places plus the nationwide
federal record feeds.

Supported query forms, tried in this order:

- a five-digit ZIP code, optionally ZIP+4 (``"10024"``, ``"10024-1234"``);
- a congressional district (``"NY-18"``, ``"ny 1"``, ``"WY-AL"``);
- a two-letter state code or full state name (``"WY"``, ``"South Carolina"``);
- a place alias or roster name (``"Tuxedo Park"``, ``"Jackson Hole"``,
  ``"Suffolk County"``), optionally qualified by state
  (``"Bluffton, SC"``).

Matching is exact after normalisation (case-folding, punctuation and
whitespace collapsing), never fuzzy, so the same query always yields the same
list.  Results are ordered by level (local, county, state, federal) and then
by canonical roster order.  Unknown or blank queries return an empty list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from subnet_contracts.sunlight.pilot_roster import (
    PILOT_JURISDICTIONS,
    Jurisdiction,
    get_jurisdiction,
)

__all__ = ["LEVELS", "lookup_jurisdictions_by_zip_or_name"]

LEVELS: tuple[str, ...] = ("local", "county", "state", "federal")

NATIONWIDE_FEED_IDS: tuple[str, ...] = ("fed-ruleclock", "fed-contracttrail")

_STATE_NAMES: Mapping[str, str] = {
    "NY": "new york",
    "SC": "south carolina",
    "FL": "florida",
    "WY": "wyoming",
}


@dataclass(frozen=True)
class _Place:
    """A residential area and every roster feed (except nationwide) covering it."""

    key: str
    state: str
    aliases: tuple[str, ...]
    zips: tuple[str, ...]
    jurisdiction_ids: tuple[str, ...]


_PLACES: tuple[_Place, ...] = (
    _Place(
        "tuxedo-park",
        "NY",
        ("tuxedo park",),
        ("10987",),
        ("ny-village-tuxedo-park", "ny-town-tuxedo", "state-ny", "cd-ny-18"),
    ),
    _Place(
        "tuxedo-outside-village",
        "NY",
        ("tuxedo", "southfields"),
        ("10987", "10975"),
        ("ny-town-tuxedo", "state-ny", "cd-ny-18"),
    ),
    _Place(
        "east-hampton",
        "NY",
        ("montauk", "east hampton", "amagansett"),
        ("11954", "11937", "11930"),
        ("ny-town-east-hampton-montauk", "ny-county-suffolk", "state-ny", "cd-ny-01"),
    ),
    _Place(
        "upper-west-side",
        "NY",
        ("upper west side", "uws", "community board 7", "cb7"),
        ("10023", "10024", "10025", "10069"),
        ("ny-nyc-cb7-upper-west-side", "ny-nyc-city-council", "state-ny", "cd-ny-12"),
    ),
    _Place(
        "bluffton",
        "SC",
        ("bluffton",),
        ("29909", "29910"),
        ("sc-town-bluffton", "state-sc", "cd-sc-01"),
    ),
    _Place(
        "jackson",
        "WY",
        ("jackson", "jackson hole"),
        ("83001", "83002"),
        ("wy-town-jackson", "wy-county-teton", "state-wy", "cd-wy-al"),
    ),
    _Place(
        "teton-county-outside-jackson",
        "WY",
        ("jackson hole", "wilson", "teton village", "moose", "kelly", "moran"),
        ("83001", "83011", "83012", "83013", "83014", "83025"),
        ("wy-county-teton", "state-wy", "cd-wy-al"),
    ),
    _Place("florida", "FL", (), (), ("state-fl",)),
)

_ZIP_RE = re.compile(r"^(\d{5})(?:-\d{4})?$")
_DISTRICT_RE = re.compile(r"^([a-z]{2})-?(\d{1,2}|al)$")
_ROSTER_INDEX: Mapping[str, int] = {
    j.jurisdiction_id: i for i, j in enumerate(PILOT_JURISDICTIONS)
}


def _normalize(text: str) -> str:
    """Case-fold and collapse every run of non-alphanumerics to one space."""
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.casefold()).split())


def _state_code(text: str) -> str | None:
    """Return the USPS code for a pilot state code or name, else ``None``."""
    normalized = _normalize(text)
    if normalized.upper() in _STATE_NAMES:
        return normalized.upper()
    for code, name in _STATE_NAMES.items():
        if normalized == name:
            return code
    return None


def _build_name_index() -> dict[str, tuple[_Place, ...]]:
    index: dict[str, list[_Place]] = {}
    for place in _PLACES:
        names = list(place.aliases)
        names.extend(get_jurisdiction(jid).name for jid in place.jurisdiction_ids)
        for name in names:
            bucket = index.setdefault(_normalize(name), [])
            if place not in bucket:
                bucket.append(place)
    return {name: tuple(places) for name, places in index.items()}


_NAME_INDEX: Mapping[str, tuple[_Place, ...]] = _build_name_index()


def _resolve_places(query: str) -> tuple[_Place, ...]:
    stripped = query.strip()
    zip_match = _ZIP_RE.match(stripped)
    if zip_match:
        return tuple(p for p in _PLACES if zip_match.group(1) in p.zips)

    normalized = _normalize(stripped)
    district_match = _DISTRICT_RE.match(normalized.replace(" ", "-"))
    if district_match and district_match.group(1).upper() in _STATE_NAMES:
        state, number = district_match.groups()
        suffix = "al" if number == "al" else number.zfill(2)
        district_id = f"cd-{state}-{suffix}"
        return tuple(p for p in _PLACES if district_id in p.jurisdiction_ids)

    state = _state_code(stripped)
    if state is not None:
        return tuple(p for p in _PLACES if p.state == state)

    if normalized in _NAME_INDEX:
        return _NAME_INDEX[normalized]

    name, sep, qualifier = stripped.rpartition(",")
    qualifier_state = _state_code(qualifier) if sep else None
    if qualifier_state is not None:
        candidates = _NAME_INDEX.get(_normalize(name), ())
        return tuple(p for p in candidates if p.state == qualifier_state)
    return ()


def _level(jurisdiction: Jurisdiction) -> str:
    return "county" if jurisdiction.kind == "county" else jurisdiction.tier


def _as_dict(jurisdiction: Jurisdiction) -> dict[str, Any]:
    return {
        "jurisdiction_id": jurisdiction.jurisdiction_id,
        "name": jurisdiction.name,
        "level": _level(jurisdiction),
        "tier": jurisdiction.tier,
        "kind": jurisdiction.kind,
        "state": jurisdiction.state,
    }


def lookup_jurisdictions_by_zip_or_name(query: Any) -> list[dict[str, Any]]:
    """Return every pilot feed applicable to ``query``.

    Each item has ``jurisdiction_id``, ``name``, ``level`` (one of
    :data:`LEVELS`), ``tier``, ``kind`` and ``state``.  A query that matches
    at least one place also yields the nationwide federal record feeds.
    Returns an empty list when nothing matches.

    Raises :class:`TypeError` for a non-string query.
    """
    if not isinstance(query, str):
        raise TypeError("query: must be a string")
    places = _resolve_places(query)
    if not places:
        return []
    ids = {jid for place in places for jid in place.jurisdiction_ids}
    ids.update(NATIONWIDE_FEED_IDS)
    jurisdictions = sorted(
        (get_jurisdiction(jid) for jid in ids),
        key=lambda j: (LEVELS.index(_level(j)), _ROSTER_INDEX[j.jurisdiction_id]),
    )
    return [_as_dict(j) for j in jurisdictions]
