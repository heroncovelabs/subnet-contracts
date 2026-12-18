import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from subnet_contracts.sunlight.congress_gov_fetcher import (
    API_BASE,
    SCHEMA,
    CongressGovError,
    CongressGovFetcher,
)

API_KEY = "hunter2"
NOW = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)


def _bill(bill_type, number, state, district, title="A bill"):
    sponsor = {"state": state}
    if district is not None:
        sponsor["district"] = district
    return {"bill": {
        "congress": 119,
        "type": bill_type,
        "number": str(number),
        "title": title,
        "originChamber": "House",
        "introducedDate": "2026-01-05",
        "sponsors": [sponsor],
    }}


def _actions(committee):
    return {"actions": [{
        "actionDate": "2026-01-06",
        "text": "Referred to committee.",
        "committees": [{"systemCode": committee, "name": "Committee"}],
    }]}


def _hearing(jacket, committee):
    return {"hearing": {
        "congress": 119,
        "chamber": "House",
        "jacketNumber": jacket,
        "title": f"Hearing {jacket}",
        "dates": [{"date": "2026-02-01"}],
        "committees": [{"systemCode": committee, "name": "Committee"}],
    }}


class FakeHttp:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        parts = urlsplit(url)
        path = parts.path[len(urlsplit(API_BASE).path):]
        offset = parse_qs(parts.query).get("offset", ["0"])[0]
        route = self.routes.get((path, offset), self.routes.get(path))
        if route is None:
            return 404, b'{"error": "not found"}'
        if isinstance(route, tuple):
            return route
        return 200, json.dumps(route).encode()

    def paths(self):
        return [urlsplit(url).path for url, _ in self.calls]


def _routes():
    return {
        "/bill/119": {"bills": [
            {"type": "HR", "number": "10"},
            {"type": "HR", "number": "20"},
            {"type": "S", "number": "30"},
            {"type": "HR", "number": "40"},
        ]},
        "/bill/119/hr/10": _bill("HR", 10, "NY", 12),
        "/bill/119/hr/20": _bill("HR", 20, "CA", 12),
        "/bill/119/s/30": _bill("S", 30, "NY", None),
        "/bill/119/hr/40": _bill("HR", 40, "WY", 0),
        "/bill/119/hr/10/actions": _actions("hsag00"),
        "/bill/119/hr/40/actions": _actions("hsii00"),
        "/hearing/119/house": {"hearings": [{"jacketNumber": 501}, {"jacketNumber": 502}]},
        "/hearing/119/house/501": _hearing(501, "hsag00"),
        "/hearing/119/house/502": _hearing(502, "hsba00"),
    }


def _fetcher(http, **kwargs):
    return CongressGovFetcher(API_KEY, http_get=http, clock=lambda: NOW, **kwargs)


def test_keeps_only_pilot_district_bills():
    http = FakeHttp(_routes())
    result = _fetcher(http).fetch_pilot_bills(119)

    assert result["schema"] == SCHEMA
    assert result["congress"] == 119
    assert result["districts"] == ["NY-01", "NY-12", "NY-18", "SC-01", "WY-AL"]
    assert [r["bill"]["record_id"] for r in result["records"]] == ["119-hr-10", "119-hr-40"]
    assert result["records"][0]["bill"]["pilot_districts"] == ["NY-12"]
    assert result["records"][1]["bill"]["pilot_districts"] == ["WY-AL"]
    assert result["records"][0]["bill"]["actions"][0]["committees"] == ["hsag00"]


def test_actions_fetched_only_for_kept_bills():
    http = FakeHttp(_routes())
    _fetcher(http).fetch_pilot_bills(119)
    actions = [p for p in http.paths() if p.endswith("/actions")]
    assert actions == ["/v3/bill/119/hr/10/actions", "/v3/bill/119/hr/40/actions"]


def test_api_key_sent_in_header_and_never_in_provenance():
    http = FakeHttp(_routes())
    result = _fetcher(http).fetch_pilot_bills(119)
    assert all(headers["X-Api-Key"] == API_KEY for _, headers in http.calls)
    assert all(API_KEY not in url for url, _ in http.calls)
    assert API_KEY not in json.dumps(result)


def test_provenance_records_every_request():
    http = FakeHttp(_routes())
    result = _fetcher(http).fetch_pilot_bills(119)
    log = result["provenance"]
    assert [entry["url"] for entry in log] == [url for url, _ in http.calls]
    first = log[0]
    assert first["url"] == f"{API_BASE}/bill/119?format=json&limit=250&offset=0"
    assert first["http_status"] == 200
    assert first["fetched_at"] == "2026-03-10T12:00:00+00:00"
    body = json.dumps(_routes()["/bill/119"]).encode()
    assert first["body_sha256"] == hashlib.sha256(body).hexdigest()

    record_urls = [entry["url"] for entry in result["records"][0]["provenance"]]
    assert record_urls == [
        f"{API_BASE}/bill/119/hr/10?format=json",
        f"{API_BASE}/bill/119/hr/10/actions?format=json&limit=250",
    ]


