from datetime import datetime, timezone

import pytest

from subnet_contracts.sunlight.official_source_verifier import (
    ISSUE_CODES,
    OFFICIAL_DOMAINS,
    SourceCheckResult,
    verify_official_sources,
)

CAPTURED = "2026-03-04T12:00:00Z"


def record(url, captured_at=CAPTURED, **extra):
    return {"source_url": url, "captured_at": captured_at, **extra}


def check_one(url, captured_at=CAPTURED, **kwargs):
    (result,) = verify_official_sources([record(url, captured_at)], **kwargs)
    return result


@pytest.mark.parametrize(
    "url",
    [
        "https://www.tuxedogov.gov/minutes/2026-03-04.pdf",
        "https://www.federalregister.gov/documents/2026/03/04/rule",
        "https://finance.state.ny.us/budget/fy2027.pdf",
        "https://www.nysenate.ny.gov/legislation/bills/2025/S1234",
        "https://www.scstatehouse.sc.gov/sess126_2025-2026/bills/100.htm",
        "https://www.flsenate.fl.gov/Session/Bill/2026/100",
        "https://wyoleg.wy.gov/Legislation/2026/HB0001",
        "https://nyc.legistar.com/LegislationDetail.aspx?ID=1",
        "https://townofbluffton.civicplus.com/AgendaCenter",
        "http://legistar.com/",
    ],
)
def test_allowlisted_official_domains_pass(url):
    result = check_one(url)
    assert isinstance(result, SourceCheckResult)
    assert result.ok is True
    assert result.official is True
    assert result.issues == ()
    assert result.source_url == url


def test_default_allowlist_covers_required_domains():
    for domain in ("gov", "us", "ny.gov", "sc.gov", "fl.gov", "wy.gov", "legistar.com", "civicplus.com"):
        assert domain in OFFICIAL_DOMAINS


def test_host_is_normalized_and_reported():
    result = check_one("HTTPS://Minutes.EastHamptonNY.GOV./2026/agenda.pdf")
    assert result.ok
    assert result.host == "minutes.easthamptonny.gov"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.facebook.com/TownOfTuxedo/posts/1",
        "https://m.facebook.com/TownOfTuxedo",
        "https://twitter.com/nycouncil/status/1",
        "https://x.com/nycouncil/status/1",
        "https://www.instagram.com/p/abc",
        "https://www.youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://nextdoor.com/news_feed/",
    ],
)
def test_social_media_urls_are_rejected(url):
    result = check_one(url)
    assert result.ok is False
    assert result.official is False
    assert result.issues == ("social_media",)


@pytest.mark.parametrize(
    "url",
    [
        "https://medium.com/@clerk/minutes",
        "https://tuxedonews.substack.com/p/budget",
        "https://localwatch.blogspot.com/2026/03/meeting.html",
        "https://clerk.wordpress.com/2026/03/04/agenda",
    ],
)
def test_blog_urls_are_rejected(url):
    result = check_one(url)
    assert result.issues == ("blog",)
    assert result.official is False


@pytest.mark.parametrize(
    "url",
    [
        "https://www.townoftuxedo.org/minutes.pdf",
        "https://example.com/agenda",
        "https://notgov.com/agenda",
        "https://legistar.com.evil.example/agenda",
        "https://fakelegistar.com/agenda",
        "https://gov.example.com/agenda",
    ],
)
def test_non_allowlisted_domains_are_rejected(url):
    result = check_one(url)
    assert result.issues == ("non_official_domain",)
    assert result.official is False


def test_extra_domains_allow_municipality_sites_and_subdomains():
    results = verify_official_sources(
        [
            record("https://www.townoftuxedo.org/minutes.pdf"),
            record("https://townoftuxedo.org/agenda.pdf"),
            record("https://example.org/agenda.pdf"),
        ],
        extra_domains=[" TownOfTuxedo.org. "],
    )
    assert [r.ok for r in results] == [True, True, False]
    assert results[2].issues == ("non_official_domain",)


def test_extra_domains_do_not_change_default_allowlist():
    result = check_one("https://www.tuxedogov.gov/minutes.pdf", extra_domains=["townoftuxedo.org"])
    assert result.ok


def test_extra_domains_cannot_allow_social_media_or_blogs():
    results = verify_official_sources(
        [record("https://www.facebook.com/town"), record("https://town.substack.com/p/1")],
        extra_domains=["facebook.com", "substack.com"],
    )
    assert [r.issues for r in results] == [("social_media",), ("blog",)]


