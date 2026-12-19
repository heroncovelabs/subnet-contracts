"""Filter and total ContractTrail federal contract awards by congressional district.

The public entry points are :class:`ContractAward` and
:func:`summarize_district_awards`.  Awards are kept for one pilot district from
:data:`PILOT_DISTRICTS` and may be narrowed further by awarding agency, NAICS
code prefix and a minimum obligation.  Obligations are totalled exactly with
:class:`decimal.Decimal`, and every listed award carries its USAspending
permalink so each figure can be checked against the public record.

Summaries are strictly factual: they report counts, totals and source links
only, and make no judgement about any recipient or awarding agency.

Matching rules
--------------
``district``
    ``"NY-18"``, ``"ny18"`` and ``"NY 18"`` are equivalent.  Wyoming's single
    at-large seat is ``"WY-AL"``; USAspending's ``"WY-00"`` is accepted too.
``agency``
    Exact name match ignoring case and repeated whitespace.
``naics``
    A 2 to 6 digit prefix, so ``"54"`` matches ``"541330"``.
``min_obligation``
    Inclusive lower bound; awards obligating exactly the threshold are kept.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

__all__ = [
    "PERMALINK_BASE",
    "PILOT_DISTRICTS",
    "ContractAward",
    "summarize_district_awards",
]

PERMALINK_BASE = "https://www.usaspending.gov/award/"

PILOT_DISTRICTS: tuple[str, ...] = ("NY-18", "NY-01", "NY-12", "SC-01", "WY-AL")

_DISTRICT_ALIASES: Mapping[str, str] = {"WY-00": "WY-AL"}
_DISTRICT_PATTERN = re.compile(r"^([A-Z]{2})[\s-]*(AL|\d{1,2})$")
_NAICS_PATTERN = re.compile(r"^\d{2,6}$")
_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


def _district(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("district must be a string")
    match = _DISTRICT_PATTERN.match(value.strip().upper())
    if match is None:
        raise ValueError(f"district is not a congressional district: {value!r}")
    state, seat = match.groups()
    code = f"{state}-{seat if seat == 'AL' else seat.zfill(2)}"
    code = _DISTRICT_ALIASES.get(code, code)
    if code not in PILOT_DISTRICTS:
        raise ValueError(f"district must be one of {', '.join(PILOT_DISTRICTS)}: {value!r}")
    return code


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return " ".join(value.split())


def _naics(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _NAICS_PATTERN.match(value.strip()):
        raise ValueError(f"{field} must be a string of 2 to 6 digits")
    return value.strip()


def _amount(value: Any, field: str) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{field} must be a Decimal, int or string, not {type(value).__name__}")
    if isinstance(value, str):
        value = value.strip().replace(",", "").removeprefix("$")
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{field} is not a number: {value!r}") from None
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite")
    if amount != amount.quantize(_CENT):
        raise ValueError(f"{field} must be a whole number of cents")
    return amount.quantize(_CENT)


@dataclass(frozen=True)
class ContractAward:
    """One federal contract award as recorded by USAspending.

    Fields are validated and normalized on construction: ``district`` becomes
    its canonical pilot code, text is whitespace-collapsed and ``obligation``
    becomes a cent-quantized :class:`~decimal.Decimal`.  Negative obligations
    are kept, as de-obligations are legitimate spending records.
    """

    award_id: str
    generated_internal_id: str
    recipient: str
    awarding_agency: str
    naics_code: str
    district: str
    obligation: Decimal

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        set_field(self, "award_id", _text(self.award_id, "award_id"))
        set_field(self, "generated_internal_id", _text(self.generated_internal_id, "generated_internal_id"))
        if any(char.isspace() or char in "/?#" for char in self.generated_internal_id):
            raise ValueError("generated_internal_id must not contain whitespace, '/', '?' or '#'")
        set_field(self, "recipient", _text(self.recipient, "recipient"))
        set_field(self, "awarding_agency", _text(self.awarding_agency, "awarding_agency"))
        set_field(self, "naics_code", _naics(self.naics_code, "naics_code"))
        set_field(self, "district", _district(self.district))
        set_field(self, "obligation", _amount(self.obligation, "obligation"))

    @property
    def permalink(self) -> str:
        """The award's public USAspending page."""
        return f"{PERMALINK_BASE}{self.generated_internal_id}"