def test_hearings_attached_by_shared_committee():
    http = FakeHttp(_routes())
    result = _fetcher(http).fetch_pilot_bills(119, hearing_chambers=["house"])
    ny, wy = result["records"]
    assert [h["hearing_id"] for h in ny["bill"]["hearings"]] == ["119-house-501"]
    assert ny["provenance"][-1]["url"] == f"{API_BASE}/hearing/119/house/501?format=json"
    assert wy["bill"]["hearings"] == []
    assert all("/hearing/" not in entry["url"] for entry in wy["provenance"])


def test_no_hearing_requests_by_default():
    http = FakeHttp(_routes())
    _fetcher(http).fetch_pilot_bills(119)
    assert not any("/hearing/" in p for p in http.paths())


def test_district_subset_filter():
    http = FakeHttp(_routes())
    result = _fetcher(http, districts=["WY-AL"]).fetch_pilot_bills(119)
    assert [r["bill"]["record_id"] for r in result["records"]] == ["119-hr-40"]
    assert result["districts"] == ["WY-AL"]


def test_bill_type_path_and_pagination():
    routes = {
        ("/bill/119/hr", "0"): {
            "bills": [{"type": "HR", "number": 10}],
            "pagination": {"count": 2, "next": "more"},
        },
        ("/bill/119/hr", "1"): {"bills": [{"type": "HR", "number": 40}], "pagination": {"count": 2}},
        "/bill/119/hr/10": _bill("HR", 10, "NY", "1"),
        "/bill/119/hr/40": _bill("HR", 40, "SC", 1),
        "/bill/119/hr/10/actions": {"actions": []},
        "/bill/119/hr/40/actions": {"actions": []},
    }
    http = FakeHttp(routes)
    result = _fetcher(http).fetch_pilot_bills(119, bill_type="HR", page_size=1, max_pages=5)
    assert [r["bill"]["pilot_districts"] for r in result["records"]] == [["NY-01"], ["SC-01"]]
    assert http.paths().count("/v3/bill/119/hr") == 2


def test_max_pages_caps_listing():
    routes = _routes()
    routes["/bill/119"] = {"bills": [{"type": "HR", "number": "10"}], "pagination": {"next": "x"}}
    http = FakeHttp(routes)
    _fetcher(http).fetch_pilot_bills(119, max_pages=1)
    assert http.paths().count("/v3/bill/119") == 1


def test_duplicate_listing_entries_fetched_once():
    routes = _routes()
    routes["/bill/119"] = {"bills": [{"type": "HR", "number": "10"}, {"type": "hr", "number": 10}]}
    http = FakeHttp(routes)
    result = _fetcher(http).fetch_pilot_bills(119)
    assert len(result["records"]) == 1
    assert http.paths().count("/v3/bill/119/hr/10") == 1


def test_deterministic_output():
    first = _fetcher(FakeHttp(_routes())).fetch_pilot_bills(119, hearing_chambers=["house"])
    second = _fetcher(FakeHttp(_routes())).fetch_pilot_bills(119, hearing_chambers=["house"])
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_empty_listing():
    http = FakeHttp({"/bill/119": {"bills": []}})
    result = _fetcher(http).fetch_pilot_bills(119)
    assert result["records"] == []
    assert len(result["provenance"]) == 1


def test_http_error_raises_without_key():
    routes = _routes()
    routes["/bill/119/hr/10"] = (500, b"boom")
    with pytest.raises(CongressGovError, match="HTTP 500") as excinfo:
        _fetcher(FakeHttp(routes)).fetch_pilot_bills(119)
    assert API_KEY not in str(excinfo.value)


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b"\xff\xfe"])
def test_invalid_body_raises(body):
    with pytest.raises(CongressGovError):
        _fetcher(FakeHttp({"/bill/119": (200, body)})).fetch_pilot_bills(119)


@pytest.mark.parametrize("listing", [
    {"bills": {"type": "HR"}},
    {"bills": ["HR10"]},
    {"bills": [{"type": "", "number": 1}]},
    {"bills": [{"type": "HR", "number": 0}]},
])
def test_malformed_listing_raises(listing):
    with pytest.raises((CongressGovError, ValueError)):
        _fetcher(FakeHttp({"/bill/119": listing})).fetch_pilot_bills(119)


@pytest.mark.parametrize("kwargs", [
    {"api_key": ""},
    {"api_key": None},
    {"api_key": API_KEY, "districts": ["CA-12"]},
    {"api_key": API_KEY, "districts": []},
])
def test_constructor_validation(kwargs):
    with pytest.raises(ValueError):
        CongressGovFetcher(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"congress": 0},
    {"congress": True},
    {"congress": 119, "page_size": 251},
    {"congress": 119, "max_pages": 0},
    {"congress": 119, "bill_type": " "},
    {"congress": 119, "hearing_chambers": ["joint"]},
])
def test_argument_validation(kwargs):
    with pytest.raises(ValueError):
        _fetcher(FakeHttp(_routes())).fetch_pilot_bills(**kwargs)


def test_naive_clock_rejected():
    fetcher = CongressGovFetcher(API_KEY, http_get=FakeHttp(_routes()), clock=lambda: datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="timezone-aware"):
        fetcher.fetch_pilot_bills(119)
