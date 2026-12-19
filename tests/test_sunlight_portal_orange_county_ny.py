import copy
import xml.etree.ElementTree as ET
from datetime import date

import pytest

from subnet_contracts.sunlight.portal_orange_county_ny import (
    ATOM_FILE,
    CALENDAR_FILE,
    HEARINGS_FILE,
    ICS_FILE,
    INDEX_FILE,
    RESOLUTIONS_FILE,
    TUXEDO_FILE,
    build_orange_county_portal,
)

COUNTY = "https://www.orangecountygov.com"
ATOM = "{http://www.w3.org/2005/Atom}"

SNAPSHOT = {
    "generated_on": "2026-12-19",
    "site_url": "https://portal.example.org/ocny",
    "resolutions": [
        {
            "number": "2026-312",
            "title": "Sterling Forest trail access easement, Town of Tuxedo",
            "introduced_on": "2026-11-05",
            "status": "adopted",
            "acted_on": "2026-12-03",
            "url": f"{COUNTY}/DocumentCenter/View/2026-312",
            "municipalities": ["town-of-tuxedo"],
        },
        {
            "number": "2026-330",
            "title": "Route 17 culvert repair near Tuxedo Park",
            "introduced_on": "2026-12-10",
            "status": "pending",
            "url": f"{COUNTY}/DocumentCenter/View/2026-330",
            "municipalities": ["tuxedo-park"],
        },
        {
            "number": "2026-301",
            "title": "Countywide fleet fuel contract",
            "introduced_on": "2026-10-01",
            "status": "failed",
            "acted_on": "2026-11-05",
            "url": f"{COUNTY}/DocumentCenter/View/2026-301",
        },
    ],
    "meetings": [
        {
            "body": "County Legislature",
            "date": "2026-12-03",
            "time": "14:00",
            "location": "Legislative Chambers, Goshen",
            "url": f"{COUNTY}/AgendaCenter/ViewFile/Agenda/_12032026",
            "resolutions": ["2026-312"],
        },
        {
            "body": "County Legislature",
            "date": "2027-01-07",
            "time": "14:00",
            "url": f"{COUNTY}/AgendaCenter/ViewFile/Agenda/_01072027",
        },
        {
            "body": "Public Works & Capital Projects Committee",
            "date": "2026-12-22",
            "url": f"{COUNTY}/AgendaCenter/ViewFile/Agenda/_12222026",
            "resolutions": ["2026-330", "2026-330"],
        },
    ],
    "hearings": [
        {
            "title": "Tuxedo trail easement",
            "date": "2026-12-03",
            "time": "13:30",
            "location": "Legislative Chambers, Goshen",
            "comment_deadline": "2026-12-03",
            "url": f"{COUNTY}/hearings/2026-312",
            "resolutions": ["2026-312"],
        },
        {
            "title": "2027 County Budget",
            "date": "2026-12-28",
            "comment_deadline": "2027-01-05",
            "url": f"{COUNTY}/hearings/budget-2027",
            "municipalities": ["tuxedo-park", "town-of-tuxedo"],
        },
    ],
}


def _build(**changes):
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot.update(changes)
    return build_orange_county_portal(snapshot)


def test_builds_every_file():
    files = build_orange_county_portal(SNAPSHOT)
    assert set(files) == {
        INDEX_FILE, CALENDAR_FILE, RESOLUTIONS_FILE, HEARINGS_FILE, TUXEDO_FILE, ICS_FILE, ATOM_FILE,
    }
    for name in (INDEX_FILE, CALENDAR_FILE, RESOLUTIONS_FILE, HEARINGS_FILE, TUXEDO_FILE):
        page = files[name]
        assert page.startswith("<!DOCTYPE html>")
        assert "<script" not in page
        assert "Built from official Orange County records on 2026-12-19" in page


def test_output_is_deterministic_and_input_untouched():
    snapshot = copy.deepcopy(SNAPSHOT)
    first = build_orange_county_portal(snapshot)
    assert snapshot == SNAPSHOT
    reordered = copy.deepcopy(SNAPSHOT)
    for key in ("resolutions", "meetings", "hearings"):
        reordered[key].reverse()
    assert build_orange_county_portal(reordered) == first


def test_index_counts():
    page = build_orange_county_portal(SNAPSHOT)[INDEX_FILE]
    assert "<tr><td>Meetings</td><td>2</td><td>3</td></tr>" in page
    assert "<tr><td>Public hearings</td><td>1</td><td>2</td></tr>" in page
    assert "<tr><td>Resolutions</td><td>1</td><td>3</td></tr>" in page


