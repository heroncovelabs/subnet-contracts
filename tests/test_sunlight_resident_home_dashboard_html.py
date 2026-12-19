import re
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.resident_home_dashboard_html import (
    DEFAULT_TITLE,
    render_resident_home_html,
)

GENERATED = "2026-12-01T12:00:00Z"


def _meeting(meeting_id="m-1", **overrides):
    base = {
        "meeting_id": meeting_id,
        "level": "local",
        "body": "Village of Tuxedo Park Board of Trustees",
        "title": "Regular Meeting",
        "start": "2026-12-08T23:00:00Z",
        "location": "Village Hall",
        "ics_url": f"calendar/{meeting_id}.ics",
        "source_url": "https://example.gov/notices/1",
        "badges": [],
    }
    base.update(overrides)
    return base


def _issue(issue_id="i-1", **overrides):
    base = {
        "issue_id": issue_id,
        "title": "Local Law 3 of 2026",
        "status": "open",
        "level": "local",
        "body": "Village Board",
        "opened_on": "2026-10-01",
        "source_url": "https://example.gov/matters/3",
    }
    base.update(overrides)
    return base


def _banner(source_id="src-1", **overrides):
    base = {
        "source_id": source_id,
        "label": "Village agendas",
        "state": "verified_no_new_postings",
        "message": "Checked 2026-12-01; no new postings.",
    }
    base.update(overrides)
    return base


def _bundle(**overrides):
    base = {
        "generated_at": GENERATED,
        "meetings": [_meeting()],
        "issues": [_issue()],
        "freshness": [_banner()],
    }
    base.update(overrides)
    return base


def _section(page, section_id):
    return page.split(f'<section id="{section_id}">', 1)[1].split("</section>", 1)[0]


def _ids(fragment, prefix):
    return re.findall(rf'id="{prefix}-([^"]+)"', fragment)


def test_standalone_document_structure():
    page = render_resident_home_html(_bundle())
    assert page.startswith('<!DOCTYPE html>\n<html lang="en">')
    assert page.endswith("</html>\n")
    assert f"<title>{DEFAULT_TITLE}</title>" in page
    assert f"<h1>{DEFAULT_TITLE}</h1>" in page
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in page
    assert "@media" in page
    assert '<time datetime="2026-12-01T12:00:00Z">' in page


def test_no_scripts_or_external_assets():
    page = render_resident_home_html(_bundle())
    assert "<script" not in page
    assert "<link" not in page
    assert "@import" not in page
    assert "url(" not in page
    assert "default-src 'none'" in page


def test_sections_in_order():
    page = render_resident_home_html(_bundle())
    positions = [
        page.index(f'<section id="{name}">')
        for name in ("freshness", "calendar", "open-issues", "historical-issues")
    ]
    assert positions == sorted(positions)
    assert "<h2>My Calendar</h2>" in page
    assert "<h2>Source freshness</h2>" in page


def test_calendar_orders_overlapping_levels():
    same = "2026-12-08T23:00:00Z"
    meetings = [
        _meeting("fed", level="federal", body="US House NY-18", start=same),
        _meeting("state", level="state", body="NY Senate", start=same),
        _meeting("early", level="federal", body="Federal Register", start="2026-12-02T15:00:00Z"),
        _meeting("county", level="county", body="Orange County Legislature", start=same),
        _meeting("local", level="local", start=same),
    ]
    page = render_resident_home_html(_bundle(meetings=meetings))
    assert _ids(_section(page, "calendar"), "meeting") == ["early", "local", "county", "state", "fed"]
    for level in ("local", "county", "state", "federal"):
        assert f'<span class="level">{level}</span>' in page


def test_meeting_start_normalised_to_utc():
    meeting = _meeting(start=datetime(2026, 12, 8, 18, 0, 0, 500, tzinfo=timezone(timedelta(hours=-5))))
    page = render_resident_home_html(_bundle(meetings=[meeting]))
    assert '<time datetime="2026-12-08T23:00:00Z">2026-12-08T23:00:00Z</time>' in page


def test_meeting_ics_and_source_links():
    page = render_resident_home_html(_bundle())
    calendar = _section(page, "calendar")
    assert '<a href="calendar/m-1.ics" rel="noopener">Add to calendar (.ics)</a>' in calendar
    assert '<a href="https://example.gov/notices/1" rel="noopener">Official notice</a>' in calendar


def test_meeting_without_optional_fields():
    meeting = _meeting(location=None, ics_url=None, source_url=None)
    del meeting["badges"]
    calendar = _section(render_resident_home_html(_bundle(meetings=[meeting])), "calendar")
    assert "<a " not in calendar
    assert "badge" not in calendar
    assert "Village Hall" not in calendar


def test_change_badges_rendered():
    badges = [
        {"kind": "rescheduled_time", "label": "Rescheduled from 2026-12-07T23:00:00Z"},
        {"kind": "item_added", "label": "Item added: Budget amendment"},
    ]
    page = render_resident_home_html(_bundle(meetings=[_meeting(badges=badges)]))
    assert (
        '<span class="badge badge-rescheduled_time">Rescheduled from 2026-12-07T23:00:00Z</span>'
        '<span class="badge badge-item_added">Item added: Budget amendment</span>'
    ) in page


