import json

import pytest

from subnet_contracts.sunlight.source_link_auditor import (
    LINK_STATUSES,
    OFFICIAL_DOMAINS,
    audit_source_links,
    is_official_url,
)

MINUTES = "https://www.townofexample.gov/minutes/2026-03-04.pdf"
AGENDA = "https://www.townofexample.gov/agenda/2026-03-04.pdf"
BUDGET = "https://finance.state.ny.us/budget/fy2027.pdf"
RULE = "https://www.federalregister.gov/documents/2026/03/04/rule"


def page(*hrefs):
    anchors = "".join(f'<li><a href="{href}">source</a></li>' for href in hrefs)
    return f"<!DOCTYPE html><html><body><ul>{anchors}</ul></body></html>"


class FakeChecker:
    """Deterministic stand-in for an HTTP client that records every request."""

    def __init__(self, results=None, default=None):
        self.results = results or {}
        self.default = default if default is not None else {"status": 200}
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        result = self.results.get(url, self.default)
        if isinstance(result, Exception):
            raise result
        return result


def test_all_links_ok_reports_clean_audit():
    pages = {"index.html": page(MINUTES, AGENDA), "budget.html": page(BUDGET)}
    report = audit_source_links(pages, FakeChecker())
    assert report["ok"] is True
    assert report["pages_scanned"] == 2
    assert report["links_checked"] == 3
    assert report["counts"] == {"ok": 3, "redirected": 0, "broken": 0}
    assert report["findings"] == []
    assert [link["url"] for link in report["links"]] == sorted([MINUTES, AGENDA, BUDGET])
    assert report["links"][0] == {
        "url": BUDGET,
        "status": "ok",
        "http_status": 200,
        "final_url": None,
        "offsite": False,
        "error": None,
        "pages": ["budget.html"],
    }


def test_each_url_is_checked_once_and_lists_every_linking_page():
    pages = {"b.html": page(MINUTES), "a.html": page(MINUTES, MINUTES), "c.html": page(AGENDA)}
    checker = FakeChecker()
    report = audit_source_links(pages, checker)
    assert sorted(checker.calls) == sorted([MINUTES, AGENDA])
    assert len(checker.calls) == 2
    by_url = {link["url"]: link for link in report["links"]}
    assert by_url[MINUTES]["pages"] == ["a.html", "b.html"]
    assert by_url[AGENDA]["pages"] == ["c.html"]


def test_broken_link_is_flagged_on_every_page():
    pages = {"a.html": page(MINUTES), "b.html": page(MINUTES, AGENDA)}
    checker = FakeChecker({MINUTES: {"status": 404}})
    report = audit_source_links(pages, checker)
    assert report["ok"] is False
    assert report["counts"] == {"ok": 1, "redirected": 0, "broken": 1}
    assert report["findings"] == [
        {
            "page": "a.html",
            "url": MINUTES,
            "code": "broken",
            "message": f"official source link is broken (HTTP 404): {MINUTES}",
        },
        {
            "page": "b.html",
            "url": MINUTES,
            "code": "broken",
            "message": f"official source link is broken (HTTP 404): {MINUTES}",
        },
    ]


@pytest.mark.parametrize("status, expected", [(100, "broken"), (204, "ok"), (299, "ok")])
def test_status_boundaries(status, expected):
    report = audit_source_links({"p.html": page(MINUTES)}, FakeChecker(default={"status": status}))
    assert report["links"][0]["status"] == expected


@pytest.mark.parametrize("status", [400, 410, 500, 503, 599])
def test_error_statuses_are_broken(status):
    report = audit_source_links({"p.html": page(MINUTES)}, FakeChecker(default={"status": status}))
    assert report["links"][0]["status"] == "broken"
    assert report["links"][0]["http_status"] == status


def test_missing_response_is_broken_with_error_text():
    checker = FakeChecker({MINUTES: {"status": None, "error": "DNS lookup failed"}})
    report = audit_source_links({"p.html": page(MINUTES)}, checker)
    link = report["links"][0]
    assert link["status"] == "broken"
    assert link["http_status"] is None
    assert link["error"] == "DNS lookup failed"
    assert report["findings"][0]["message"] == (
        f"official source link is broken (DNS lookup failed): {MINUTES}"
    )


def test_missing_response_without_error_text():
    report = audit_source_links({"p.html": page(MINUTES)}, FakeChecker(default={"status": None}))
    assert report["findings"][0]["message"] == f"official source link is broken (no response): {MINUTES}"


