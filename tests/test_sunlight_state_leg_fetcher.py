"""Deterministic tests for the pilot-state legislature fetcher."""
import hashlib
import json
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight import state_leg_fetcher
from subnet_contracts.sunlight.state_leg_fetcher import (
    DEFAULT_ENDPOINTS,
    PILOT_STATES,
    FetchResult,
    HttpResponse,
    StateLegFetchError,
    StateLegFetcher,
    canonical_bill_id,
    verify_provenance,
)

FIXED = datetime(2026, 3, 1, 12, 30, tzinfo=timezone.utc)
BODY = json.dumps({"success": True, "result": {"basePrintNo": "S1234"}}).encode()


class FakeTransport:
    def __init__(self, response=None, error=None):
        self.response = response or HttpResponse(200, BODY, "application/json")
        self.error = error
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        return self.response


def make(transport=None, **kwargs):
    return StateLegFetcher(transport or FakeTransport(), clock=lambda: FIXED, **kwargs)


def test_pilot_states_are_locked():
    assert PILOT_STATES == ("NY", "SC", "FL", "WY")
    assert set(DEFAULT_ENDPOINTS) == set(PILOT_STATES)
    for templates in DEFAULT_ENDPOINTS.values():
        assert set(templates) == {"bill", "committee_hearings"}
        assert all(url.startswith("https://") for url in templates.values())


@pytest.mark.parametrize(
    "state, session, bill_id, expected_id, expected_url",
    [
        ("NY", 2025, "s. 1234-a", "S1234A",
         "https://legislation.nysenate.gov/api/3/bills/2025/S1234A"),
        ("sc", "126", "H 3001", "H3001",
         "https://www.scstatehouse.gov/billsearch.php?billnumbers=3001&session=126&summary=B"),
        ("FL", 2024, "sb 0007", "SB7", "https://www.flsenate.gov/Session/Bill/2024/7"),
        ("WY", 2025, "hb 1", "HB0001", "https://wyoleg.gov/Legislation/2025/HB0001"),
    ],
)
def test_fetch_bill_builds_state_urls(state, session, bill_id, expected_id, expected_url):
    transport = FakeTransport()
    result = make(transport).fetch_bill(state, session, bill_id)
    assert transport.urls == [expected_url]
    assert result.url == expected_url
    assert result.bill_id == expected_id
    assert result.state == state.upper()
    assert result.session == int(session)
    assert result.kind == "bill"


def test_fetch_bill_provenance_is_sha256_of_exact_bytes():
    result = make().fetch_bill("NY", 2025, "S1234")
    assert result.body == BODY
    assert result.sha256 == hashlib.sha256(BODY).hexdigest()
    assert verify_provenance(result) is True
    assert result.provenance() == {
        "schema": "sunlight.state_leg_fetch.v1",
        "jurisdiction_id": "state-ny",
        "state": "NY",
        "kind": "bill",
        "session": 2025,
        "bill_id": "S1234",
        "url": "https://legislation.nysenate.gov/api/3/bills/2025/S1234",
        "status": 200,
        "content_type": "application/json",
        "byte_length": len(BODY),
        "sha256": hashlib.sha256(BODY).hexdigest(),
        "fetched_at": "2026-03-01T12:30:00Z",
    }
    assert json.loads(json.dumps(result.provenance())) == result.provenance()
    assert result.json()["result"]["basePrintNo"] == "S1234"


def test_tampered_body_fails_verification():
    result = make().fetch_bill("FL", 2024, "HB 1")
    tampered = FetchResult(**{**result.__dict__, "body": BODY + b" "})
    assert verify_provenance(tampered) is False


def test_repeated_fetches_are_deterministic():
    first = make().fetch_bill("WY", 2025, "SF 12")
    second = make().fetch_bill("WY", 2025, "sf0012")
    assert first == second
    assert first.provenance() == second.provenance()


