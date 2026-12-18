"""Fetch federal awards from the USAspending.gov API v2 for ContractTrail.

The public entry points are :func:`build_award_search`,
:func:`normalize_award`, :func:`fetch_county_awards` and
:func:`fetch_pilot_awards`.

Awards are searched with ``POST /api/v2/search/spending_by_award/`` filtered by
place of performance to one of the locked pilot counties in
:data:`PILOT_COUNTIES`, identified by state code and three-digit county FIPS
code.  Results are paged until the API reports no further page, de-duplicated
by USAspending's ``generated_internal_id`` and sorted deterministically.

Network access goes through a *transport*: a callable taking ``(url, body)``,
where ``body`` is the JSON request object, and returning the decoded JSON
response object.  :func:`urllib_transport` is the stdlib default; tests pass
an in-memory transport so no request ever leaves the process.

Amounts are exact :class:`decimal.Decimal` values rendered as two-decimal
strings; floats from the API are converted through ``str`` so that
``1234.5`` becomes ``"1234.50"`` rather than a binary approximation.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "API_URL",
    "AWARD_GROUPS",
    "PILOT_COUNTIES",
    "PilotCounty",
    "UsaspendingError",
    "build_award_search",
    "fetch_county_awards",
    "fetch_pilot_awards",
    "normalize_award",
    "urllib_transport",
]

API_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"

AWARD_GROUPS: Mapping[str, tuple[str, ...]] = {
    "contracts": ("A", "B", "C", "D"),
    "idvs": ("IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"),
    "grants": ("02", "03", "04", "05"),
}

FIELDS: tuple[str, ...] = (
    "Award ID",
    "Recipient Name",
    "Award Amount",
    "Awarding Agency",
    "Awarding Sub Agency",
    "Start Date",
    "End Date",
    "Description",
    "generated_internal_id",
)

# USAspending search data begins with fiscal year 2008.
EARLIEST_DATE = date(2007, 10, 1)
MAX_PAGE_SIZE = 100

Transport = Callable[[str, Mapping[str, Any]], Any]


class UsaspendingError(RuntimeError):
    """The USAspending API could not be reached or returned a bad response."""


@dataclass(frozen=True)
class PilotCounty:
    """One locked pilot county, keyed by USPS state code and county FIPS."""

    county_id: str
    name: str
    state: str
    county_fips: str


PILOT_COUNTIES: tuple[PilotCounty, ...] = (
    PilotCounty("ny-county-orange", "Orange County, NY", "NY", "071"),
    PilotCounty("ny-county-suffolk", "Suffolk County, NY", "NY", "103"),
    PilotCounty("ny-county-new-york", "New York County (Manhattan), NY", "NY", "061"),
    PilotCounty("sc-county-beaufort", "Beaufort County, SC", "SC", "013"),
    PilotCounty("wy-county-teton", "Teton County, WY", "WY", "039"),
)

_BY_ID = {county.county_id: county for county in PILOT_COUNTIES}
_CENT = Decimal("0.01")


def _county(county_id: Any) -> PilotCounty:
    county = _BY_ID.get(county_id) if isinstance(county_id, str) else None
    if county is None:
        raise ValueError(f"county_id: must be one of {sorted(_BY_ID)}")
    return county


def _date(value: Any, label: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            pass
    raise ValueError(f"{label}: must be a date or YYYY-MM-DD string")


def _period(start_date: Any, end_date: Any) -> tuple[date, date]:
    start = _date(start_date, "start_date")
    end = _date(end_date, "end_date")
    if start < EARLIEST_DATE:
        raise ValueError(f"start_date: must not precede {EARLIEST_DATE.isoformat()}")
    if end < start:
        raise ValueError("end_date: must not precede start_date")
    return start, end


def _award_codes(award_group: Any) -> tuple[str, ...]:
    codes = AWARD_GROUPS.get(award_group) if isinstance(award_group, str) else None
    if codes is None:
        raise ValueError(f"award_group: must be one of {sorted(AWARD_GROUPS)}")
    return codes


def _positive_int(value: Any, label: str, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}: must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label}: must not exceed {maximum}")
    return value


def build_award_search(
    county_id: str,
    *,
    start_date: Any,
    end_date: Any,
    award_group: str = "contracts",
    page: int = 1,
    limit: int = MAX_PAGE_SIZE,
) -> dict:
    """Return the ``spending_by_award`` request body for one pilot county.

    The period is inclusive and filters on action date; ``award_group`` picks
    one family of award type codes from :data:`AWARD_GROUPS`, as the API does
    not allow mixing families in a single search.
    """
    county = _county(county_id)
    start, end = _period(start_date, end_date)
    return {
        "filters": {
            "award_type_codes": list(_award_codes(award_group)),
            "place_of_performance_locations": [
                {"country": "USA", "state": county.state, "county": county.county_fips}
            ],
            "time_period": [{"start_date": start.isoformat(), "end_date": end.isoformat()}],
        },
        "fields": list(FIELDS),
        "page": _positive_int(page, "page"),
        "limit": _positive_int(limit, "limit", MAX_PAGE_SIZE),
        "sort": "Award ID",
        "order": "asc",
        "subawards": False,
    }


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _text(value, label)


def _optional_date(value: Any, label: str) -> str | None:
    return None if value is None else _date(value, label).isoformat()


def _amount(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError("award.Award Amount: must be a number")
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError("award.Award Amount: must be a number") from None
    if not amount.is_finite():
        raise ValueError("award.Award Amount: must be finite")
    return str(amount.quantize(_CENT))


def normalize_award(result: Any, county_id: str) -> dict:
    """Normalize one ``spending_by_award`` result row for a pilot county.

    ``Award ID`` and ``generated_internal_id`` are required; other fields are
    optional and become ``None`` when absent or blank.  Negative amounts are
    kept, as de-obligations are legitimate federal spending records.
    """
    county = _county(county_id)
    if not isinstance(result, Mapping):
        raise ValueError("award: must be an object")
    internal_id = _text(result.get("generated_internal_id"), "award.generated_internal_id")
    start = _optional_date(result.get("Start Date"), "award.Start Date")
    end = _optional_date(result.get("End Date"), "award.End Date")
    if start is not None and end is not None and end < start:
        raise ValueError("award.End Date: must not precede Start Date")
    return {
        "award_id": _text(result.get("Award ID"), "award.Award ID"),
        "internal_id": internal_id,
        "url": f"https://www.usaspending.gov/award/{internal_id}",
        "county_id": county.county_id,
        "state": county.state,
        "county_fips": county.county_fips,
        "recipient": _optional_text(result.get("Recipient Name"), "award.Recipient Name"),
        "amount": _amount(result.get("Award Amount")),
        "awarding_agency": _optional_text(result.get("Awarding Agency"), "award.Awarding Agency"),
        "awarding_sub_agency": _optional_text(
            result.get("Awarding Sub Agency"), "award.Awarding Sub Agency"
        ),
        "start_date": start,
        "end_date": end,
        "description": _optional_text(result.get("Description"), "award.Description"),
    }


def urllib_transport(url: str, body: Mapping[str, Any], *, timeout: float = 30.0) -> Any:
    """POST ``body`` as JSON to ``url`` with :mod:`urllib` and decode the reply.

    Floats in the reply are decoded as :class:`~decimal.Decimal` so amounts
    stay exact.  Network, HTTP and decoding failures raise
    :class:`UsaspendingError`.
    """
    request = urllib.request.Request(
        url,
        data=json.dumps(body, sort_keys=True).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"), parse_float=Decimal)
    except urllib.error.HTTPError as exc:
        raise UsaspendingError(f"USAspending returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UsaspendingError(f"USAspending request failed: {exc}") from exc
    except (UnicodeDecodeError, ValueError) as exc:
        raise UsaspendingError("USAspending returned invalid JSON") from exc


def _page(response: Any) -> tuple[list, bool]:
    if not isinstance(response, Mapping):
        raise UsaspendingError("response: must be an object")
    results = response.get("results")
    if not isinstance(results, list):
        raise UsaspendingError("response.results: must be a list")
    metadata = response.get("page_metadata")
    if not isinstance(metadata, Mapping) or not isinstance(metadata.get("hasNext"), bool):
        raise UsaspendingError("response.page_metadata.hasNext: must be a boolean")
    return results, metadata["hasNext"]


def _sort_key(award: Mapping[str, Any]) -> tuple:
    return (award["start_date"] or "", award["award_id"], award["internal_id"])


def fetch_county_awards(
    county_id: str,
    *,
    start_date: Any,
    end_date: Any,
    award_group: str = "contracts",
    transport: Transport | None = None,
    limit: int = MAX_PAGE_SIZE,
    max_pages: int = 50,
) -> list[dict]:
    """Fetch and normalize every award for one pilot county and period.

    Pages are requested in order until ``hasNext`` is false.  Exceeding
    ``max_pages`` raises :class:`UsaspendingError` rather than silently
    returning a truncated list.  Awards repeated across pages are kept once,
    keyed by ``internal_id``; the result is sorted by start date, award id
    and internal id.
    """
    transport = urllib_transport if transport is None else transport
    _positive_int(max_pages, "max_pages")
    awards: dict[str, dict] = {}
    for page in range(1, max_pages + 1):
        body = build_award_search(
            county_id,
            start_date=start_date,
            end_date=end_date,
            award_group=award_group,
            page=page,
            limit=limit,
        )
        results, has_next = _page(transport(API_URL, body))
        for result in results:
            award = normalize_award(result, county_id)
            awards.setdefault(award["internal_id"], award)
        if not has_next:
            return sorted(awards.values(), key=_sort_key)
    raise UsaspendingError(f"{county_id}: more than {max_pages} pages of results")


def fetch_pilot_awards(
    *,
    start_date: Any,
    end_date: Any,
    award_group: str = "contracts",
    transport: Transport | None = None,
    limit: int = MAX_PAGE_SIZE,
    max_pages: int = 50,
) -> dict[str, list[dict]]:
    """Fetch awards for every pilot county, keyed by ``county_id``.

    Counties are queried in :data:`PILOT_COUNTIES` order and the returned
    mapping preserves that order.
    """
    return {
        county.county_id: fetch_county_awards(
            county.county_id,
            start_date=start_date,
            end_date=end_date,
            award_group=award_group,
            transport=transport,
            limit=limit,
            max_pages=max_pages,
        )
        for county in PILOT_COUNTIES
    }