def test_checker_exception_is_recorded_as_broken():
    checker = FakeChecker({MINUTES: TimeoutError("timed out")})
    report = audit_source_links({"p.html": page(MINUTES, AGENDA)}, checker)
    by_url = {link["url"]: link for link in report["links"]}
    assert by_url[MINUTES]["status"] == "broken"
    assert by_url[MINUTES]["error"] == "TimeoutError: timed out"
    assert by_url[AGENDA]["status"] == "ok"


def test_followed_redirect_to_another_official_url():
    moved = "https://records.townofexample.gov/minutes/2026-03-04.pdf"
    checker = FakeChecker({MINUTES: {"status": 200, "final_url": moved}})
    report = audit_source_links({"p.html": page(MINUTES)}, checker)
    link = report["links"][0]
    assert link["status"] == "redirected"
    assert link["final_url"] == moved
    assert link["offsite"] is False
    assert report["findings"] == [
        {
            "page": "p.html",
            "url": MINUTES,
            "code": "redirected",
            "message": f"official source link redirects: {MINUTES} -> {moved}",
        }
    ]


def test_redirect_to_non_official_host_is_marked_offsite():
    parked = "https://parked-domains.example.com/landing"
    checker = FakeChecker({MINUTES: {"status": 200, "final_url": parked}})
    report = audit_source_links({"p.html": page(MINUTES)}, checker)
    assert report["links"][0]["offsite"] is True
    assert report["findings"][0]["message"] == (
        f"official source link redirects to a non-official host: {MINUTES} -> {parked}"
    )


def test_unfollowed_3xx_is_redirected():
    checker = FakeChecker({MINUTES: {"status": 301, "final_url": AGENDA}, AGENDA: {"status": 302}})
    report = audit_source_links({"p.html": page(MINUTES, AGENDA)}, checker)
    by_url = {link["url"]: link for link in report["links"]}
    assert by_url[MINUTES]["status"] == "redirected"
    assert by_url[AGENDA]["status"] == "redirected"
    assert by_url[AGENDA]["offsite"] is False
    messages = {finding["url"]: finding["message"] for finding in report["findings"]}
    assert messages[AGENDA] == f"official source link redirects: {AGENDA} -> an unknown location"


def test_redirect_to_broken_target_reports_final_status():
    moved = "https://records.townofexample.gov/gone.pdf"
    checker = FakeChecker({MINUTES: {"status": 404, "final_url": moved}})
    report = audit_source_links({"p.html": page(MINUTES)}, checker)
    assert report["links"][0]["status"] == "broken"


def test_final_url_differing_only_in_host_case_or_fragment_is_ok():
    final = "https://WWW.TownOfExample.GOV/minutes/2026-03-04.pdf#page=2"
    checker = FakeChecker({MINUTES: {"status": 200, "final_url": final}})
    report = audit_source_links({"p.html": page(MINUTES)}, checker)
    assert report["links"][0]["status"] == "ok"


def test_http_to_https_upgrade_is_a_redirect():
    insecure = MINUTES.replace("https://", "http://")
    checker = FakeChecker({insecure: {"status": 200, "final_url": MINUTES}})
    report = audit_source_links({"p.html": page(insecure)}, checker)
    assert report["links"][0]["status"] == "redirected"


def test_non_official_relative_and_other_scheme_links_are_ignored():
    html = page(
        "https://news.example.com/story",
        "/meetings/2026-03-04.html",
        "../index.html",
        "#top",
        "mailto:clerk@townofexample.gov",
        "ftp://files.townofexample.gov/a.pdf",
        "javascript:void(0)",
        "https://notgov.example/gov",
        "https://example.gov.evil.com/doc",
        MINUTES,
    )
    checker = FakeChecker()
    report = audit_source_links({"p.html": html}, checker)
    assert checker.calls == [MINUTES]
    assert report["links_checked"] == 1


def test_fragment_is_dropped_and_scheme_host_normalized():
    html = page(MINUTES + "#page=3", "HTTPS://WWW.TOWNOFEXAMPLE.GOV/minutes/2026-03-04.pdf")
    checker = FakeChecker()
    report = audit_source_links({"p.html": html}, checker)
    assert checker.calls == [MINUTES]
    assert report["links"][0]["pages"] == ["p.html"]


def test_query_and_path_case_are_preserved():
    upper = "https://www.townofexample.gov/Minutes/2026.pdf?id=7"
    checker = FakeChecker()
    audit_source_links({"p.html": page(upper)}, checker)
    assert checker.calls == [upper]


