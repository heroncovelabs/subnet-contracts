import hashlib
import xml.etree.ElementTree as ET
from datetime import date

import pytest

from subnet_contracts.sunlight.tuxedo_twin_portal_builder import (
    CHECKSUM_FILE,
    COUNTY_FILE,
    ICS_FILE,
    INDEX_FILE,
    NY_18,
    ORANGE_COUNTY,
    RSS_FILE,
    TOWN_FILE,
    VILLAGE_FILE,
    build_twin_portal,
    write_twin_portal,
)

VILLAGE = "village_of_tuxedo_park"
TOWN = "town_of_tuxedo"
STAMP = "2026-12-01T12:00:00Z"
PAGES = (INDEX_FILE, VILLAGE_FILE, TOWN_FILE, COUNTY_FILE)
ALL_FILES = {*PAGES, ICS_FILE, RSS_FILE, CHECKSUM_FILE}


def _event(scope, event_id, **extra):
    event = {
        "event_id": event_id,
        "scope": scope,
        "title": f"Sample meeting {event_id}",
        "url": f"https://example.org/events/{event_id}",
        "date": "2026-12-10",
    }
    event.update(extra)
    return event


def _issue(scopes, issue_id, **extra):
    issue = {
        "issue_id": issue_id,
        "scopes": scopes,
        "title": f"Sample issue {issue_id}",
        "status": "open",
        "opened_on": "2026-02-01",
        "url": f"https://example.org/issues/{issue_id}",
    }
    issue.update(extra)
    return issue


EVENTS = [
    _event(VILLAGE, "v1"),
    _event(TOWN, "t1", date=None, start="2026-12-09T19:00:00-05:00", end="2026-12-09T21:00:00-05:00"),
    _event(ORANGE_COUNTY, "c1", location="Room 1, Floor 2; East"),
    _event(NY_18, "d1", date=date(2026, 11, 1)),
]
ISSUES = [
    _issue([VILLAGE], "i-village"),
    _issue([TOWN, VILLAGE], "i-shared"),
    _issue([ORANGE_COUNTY], "i-county", status="historical", closed_on="2026-03-01"),
    _issue([NY_18], "i-district"),
]


def _build(**kwargs):
    kwargs.setdefault("events", EVENTS)
    kwargs.setdefault("issues", ISSUES)
    return build_twin_portal(generated_at=STAMP, **kwargs)


def _items(site):
    return ET.fromstring(site[RSS_FILE]).find("channel").findall("item")


def test_bundle_is_deterministic_and_order_independent():
    site = _build()
    assert set(site) == ALL_FILES
    assert site == _build(events=EVENTS[::-1], issues=ISSUES[::-1])


@pytest.mark.parametrize(
    "page, ids",
    [
        (INDEX_FILE, {"v1", "t1", "c1", "d1"}),
        (VILLAGE_FILE, {"v1", "t1", "c1", "d1"}),
        (TOWN_FILE, {"t1", "c1", "d1"}),
        (COUNTY_FILE, {"c1", "d1"}),
    ],
)
def test_pages_show_overlapping_scopes(page, ids):
    html = _build()[page]
    assert {i for i in ("v1", "t1", "c1", "d1") if f"/events/{i}" in html} == ids


def test_issue_visibility_and_status_sections():
    site = _build()
    assert "i-village" not in site[TOWN_FILE]
    assert "i-shared" in site[TOWN_FILE]
    assert "i-shared" not in site[COUNTY_FILE]
    open_part, historical_part = site[INDEX_FILE].split("<h2>Historical issues</h2>")
    assert "i-county" in historical_part and "i-county" not in open_part
    assert "i-district" in open_part and "i-district" not in historical_part


def test_pages_are_self_contained():
    site = _build()
    for page in PAGES:
        assert site[page].startswith("<!DOCTYPE html>")
        assert "<script" not in site[page]
        assert "src=" not in site[page]
        assert f'href="{ICS_FILE}"' in site[page]
        assert f'href="{RSS_FILE}"' in site[page]
        assert "Generated 2026-12-01 12:00 UTC" in site[page]


def test_ics_has_all_day_and_timed_events():
    ics = _build()[ICS_FILE]
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    text = ics.replace("\r\n ", "")
    assert text.count("BEGIN:VEVENT") == 4
    assert "DTSTART:20261210T000000Z\r\nDTEND:20261210T020000Z" in text
    assert "DTSTART;VALUE=DATE:20261101\r\nDTEND;VALUE=DATE:20261102" in text
    assert "LOCATION:Room 1\\, Floor 2\\; East" in text
    assert text.count("DTSTAMP:20261201T120000Z") == 4


