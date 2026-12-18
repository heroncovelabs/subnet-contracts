import hashlib
import json
import urllib.error
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit

import pytest

from subnet_contracts.sunlight import federal_register_fetcher as fetcher
from subnet_contracts.sunlight.federal_register_fetcher import (
    FEDERAL_REGISTER_DOCUMENTS_URL,
    FederalRegisterFetchError,
    build_documents_url,
    fetch_proposed_rules,
    make_receipt,
    urllib_transport,
    verify_receipt,
)
from subnet_contracts.sunlight.federal_ruleclock import (
    compute_comment_countdown,
    normalize_federal_rule,
)

FETCHED_AT = datetime(2026, 12, 18, 15, 30, 0, tzinfo=timezone.utc)


def _doc(number, **overrides):
    base = {
        "document_number": number,
        "title": f"Proposed Standards {number} for New York Harbors",
        "type": "Proposed Rule",
        "agencies": [{"name": "Environmental Protection Agency"}],
        "publication_date": "2026-12-01",
        "comments_close_on": "2027-01-30",
        "docket_ids": [f"EPA-HQ-{number}"],
        "abstract": "Affects waters near NY-12.",
        "html_url": f"https://www.federalregister.gov/d/{number}",
    }
    base.update(overrides)
    return base


def _page(results, next_page_url=None):
    payload = {"count": len(results), "results": results}
    if next_page_url is not None:
        payload["next_page_url"] = next_page_url
    return json.dumps(payload, sort_keys=True).encode()


class FakeTransport:
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append((url, timeout))
        return self.bodies.pop(0)


def _fetch(transport, **kwargs):
    return fetch_proposed_rules(transport=transport, clock=lambda: FETCHED_AT, **kwargs)


def _query(url):
    return parse_qsl(urlsplit(url).query)


def test_build_documents_url_filters_proposed_rules_deterministically():
    first = build_documents_url(
        agencies=["noaa", "environmental-protection-agency", "noaa"],
        published_on_or_after=date(2026, 11, 1),
        comments_close_on_or_after="2026-12-18",
        per_page=50,
        page=2,
    )
    second = build_documents_url(
        agencies=("environmental-protection-agency", "noaa"),
        published_on_or_after="2026-11-01",
        comments_close_on_or_after=date(2026, 12, 18),
        per_page=50,
        page=2,
    )
    assert first == second
    assert first.startswith(FEDERAL_REGISTER_DOCUMENTS_URL + "?")
    query = _query(first)
    assert ("conditions[type][]", "PRORULE") in query
    assert [v for k, v in query if k == "conditions[agencies][]"] == [
        "environmental-protection-agency",
        "noaa",
    ]
    assert ("conditions[publication_date][gte]", "2026-11-01") in query
    assert ("conditions[comment_date][gte]", "2026-12-18") in query
    assert ("page", "2") in query
    assert ("per_page", "50") in query
    fields = {v for k, v in query if k == "fields[]"}
    assert {"document_number", "comments_close_on", "agencies", "abstract"} <= fields


def test_build_documents_url_defaults_omit_optional_conditions():
    keys = {k for k, _ in _query(build_documents_url())}
    assert "conditions[agencies][]" not in keys
    assert "conditions[publication_date][gte]" not in keys
    assert "conditions[comment_date][gte]" not in keys


@pytest.mark.parametrize(
    "kwargs",
    [
        {"agencies": "noaa"},
        {"agencies": [""]},
        {"agencies": [None]},
        {"per_page": 0},
        {"per_page": 1001},
        {"per_page": True},
        {"page": 0},
        {"published_on_or_after": "11/01/2026"},
        {"published_on_or_after": datetime(2026, 11, 1, tzinfo=timezone.utc)},
        {"comments_close_on_or_after": 20261218},
    ],
)
def test_build_documents_url_rejects_bad_arguments(kwargs):
    with pytest.raises(ValueError):
        build_documents_url(**kwargs)


def test_fetch_single_page_normalises_and_receipts():
    body = _page([_doc("2026-30002"), _doc("2026-30001")])
    transport = FakeTransport([body])
    result = _fetch(transport, agencies=["environmental-protection-agency"], timeout=5.0)

    assert len(transport.calls) == 1
    url, timeout = transport.calls[0]
    assert timeout == 5.0
    assert ("conditions[agencies][]", "environmental-protection-agency") in _query(url)

    assert [rule["document_id"] for rule in result["rules"]] == ["2026-30001", "2026-30002"]
    assert result["rules"][0] == normalize_federal_rule(_doc("2026-30001"))
    assert result["truncated"] is False
    assert result["receipts"] == [
        {
            "url": url,
            "fetched_at_utc": "2026-12-18T15:30:00Z",
            "sha256": hashlib.sha256(body).hexdigest(),
            "byte_length": len(body),
            "result_count": 2,
        }
    ]
    assert verify_receipt(result["receipts"][0], body)


def test_fetched_rules_feed_rule_clock_countdown():
    result = _fetch(FakeTransport([_page([_doc("2026-30001", comments_close_on="2026-12-21")])]))
    countdown = compute_comment_countdown(result["rules"][0], FETCHED_AT)
    # 11:59:59 PM EST on 2026-12-21 is 04:59:59 UTC on 2026-12-22.
    assert countdown["comment_close_utc"] == "2026-12-22T04:59:59Z"
    assert countdown["status"] == "closing_soon"


