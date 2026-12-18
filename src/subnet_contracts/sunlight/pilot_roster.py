"""Canonical, locked pilot jurisdiction roster for Sunlight on Government.

The public entry points are :data:`PILOT_JURISDICTIONS`,
:func:`get_jurisdiction` and :func:`list_by_tier`.

The roster spans three tiers:

``local``
    Villages, towns, counties, community boards and city councils.
``state``
    State governments.
``federal``
    Congressional districts plus the two federal record feeds: RuleClock
    (Federal Register / Regulations.gov) and ContractTrail (USASpending).

Entries identify public bodies and record sources only; they carry no
personal names and no partisan labels.  The roster is immutable: it is a
tuple of frozen dataclasses, and its order is the canonical order used by
:func:`list_by_tier`.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Optional

__all__ = [
    "PILOT_JURISDICTIONS",
    "TIERS",
    "Jurisdiction",
    "get_jurisdiction",
    "list_by_tier",
]

TIERS: tuple[str, ...] = ("local", "state", "federal")


@dataclass(frozen=True)
class Jurisdiction:
    """One pilot jurisdiction or federal record feed.

    ``state`` is the two-letter USPS code, or ``None`` for nationwide feeds.
    """

    jurisdiction_id: str
    name: str
    tier: str
    kind: str
    state: Optional[str]


PILOT_JURISDICTIONS: tuple[Jurisdiction, ...] = (
    # Local / county
    Jurisdiction("ny-village-tuxedo-park", "Village of Tuxedo Park", "local", "village", "NY"),
    Jurisdiction("ny-town-tuxedo", "Town of Tuxedo", "local", "town", "NY"),
    Jurisdiction(
        "ny-town-east-hampton-montauk",
        "Montauk / Town of East Hampton",
        "local",
        "town",
        "NY",
    ),
    Jurisdiction("ny-county-suffolk", "Suffolk County", "local", "county", "NY"),
    Jurisdiction(
        "ny-nyc-cb7-upper-west-side",
        "Upper West Side, Manhattan Community Board 7",
        "local",
        "community_board",
        "NY",
    ),
    Jurisdiction("ny-nyc-city-council", "New York City Council", "local", "city_council", "NY"),
    Jurisdiction("sc-town-bluffton", "Town of Bluffton", "local", "town", "SC"),
    Jurisdiction("wy-town-jackson", "Town of Jackson", "local", "town", "WY"),
    Jurisdiction("wy-county-teton", "Teton County", "local", "county", "WY"),
    # State
    Jurisdiction("state-ny", "State of New York", "state", "state", "NY"),
    Jurisdiction("state-sc", "State of South Carolina", "state", "state", "SC"),
    Jurisdiction("state-fl", "State of Florida", "state", "state", "FL"),
    Jurisdiction("state-wy", "State of Wyoming", "state", "state", "WY"),
    # Federal
    Jurisdiction("cd-ny-18", "Congressional District NY-18", "federal", "congressional_district", "NY"),
    Jurisdiction("cd-ny-01", "Congressional District NY-01", "federal", "congressional_district", "NY"),
    Jurisdiction("cd-ny-12", "Congressional District NY-12", "federal", "congressional_district", "NY"),
    Jurisdiction("cd-sc-01", "Congressional District SC-01", "federal", "congressional_district", "SC"),
    Jurisdiction(
        "cd-wy-al",
        "Congressional District WY-AL (At-Large)",
        "federal",
        "congressional_district",
        "WY",
    ),
    Jurisdiction(
        "fed-ruleclock",
        "RuleClock (Federal Register / Regulations.gov)",
        "federal",
        "record_feed",
        None,
    ),
    Jurisdiction(
        "fed-contracttrail",
        "ContractTrail (USASpending.gov)",
        "federal",
        "record_feed",
        None,
    ),
)

_BY_ID: Mapping[str, Jurisdiction] = MappingProxyType(
    {j.jurisdiction_id: j for j in PILOT_JURISDICTIONS}
)


def get_jurisdiction(jurisdiction_id: Any) -> Jurisdiction:
    """Return the roster entry with exactly ``jurisdiction_id``.

    Raises :class:`TypeError` for a non-string id and :class:`KeyError` for an
    id that is not on the roster.
    """
    if not isinstance(jurisdiction_id, str):
        raise TypeError("jurisdiction_id: must be a string")
    try:
        return _BY_ID[jurisdiction_id]
    except KeyError:
        raise KeyError(f"unknown jurisdiction_id: {jurisdiction_id!r}") from None


def list_by_tier(tier: Any) -> tuple[Jurisdiction, ...]:
    """Return every roster entry in ``tier``, in canonical roster order.

    Raises :class:`TypeError` for a non-string tier and :class:`ValueError`
    for a tier not in :data:`TIERS`.
    """
    if not isinstance(tier, str):
        raise TypeError("tier: must be a string")
    if tier not in TIERS:
        raise ValueError(f"tier: must be one of {', '.join(TIERS)}")
    return tuple(j for j in PILOT_JURISDICTIONS if j.tier == tier)