@pytest.mark.parametrize(
    "state, expected_url",
    [
        ("NY", "https://legislation.nysenate.gov/api/3/agendas/2025"),
        ("SC", "https://www.scstatehouse.gov/meetings.php"),
        ("FL", "https://www.flsenate.gov/Committees/Calendar/2025"),
        ("WY", "https://wyoleg.gov/Committees/2025"),
    ],
)
def test_fetch_committee_hearings(state, expected_url):
    body = b"<html>meetings</html>"
    transport = FakeTransport(HttpResponse(200, body, "text/html"))
    result = make(transport).fetch_committee_hearings(state, 2025)
    assert transport.urls == [expected_url]
    record = result.provenance()
    assert record["kind"] == "committee_hearings"
    assert record["bill_id"] is None
    assert record["jurisdiction_id"] == f"state-{state.lower()}"
    assert record["sha256"] == hashlib.sha256(body).hexdigest()
    assert record["byte_length"] == len(body)


def test_ny_api_key_is_sent_but_not_recorded():
    transport = FakeTransport()
    result = make(transport, ny_api_key="hunter2").fetch_bill("NY", 2025, "A100")
    assert transport.urls == ["https://legislation.nysenate.gov/api/3/bills/2025/A100?key=hunter2"]
    assert "hunter2" not in json.dumps(result.provenance())


def test_ny_api_key_not_sent_to_other_states():
    transport = FakeTransport()
    make(transport, ny_api_key="hunter2").fetch_committee_hearings("WY", 2025)
    assert transport.urls == ["https://wyoleg.gov/Committees/2025"]


def test_ny_api_key_appended_to_existing_query():
    transport = FakeTransport()
    endpoints = {"NY": {"committee_hearings": "https://example.test/agendas?year={session}"}}
    make(transport, endpoints=endpoints, ny_api_key="hunter2").fetch_committee_hearings("NY", 2025)
    assert transport.urls == ["https://example.test/agendas?year=2025&key=hunter2"]


def test_endpoint_override_supports_placeholders():
    transport = FakeTransport()
    endpoints = {"fl": {"bill": "https://mirror.test/{session}/{prefix}/{number}/{bill}"}}
    make(transport, endpoints=endpoints).fetch_bill("FL", 2024, "HJR 0012")
    assert transport.urls == ["https://mirror.test/2024/HJR/12/HJR12"]
    assert DEFAULT_ENDPOINTS["FL"]["bill"].startswith("https://www.flsenate.gov/")


def test_endpoint_override_rejects_unknown_kind_and_state():
    with pytest.raises(ValueError, match="unknown kind"):
        make(endpoints={"NY": {"votes": "https://x.test"}})
    with pytest.raises(ValueError, match="pilot state"):
        make(endpoints={"TX": {"bill": "https://x.test"}})


@pytest.mark.parametrize(
    "state, bill_id, expected",
    [
        ("NY", "S 1234", "S1234"),
        ("ny", "a00010b", "A10B"),
        ("SC", "s.5", "S5"),
        ("FL", "Sjr-12", "SJR12"),
        ("WY", "SJ 0003", "SJ0003"),
        ("WY", "HB12345", "HB12345"),
    ],
)
def test_canonical_bill_id(state, bill_id, expected):
    assert canonical_bill_id(state, bill_id) == expected


@pytest.mark.parametrize(
    "state, bill_id, message",
    [
        ("NY", "X100", "prefix"),
        ("SC", "HB 100", "prefix"),
        ("FL", "S 100", "prefix"),
        ("WY", "SB 1", "prefix"),
        ("FL", "SB 7A", "amendment suffix"),
        ("NY", "S0", "positive"),
        ("NY", "1234", "invalid"),
        ("NY", "", "invalid"),
        ("NY", "S123456", "invalid"),
    ],
)
def test_invalid_bill_ids_are_rejected(state, bill_id, message):
    transport = FakeTransport()
    with pytest.raises(ValueError, match=message):
        make(transport).fetch_bill(state, 2025, bill_id)
    assert transport.urls == []


def test_non_string_bill_id_is_rejected():
    with pytest.raises(TypeError, match="bill_id"):
        make().fetch_bill("NY", 2025, 1234)


@pytest.mark.parametrize("state", ["TX", "", "New York"])
def test_non_pilot_states_are_rejected(state):
    with pytest.raises(ValueError, match="pilot state"):
        make().fetch_committee_hearings(state, 2025)


def test_non_string_state_is_rejected():
    with pytest.raises(TypeError, match="state"):
        make().fetch_committee_hearings(None, 2025)