def test_calendar_groups_legislature_then_committees():
    page = build_orange_county_portal(SNAPSHOT)[CALENDAR_FILE]
    assert page.index("<h2>County Legislature</h2>") < page.index(
        "<h2>Public Works &amp; Capital Projects Committee</h2>"
    )
    assert "<h3>Upcoming meetings (1)</h3>" in page
    assert "<h3>Past meetings (1)</h3>" in page
    assert "<td>TBA</td>" in page
    # The duplicated reference to 2026-330 is linked once.
    assert page.count('href="resolutions.html#res-2026-330"') == 1


def test_calendar_lists_legislature_even_without_meetings():
    page = _build(meetings=[])[CALENDAR_FILE]
    assert "<h2>County Legislature</h2>" in page
    assert page.count("<p>None.</p>") == 2


def test_resolutions_newest_first_with_status():
    page = build_orange_county_portal(SNAPSHOT)[RESOLUTIONS_FILE]
    assert page.index("2026-330") < page.index("2026-312") < page.index("2026-301")
    assert '<tr id="res-2026-330">' in page
    assert "<td>pending</td><td>-</td><td>Village of Tuxedo Park</td>" in page
    assert "<td>failed</td><td>2026-11-05</td><td>-</td>" in page


def test_hearings_page_lists_open_comment_windows():
    page = build_orange_county_portal(SNAPSHOT)[HEARINGS_FILE]
    assert "<h3>Upcoming public hearings (1)</h3>" in page
    assert "<h3>Past public hearings (1)</h3>" in page
    assert "<h2>Written comment still open (1)</h2>" in page
    assert "2027 County Budget: comments due 2027-01-05" in page
    assert "Tuxedo trail easement: comments due" not in page


def test_tuxedo_page_includes_records_via_resolutions():
    page = build_orange_county_portal(SNAPSHOT)[TUXEDO_FILE]
    park, town = page.split('<h2 id="town-of-tuxedo">')
    assert '<h2 id="tuxedo-park">' in park
    # Village: committee meeting via 2026-330, budget hearing, one resolution.
    assert "<h3>Meetings (1)</h3>" in park and "<h3>Public hearings (1)</h3>" in park
    assert "<h3>Resolutions (1)</h3>" in park and "Countywide fleet" not in park
    # Town: Legislature meeting via 2026-312, both hearings, one resolution.
    assert "<h3>Meetings (1)</h3>" in town and "<h3>Public hearings (2)</h3>" in town
    assert "<h3>Resolutions (1)</h3>" in town and "Countywide fleet" not in town