def test_extra_domains_validation():
    with pytest.raises(TypeError):
        verify_official_sources([record("https://a.gov/")], extra_domains="townoftuxedo.org")
    with pytest.raises(ValueError):
        verify_official_sources([record("https://a.gov/")], extra_domains=[" . "])
    with pytest.raises(ValueError):
        verify_official_sources([record("https://a.gov/")], extra_domains=[42])


@pytest.mark.parametrize("url", [None, "", "   "])
def test_missing_source_url_is_flagged(url):
    result = check_one(url)
    assert result.issues == ("missing_source_url",)
    assert result.source_url is None
    assert result.host is None
    assert result.official is False


def test_record_without_source_url_key_is_flagged():
    (result,) = verify_official_sources([{"id": "m-1", "captured_at": CAPTURED}])
    assert result.issues == ("missing_source_url",)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://ftp.tuxedogov.gov/minutes.pdf",
        "mailto:clerk@tuxedogov.gov",
        "/minutes/2026-03-04.pdf",
        "www.tuxedogov.gov/minutes.pdf",
        "https://",
        "https://[invalid/",
    ],
)
def test_invalid_urls_are_flagged(url):
    result = check_one(url)
    assert result.issues == ("invalid_url",)
    assert result.host is None
    assert result.official is False


def test_non_string_source_url_raises():
    with pytest.raises(TypeError):
        verify_official_sources([record(123)])


@pytest.mark.parametrize("captured_at", [None, "", "  "])
def test_missing_capture_timestamp_is_flagged(captured_at):
    result = check_one("https://www.tuxedogov.gov/minutes.pdf", captured_at)
    assert result.issues == ("missing_captured_at",)
    assert result.official is True
    assert result.ok is False


def test_record_without_captured_at_key_is_flagged():
    (result,) = verify_official_sources([{"source_url": "https://a.gov/"}])
    assert result.issues == ("missing_captured_at",)


@pytest.mark.parametrize(
    "captured_at",
    [
        "2026-03-04",
        "2026-03-04T12:00:00",
        "2026-03-04T12:00:00+00:00",
        "2026-03-04T12:00:00z",
        datetime(2026, 3, 4, 12, tzinfo=timezone.utc),
    ],
)
def test_valid_capture_timestamps(captured_at):
    assert check_one("https://a.gov/", captured_at).ok


@pytest.mark.parametrize("captured_at", ["yesterday", "2026-13-01", "03/04/2026", 1709553600, ["2026"]])
def test_invalid_capture_timestamps_are_flagged(captured_at):
    result = check_one("https://a.gov/", captured_at)
    assert result.issues == ("invalid_captured_at",)
    assert result.official is True


def test_multiple_issues_are_sorted():
    result = check_one("https://www.facebook.com/town", None)
    assert result.issues == ("missing_captured_at", "social_media")
    assert all(issue in ISSUE_CODES for issue in result.issues)


def test_results_preserve_order_and_record_ids():
    results = verify_official_sources(
        [
            record("https://a.gov/", id="agenda-1"),
            record("https://example.com/"),
            record("https://b.us/", id=7),
        ]
    )
    assert [r.record_id for r in results] == ["agenda-1", "1", "7"]
    assert [r.ok for r in results] == [True, False, True]


def test_accepts_generators_and_empty_input():
    assert verify_official_sources([]) == []
    results = verify_official_sources(record(u) for u in ("https://a.gov/", "https://b.gov/"))
    assert len(results) == 2


def test_results_are_deterministic_and_immutable():
    records = [record("https://a.gov/"), record("https://x.com/a", None)]
    first = verify_official_sources(records)
    assert first == verify_official_sources(records)
    with pytest.raises(AttributeError):
        first[0].official = False


def test_input_records_are_not_mutated():
    records = [record(" https://a.gov/ ")]
    snapshot = [dict(r) for r in records]
    (result,) = verify_official_sources(records)
    assert records == snapshot
    assert result.source_url == "https://a.gov/"


@pytest.mark.parametrize("records", ["https://a.gov/", b"x", {"source_url": "https://a.gov/"}])
def test_records_must_be_an_iterable_of_mappings(records):
    with pytest.raises(TypeError):
        verify_official_sources(records)


def test_non_mapping_record_raises():
    with pytest.raises(TypeError):
        verify_official_sources(["https://a.gov/"])