def test_rss_covers_events_and_issues():
    site = _build(site_url="https://example.org/portal")
    items = _items(site)
    assert len(items) == len(EVENTS) + len(ISSUES)
    assert len({item.findtext("guid") for item in items}) == len(items)
    titles = [item.findtext("title") for item in items]
    assert "[modified] Orange County, NY - Historical issue: Sample issue i-county" in titles
    assert f"https://example.org/portal/{RSS_FILE}" in site[RSS_FILE]


def test_record_payloads_join_calendar_and_feed():
    payload = {
        "jurisdiction": "Town of Tuxedo",
        "body": "Town Board",
        "documents": [
            "https://example.org/2026-11-09-agenda.pdf",
            "https://example.org/2026-11-09-minutes.pdf",
            "https://example.org/undated.pdf",
            "https://example.org/bad name-2026-11-09.pdf",
            "mailto:someone@example.org",
        ],
    }
    site = _build(events=(), issues=(), record_payloads=payload)
    assert site[ICS_FILE].count("BEGIN:VEVENT") == 1
    assert len(_items(site)) == 2
    assert "Town Board" in site[TOWN_FILE]
    assert "Town Board" not in site[COUNTY_FILE]
    assert "<li>invalid_url: 2</li>" in site[INDEX_FILE]
    assert "<li>undated_record: 1</li>" in site[INDEX_FILE]
    assert "bad name" not in "".join(site.values())


def test_empty_portal():
    site = build_twin_portal(generated_at=STAMP)
    assert set(site) == ALL_FILES
    for page in PAGES:
        assert "No events." in site[page]
        assert "No open issues." in site[page]
        assert "No historical issues." in site[page]
    assert "BEGIN:VEVENT" not in site[ICS_FILE]
    assert _items(site) == []


def test_free_text_is_escaped():
    hostile = '<script>alert("x")</script> & co'
    site = _build(events=[_event(TOWN, "x", title=hostile)], issues=[_issue([TOWN], "y", summary=hostile)])
    assert "<script" not in site[INDEX_FILE]
    assert "&lt;script&gt;" in site[INDEX_FILE]
    assert any(hostile in item.findtext("title") for item in _items(site))


@pytest.mark.parametrize(
    "event",
    [
        _event("rockland", "x"),
        _event(TOWN, ""),
        _event(TOWN, "x", title="two\r\nBEGIN:VEVENT"),
        _event(TOWN, "x", url="javascript:alert(1)"),
        _event(TOWN, "x", url="https://example.org/a b"),
        _event(TOWN, "x", date="2026-02-30"),
        _event(TOWN, "x", date=None),
        _event(TOWN, "x", start="2026-12-10T10:00:00Z"),
        _event(TOWN, "x", end="2026-12-10T10:00:00Z"),
        _event(TOWN, "x", date=None, start="2026-12-10T10:00:00"),
        _event(TOWN, "x", date=None, start="2026-12-10T10:00:00Z", end="2026-12-10T10:00:00Z"),
    ],
)
def test_rejects_invalid_events(event):
    with pytest.raises(ValueError):
        _build(events=[event])


@pytest.mark.parametrize(
    "issue",
    [
        _issue([], "x"),
        _issue(TOWN, "x"),
        _issue([TOWN], "x", status="pending"),
        _issue([TOWN], "x", status="historical"),
        _issue([TOWN], "x", status="historical", closed_on="2026-01-01"),
        _issue([TOWN], "x", closed_on="2026-03-01"),
        _issue([TOWN], "x", url=None),
    ],
)
def test_rejects_invalid_issues(issue):
    with pytest.raises(ValueError):
        _build(issues=[issue])


def test_rejects_duplicates_bad_containers_and_arguments():
    with pytest.raises(ValueError, match="event_id"):
        _build(events=[EVENTS[0], EVENTS[0]])
    with pytest.raises(ValueError, match="issue_id"):
        _build(issues=[ISSUES[0], ISSUES[0]])
    with pytest.raises(TypeError):
        _build(events=EVENTS[0])
    with pytest.raises(TypeError):
        _build(issues=["x"])
    with pytest.raises(ValueError, match="site_url"):
        _build(site_url="https://example.org/?q=1")
    with pytest.raises(ValueError, match="generated_at"):
        build_twin_portal(generated_at="2026-12-01")


def test_write_twin_portal_matches_build_and_checksums(tmp_path):
    written = write_twin_portal(tmp_path / "site", generated_at=STAMP, events=EVENTS, issues=ISSUES)
    site = _build()
    assert len(written) == len(site)
    for name, content in site.items():
        assert (tmp_path / "site" / name).read_bytes() == content.encode("utf-8")
    for line in site[CHECKSUM_FILE].splitlines():
        digest, name = line.split("  ")
        assert digest == hashlib.sha256(site[name].encode("utf-8")).hexdigest()
