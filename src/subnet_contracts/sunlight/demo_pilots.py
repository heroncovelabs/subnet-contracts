"""Illustrative before/after public-record snapshots for the pilot roster.

The public entry point is :func:`build_pilot_demo_snapshots`.  It returns a
fresh, JSON-serialisable dict describing one or more demo records for every
jurisdiction in :data:`~subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`.

Each item pairs a ``before`` and an ``after`` observation of the same public
record (an agenda, a docket, a bill status, a rulemaking comment window or a
federal award) and lists the record fields that differ between the two.
Federal congressional-district items are tagged with the RuleClock or
ContractTrail feed they come from.

The data is illustrative demo content shaped like real public records.  It
carries no personal names, no partisan labels and no commentary; it reads no
clock and performs no network access, so every call returns equal output.
"""

from __future__ import annotations

import copy
from typing import Any

from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

__all__ = ["DEMO_SCHEMA_VERSION", "build_pilot_demo_snapshots"]

DEMO_SCHEMA_VERSION = "1"

_NOTICE = (
    "Illustrative demo data shaped like public records; verify every value "
    "against the linked official source before relying on it."
)

# (retrieved_at, record) pair for one side of a before/after snapshot.
_Observation = tuple[str, dict[str, Any]]


def _item(
    jurisdiction_id: str,
    item_id: str,
    record_type: str,
    title: str,
    source_url: str,
    before: _Observation,
    after: _Observation,
    feed_id: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "item_id": item_id,
        "jurisdiction_id": jurisdiction_id,
        "record_type": record_type,
        "title": title,
        "source_url": source_url,
        "before": {"retrieved_at": before[0], "record": before[1]},
        "after": {"retrieved_at": after[0], "record": after[1]},
    }
    if feed_id is not None:
        item["feed_id"] = feed_id
    return item


def _ruleclock(
    district: str, item_id: str, title: str, docket: str,
    before: _Observation, after: _Observation,
) -> dict[str, Any]:
    return _item(
        district,
        item_id,
        "federal_rulemaking",
        title,
        f"https://www.regulations.gov/docket/{docket}",
        before,
        after,
        feed_id="fed-ruleclock",
    )


def _contracttrail(
    district: str, item_id: str, title: str, award: str,
    before: _Observation, after: _Observation,
) -> dict[str, Any]:
    return _item(
        district,
        item_id,
        "federal_award",
        title,
        f"https://www.usaspending.gov/award/{award}",
        before,
        after,
        feed_id="fed-contracttrail",
    )


