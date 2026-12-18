import copy
import io
import json
import urllib.error
from datetime import date
from decimal import Decimal

import pytest

from subnet_contracts.sunlight import usaspending_fetcher
from subnet_contracts.sunlight.usaspending_fetcher import (
    API_URL,
    AWARD_GROUPS,
    PILOT_COUNTIES,
    UsaspendingError,
    build_award_search,
    fetch_county_awards,
    fetch_pilot_awards,
    normalize_award,
    urllib_transport,
)

PERIOD = {"start_date": "2024-10-01", "end_date": "2025-09-30"}


def result(award_id="W912DS-24-C-0001", internal_id=None, **overrides):
    row = {
        "Award ID": award_id,
        "Recipient Name": "  Hudson   Valley Builders LLC ",
        "Award Amount": 1234.5,
        "Awarding Agency": "Department of Defense",
        "Awarding Sub Agency": "Department of the Army",
        "Start Date": "2024-11-01",
        "End Date": "2025-06-30",
        "Description": "LEVEE  REPAIR",
        "generated_internal_id": internal_id or f"CONT_AWD_{award_id}_9700",
    }
    row.update(overrides)
    return row


def response(results, has_next=False, page=1):
    return {
        "limit": 100,
        "results": results,
        "page_metadata": {"page": page, "hasNext": has_next},
    }


class FakeTransport:
    def __init__(self, pages):
        self.pages = {key: list(value) for key, value in pages.items()}
        self.calls = []

    def __call__(self, url, body):
        self.calls.append((url, copy.deepcopy(body)))
        location = body["filters"]["place_of_performance_locations"][0]
        return self.pages[(location["state"], location["county"])].pop(0)


def test_pilot_counties_are_locked():
    assert [(c.county_id, c.state, c.county_fips) for c in PILOT_COUNTIES] == [
        ("ny-county-orange", "NY", "071"),
        ("ny-county-suffolk", "NY", "103"),
        ("ny-county-new-york", "NY", "061"),
        ("sc-county-beaufort", "SC", "013"),
        ("wy-county-teton", "WY", "039"),
    ]
    with pytest.raises(AttributeError):
        PILOT_COUNTIES[0].state = "NJ"


def test_build_award_search_body():
    body = build_award_search("wy-county-teton", **PERIOD, page=2, limit=25)
    assert body == {
        "filters": {
            "award_type_codes": ["A", "B", "C", "D"],
            "place_of_performance_locations": [
                {"country": "USA", "state": "WY", "county": "039"}
            ],
            "time_period": [{"start_date": "2024-10-01", "end_date": "2025-09-30"}],
        },
        "fields": list(usaspending_fetcher.FIELDS),
        "page": 2,
        "limit": 25,
        "sort": "Award ID",
        "order": "asc",
        "subawards": False,
    }
    json.dumps(body)


def test_build_award_search_accepts_dates_and_groups():
    body = build_award_search(
        "sc-county-beaufort",
        start_date=date(2024, 1, 1),
        end_date=date(2024, 1, 1),
        award_group="grants",
    )
    assert body["filters"]["award_type_codes"] == list(AWARD_GROUPS["grants"])
    assert body["filters"]["time_period"] == [
        {"start_date": "2024-01-01", "end_date": "2024-01-01"}
    ]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"county_id": "nj-county-bergen"}, "county_id"),
        ({"county_id": None}, "county_id"),
        ({"start_date": "2024-13-01"}, "start_date"),
        ({"start_date": 20240101}, "start_date"),
        ({"start_date": "2007-09-30"}, "start_date"),
        ({"end_date": "2024-09-30"}, "end_date"),
        ({"award_group": "loans"}, "award_group"),
        ({"page": 0}, "page"),
        ({"page": True}, "page"),
        ({"limit": 101}, "limit"),
        ({"limit": "10"}, "limit"),
    ],
)
def test_build_award_search_rejects_bad_input(kwargs, message):
    args = {"county_id": "ny-county-orange", **PERIOD, **kwargs}
    with pytest.raises(ValueError, match=message):
        build_award_search(args.pop("county_id"), **args)


