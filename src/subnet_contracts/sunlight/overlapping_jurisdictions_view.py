"""Show every overlapping body a resident answers to, from one location.

The public entry points are :func:`build_overlapping_jurisdictions_view` and
:func:`render_overlapping_jurisdictions_markdown`.

A resident's location (for example ``"Tuxedo Park"``, ``"Montauk"``,
``"Upper West Side"``, ``"Bluffton, SC"`` or ``"Jackson Hole, WY"``) is
resolved against the locked pilot roster in
:mod:`subnet_contracts.sunlight.pilot_roster` and expanded into every
overlapping body, grouped by level:

``local``
    Villages, towns, community boards and city councils.
``county``
    Counties (a county is a ``local`` roster tier entry of kind ``county``).
``state``
    The state government.
``federal``
    The congressional district plus the two nationwide federal record feeds
    (RuleClock and ContractTrail), which cover every US resident.

Resolution is exact after normalisation (case-folding, punctuation and
whitespace collapsing), never fuzzy, so the same location always yields the
same view.  A location may be qualified by state (``"Bluffton, SC"``) to
disambiguate; an unqualified name that matches places in more than one state
is reported as ambiguous instead of being guessed.  Unknown or blank
locations raise :class:`ValueError`.

The view carries public bodies and record sources only: no personal names,
no addresses and no partisan labels.  Every collection is emitted in a fixed
order (level order, then canonical roster order), so the same input produces
byte-identical JSON and markdown.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from subnet_contracts.canonical_json import canonical_dumps
from subnet_contracts.sunlight.pilot_roster import (
    PILOT_JURISDICTIONS,
    Jurisdiction,
    get_jurisdiction,
)

__all__ = [
    "LEVELS",
    "METHODOLOGY_VERSION",
    "NATIONWIDE_FEED_IDS",
    "build_overlapping_jurisdictions_view",
    "render_overlapping_jurisdictions_markdown",
    "view_json",
]

METHODOLOGY_VERSION = "sunlight.overlapping-jurisdictions-view.v1"

LEVELS: tuple[str, ...] = ("local", "county", "state", "federal")

LEVEL_LABELS: Mapping[str, str] = {
    "local": "Local",
    "county": "County",
    "state": "State",
    "federal": "Federal",
}

NATIONWIDE_FEED_IDS: tuple[str, ...] = ("fed-ruleclock", "fed-contracttrail")

_STATE_NAMES: Mapping[str, str] = {
    "NY": "new york",
    "SC": "south carolina",
    "FL": "florida",
    "WY": "wyoming",
}


@dataclass(frozen=True)
class _Place:
    """A residential area and every roster body (except nationwide) covering it."""

    key: str
    state: str
    aliases: tuple[str, ...]
    jurisdiction_ids: tuple[str, ...]


_PLACES: tuple[_Place, ...] = (
    _Place(
        "tuxedo-park",
        "NY",
        ("tuxedo park", "village of tuxedo park"),
        ("ny-village-tuxedo-park", "ny-town-tuxedo", "state-ny", "cd-ny-18"),
    ),
    _Place(
        "tuxedo-outside-village",
        "NY",
        ("tuxedo", "southfields"),
        ("ny-town-tuxedo", "state-ny", "cd-ny-18"),
    ),
    _Place(
        "east-hampton",
        "NY",
        ("montauk", "east hampton", "amagansett"),
        ("ny-town-east-hampton-montauk", "ny-county-suffolk", "state-ny", "cd-ny-01"),
    ),
    _Place(
        "upper-west-side",
        "NY",
        ("upper west side", "uws", "community board 7", "cb7"),
        ("ny-nyc-cb7-upper-west-side", "ny-nyc-city-council", "state-ny", "cd-ny-12"),
    ),
    _Place(
        "bluffton",
        "SC",
        ("bluffton",),
        ("sc-town-bluffton", "state-sc", "cd-sc-01"),
    ),
    _Place(
        "jackson",
        "WY",
        ("jackson", "jackson hole"),
        ("wy-town-jackson", "wy-county-teton", "state-wy", "cd-wy-al"),
    ),
    _Place(
        "teton-county-outside-jackson",
        "WY",
        ("wilson", "teton village", "moose", "kelly", "moran"),
        ("wy-county-teton", "state-wy", "cd-wy-al"),
    ),
    _Place("florida", "FL", (), ("state-fl",)),
)

_ROSTER_INDEX: Mapping[str, int] = {
    j.jurisdiction_id: i for i, j in enumerate(PILOT_JURISDICTIONS)
}

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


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


def _resolve_places(location: str) -> tuple[_Place, ...]:
    """Return the places matching ``location``; empty when nothing matches."""
    stripped = location.strip()
    normalized = _normalize(stripped)
    if not normalized:
        return ()

    name, sep, qualifier = stripped.rpartition(",")
    if sep:
        qualifier_state = _state_code(qualifier)
        if qualifier_state is not None:
            candidates = _NAME_INDEX.get(_normalize(name), ())
            return tuple(p for p in candidates if p.state == qualifier_state)

    state = _state_code(stripped)
    if state is not None:
        return tuple(p for p in _PLACES if p.state == state)

    return _NAME_INDEX.get(normalized, ())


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


def _cell(value: Any) -> str:
    """Escape untrusted text for a single-line markdown table cell."""
    text = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def build_overlapping_jurisdictions_view(location: Any) -> dict[str, Any]:
    """Return every overlapping pilot body for a resident's ``location``.

    The result has ``methodology_version``, ``location`` (the normalised
    query), ``places`` (the resolved place keys, in roster order), ``levels``
    (one entry per level in :data:`LEVELS` order, each with ``level``,
    ``label`` and its ``jurisdictions``) and ``jurisdictions`` (the flat list
    in level order, then canonical roster order).  Each jurisdiction item has
    ``jurisdiction_id``, ``name``, ``level``, ``tier``, ``kind`` and
    ``state``.

    Raises :class:`TypeError` for a non-string location and
    :class:`ValueError` for a blank, unknown or ambiguous location.
    """
    if not isinstance(location, str):
        raise TypeError("location: must be a string")
    normalized = _normalize(location)
    if not normalized:
        raise ValueError("location: must be a non-empty string")

    places = _resolve_places(location)
    if not places:
        raise ValueError(f"location: unknown location {location!r}")

    states = sorted({place.state for place in places})
    if len(states) > 1:
        raise ValueError(
            f"location: ambiguous location {location!r}; qualify it with a state "
            f"(one of {', '.join(states)})"
        )

    ids = {jid for place in places for jid in place.jurisdiction_ids}
    ids.update(NATIONWIDE_FEED_IDS)
    jurisdictions = sorted(
        (get_jurisdiction(jid) for jid in ids),
        key=lambda j: (LEVELS.index(_level(j)), _ROSTER_INDEX[j.jurisdiction_id]),
    )
    items = [_as_dict(j) for j in jurisdictions]

    levels = [
        {
            "level": level,
            "label": LEVEL_LABELS[level],
            "jurisdictions": [item for item in items if item["level"] == level],
        }
        for level in LEVELS
    ]

    return {
        "methodology_version": METHODOLOGY_VERSION,
        "location": normalized,
        "state": states[0],
        "places": [place.key for place in places],
        "levels": levels,
        "jurisdictions": items,
    }


def render_overlapping_jurisdictions_markdown(view: Mapping[str, Any]) -> str:
    """Render a view from :func:`build_overlapping_jurisdictions_view` as markdown.

    Raises :class:`TypeError` when ``view`` is not a mapping and
    :class:`ValueError` when it is not a view produced by
    :func:`build_overlapping_jurisdictions_view`.
    """
    if not isinstance(view, Mapping):
        raise TypeError("view: must be a mapping")
    if view.get("methodology_version") != METHODOLOGY_VERSION:
        raise ValueError("view: not an overlapping jurisdictions view")

    lines = [
        f"# Overlapping Jurisdictions: {_cell(view['location'])}",
        "",
        f"State: {_cell(view['state'])}",
        f"Places: {', '.join(_cell(place) for place in view['places'])}",
        f"Methodology: {_cell(view['methodology_version'])}",
        "",
        "| Level | Jurisdiction | Kind | State |",
        "| --- | --- | --- | --- |",
    ]
    for item in view["jurisdictions"]:
        lines.append(
            f"| {_cell(LEVEL_LABELS[item['level']])} | {_cell(item['name'])}"
            f" | {_cell(item['kind'])} | {_cell(item['state'] or 'nationwide')} |"
        )
    lines += ["", f"Total bodies: {len(view['jurisdictions'])}"]
    return "\n".join(lines) + "\n"


def view_json(view: Mapping[str, Any]) -> str:
    """Return the canonical JSON text of ``view``."""
    return canonical_dumps(view)