_DEMO_ITEMS: tuple[dict[str, Any], ...] = (
    # Local / county
    _item(
        "ny-village-tuxedo-park",
        "tuxedo-park-bot-agenda-2026-11",
        "meeting_agenda",
        "Board of Trustees regular meeting agenda",
        "https://www.tuxedopark-ny.gov/agendas",
        ("2026-11-10T14:00:00Z", {
            "meeting_date": "2026-11-18",
            "agenda_items": 7,
            "status": "draft",
            "attachments": 2,
        }),
        ("2026-11-17T14:00:00Z", {
            "meeting_date": "2026-11-18",
            "agenda_items": 9,
            "status": "final",
            "attachments": 5,
        }),
    ),
    _item(
        "ny-town-tuxedo",
        "town-tuxedo-budget-2027",
        "budget",
        "Town Board preliminary vs. adopted 2027 budget",
        "https://www.tuxedogov.org/budget",
        ("2026-10-01T15:00:00Z", {
            "stage": "preliminary",
            "total_appropriations_usd": 14_250_000,
            "tax_levy_usd": 9_870_000,
            "public_hearing_date": "2026-11-05",
        }),
        ("2026-11-21T15:00:00Z", {
            "stage": "adopted",
            "total_appropriations_usd": 14_180_000,
            "tax_levy_usd": 9_820_000,
            "public_hearing_date": "2026-11-05",
        }),
    ),
    _item(
        "ny-town-east-hampton-montauk",
        "east-hampton-zba-montauk-2026-114",
        "permit_docket",
        "Zoning Board of Appeals application, Montauk hamlet",
        "https://ehamptonny.gov/zba",
        ("2026-09-02T13:00:00Z", {
            "application_no": "ZBA-2026-114",
            "hamlet": "Montauk",
            "status": "pending",
            "hearing_date": "2026-10-07",
        }),
        ("2026-10-21T13:00:00Z", {
            "application_no": "ZBA-2026-114",
            "hamlet": "Montauk",
            "status": "decision_filed",
            "hearing_date": "2026-10-07",
        }),
    ),
    _item(
        "ny-county-suffolk",
        "suffolk-legislature-resolution-2026-0931",
        "resolution",
        "County Legislature resolution status",
        "https://legis.suffolkcountyny.gov/resolutions",
        ("2026-09-15T16:00:00Z", {
            "resolution_no": "IR 0931-2026",
            "status": "in_committee",
            "committee": "Environment, Parks and Agriculture",
        }),
        ("2026-10-08T16:00:00Z", {
            "resolution_no": "IR 0931-2026",
            "status": "adopted",
            "committee": "Environment, Parks and Agriculture",
        }),
    ),
    _item(
        "ny-nyc-cb7-upper-west-side",
        "cb7-full-board-2026-12",
        "meeting_agenda",
        "Manhattan CB7 full board meeting agenda",
        "https://www.nyc.gov/site/manhattancb7/meetings/calendar.page",
        ("2026-11-25T17:00:00Z", {
            "meeting_date": "2026-12-02",
            "agenda_items": 11,
            "location": "virtual",
            "status": "draft",
        }),
        ("2026-12-01T17:00:00Z", {
            "meeting_date": "2026-12-02",
            "agenda_items": 12,
            "location": "hybrid",
            "status": "final",
        }),
    ),
    _item(
        "ny-nyc-city-council",
        "nyc-council-int-2026-0412",
        "legislation",
        "City Council introduction status",
        "https://legistar.council.nyc.gov/Legislation.aspx",
        ("2026-10-02T18:00:00Z", {
            "file_no": "Int 0412-2026",
            "status": "committee",
            "committee": "Transportation and Infrastructure",
            "version": "A",
        }),
        ("2026-11-13T18:00:00Z", {
            "file_no": "Int 0412-2026",
            "status": "enacted",
            "committee": "Transportation and Infrastructure",
            "version": "B",
        }),
    ),
    _item(
        "sc-town-bluffton",
        "bluffton-council-agenda-2026-12",
        "meeting_agenda",
        "Town Council regular meeting agenda",
        "https://www.townofbluffton.sc.gov/AgendaCenter",
        ("2026-12-03T15:00:00Z", {
            "meeting_date": "2026-12-09",
            "agenda_items": 14,
            "status": "draft",
            "attachments": 6,
        }),
        ("2026-12-08T15:00:00Z", {
            "meeting_date": "2026-12-09",
            "agenda_items": 14,
            "status": "amended",
            "attachments": 8,
        }),
    ),
    _item(
        "wy-town-jackson",
        "jackson-council-agenda-2026-12",
        "meeting_agenda",
        "Town Council regular meeting agenda",
        "https://www.jacksonwy.gov/AgendaCenter",
        ("2026-11-26T16:00:00Z", {
            "meeting_date": "2026-12-01",
            "agenda_items": 10,
            "status": "draft",
        }),
        ("2026-11-30T16:00:00Z", {
            "meeting_date": "2026-12-01",
            "agenda_items": 11,
            "status": "final",
        }),
    ),
    _item(
        "wy-county-teton",
        "teton-county-ldr-amendment-2026-07",
        "zoning_amendment",
        "Land Development Regulations text amendment",
        "https://www.tetoncountywy.gov/planning",
        ("2026-08-12T16:00:00Z", {
            "amendment_no": "AMD2026-0007",
            "stage": "planning_commission",
            "comment_deadline": "2026-09-10",
        }),
        ("2026-10-06T16:00:00Z", {
            "amendment_no": "AMD2026-0007",
            "stage": "board_of_county_commissioners",
            "comment_deadline": "2026-10-28",
        }),
    ),
    # State
    _item(
        "state-ny",
        "ny-senate-s-2026-4410",
        "state_bill",
        "New York Senate bill status",
        "https://www.nysenate.gov/legislation/bills/2025/S4410",
        ("2026-03-02T19:00:00Z", {
            "bill_no": "S4410",
            "status": "in_committee",
            "amendment": "original",
            "cosponsors": 4,
        }),
        ("2026-05-20T19:00:00Z", {
            "bill_no": "S4410",
            "status": "passed_senate",
            "amendment": "A",
            "cosponsors": 9,
        }),
    ),
    _item(
        "state-sc",
        "sc-house-h-2026-3921",
        "state_bill",
        "South Carolina House bill status",
        "https://www.scstatehouse.gov/billsearch.php",
        ("2026-02-10T17:00:00Z", {
            "bill_no": "H.3921",
            "status": "referred",
            "committee": "Ways and Means",
        }),
        ("2026-04-14T17:00:00Z", {
            "bill_no": "H.3921",
            "status": "passed_house",
            "committee": "Ways and Means",
        }),
    ),
    _item(
        "state-fl",
        "fl-senate-sb-2026-0718",
        "state_bill",
        "Florida Senate bill status",
        "https://www.flsenate.gov/Session/Bill/2026/718",
        ("2026-01-20T15:00:00Z", {
            "bill_no": "SB 718",
            "status": "filed",
            "committee_stops": 3,
            "fiscal_note": False,
        }),
        ("2026-03-04T15:00:00Z", {
            "bill_no": "SB 718",
            "status": "committee_substitute",
            "committee_stops": 2,
            "fiscal_note": True,
        }),
    ),
    _item(
        "state-wy",
        "wy-house-hb-2026-0057",
        "state_bill",
        "Wyoming House bill status",
        "https://wyoleg.gov/Legislation/2026/HB0057",
        ("2026-02-09T18:00:00Z", {
            "bill_no": "HB0057",
            "status": "introduced",
            "committee": "Travel, Recreation, Wildlife and Cultural Resources",
        }),
        ("2026-02-27T18:00:00Z", {
            "bill_no": "HB0057",
            "status": "passed_house",
            "committee": "Travel, Recreation, Wildlife and Cultural Resources",
        }),
    ),
    # Federal: RuleClock (comment windows) and ContractTrail (awards)
    _ruleclock(
        "cd-ny-18",
        "ny18-ruleclock-hudson-river-navigation",
        "Hudson River navigation safety zone rulemaking",
        "USCG-2026-0311",
        ("2026-06-01T12:00:00Z", {"comment_close": "2026-07-01", "comments_received": 18, "stage": "proposed_rule"}),
        ("2026-07-02T12:00:00Z", {"comment_close": "2026-07-31", "comments_received": 46, "stage": "comment_extended"}),
    ),
    _contracttrail(
        "cd-ny-18",
        "ny18-contracttrail-orange-county-facilities",
        "Facilities maintenance contract, Orange County NY",
        "CONT_AWD_W911SD26C0012",
        ("2026-04-01T12:00:00Z", {"obligated_usd": 3_400_000, "modifications": 0, "end_date": "2027-03-31"}),
        ("2026-09-30T12:00:00Z", {"obligated_usd": 3_950_000, "modifications": 2, "end_date": "2027-09-30"}),
    ),
    _ruleclock(
        "cd-ny-01",
        "ny01-ruleclock-atlantic-fisheries",
        "Atlantic fisheries management measures",
        "NOAA-NMFS-2026-0087",
        ("2026-05-12T12:00:00Z", {"comment_close": "2026-06-11", "comments_received": 112, "stage": "proposed_rule"}),
        ("2026-08-20T12:00:00Z", {"comment_close": "2026-06-11", "comments_received": 240, "stage": "final_rule"}),
    ),
    _contracttrail(
        "cd-ny-01",
        "ny01-contracttrail-shoreline-protection",
        "Shoreline protection project, Suffolk County NY",
        "CONT_AWD_W912DS26C0044",
        ("2026-03-15T12:00:00Z", {"obligated_usd": 12_600_000, "modifications": 1, "end_date": "2027-12-31"}),
        ("2026-10-15T12:00:00Z", {"obligated_usd": 12_600_000, "modifications": 3, "end_date": "2028-06-30"}),
    ),
    _ruleclock(
        "cd-ny-12",
        "ny12-ruleclock-transit-accessibility",
        "Transit station accessibility standards",
        "FTA-2026-0005",
        ("2026-07-08T12:00:00Z", {"comment_close": "2026-09-08", "comments_received": 64, "stage": "proposed_rule"}),
        ("2026-09-09T12:00:00Z", {"comment_close": "2026-09-08", "comments_received": 158, "stage": "comment_closed"}),
    ),
    _contracttrail(
        "cd-ny-12",
        "ny12-contracttrail-federal-building-hvac",
        "Federal building HVAC modernization, Manhattan",
        "CONT_AWD_47PC0326C0019",
        ("2026-02-02T12:00:00Z", {"obligated_usd": 8_100_000, "modifications": 0, "end_date": "2027-06-30"}),
        ("2026-08-03T12:00:00Z", {"obligated_usd": 8_740_000, "modifications": 1, "end_date": "2027-06-30"}),
    ),
    _ruleclock(
        "cd-sc-01",
        "sc01-ruleclock-coastal-flood-insurance",
        "Coastal flood insurance rate map revisions",
        "FEMA-2026-0021",
        ("2026-04-20T12:00:00Z", {"comment_close": "2026-07-19", "comments_received": 37, "stage": "proposed_rule"}),
        ("2026-07-20T12:00:00Z", {"comment_close": "2026-07-19", "comments_received": 91, "stage": "comment_closed"}),
    ),
    _contracttrail(
        "cd-sc-01",
        "sc01-contracttrail-harbor-dredging",
        "Harbor maintenance dredging, Charleston SC",
        "CONT_AWD_W912HN26C0031",
        ("2026-01-10T12:00:00Z", {"obligated_usd": 21_500_000, "modifications": 0, "end_date": "2026-12-31"}),
        ("2026-11-10T12:00:00Z", {"obligated_usd": 23_200_000, "modifications": 2, "end_date": "2027-04-30"}),
    ),
    _ruleclock(
        "cd-wy-al",
        "wyal-ruleclock-public-lands-grazing",
        "Public lands grazing administration rulemaking",
        "BLM-2026-0014",
        ("2026-03-03T12:00:00Z", {"comment_close": "2026-05-02", "comments_received": 205, "stage": "proposed_rule"}),
        ("2026-05-04T12:00:00Z", {"comment_close": "2026-06-01", "comments_received": 388, "stage": "comment_extended"}),
    ),
    _contracttrail(
        "cd-wy-al",
        "wyal-contracttrail-park-road-rehabilitation",
        "Park road rehabilitation, Teton County WY",
        "CONT_AWD_140P1526C0008",
        ("2026-05-01T12:00:00Z", {"obligated_usd": 6_750_000, "modifications": 0, "end_date": "2027-10-31"}),
        ("2026-10-01T12:00:00Z", {"obligated_usd": 6_750_000, "modifications": 1, "end_date": "2028-05-31"}),
    ),
)


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k))