@pytest.mark.parametrize("session", [0, -1, True, 2025.0, "20x5", None])
def test_invalid_sessions_are_rejected(session):
    with pytest.raises(ValueError, match="session"):
        make().fetch_committee_hearings("NY", session)


@pytest.mark.parametrize("status", [301, 404, 500])
def test_non_2xx_status_raises(status):
    transport = FakeTransport(HttpResponse(status, b"nope"))
    with pytest.raises(StateLegFetchError) as excinfo:
        make(transport).fetch_bill("SC", 126, "H3001")
    assert excinfo.value.status == status
    assert excinfo.value.url.startswith("https://www.scstatehouse.gov/")


def test_transport_failure_is_wrapped_without_leaking_key():
    transport = FakeTransport(error=urllib.error.URLError("timed out"))
    with pytest.raises(StateLegFetchError, match="transport failed") as excinfo:
        make(transport, ny_api_key="hunter2").fetch_bill("NY", 2025, "S1")
    assert excinfo.value.status is None
    assert "hunter2" not in str(excinfo.value)
    assert "hunter2" not in excinfo.value.url


def test_oversized_body_raises():
    transport = FakeTransport(HttpResponse(200, b"x" * 11))
    with pytest.raises(StateLegFetchError, match="exceeds 10 bytes"):
        make(transport, max_bytes=10).fetch_committee_hearings("WY", 2025)
    assert make(FakeTransport(HttpResponse(200, b"x" * 10)), max_bytes=10) \
        .fetch_committee_hearings("WY", 2025).provenance()["byte_length"] == 10


@pytest.mark.parametrize("max_bytes", [0, -5, True, 1.5])
def test_invalid_max_bytes_is_rejected(max_bytes):
    with pytest.raises(ValueError, match="max_bytes"):
        StateLegFetcher(FakeTransport(), max_bytes=max_bytes)


def test_empty_body_is_hashed():
    result = make(FakeTransport(HttpResponse(204, b""))).fetch_committee_hearings("FL", 2025)
    assert result.sha256 == hashlib.sha256(b"").hexdigest()
    assert result.provenance()["content_type"] is None


def test_transport_must_return_http_response():
    with pytest.raises(TypeError, match="HttpResponse"):
        StateLegFetcher(lambda url: (200, b"{}"), clock=lambda: FIXED).fetch_bill("NY", 2025, "S1")
    with pytest.raises(TypeError, match="bytes"):
        make(FakeTransport(HttpResponse(200, "text"))).fetch_bill("NY", 2025, "S1")


def test_clock_is_normalised_to_utc_and_must_be_aware():
    eastern = timezone(timedelta(hours=-5))
    fetcher = StateLegFetcher(FakeTransport(), clock=lambda: datetime(2026, 3, 1, 7, tzinfo=eastern))
    assert fetcher.fetch_bill("NY", 2025, "S1").fetched_at == "2026-03-01T12:00:00Z"
    naive = StateLegFetcher(FakeTransport(), clock=lambda: datetime(2026, 3, 1))
    with pytest.raises(ValueError, match="timezone-aware"):
        naive.fetch_bill("NY", 2025, "S1")


def test_default_transport_returns_http_error_status(monkeypatch):
    def fake_urlopen(request, timeout):
        assert request.get_header("User-agent") == state_leg_fetcher.USER_AGENT
        assert timeout == 30.0
        raise urllib.error.HTTPError(request.full_url, 503, "down", None, None)

    monkeypatch.setattr(state_leg_fetcher.urllib.request, "urlopen", fake_urlopen)
    response = state_leg_fetcher.urllib_transport("https://wyoleg.gov/Committees/2025")
    assert response == HttpResponse(503, b"", None)


def test_default_transport_reads_success(monkeypatch):
    class FakeResponse:
        status = 200
        headers = {"Content-Type": "text/html"}

        def read(self):
            return b"<html></html>"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(state_leg_fetcher.urllib.request, "urlopen",
                        lambda request, timeout: FakeResponse())
    fetcher = StateLegFetcher(clock=lambda: FIXED)
    result = fetcher.fetch_committee_hearings("SC", 126)
    assert result.body == b"<html></html>"
    assert result.content_type == "text/html"