def test_fetch_follows_pagination_and_deduplicates():
    second_url = build_documents_url(page=2)
    first_body = _page([_doc("2026-1"), _doc("2026-2")], next_page_url=second_url)
    second_body = _page([_doc("2026-2", title="Revised Title"), _doc("2026-3")])
    transport = FakeTransport([first_body, second_body])
    result = _fetch(transport)

    assert [call[0] for call in transport.calls] == [build_documents_url(), second_url]
    assert [rule["document_id"] for rule in result["rules"]] == ["2026-1", "2026-2", "2026-3"]
    duplicate = next(rule for rule in result["rules"] if rule["document_id"] == "2026-2")
    assert duplicate["title"] != "Revised Title"
    assert [r["sha256"] for r in result["receipts"]] == [
        hashlib.sha256(first_body).hexdigest(),
        hashlib.sha256(second_body).hexdigest(),
    ]
    assert [r["result_count"] for r in result["receipts"]] == [2, 2]
    assert result["truncated"] is False


def test_fetch_stops_at_max_pages_and_flags_truncation():
    next_url = build_documents_url(page=2)
    transport = FakeTransport([_page([_doc("2026-1")], next_page_url=next_url)])
    result = _fetch(transport, max_pages=1)
    assert len(transport.calls) == 1
    assert result["truncated"] is True
    assert len(result["receipts"]) == 1


def test_fetch_empty_results_and_missing_results_key():
    for body in (_page([]), b"{}"):
        result = _fetch(FakeTransport([body]))
        assert result["rules"] == []
        assert result["receipts"][0]["result_count"] == 0
        assert result["truncated"] is False


def test_fetch_is_deterministic_across_runs():
    bodies = [_page([_doc("2026-9"), _doc("2026-8")])]
    assert _fetch(FakeTransport(bodies)) == _fetch(FakeTransport(bodies))


def test_receipt_timestamp_converts_to_utc():
    eastern = timezone(timedelta(hours=-5))
    moment = datetime(2026, 12, 18, 10, 30, 0, 999, tzinfo=eastern)
    result = fetch_proposed_rules(
        transport=FakeTransport([_page([])]), clock=lambda: moment
    )
    assert result["receipts"][0]["fetched_at_utc"] == "2026-12-18T15:30:00Z"


def test_naive_clock_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        fetch_proposed_rules(
            transport=FakeTransport([_page([])]), clock=lambda: datetime(2026, 12, 18)
        )


def test_pilot_jurisdictions_are_passed_to_rule_clock():
    doc = _doc("2026-1", abstract="Affects NY-12 and Texas.")
    result = _fetch(FakeTransport([_page([doc])]), pilot_jurisdictions=iter(["TX"]))
    assert result["rules"][0]["pilot_tags"] == ["state:TX"]


@pytest.mark.parametrize(
    "body, message",
    [
        (b"not json", "not valid JSON"),
        (b"\xff\xfe", "not valid JSON"),
        (b"[]", "JSON object"),
        (b'{"results": {}}', "'results' must be a list"),
        (b'{"results": [], "next_page_url": 5}', "next_page_url"),
        (
            b'{"results": [], "next_page_url": "https://evil.example/api/v1/documents.json?page=2"}',
            "next_page_url",
        ),
        ("text", "must return bytes"),
    ],
)
def test_malformed_responses_raise_fetch_error(body, message):
    with pytest.raises(FederalRegisterFetchError, match=message):
        _fetch(FakeTransport([body]))


def test_pagination_loop_is_detected():
    first = build_documents_url()
    transport = FakeTransport([_page([], next_page_url=first)] * 2)
    with pytest.raises(FederalRegisterFetchError, match="pagination loop"):
        _fetch(transport)


def test_unnormalisable_result_names_page_and_index():
    bad = _doc("2026-2")
    del bad["title"]
    with pytest.raises(ValueError, match=r"results\[1\]: title"):
        _fetch(FakeTransport([_page([_doc("2026-1"), bad])]))


def test_invalid_max_pages_rejected_before_any_request():
    transport = FakeTransport([])
    with pytest.raises(ValueError, match="max_pages"):
        _fetch(transport, max_pages=0)
    assert transport.calls == []


def test_transport_errors_propagate():
    def failing(url, timeout):
        raise FederalRegisterFetchError(f"{url}: HTTP 503")

    with pytest.raises(FederalRegisterFetchError, match="HTTP 503"):
        _fetch(failing)


def test_make_and_verify_receipt():
    receipt = make_receipt("https://example.test/x", b"abc", FETCHED_AT)
    assert receipt == {
        "url": "https://example.test/x",
        "fetched_at_utc": "2026-12-18T15:30:00Z",
        "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        "byte_length": 3,
    }
    assert verify_receipt(receipt, b"abc") is True
    assert verify_receipt(receipt, b"abd") is False
    assert verify_receipt(receipt, b"abcd") is False


class _FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def test_urllib_transport_returns_body(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        seen["accept"] = request.get_header("Accept")
        return _FakeResponse(b"{}")

    monkeypatch.setattr(fetcher.urllib.request, "urlopen", fake_urlopen)
    assert urllib_transport("https://example.test/a", 2.5) == b"{}"
    assert seen == {"url": "https://example.test/a", "timeout": 2.5, "accept": "application/json"}


@pytest.mark.parametrize(
    "error, message",
    [
        (urllib.error.HTTPError("https://example.test/a", 429, "Too Many", {}, None), "HTTP 429"),
        (urllib.error.URLError("no route"), "no route"),
        (TimeoutError("timed out"), "timed out"),
    ],
)
def test_urllib_transport_wraps_errors(monkeypatch, error, message):
    def fake_urlopen(request, timeout):
        raise error

    monkeypatch.setattr(fetcher.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(FederalRegisterFetchError, match=message):
        urllib_transport("https://example.test/a", 1.0)