def build_pilot_demo_snapshots() -> dict:
    """Return illustrative before/after snapshots for every pilot jurisdiction.

    The result is a fresh dict on every call (callers may mutate it freely)::

        {
            "schema_version": "1",
            "illustrative": True,
            "notice": "...",
            "jurisdictions": {
                "<jurisdiction_id>": {
                    "name": ..., "tier": ..., "state": ...,
                    "items": [ {item}, ... ],
                },
                ...
            },
        }

    ``jurisdictions`` follows canonical roster order.  The two federal record
    feeds (``fed-ruleclock`` and ``fed-contracttrail``) hold no items of their
    own; their items live under each congressional district and name the feed
    in ``feed_id``.  Every item has ``item_id``, ``jurisdiction_id``,
    ``record_type``, ``title``, ``source_url``, ``before`` and ``after``
    (each ``{"retrieved_at", "record"}``) and ``changed_fields``, the sorted
    record keys whose values differ between the two observations.
    """
    jurisdictions: dict[str, dict[str, Any]] = {}
    for jurisdiction in PILOT_JURISDICTIONS:
        jurisdictions[jurisdiction.jurisdiction_id] = {
            "name": jurisdiction.name,
            "tier": jurisdiction.tier,
            "state": jurisdiction.state,
            "items": [],
        }
    for template in _DEMO_ITEMS:
        item = copy.deepcopy(template)
        item["changed_fields"] = _changed_fields(
            item["before"]["record"], item["after"]["record"]
        )
        jurisdictions[item["jurisdiction_id"]]["items"].append(item)
    return {
        "schema_version": DEMO_SCHEMA_VERSION,
        "illustrative": True,
        "notice": _NOTICE,
        "jurisdictions": jurisdictions,
    }