def test_html_entities_in_href_are_decoded():
    html = '<a href="https://data.example.gov/doc?id=1&amp;fmt=pdf">doc</a>'
    checker = FakeChecker()
    audit_source_links({"p.html": html}, checker)
    assert checker.calls == ["https://data.example.gov/doc?id=1&fmt=pdf"]


def test_only_anchor_hrefs_are_collected():
    html = (
        '<link rel="stylesheet" href="https://cdn.example.gov/site.css">'
        '<img src="https://img.example.gov/seal.png">'
        '<a name="top">no href</a><a href="">empty</a>'
        f'<A HREF="{MINUTES}">upper-case tag</A>'
    )
    checker = FakeChecker()
    audit_source_links({"p.html": html}, checker)
    assert checker.calls == [MINUTES]


def test_bytes_pages_are_decoded_as_utf8():
    html = page(MINUTES).replace("source", "Résumé des procès-verbaux").encode("utf-8")
    report = audit_source_links({"p.html": html}, FakeChecker())
    assert report["links_checked"] == 1


def test_custom_official_domains():
    county = "https://records.examplecounty.org/minutes.pdf"
    pages = {"p.html": page(county, MINUTES)}
    checker = FakeChecker()
    report = audit_source_links(pages, checker, official_domains=["ExampleCounty.org."])
    assert checker.calls == [county]
    assert report["links_checked"] == 1


def test_empty_pages_and_pages_without_links():
    assert audit_source_links({}, FakeChecker()) == {
        "ok": True,
        "pages_scanned": 0,
        "links_checked": 0,
        "counts": {"ok": 0, "redirected": 0, "broken": 0},
        "links": [],
        "findings": [],
    }
    report = audit_source_links({"about.html": "<p>No links here.</p>"}, FakeChecker())
    assert report["pages_scanned"] == 1
    assert report["links_checked"] == 0


def test_report_is_deterministic_and_json_serializable():
    pages = {"z.html": page(RULE, MINUTES), "a.html": page(BUDGET, MINUTES)}
    results = {MINUTES: {"status": 404}, RULE: {"status": 200, "final_url": RULE + "/v2"}}
    first = audit_source_links(pages, FakeChecker(results))
    second = audit_source_links(dict(reversed(list(pages.items()))), FakeChecker(results))
    assert first == second
    assert json.loads(json.dumps(first)) == first
    assert [(f["page"], f["url"]) for f in first["findings"]] == [
        ("a.html", MINUTES),
        ("z.html", RULE),
        ("z.html", MINUTES),
    ]


def test_is_official_url():
    assert is_official_url(MINUTES)
    assert is_official_url("http://gov/doc")
    assert is_official_url("https://army.mil./page")
    assert is_official_url(BUDGET)
    assert not is_official_url("https://example.com/gov")
    assert not is_official_url("/relative/path")
    assert not is_official_url("ftp://ftp.example.gov/file")
    assert not is_official_url("https://[broken/doc")
    assert is_official_url("https://data.example.org", official_domains=["example.org"])


def test_public_constants():
    assert LINK_STATUSES == ("ok", "redirected", "broken")
    assert OFFICIAL_DOMAINS == ("gov", "mil", "us")


@pytest.mark.parametrize(
    "result, error",
    [
        ("200", TypeError),
        ({}, ValueError),
        ({"status": "200"}, TypeError),
        ({"status": True}, TypeError),
        ({"status": 99}, ValueError),
        ({"status": 600}, ValueError),
        ({"status": 200, "final_url": ""}, TypeError),
        ({"status": 200, "final_url": 5}, TypeError),
        ({"status": None, "error": 5}, TypeError),
    ],
)
def test_malformed_check_results_raise(result, error):
    with pytest.raises(error):
        audit_source_links({"p.html": page(MINUTES)}, lambda url: result)


@pytest.mark.parametrize(
    "pages, check, kwargs, error",
    [
        ([("p.html", "")], FakeChecker(), {}, TypeError),
        ({"p.html": page(MINUTES)}, "not callable", {}, TypeError),
        ({"p.html": 42}, FakeChecker(), {}, TypeError),
        ({"": page(MINUTES)}, FakeChecker(), {}, TypeError),
        ({"p.html": ""}, FakeChecker(), {"official_domains": "gov"}, TypeError),
        ({"p.html": ""}, FakeChecker(), {"official_domains": []}, ValueError),
        ({"p.html": ""}, FakeChecker(), {"official_domains": [" . "]}, ValueError),
    ],
)
def test_invalid_arguments_raise(pages, check, kwargs, error):
    with pytest.raises(error):
        audit_source_links(pages, check, **kwargs)