def test_ics_feed():
    ics = build_orange_county_portal(SNAPSHOT)[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 5
    assert "DTSTART;TZID=America/New_York:20261203T140000" in ics
    assert "DTSTART;VALUE=DATE:20261222\r\nDTEND;VALUE=DATE:20261223" in ics
    assert "SUMMARY:Public hearing: 2027 County Budget" in ics
    assert "LOCATION:Legislative Chambers\\, Goshen" in ics
    assert "DTSTAMP:20261219T000000Z" in ics
    # Hearing at 13:30 precedes the 14:00 meeting on the same day.
    assert ics.index("T133000") < ics.index("T140000")
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75


def test_ics_folds_long_lines():
    title = "Hearing on " + "the Tuxedo Lake watershed protection plan " * 4
    ics = _build(hearings=[{"title": title, "date": "2027-02-01", "url": f"{COUNTY}/h/1"}])[ICS_FILE]
    assert "\r\n " in ics
    unfolded = ics.replace("\r\n ", "")
    assert f"SUMMARY:Public hearing: {title.strip()}" in unfolded


def test_atom_feed_is_valid_and_newest_first():
    root = ET.fromstring(build_orange_county_portal(SNAPSHOT)[ATOM_FILE])
    assert root.tag == f"{ATOM}feed"
    assert root.find(f"{ATOM}id").text == "https://portal.example.org/ocny/feed.xml"
    assert root.find(f"{ATOM}updated").text == "2026-12-19T00:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    assert len(entries) == 8
    updated = [entry.find(f"{ATOM}updated").text for entry in entries]
    assert updated == sorted(updated, reverse=True)
    titles = [entry.find(f"{ATOM}title").text for entry in entries]
    assert "Resolution 2026-312 (adopted): Sterling Forest trail access easement, Town of Tuxedo" in titles
    assert all(entry.find(f"{ATOM}link").get("href").startswith(COUNTY) for entry in entries)
    ids = [entry.find(f"{ATOM}id").text for entry in entries]
    assert len(set(ids)) == len(ids)


def test_empty_snapshot_builds_default_site():
    files = build_orange_county_portal({"generated_on": date(2026, 12, 19)})
    root = ET.fromstring(files[ATOM_FILE])
    assert root.findall(f"{ATOM}entry") == []
    assert root.find(f"{ATOM}id").text == "https://sunlight.example.org/orange-county-ny/feed.xml"
    assert files[ICS_FILE].count("BEGIN:VEVENT") == 0
    assert "<tr><td>Resolutions</td><td>0</td><td>0</td></tr>" in files[INDEX_FILE]


def test_html_is_escaped():
    files = _build(meetings=[{"body": "<b>Rules</b> Committee", "date": "2027-01-04", "url": f"{COUNTY}/a"}])
    assert "&lt;b&gt;Rules&lt;/b&gt; Committee" in files[CALENDAR_FILE]
    assert "<b>Rules</b>" not in files[CALENDAR_FILE]
    ET.fromstring(files[ATOM_FILE])


@pytest.mark.parametrize(
    "url",
    [
        "http://www.orangecountygov.com/agenda",
        "https://orangecountygov.com.evil.example/agenda",
        "https://www.tuxedogov.org/agenda",
        "https://notorangecountygov.com/agenda",
        "/AgendaCenter/relative",
        "",
    ],
)
def test_rejects_unofficial_urls(url):
    meeting = {"body": "County Legislature", "date": "2027-01-07", "url": url}
    with pytest.raises(ValueError, match=r"meetings\[0\]\.url"):
        _build(meetings=[meeting])


def test_accepts_official_subdomain_and_bare_domain():
    meetings = [
        {"body": "County Legislature", "date": "2027-01-07", "url": "https://orangecountygov.com/a"},
        {"body": "Rules Committee", "date": "2027-01-07", "url": "https://legislature.orangecountygov.com/b"},
    ]
    assert "Rules Committee" in _build(meetings=meetings)[CALENDAR_FILE]


@pytest.mark.parametrize(
    "resolution, message",
    [
        ({"status": "pending", "acted_on": "2026-12-01"}, "pending resolution"),
        ({"status": "adopted", "acted_on": None}, "required once"),
        ({"status": "vetoed"}, "status: must be one of"),
        ({"acted_on": "2026-01-01"}, "must not precede"),
        ({"number": "2026 312"}, "number: must contain"),
        ({"introduced_on": "12/03/2026"}, "ISO date"),
        ({"municipalities": ["goshen"]}, "unsupported municipality"),
        ({"municipalities": "tuxedo-park"}, "must be a list"),
        ({"title": "  "}, "title: must be a non-empty string"),
    ],
)
def test_rejects_invalid_resolutions(resolution, message):
    raw = {**SNAPSHOT["resolutions"][0], **resolution}
    with pytest.raises(ValueError, match=message):
        _build(resolutions=[raw])


def test_rejects_duplicate_resolution_numbers():
    with pytest.raises(ValueError, match="duplicate number"):
        _build(resolutions=[SNAPSHOT["resolutions"][0]] * 2)


def test_rejects_unknown_resolution_reference():
    hearing = {"title": "X", "date": "2027-01-01", "url": f"{COUNTY}/x", "resolutions": ["2099-1"]}
    with pytest.raises(ValueError, match="unknown resolution"):
        _build(hearings=[hearing])


def test_rejects_duplicate_meetings():
    meeting = {"body": "County Legislature", "date": "2027-01-07", "url": f"{COUNTY}/a"}
    duplicate = {**meeting, "body": "county   legislature", "url": f"{COUNTY}/b"}
    with pytest.raises(ValueError, match="duplicate meeting"):
        _build(meetings=[meeting, duplicate])


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"time": "2pm"}, "HH:MM"),
        ({"time": "24:00"}, "HH:MM"),
        ({"date": None}, r"hearings\[0\]\.date: must be an ISO date"),
        ({"comment_deadline": "soon"}, "comment_deadline"),
        ({"location": 5}, "location: must be a string"),
    ],
)
def test_rejects_invalid_hearings(changes, message):
    raw = {**SNAPSHOT["hearings"][1], **changes}
    with pytest.raises(ValueError, match=message):
        _build(hearings=[raw])


@pytest.mark.parametrize(
    "snapshot, message",
    [
        ([], "snapshot: must be an object"),
        ({}, "generated_on"),
        ({"generated_on": "2026-12-19T00:00"}, "generated_on"),
        ({"generated_on": "2026-12-19", "site_url": "ftp://x"}, "site_url"),
        ({"generated_on": "2026-12-19", "meetings": {"body": "x"}}, "meetings: must be a list"),
        ({"generated_on": "2026-12-19", "hearings": ["x"]}, r"hearings\[0\]: must be an object"),
    ],
)
def test_rejects_invalid_snapshots(snapshot, message):
    with pytest.raises(ValueError, match=message):
        build_orange_county_portal(snapshot)
