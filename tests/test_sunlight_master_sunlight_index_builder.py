import re
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.master_sunlight_index_builder import (
    DEFAULT_TITLE,
    PORTAL_GROUPS,
    UNIFIED_CALENDAR_PATH,
    build_master_sunlight_index,
)
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

AS_OF = "2026-12-01T12:00:00Z"
ALL_IDS = [j.jurisdiction_id for j in PILOT_JURISDICTIONS]


def _all_fresh():
    return {jurisdiction_id: "2026-12-01T06:00:00Z" for jurisdiction_id in ALL_IDS}


def _issue(**overrides):
    base = {
        "issue_id": "SW-1",
        "title": "Agenda PDF missing",
        "jurisdiction_id": "sc-town-bluffton",
        "url": "https://example.org/issues/1",
        "opened_utc": "2026-11-20T09:00:00Z",
    }
    base.update(overrides)
    return base


def _section(page, heading):
    match = re.search(rf"<h3>{heading} \(\d+\)</h3>\n<ul>\n(.*?)\n</ul>", page, re.S)
    assert match, heading
    return match.group(1)


def test_links_all_twenty_portals_and_their_calendar_feeds():
    page = build_master_sunlight_index(AS_OF, last_captured=_all_fresh())
    assert len(ALL_IDS) == 20
    assert "<h2 id=\"portals\">Portals (20)</h2>" in page
    for jurisdiction_id in ALL_IDS:
        assert page.count(f'href="{jurisdiction_id}/index.html"') == 1
        assert page.count(f'href="{jurisdiction_id}/calendar.ics"') == 1


def test_portals_grouped_by_ny_sc_fl_wy_federal_in_roster_order():
    page = build_master_sunlight_index(AS_OF)
    headings = re.findall(r"<h3>([^<(]+) \((\d+)\)</h3>", page)
    assert headings == [
        ("New York", "7"),
        ("South Carolina", "2"),
        ("Florida", "1"),
        ("Wyoming", "3"),
        ("Federal", "7"),
    ]
    assert [heading for _, heading in PORTAL_GROUPS] == [h for h, _ in headings]
    federal = _section(page, "Federal")
    ids = re.findall(r'href="([^"/]+)/index\.html"', federal)
    assert ids == ["cd-ny-18", "cd-ny-01", "cd-ny-12", "cd-sc-01", "cd-wy-al", "fed-ruleclock", "fed-contracttrail"]
    assert "cd-ny-18" not in _section(page, "New York")
    assert re.findall(r'href="([^"/]+)/index\.html"', _section(page, "Florida")) == ["state-fl"]


def test_unified_calendar_feed_is_linked():
    page = build_master_sunlight_index(AS_OF)
    assert UNIFIED_CALENDAR_PATH == "calendar/all.ics"
    assert f'<link rel="alternate" type="text/calendar" href="{UNIFIED_CALENDAR_PATH}"' in page
    assert f'<a href="{UNIFIED_CALENDAR_PATH}" type="text/calendar">' in page


def test_all_fresh_banner():
    page = build_master_sunlight_index(AS_OF, last_captured=_all_fresh())
    assert '<p class="banner banner-ok" role="status">All 20 portals captured within the last 48 hours.</p>' in page
    assert page.count('class="badge badge-fresh">Fresh</span>') == 20
    assert 'class="banner banner-warn"' not in page


def test_stale_and_missing_portals_flagged():
    captured = _all_fresh()
    captured["state-wy"] = "2026-11-28T12:00:00Z"
    del captured["fed-ruleclock"]
    del captured["ny-town-tuxedo"]
    page = build_master_sunlight_index(AS_OF, last_captured=captured)
    assert (
        "Data freshness warning: 1 stale (older than 48 hours) and 2 with no captured data of 20 portals."
        in page
    )
    assert re.search(r'id="portal-state-wy">.*?badge-stale">Stale</span> last captured', page)
    assert re.search(r'id="portal-fed-ruleclock">.*?badge-missing">No data</span> never captured', page)
    assert page.count("badge-fresh") == 17


def test_no_captures_reports_every_portal_missing():
    page = build_master_sunlight_index(AS_OF)
    assert "Data freshness warning: 20 with no captured data of 20 portals." in page
    assert page.count("never captured") == 20


def test_stale_threshold_is_inclusive_and_configurable():
    captured = _all_fresh()
    captured["state-ny"] = "2026-11-30T12:00:00Z"  # exactly 24 hours old
    page = build_master_sunlight_index(AS_OF, last_captured=captured, stale_after_hours=24)
    assert "All 20 portals captured within the last 24 hours." in page
    captured["state-ny"] = "2026-11-30T11:59:59Z"
    page = build_master_sunlight_index(AS_OF, last_captured=captured, stale_after_hours=24)
    assert "1 stale (older than 24 hours)" in page


def test_timestamps_normalized_to_utc():
    as_of = datetime(2026, 12, 1, 7, 0, 0, 500, tzinfo=timezone(timedelta(hours=-5)))
    captured = {"state-fl": datetime(2026, 12, 1, 3, 0, tzinfo=timezone(timedelta(hours=-5)))}
    page = build_master_sunlight_index(as_of, last_captured=captured)
    assert '<time datetime="2026-12-01T12:00:00Z">2026-12-01T12:00:00Z</time>' in page
    assert '<time datetime="2026-12-01T08:00:00Z">' in page


