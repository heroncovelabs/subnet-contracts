import xml.etree.ElementTree as ET
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.portal_manhattan_cb7_ny import (
    ATOM_FILE,
    CALENDAR_FILE,
    ICS_FILE,
    INDEX_FILE,
    RESOLUTIONS_FILE,
    build_manhattan_cb7_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"
CB7_URL = "https://cbmanhattan.cityofnewyork.us/cb7/calendar/"
COUNCIL_URL = "https://legistar.council.nyc.gov/Calendar.aspx"
ZOOM_URL = "https://us06web.zoom.us/j/81234567890"

CB7_MEETINGS = [
    {
        "title": "Land Use Committee Meeting",
        "committee": "Land Use",
        "date": "2026-03-04",
        "time": "6:30 PM",
        "location": "250 West 87th Street",
        "url": CB7_URL,
        "zoom_url": ZOOM_URL,
    },
    {
        "title": "Preservation Committee: <Riverside> facade",
        "committee": "Preservation",
        "date": "2026-02-11",
        "time": "7:00 PM",
        "url": CB7_URL,
    },
    {
        "title": "Joint Transportation / Parks & Environment Meeting",
        "committee": ["Transportation", "Parks & Environment"],
        "date": "2026-03-10",
        "url": CB7_URL,
        "status": "Cancelled",
    },
    {
        "title": "Monthly Full Board Meeting",
        "committee": "Full Board",
        "type": "meeting",
        "date": "2026-02-03",
        "time": "6:30 PM",
        "url": CB7_URL,
    },
]

COUNCIL_MEETINGS = [
    {
        "title": "Subcommittee on Landmarks, Public Sitings and Dispositions",
        "committee": "Subcommittee on Landmarks, Public Sitings and Dispositions",
        "date": "2026-03-05",
        "time": "10:00",
        "location": "250 Broadway, 14th Floor",
        "url": COUNCIL_URL,
        "zoom_url": "https://council.zoomgov.com/j/1601234567",
    },
    {
        "title": "Committee on Parks and Recreation",
        "committee": "Parks and Recreation",
        "date": "2026-02-20",
        "url": COUNCIL_URL,
    },
]

RESOLUTIONS = [
    {
        "number": "2026-02-PRES-01",
        "title": "Certificate of appropriateness, 300 Riverside Drive",
        "committee": "Preservation",
        "date": "2026-03-03",
        "url": "https://cbmanhattan.cityofnewyork.us/cb7/resolutions/2026-03.pdf",
        "outcome": "Approved with conditions",
        "vote": {"for": 30, "against": 2, "abstain": 1},
    },
    {
        "title": "Protected bike lane on Amsterdam Avenue",
        "committee": "Transportation",
        "date": "2026-01-06",
        "url": "https://cbmanhattan.cityofnewyork.us/cb7/resolutions/2026-01.pdf",
        "outcome": "Disapproved",
    },
]


def _snapshot(**overrides):
    snapshot = {
        "generated_on": "2026-03-01",
        "cb7_meetings": CB7_MEETINGS,
        "council_meetings": COUNCIL_MEETINGS,
        "resolutions": RESOLUTIONS,
    }
    snapshot.update(overrides)
    return snapshot


def _events(ics):
    events, current = [], None
    for line in ics.replace("\r\n ", "").split("\r\n"):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            events.append(current)
            current = None
        elif current is not None and line:
            key, _, value = line.partition(":")
            current[key] = value
    return events


def _section(page, anchor):
    start = page.index(f'<section id="{anchor}">')
    return page[start : page.index("</section>", start)]


@pytest.fixture(scope="module")
def site():
    return build_manhattan_cb7_portal(_snapshot())


def test_bundle_files_and_determinism(site):
    assert set(site) == {INDEX_FILE, CALENDAR_FILE, RESOLUTIONS_FILE, ICS_FILE, ATOM_FILE}
    assert build_manhattan_cb7_portal(_snapshot()) == site
    for name in (INDEX_FILE, CALENDAR_FILE, RESOLUTIONS_FILE):
        assert "<script" not in site[name]
        assert 'src="http' not in site[name]


def test_index_counts_per_committee_group(site):
    index = site[INDEX_FILE]
    rows = {
        "land-use": "Land Use</a></td><td>1</td><td>0</td><td>0</td>",
        "preservation": "Preservation</a></td><td>1</td><td>1</td><td>1</td>",
        "transportation": "Transportation</a></td><td>1</td><td>0</td><td>1</td>",
        "parks": "Parks</a></td><td>1</td><td>1</td><td>0</td>",
        "other": "Full Board &amp; Other Committees</a></td><td>0</td><td>1</td><td>0</td>",
    }
    for anchor, row in rows.items():
        assert f'<a href="{CALENDAR_FILE}#{anchor}">{row}' in index
    assert "Meetings: 6. Resolutions: 2. Upcoming meetings with a Zoom link: 2." in index
    for name in (CALENDAR_FILE, RESOLUTIONS_FILE, ICS_FILE, ATOM_FILE):
        assert f'href="{name}"' in index


def test_calendar_groups_committees_and_splits_upcoming(site):
    page = site[CALENDAR_FILE]
    land_use = _section(page, "land-use")
    assert "Land Use Committee Meeting" in land_use
    assert f'<a href="{ZOOM_URL}">Join on Zoom</a>' in land_use
    assert "<td>18:30</td>" in land_use

    preservation = _section(page, "preservation")
    upcoming, past = preservation.split("<h3>Past</h3>")
    assert "NYC Council: Subcommittee on Landmarks" in upcoming
    assert "250 Broadway, 14th Floor" in upcoming
    assert "Preservation Committee: &lt;Riverside&gt; facade" in past
    assert "<Riverside>" not in page

    # A joint meeting appears on both calendars.
    for anchor in ("transportation", "parks"):
        section = _section(page, anchor)
        assert "Joint Transportation / Parks &amp; Environment Meeting" in section
        assert "<td>cancelled</td>" in section
        assert "<td>TBA</td>" in section
    assert "Committee on Parks and Recreation" in _section(page, "parks").split("<h3>Past</h3>")[1]
    assert "Monthly Full Board Meeting" in _section(page, "other")
    assert "In person only" in _section(page, "other")


def test_past_meetings_are_newest_first():
    meetings = [
        dict(CB7_MEETINGS[1], date="2026-01-14"),
        dict(CB7_MEETINGS[1], date="2026-02-11"),
    ]
    page = build_manhattan_cb7_portal(_snapshot(cb7_meetings=meetings))[CALENDAR_FILE]
    past = _section(page, "preservation").split("<h3>Past</h3>")[1]
    assert past.index("2026-02-11") < past.index("2026-01-14")


def test_meeting_on_generation_day_is_upcoming():
    site = build_manhattan_cb7_portal(_snapshot(cb7_meetings=[dict(CB7_MEETINGS[0], date="2026-03-01")]))
    upcoming = _section(site[CALENDAR_FILE], "land-use").split("<h3>Past</h3>")[0]
    assert "Land Use Committee Meeting" in upcoming


def test_resolution_dossiers(site):
    page = site[RESOLUTIONS_FILE]
    assert "<p>Resolutions: 2</p>" in page
    # Newest board action first.
    assert page.index("300 Riverside Drive") < page.index("Amsterdam Avenue")
    assert "<dt>Resolution</dt><dd><code>2026-02-PRES-01</code></dd>" in page
    assert "<dt>Outcome</dt><dd>approved with conditions</dd>" in page
    assert "<dt>Vote</dt><dd>for 30, against 2, abstain 1</dd>" in page
    assert "<dt>Calendar</dt><dd>Preservation</dd>" in page
    assert '<a href="https://cbmanhattan.cityofnewyork.us/cb7/resolutions/2026-03.pdf">' in page
    # The CB7 committee meeting before the vote is linked; the council meeting is not.
    preservation_dossier = page[page.index("300 Riverside Drive") : page.index("Amsterdam Avenue")]
    assert f'<li>2026-02-11: <a href="{CB7_URL}">' in preservation_dossier
    assert "Landmarks" not in preservation_dossier
    transportation_dossier = page[page.index("Amsterdam Avenue") :]
    assert "<code>Unnumbered</code>" in transportation_dossier
    assert "<dt>Vote</dt><dd>Not recorded</dd>" in transportation_dossier
    assert "<h3>Committee meetings</h3>\n<p>None.</p>" in transportation_dossier


def test_ics_events(site):
    ics = site[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "TZID:America/New_York" in ics
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    events = _events(ics)
    assert len(events) == 6
    assert len({event["UID"] for event in events}) == 6
    assert all(event["DTSTAMP"] == "20260301T000000Z" for event in events)
    land_use = next(e for e in events if "Land Use" in e["SUMMARY"])
    assert land_use["DTSTART;TZID=America/New_York"] == "20260304T183000"
    assert land_use["SUMMARY"] == "Manhattan Community Board 7 - Land Use Committee Meeting"
    assert f"Join on Zoom: {ZOOM_URL}" in land_use["DESCRIPTION"]
    assert land_use["LOCATION"] == "250 West 87th Street"
    assert land_use["CATEGORIES"] == "Land Use"
    assert land_use["URL"] == CB7_URL
    joint = next(e for e in events if e["SUMMARY"].endswith("Environment Meeting"))
    assert joint["DTSTART;VALUE=DATE"] == "20260310"
    assert joint["STATUS"] == "CANCELLED"
    assert joint["CATEGORIES"] == "Transportation,Parks"
    council = next(e for e in events if "Landmarks" in e["SUMMARY"])
    assert council["DTSTART;TZID=America/New_York"] == "20260305T100000"
    assert "Public Sitings and Dispositions" in council["SUMMARY"]
    assert council["LOCATION"] == "250 Broadway\\, 14th Floor"


def test_atom_feed(site):
    feed = ET.fromstring(site[ATOM_FILE])
    assert feed.findtext(f"{ATOM}id") == "https://sunlight.example.org/manhattan-cb7/"
    assert feed.findtext(f"{ATOM}updated") == "2026-03-01T00:00:00Z"
    entries = feed.findall(f"{ATOM}entry")
    assert len(entries) == 8
    updated = [entry.findtext(f"{ATOM}updated") for entry in entries]
    assert updated == sorted(updated, reverse=True)
    assert updated[0] == "2026-03-10T00:00:00Z"
    ids = [entry.findtext(f"{ATOM}id") for entry in entries]
    assert len(set(ids)) == len(ids)
    assert all(entry_id.startswith("urn:sunlight:") for entry_id in ids)
    by_title = {entry.findtext(f"{ATOM}title"): entry for entry in entries}
    land_use = by_title["Land Use Committee Meeting"]
    assert land_use.find(f"{ATOM}link").get("href") == CB7_URL
    assert ZOOM_URL in land_use.findtext(f"{ATOM}summary")
    assert [c.get("term") for c in land_use.findall(f"{ATOM}category")] == ["land-use"]
    resolution = by_title["Certificate of appropriateness, 300 Riverside Drive"]
    assert resolution.findtext(f"{ATOM}summary") == (
        "Resolution 2026-02-PRES-01: approved with conditions"
    )
    assert "Preservation Committee: <Riverside> facade" in by_title


def test_empty_snapshot():
    site = build_manhattan_cb7_portal({"generated_on": date(2026, 3, 1)})
    assert "Meetings: 0. Resolutions: 0." in site[INDEX_FILE]
    assert site[CALENDAR_FILE].count("<p>None.</p>") == 10
    assert "<p>None.</p>" in site[RESOLUTIONS_FILE]
    assert _events(site[ICS_FILE]) == []
    assert ET.fromstring(site[ATOM_FILE]).findall(f"{ATOM}entry") == []


def test_exact_duplicates_collapse():
    site = build_manhattan_cb7_portal(
        _snapshot(
            cb7_meetings=[CB7_MEETINGS[0], dict(CB7_MEETINGS[0])],
            council_meetings=[COUNCIL_MEETINGS[1], dict(COUNCIL_MEETINGS[1])],
            resolutions=[RESOLUTIONS[0], dict(RESOLUTIONS[0])],
        )
    )
    assert len(_events(site[ICS_FILE])) == 2
    assert "<p>Resolutions: 1</p>" in site[RESOLUTIONS_FILE]


def test_conflicting_duplicate_meeting_rejected():
    other_zoom = dict(CB7_MEETINGS[0], zoom_url="https://zoom.us/j/99999999999")
    with pytest.raises(ValueError, match=r"cb7_meetings\[1\]: conflicts"):
        build_manhattan_cb7_portal(_snapshot(cb7_meetings=[CB7_MEETINGS[0], other_zoom]))


def test_site_url_normalized():
    site = build_manhattan_cb7_portal(_snapshot(site_url=" https://example.org/uws "))
    feed = ET.fromstring(site[ATOM_FILE])
    links = {link.get("rel"): link.get("href") for link in feed.findall(f"{ATOM}link")}
    assert links == {
        "alternate": "https://example.org/uws/index.html",
        "self": "https://example.org/uws/feed.xml",
    }


@pytest.mark.parametrize("site_url", ["ftp://example.org/", "example.org", None])
def test_invalid_site_url(site_url):
    with pytest.raises(ValueError, match="site_url"):
        build_manhattan_cb7_portal(_snapshot(site_url=site_url))


@pytest.mark.parametrize("generated_on", [None, "03/01/2026", datetime(2026, 3, 1)])
def test_invalid_generated_on(generated_on):
    with pytest.raises(ValueError, match="generated_on"):
        build_manhattan_cb7_portal(_snapshot(generated_on=generated_on))


def test_snapshot_must_be_mapping():
    with pytest.raises(ValueError, match="snapshot"):
        build_manhattan_cb7_portal([])


@pytest.mark.parametrize(
    "key, value, message",
    [
        ("cb7_meetings", "none", r"cb7_meetings: must be a list"),
        ("council_meetings", ["x"], r"council_meetings\[0\]: must be a JSON object"),
        ("resolutions", {"a": 1}, r"resolutions: must be a list"),
    ],
)
def test_invalid_collections(key, value, message):
    with pytest.raises(ValueError, match=message):
        build_manhattan_cb7_portal(_snapshot(**{key: value}))


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"url": "https://www.example.com/cb7/"}, r"cb7_meetings\[0\]: .*official CB7"),
        ({"date": "someday"}, r"cb7_meetings\[0\]: .*date"),
        ({"zoom_url": "http://zoom.us/j/1"}, r"cb7_meetings\[0\]\.zoom_url: must be an HTTPS Zoom URL"),
        ({"zoom_url": "https://zoom.us.evil.example/j/1"}, r"zoom_url: must be an HTTPS Zoom URL"),
        ({"zoom_url": "https://meet.google.com/abc"}, r"zoom_url: must be an HTTPS Zoom URL"),
    ],
)
def test_invalid_cb7_meeting(overrides, message):
    with pytest.raises(ValueError, match=message):
        build_manhattan_cb7_portal(_snapshot(cb7_meetings=[dict(CB7_MEETINGS[0], **overrides)]))


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"title": " "}, r"council_meetings\[0\]\.title"),
        ({"committee": None}, r"council_meetings\[0\]\.committee"),
        ({"date": "2026-02-30"}, "ISO date"),
        ({"time": "6:30 PM"}, "24-hour HH:MM"),
        ({"time": "24:00"}, "24-hour HH:MM"),
        ({"status": "maybe"}, r"\.status: unrecognized"),
        ({"url": "https://council.nyc.gov.evil.example/x"}, "official NYC Council"),
        ({"url": "http://council.nyc.gov/calendar"}, "official NYC Council"),
        ({"url": "https://www.nyc.gov/site/manhattancb7"}, "official NYC Council"),
    ],
)
def test_invalid_council_meeting(overrides, message):
    with pytest.raises(ValueError, match=message):
        build_manhattan_cb7_portal(
            _snapshot(council_meetings=[dict(COUNCIL_MEETINGS[1], **overrides)])
        )


def test_council_status_canceled_spelling_normalized():
    meeting = dict(COUNCIL_MEETINGS[1], status="Canceled", date="2026-03-20")
    site = build_manhattan_cb7_portal(_snapshot(council_meetings=[meeting]))
    assert "<td>cancelled</td>" in _section(site[CALENDAR_FILE], "parks")
    [event] = [e for e in _events(site[ICS_FILE]) if "Parks and Recreation" in e["SUMMARY"]]
    assert event["STATUS"] == "CANCELLED"


def test_invalid_resolution_reported():
    bad = dict(RESOLUTIONS[0], outcome="pending")
    with pytest.raises(ValueError, match=r"resolutions: records\[0\]\.outcome"):
        build_manhattan_cb7_portal(_snapshot(resolutions=[bad]))
