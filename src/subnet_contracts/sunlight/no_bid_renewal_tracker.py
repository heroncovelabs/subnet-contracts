"""Deterministic tracking of no-bid renewal chains in an award history.

The public entry points are :class:`RenewalLink` and
:func:`trackNoBidRenewals`.  A no-bid renewal is an award for a recurring
requirement that goes to the same vendor as the previous award for that
requirement without a competitive solicitation.  Consecutive no-bid renewals
form a chain that starts at the award they all renew.  Only the recorded
facts are measured; no judgement about any vendor or official is made.

Awards
------
Each award is a mapping with:

* ``id`` -- unique string or integer identifier;
* ``requirement`` -- non-empty name of the recurring need the award serves
  (for example a service line or commodity code);
* ``vendor`` -- non-empty vendor name;
* ``date`` -- :class:`~datetime.date`, :class:`~datetime.datetime` or ISO
  ``YYYY-MM-DD`` string;
* ``competitive`` -- :class:`bool`, ``True`` when the award followed a
  competitive solicitation.

Requirement and vendor names are compared case-insensitively with
surrounding and repeated internal whitespace ignored.

Options
-------
``options`` is an optional mapping with:

* ``max_gap_days`` -- largest number of days between an award and the award
  it renews, or ``None`` (the default) for no limit;
* ``min_renewals`` -- minimum number of no-bid renewals a chain needs to be
  reported, default ``1``.

Chains
------
Per requirement, awards are ordered by ``(date, id)``.  An award renews the
previous one when it is not competitive, names the same vendor and falls
within ``max_gap_days``.  A competitive award, a vendor change or a gap that
is too long ends the chain.  Links are returned ordered by requirement key,
chain origin date, chain origin id and position.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Mapping

__all__ = ["RenewalLink", "trackNoBidRenewals"]

DEFAULT_OPTIONS: dict[str, Any] = {"max_gap_days": None, "min_renewals": 1}


@dataclass(frozen=True)
class RenewalLink:
    """One no-bid renewal: ``award_id`` repeats the vendor of ``previous_award_id``.

    ``chain_id`` is the id of the award the chain started from and
    ``origin_competitive`` whether that award was competitively solicited.
    ``position`` is the 1-based place of the renewal in its chain and
    ``chain_length`` the number of renewals in the whole chain.
    """

    requirement: str
    vendor: str
    chain_id: str
    origin_competitive: bool
    position: int
    chain_length: int
    previous_award_id: str
    award_id: str
    previous_date: date
    award_date: date
    gap_days: int


@dataclass(frozen=True)
class _Award:
    award_id: str
    requirement_key: str
    requirement: str
    vendor_key: str
    vendor: str
    awarded_on: date
    competitive: bool


def _parse_name(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    name = " ".join(value.split())
    if not name:
        raise ValueError(f"{field} must not be blank")
    return name


def _parse_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} must be an ISO date: {value!r}") from None
    raise TypeError(f"{field} must be a date or ISO string, got {type(value).__name__}")


def _parse_award(index: int, award: Any) -> _Award:
    label = f"awards[{index}]"
    if not isinstance(award, Mapping):
        raise TypeError(f"{label} must be a mapping")
    for key in ("id", "requirement", "vendor", "date", "competitive"):
        if key not in award:
            raise ValueError(f"{label} must include {key!r}")

    award_id = award["id"]
    if isinstance(award_id, bool) or not isinstance(award_id, (str, int)):
        raise TypeError(f"{label}.id must be a string or int")
    award_id = str(award_id).strip()
    if not award_id:
        raise ValueError(f"{label}.id must not be blank")
    competitive = award["competitive"]
    if not isinstance(competitive, bool):
        raise TypeError(f"{label}.competitive must be a bool")

    requirement = _parse_name(award["requirement"], f"{label}.requirement")
    vendor = _parse_name(award["vendor"], f"{label}.vendor")
    return _Award(
        award_id=award_id,
        requirement_key=requirement.casefold(),
        requirement=requirement,
        vendor_key=vendor.casefold(),
        vendor=vendor,
        awarded_on=_parse_date(award["date"], f"{label}.date"),
        competitive=competitive,
    )


def _parse_options(options: Any) -> tuple[int | None, int]:
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        raise TypeError("options must be a mapping")
    unknown = sorted(set(options) - set(DEFAULT_OPTIONS))
    if unknown:
        raise ValueError(f"unknown option keys: {unknown}")

    merged = {**DEFAULT_OPTIONS, **options}
    max_gap_days = merged["max_gap_days"]
    if max_gap_days is not None:
        if isinstance(max_gap_days, bool) or not isinstance(max_gap_days, int):
            raise TypeError("options.max_gap_days must be an int or None")
        if max_gap_days < 0:
            raise ValueError("options.max_gap_days must not be negative")
    min_renewals = merged["min_renewals"]
    if isinstance(min_renewals, bool) or not isinstance(min_renewals, int):
        raise TypeError("options.min_renewals must be an int")
    if min_renewals < 1:
        raise ValueError("options.min_renewals must be at least 1")
    return max_gap_days, min_renewals


def _renews(previous: _Award, current: _Award, max_gap_days: int | None) -> bool:
    gap_days = (current.awarded_on - previous.awarded_on).days
    return (
        not current.competitive
        and current.vendor_key == previous.vendor_key
        and (max_gap_days is None or gap_days <= max_gap_days)
    )


def _build_chain(chain: list[_Award]) -> list[RenewalLink]:
    origin = chain[0]
    return [
        RenewalLink(
            requirement=origin.requirement,
            vendor=origin.vendor,
            chain_id=origin.award_id,
            origin_competitive=origin.competitive,
            position=position,
            chain_length=len(chain) - 1,
            previous_award_id=previous.award_id,
            award_id=current.award_id,
            previous_date=previous.awarded_on,
            award_date=current.awarded_on,
            gap_days=(current.awarded_on - previous.awarded_on).days,
        )
        for position, (previous, current) in enumerate(zip(chain, chain[1:]), start=1)
    ]


def trackNoBidRenewals(
    awards: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> list[RenewalLink]:
    """Return every no-bid renewal link in chains of at least ``min_renewals``."""
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")
    parsed = [_parse_award(index, award) for index, award in enumerate(awards)]
    max_gap_days, min_renewals = _parse_options(options)

    seen_ids: set[str] = set()
    by_requirement: dict[str, list[_Award]] = {}
    for award in parsed:
        if award.award_id in seen_ids:
            raise ValueError(f"duplicate award id {award.award_id!r}")
        seen_ids.add(award.award_id)
        by_requirement.setdefault(award.requirement_key, []).append(award)

    links: list[RenewalLink] = []
    for requirement_key in sorted(by_requirement):
        ordered = sorted(by_requirement[requirement_key], key=lambda a: (a.awarded_on, a.award_id))
        chain = [ordered[0]]
        for award in ordered[1:]:
            if _renews(chain[-1], award, max_gap_days):
                chain.append(award)
                continue
            if len(chain) > min_renewals:
                links.extend(_build_chain(chain))
            chain = [award]
        if len(chain) > min_renewals:
            links.extend(_build_chain(chain))
    return links