def test_open_issues_sorted_oldest_first_with_scope():
    issues = [
        _issue(issue_id="SW-3", title="Feed late", opened_utc="2026-11-25T00:00:00Z", url=None),
        _issue(issue_id="SW-2", title="Site banner typo", jurisdiction_id=None, opened_utc="2026-11-10T00:00:00Z"),
        _issue(),
    ]
    page = build_master_sunlight_index(AS_OF, open_issues=issues)
    assert '<h2 id="issues">Open issues (3)</h2>' in page
    assert re.findall(r"<li>\[(SW-\d)\]", page) == ["SW-2", "SW-1", "SW-3"]
    assert "Site banner typo</a> &mdash; Site-wide" in page
    assert "Agenda PDF missing</a> &mdash; Town of Bluffton" in page
    assert "[SW-3] Feed late &mdash; Town of Bluffton" in page


def test_issue_ties_break_on_issue_id():
    issues = [_issue(issue_id="B"), _issue(issue_id="A")]
    page = build_master_sunlight_index(AS_OF, open_issues=issues)
    assert re.findall(r"<li>\[([AB])\]", page) == ["A", "B"]


def test_no_open_issues():
    page = build_master_sunlight_index(AS_OF)
    assert '<h2 id="issues">Open issues (0)</h2>\n<p>No open issues.</p>' in page


def test_values_are_html_escaped():
    issues = [_issue(title="<script>alert(1)</script> & more", url="https://example.org/?a=1&b=2")]
    page = build_master_sunlight_index(AS_OF, open_issues=issues, title="Watch <b>&</b>")
    assert "<script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in page
    assert 'href="https://example.org/?a=1&amp;b=2"' in page
    assert "<h1>Watch &lt;b&gt;&amp;&lt;/b&gt;</h1>" in page


def test_default_title_and_document_shape():
    page = build_master_sunlight_index(AS_OF)
    assert DEFAULT_TITLE == "Sunlight Watch"
    assert page.startswith("<!DOCTYPE html>\n")
    assert page.endswith("</html>\n")
    assert f"<title>{DEFAULT_TITLE}</title>" in page
    assert "<script" not in page
    assert "Content-Security-Policy" in page


def test_output_is_deterministic():
    kwargs = {"last_captured": _all_fresh(), "open_issues": [_issue(), _issue(issue_id="SW-9")]}
    first = build_master_sunlight_index(AS_OF, **kwargs)
    assert build_master_sunlight_index(AS_OF, **kwargs) == first
    reordered = {
        "last_captured": dict(reversed(list(_all_fresh().items()))),
        "open_issues": [_issue(issue_id="SW-9"), _issue()],
    }
    assert build_master_sunlight_index(AS_OF, **reordered) == first


@pytest.mark.parametrize(
    "as_of",
    ["2026-12-01T12:00:00", datetime(2026, 12, 1, 12), "not a date", 12345, None],
)
def test_rejects_bad_as_of(as_of):
    with pytest.raises(ValueError, match="as_of"):
        build_master_sunlight_index(as_of)


def test_rejects_unknown_jurisdiction_in_last_captured():
    with pytest.raises(ValueError, match="unknown jurisdiction_id 'state-ca'"):
        build_master_sunlight_index(AS_OF, last_captured={"state-ca": AS_OF})


def test_rejects_capture_after_as_of():
    with pytest.raises(ValueError, match="is after as_of"):
        build_master_sunlight_index(AS_OF, last_captured={"state-ny": "2026-12-01T12:00:01Z"})


def test_rejects_naive_capture_and_non_mapping():
    with pytest.raises(ValueError, match="UTC offset"):
        build_master_sunlight_index(AS_OF, last_captured={"state-ny": "2026-12-01T10:00:00"})
    with pytest.raises(ValueError, match="last_captured: must be a mapping"):
        build_master_sunlight_index(AS_OF, last_captured=[("state-ny", AS_OF)])


@pytest.mark.parametrize("hours", [0, -1, 1.5, True, "48"])
def test_rejects_bad_stale_after_hours(hours):
    with pytest.raises(ValueError, match="stale_after_hours"):
        build_master_sunlight_index(AS_OF, stale_after_hours=hours)


@pytest.mark.parametrize("title", ["", "   ", None])
def test_rejects_empty_title(title):
    with pytest.raises(ValueError, match="title"):
        build_master_sunlight_index(AS_OF, title=title)


@pytest.mark.parametrize(
    ("issues", "message"),
    [
        ("SW-1", "open_issues: must be an iterable"),
        (_issue(), "open_issues: must be an iterable"),
        (["SW-1"], r"open_issues\[0\]: must be an object"),
        ([_issue(issue_id="")], r"open_issues\[0\]\.issue_id"),
        ([_issue(), _issue()], r"open_issues\[1\]: duplicate issue_id 'SW-1'"),
        ([_issue(title=" ")], r"open_issues\[0\]\.title"),
        ([_issue(jurisdiction_id="state-tx")], r"open_issues\[0\]\.jurisdiction_id"),
        ([_issue(url="javascript:alert(1)")], r"open_issues\[0\]\.url"),
        ([_issue(url="//example.org/x")], r"open_issues\[0\]\.url"),
        ([_issue(opened_utc=None)], r"open_issues\[0\]\.opened_utc"),
        ([_issue(opened_utc="2026-11-20")], r"open_issues\[0\]\.opened_utc: must include a UTC offset"),
    ],
)
def test_rejects_malformed_issues(issues, message):
    with pytest.raises(ValueError, match=message):
        build_master_sunlight_index(AS_OF, open_issues=issues)