def test_normalize_award_happy_path():
    award = normalize_award(result(), "ny-county-orange")
    assert award == {
        "award_id": "W912DS-24-C-0001",
        "internal_id": "CONT_AWD_W912DS-24-C-0001_9700",
        "url": "https://www.usaspending.gov/award/CONT_AWD_W912DS-24-C-0001_9700",
        "county_id": "ny-county-orange",
        "state": "NY",
        "county_fips": "071",
        "recipient": "Hudson Valley Builders LLC",
        "amount": "1234.50",
        "awarding_agency": "Department of Defense",
        "awarding_sub_agency": "Department of the Army",
        "start_date": "2024-11-01",
        "end_date": "2025-06-30",
        "description": "LEVEE REPAIR",
    }


@pytest.mark.parametrize(
    "value, expected",
    [
        (0.1, "0.10"),
        (Decimal("99.999"), "100.00"),
        (500, "500.00"),
        ("-25.5", "-25.50"),
        (None, None),
    ],
)
def test_normalize_award_amounts_are_exact(value, expected):
    award = normalize_award(result(**{"Award Amount": value}), "ny-county-suffolk")
    assert award["amount"] == expected


def test_normalize_award_optional_fields_default_to_none():
    row = result(**{"Recipient Name": "  ", "Description": None, "Start Date": None})
    del row["End Date"], row["Awarding Sub Agency"]
    award = normalize_award(row, "ny-county-new-york")
    assert award["recipient"] is None
    assert award["description"] is None
    assert award["start_date"] is None
    assert award["end_date"] is None
    assert award["awarding_sub_agency"] is None


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"Award ID": ""}, "Award ID"),
        ({"generated_internal_id": None}, "generated_internal_id"),
        ({"Award Amount": "lots"}, "Award Amount"),
        ({"Award Amount": True}, "Award Amount"),
        ({"Award Amount": "NaN"}, "Award Amount"),
        ({"Start Date": "soon"}, "Start Date"),
        ({"Start Date": "2025-07-01"}, "End Date"),
        ({"Awarding Agency": 42}, "Awarding Agency"),
    ],
)
def test_normalize_award_rejects_bad_rows(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_award(result(**overrides), "ny-county-orange")


def test_normalize_award_rejects_non_object_and_unknown_county():
    with pytest.raises(ValueError, match="award"):
        normalize_award(["W912DS"], "ny-county-orange")
    with pytest.raises(ValueError, match="county_id"):
        normalize_award(result(), "fl-county-miami-dade")


def test_fetch_county_awards_pages_dedupes_and_sorts():
    late = result("B-2", **{"Start Date": "2025-03-01"})
    early = result("A-1", **{"Start Date": "2024-10-15"})
    undated = result("C-3", **{"Start Date": None, "End Date": None})
    transport = FakeTransport({
        ("SC", "013"): [
            response([late, early], has_next=True),
            response([copy.deepcopy(early), undated], page=2),
        ]
    })
    awards = fetch_county_awards("sc-county-beaufort", **PERIOD, transport=transport)
    assert [award["award_id"] for award in awards] == ["C-3", "A-1", "B-2"]
    assert {award["county_id"] for award in awards} == {"sc-county-beaufort"}
    assert [body["page"] for _, body in transport.calls] == [1, 2]
    assert {url for url, _ in transport.calls} == {API_URL}


def test_fetch_county_awards_keeps_same_award_id_from_different_agencies():
    transport = FakeTransport({
        ("NY", "103"): [
            response([
                result("0001", internal_id="CONT_AWD_0001_9700"),
                result("0001", internal_id="CONT_AWD_0001_7000"),
            ])
        ]
    })
    awards = fetch_county_awards("ny-county-suffolk", **PERIOD, transport=transport)
    assert [award["internal_id"] for award in awards] == [
        "CONT_AWD_0001_7000",
        "CONT_AWD_0001_9700",
    ]


def test_fetch_county_awards_empty_result():
    transport = FakeTransport({("WY", "039"): [response([])]})
    assert fetch_county_awards("wy-county-teton", **PERIOD, transport=transport) == []


def test_fetch_county_awards_refuses_to_truncate():
    transport = FakeTransport({
        ("NY", "071"): [response([result("A-1")], has_next=True)] * 2
    })
    with pytest.raises(UsaspendingError, match="more than 2 pages"):
        fetch_county_awards("ny-county-orange", **PERIOD, transport=transport, max_pages=2)


@pytest.mark.parametrize(
    "payload, message",
    [
        ([], "response"),
        ({"page_metadata": {"hasNext": False}}, "results"),
        ({"results": [], "page_metadata": {}}, "hasNext"),
        ({"results": [], "page_metadata": {"hasNext": "no"}}, "hasNext"),
    ],
)
def test_fetch_county_awards_rejects_malformed_responses(payload, message):
    transport = FakeTransport({("NY", "071"): [payload]})
    with pytest.raises(UsaspendingError, match=message):
        fetch_county_awards("ny-county-orange", **PERIOD, transport=transport)


def test_fetch_county_awards_validates_before_calling_transport():
    transport = FakeTransport({})
    with pytest.raises(ValueError, match="end_date"):
        fetch_county_awards(
            "ny-county-orange", start_date="2025-01-01", end_date="2024-01-01",
            transport=transport,
        )
    with pytest.raises(ValueError, match="max_pages"):
        fetch_county_awards("ny-county-orange", **PERIOD, transport=transport, max_pages=0)
    assert transport.calls == []


def test_fetch_pilot_awards_queries_every_county_in_order():
    pages = {
        (county.state, county.county_fips): [response([result(f"{county.county_fips}-1")])]
        for county in PILOT_COUNTIES
    }
    transport = FakeTransport(pages)
    awards = fetch_pilot_awards(**PERIOD, award_group="grants", transport=transport)
    assert list(awards) == [county.county_id for county in PILOT_COUNTIES]
    assert [awards[c.county_id][0]["county_fips"] for c in PILOT_COUNTIES] == [
        "071", "103", "061", "013", "039",
    ]
    assert all(
        body["filters"]["award_type_codes"] == list(AWARD_GROUPS["grants"])
        for _, body in transport.calls
    )


def test_fetch_pilot_awards_is_deterministic():
    def run():
        pages = {
            (county.state, county.county_fips): [
                response([result("B"), result("A")], has_next=True),
                response([result("C")], page=2),
            ]
            for county in PILOT_COUNTIES
        }
        return fetch_pilot_awards(**PERIOD, transport=FakeTransport(pages))

    assert json.dumps(run(), sort_keys=True) == json.dumps(run(), sort_keys=True)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_urllib_transport_posts_json_and_decodes_decimals(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["request"], seen["timeout"] = request, timeout
        return FakeResponse(b'{"results": [{"Award Amount": 0.1}]}')

    monkeypatch.setattr(usaspending_fetcher.urllib.request, "urlopen", fake_urlopen)
    reply = urllib_transport(API_URL, {"page": 1}, timeout=5)
    assert reply == {"results": [{"Award Amount": Decimal("0.1")}]}
    request = seen["request"]
    assert request.full_url == API_URL
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"page": 1}
    assert request.get_header("Content-type") == "application/json"
    assert seen["timeout"] == 5


@pytest.mark.parametrize(
    "error, message",
    [
        (urllib.error.HTTPError(API_URL, 422, "Unprocessable", {}, None), "HTTP 422"),
        (urllib.error.URLError("no route"), "request failed"),
        (TimeoutError("slow"), "request failed"),
    ],
)
def test_urllib_transport_wraps_network_errors(monkeypatch, error, message):
    def fake_urlopen(request, timeout):
        raise error

    monkeypatch.setattr(usaspending_fetcher.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(UsaspendingError, match=message):
        urllib_transport(API_URL, {})


def test_urllib_transport_wraps_invalid_json(monkeypatch):
    monkeypatch.setattr(
        usaspending_fetcher.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(b"<html>"),
    )
    with pytest.raises(UsaspendingError, match="invalid JSON"):
        urllib_transport(API_URL, {})