def _award_row(award: ContractAward) -> dict[str, Any]:
    return {
        "award_id": award.award_id,
        "recipient": award.recipient,
        "awarding_agency": award.awarding_agency,
        "naics_code": award.naics_code,
        "obligation": award.obligation,
        "permalink": award.permalink,
    }


def _group(awards: list[ContractAward], key: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for award in awards:
        group = groups.setdefault(getattr(award, key), {"award_count": 0, "total_obligation": _ZERO})
        group["award_count"] += 1
        group["total_obligation"] += award.obligation
    return dict(sorted(groups.items()))


def _statement(district: str, count: int, total: Decimal) -> str:
    noun = "award" if count == 1 else "awards"
    sign = "-" if total < 0 else ""
    return f"{count} federal contract {noun} in {district} with {sign}${abs(total):,} obligated."


def summarize_district_awards(
    awards: Iterable[ContractAward],
    *,
    district: str,
    agency: str | None = None,
    naics: str | None = None,
    min_obligation: Any = None,
) -> dict[str, Any]:
    """Filter contract awards to one pilot district and total their obligations.

    Awards outside ``district`` are skipped; the optional ``agency``, ``naics``
    and ``min_obligation`` filters narrow the result further as described in
    the module docstring.  Returns a dictionary with ``district``, ``filters``
    (the normalized filters, ``None`` when unused), ``award_count``,
    ``total_obligation``, ``by_agency`` and ``by_naics`` (count and total per
    key, sorted by key), ``awards`` (rows with permalinks, sorted by obligation
    descending then ``award_id``) and a one-sentence factual ``statement``.

    Raises :class:`TypeError` for non-:class:`ContractAward` input and
    :class:`ValueError` for an invalid filter or a repeated
    ``generated_internal_id``.
    """
    if isinstance(awards, (Mapping, str, bytes, bytearray)):
        raise TypeError("awards must be an iterable of ContractAward")
    code = _district(district)
    agency_name = None if agency is None else _text(agency, "agency")
    agency_key = None if agency_name is None else agency_name.casefold()
    naics_prefix = None if naics is None else _naics(naics, "naics")
    threshold = None if min_obligation is None else _amount(min_obligation, "min_obligation")

    seen: set[str] = set()
    selected: list[ContractAward] = []
    for index, award in enumerate(awards):
        if not isinstance(award, ContractAward):
            raise TypeError(f"award {index} must be a ContractAward, not {type(award).__name__}")
        if award.generated_internal_id in seen:
            raise ValueError(f"award {index}: duplicate generated_internal_id {award.generated_internal_id!r}")
        seen.add(award.generated_internal_id)
        if (
            award.district == code
            and (agency_key is None or award.awarding_agency.casefold() == agency_key)
            and (naics_prefix is None or award.naics_code.startswith(naics_prefix))
            and (threshold is None or award.obligation >= threshold)
        ):
            selected.append(award)

    selected.sort(key=lambda a: (-a.obligation, a.award_id, a.generated_internal_id))
    total = sum((a.obligation for a in selected), _ZERO)
    return {
        "district": code,
        "filters": {
            "agency": agency_name,
            "naics": naics_prefix,
            "min_obligation": threshold,
        },
        "award_count": len(selected),
        "total_obligation": total,
        "by_agency": _group(selected, "awarding_agency"),
        "by_naics": _group(selected, "naics_code"),
        "awards": [_award_row(award) for award in selected],
        "statement": _statement(code, len(selected), total),
    }