def test_issues_split_open_and_historical():
    issues = [
        _issue("a"),
        _issue("b", status="closed", closed_on="2026-11-15"),
        _issue("c", level=None, body=None, opened_on=None, source_url=None),
    ]
    page = render_resident_home_html(_bundle(issues=issues))
    assert _ids(_section(page, "open-issues"), "issue") == ["a", "c"]
    historical = _section(page, "historical-issues")
    assert _ids(historical, "issue") == ["b"]
    assert "Closed 2026-11-15" in historical
    assert '<li class="card" id="issue-c"><strong>Local Law 3 of 2026</strong></li>' in page


def test_freshness_banners_ordered_by_severity():
    banners = [
        _banner("ok", label="A ok"),
        _banner("new", label="B new", state="new_postings", message="3 new postings."),
        _banner("down", label="C down", state="unavailable", message="Last fetch failed."),
        _banner("old", label="D old", state="stale", message="Last fetched 2026-11-20."),
    ]
    freshness = _section(render_resident_home_html(_bundle(freshness=banners)), "freshness")
    order = re.findall(r'data-source="([^"]+)"', freshness)
    assert order == ["down", "old", "new", "ok"]
    assert 'class="banner banner-unavailable"' in freshness
    assert "<strong>C down:</strong> Last fetch failed." in freshness


def test_banner_label_defaults_to_source_id():
    banner = _banner("agendas-feed")
    del banner["label"]
    page = render_resident_home_html(_bundle(freshness=[banner]))
    assert "<strong>agendas-feed:</strong>" in page


def test_empty_bundle_shows_placeholders():
    page = render_resident_home_html({"generated_at": GENERATED})
    assert "No source freshness records." in page
    assert "No meetings on record." in page
    assert "No open issues on record." in page
    assert "No historical issues on record." in page


def test_values_are_escaped():
    hostile = '<script>alert("x")</script>&'
    bundle = _bundle(
        title=hostile,
        meetings=[_meeting(title=hostile, body=hostile, location=hostile,
                           badges=[{"kind": "item_added", "label": hostile}])],
        issues=[_issue(title=hostile)],
        freshness=[_banner(label=hostile, message=hostile)],
    )
    page = render_resident_home_html(bundle)
    assert "<script" not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;" in page


def test_custom_title_whitespace_collapsed():
    page = render_resident_home_html(_bundle(title="  My   Home \n"))
    assert "<title>My Home</title>" in page


def test_deterministic_output():
    bundle = _bundle(meetings=[_meeting("b"), _meeting("a")])
    assert render_resident_home_html(bundle) == render_resident_home_html(bundle)
    reversed_bundle = _bundle(meetings=[_meeting("a"), _meeting("b")])
    assert render_resident_home_html(bundle) == render_resident_home_html(reversed_bundle)


def test_no_political_commentary_vocabulary():
    page = render_resident_home_html(_bundle()).lower()
    for word in ("democrat", "republican", "liberal", "conservative", "partisan"):
        assert word not in page


@pytest.mark.parametrize(
    "bundle, message",
    [
        ("not a mapping", "bundle"),
        ({"meetings": []}, "generated_at"),
        ({"generated_at": "2026-12-01T12:00:00"}, "UTC offset"),
        ({"generated_at": "yesterday"}, "ISO 8601"),
        (_bundle(title=" "), "title"),
        (_bundle(meetings="m-1"), "meetings"),
        (_bundle(meetings=["m-1"]), r"meetings\[0\]"),
        (_bundle(meetings=[_meeting(level="city")]), "level"),
        (_bundle(meetings=[_meeting(), _meeting()]), "duplicate"),
        (_bundle(meetings=[_meeting(title="")]), "title"),
        (_bundle(meetings=[_meeting(start=None)]), "start"),
        (_bundle(meetings=[_meeting(ics_url="calendar/m-1.txt")]), ".ics"),
        (_bundle(meetings=[_meeting(ics_url="javascript:alert(1)//.ics")]), "ics_url"),
        (_bundle(meetings=[_meeting(source_url="data:text/html,hi")]), "source_url"),
        (_bundle(meetings=[_meeting(badges=[{"kind": "x"}])]), "label"),
        (_bundle(meetings=[_meeting(badges="moved")]), "badges"),
        (_bundle(issues=[_issue(status="pending")]), "status"),
        (_bundle(issues=[_issue(), _issue()]), "duplicate"),
        (_bundle(issues=[_issue(level="world")]), "level"),
        (_bundle(freshness=[_banner(state="fresh")]), "state"),
        (_bundle(freshness=[_banner(message=None)]), "message"),
        (_bundle(freshness=[_banner(), _banner()]), "duplicate"),
    ],
)
def test_rejects_malformed_bundles(bundle, message):
    with pytest.raises(ValueError, match=message):
        render_resident_home_html(bundle)
