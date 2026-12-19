import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_tuxedo_town_ny import (
    ATOM_FILE,
    BODY_LABELS,
    DEFAULT_SITE_URL,
    ICS_FILE,
    INDEX_FILE,
    ISSUES_FILE,
    MY_CALENDAR_FILE,
    body_ics_file,
    build_tuxedo_town_portal,
)

TOWN = "https://www.tuxedogov.org"
ATOM = "{http://www.w3.org/2005/Atom}"


def _snapshot():
    return {
        "as_of": "2026-12-01",
        "site_url": "https://portal.example.org/tuxedo",
        "sources": [
            {"body": "town_board", "url": f"{TOWN}/town-board", "fetched_on": "2026-11-30"},
            {"body": "planning_board", "url": f"{TOWN}/planning", "fetched_on": "2026-11-01"},
        ],
        "meetings": [
            {"body": "town_board", "date": "2026-12-14", "url": f"{TOWN}/tb/2026-12-14.pdf",
             "title": "Regular Meeting"},
            {"body": "town_board", "date": "2026-11-23", "url": f"{TOWN}/tb/2026-11-23.pdf"},
            {"body": "planning_board", "date": "2026-12-03", "url": f"{TOWN}/pb/2026-12-03.pdf",
             "title": "Work Session"},
        ],
        "issues": [
            {"id": "tb-2026-41", "body": "town_board", "title": "Local Law 4 of 2026",
             "status": "pending", "opened_on": "2026-10-12", "url": f"{TOWN}/tb/ll-4.pdf"},
            {"id": "zba-2026-07", "body": "zoning_board_of_appeals", "title": "Area variance",
             "status": "approved", "opened_on": "2026-09-01", "closed_on": "2026-11-12",
             "url": f"{TOWN}/zba/2026-07.pdf"},
            {"id": "pb-2026-03", "body": "planning_board", "title": "Site plan review",
             "status": "Tabled", "opened_on": "2026-11-05", "url": f"{TOWN}/pb/2026-03.pdf"},
        ],
    }


def _section(page, element_id):
    start = page.index(f'id="{element_id}"')
    return page[start:page.index("</section>", start)]


def test_bundle_file_names():
    files = build_tuxedo_town_portal(_snapshot())
    assert sorted(files) == sorted([
        INDEX_FILE, MY_CALENDAR_FILE, ISSUES_FILE, ATOM_FILE, ICS_FILE,
        "calendar-town-board.ics", "calendar-planning-board.ics",
        "calendar-zoning-board-of-appeals.ics",
    ])
    assert body_ics_file("zoning_board_of_appeals") == "calendar-zoning-board-of-appeals.ics"


def test_output_is_deterministic_and_does_not_mutate_snapshot():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    assert build_tuxedo_town_portal(snapshot) == build_tuxedo_town_portal(_snapshot())
    assert snapshot == original


def test_index_banners():
    index = build_tuxedo_town_portal(_snapshot())[INDEX_FILE]
    calendar = _section(index, "my-calendar")
    assert "2 upcoming meetings" in calendar
    assert "Next: 2026-12-03, Planning Board: Work Session." in calendar
    issues = _section(index, "issues")
    assert "<tr><td>Town Board</td><td>1</td><td>0</td></tr>" in issues
    assert "<tr><td>Planning Board</td><td>1</td><td>0</td></tr>" in issues
    assert "<tr><td>Zoning Board of Appeals</td><td>0</td><td>1</td></tr>" in issues
    assert f'<a href="{ISSUES_FILE}#open">2</a>' in issues
    assert f'<a href="{ISSUES_FILE}#historical">1</a>' in issues


def test_source_freshness_banner_on_every_page():
    files = build_tuxedo_town_portal(_snapshot())
    for name in (INDEX_FILE, MY_CALENDAR_FILE, ISSUES_FILE):
        banner = _section(files[name], "source-freshness")
        assert "Snapshot as of 2026-12-01." in banner
        assert "Town Board: fresh, fetched 2026-11-30 (1 days before snapshot)" in banner
        assert "Planning Board: stale, fetched 2026-11-01 (30 days before snapshot)" in banner
        assert "Zoning Board of Appeals: missing (no source in this snapshot)" in banner


def test_max_source_age_controls_staleness():
    snapshot = _snapshot()
    snapshot["max_source_age_days"] = 30
    banner = _section(build_tuxedo_town_portal(snapshot)[INDEX_FILE], "source-freshness")
    assert "Planning Board: fresh" in banner
    snapshot["max_source_age_days"] = 0
    banner = _section(build_tuxedo_town_portal(snapshot)[INDEX_FILE], "source-freshness")
    assert "Town Board: stale" in banner


def test_my_calendar_groups_upcoming_and_past_by_body():
    page = build_tuxedo_town_portal(_snapshot())[MY_CALENDAR_FILE]
    for slug in BODY_LABELS:
        assert f'href="{body_ics_file(slug)}"' in page
    town = page[page.index('id="town-board"'):page.index('id="planning-board"')]
    upcoming, past = town.split("<h3>Past</h3>")
    assert "2026-12-14" in upcoming and "2026-11-23" not in upcoming
    assert f'<a href="{TOWN}/tb/2026-11-23.pdf">Meeting</a>' in past
    zba = page[page.index('id="zoning-board-of-appeals"'):]
    assert zba.count("<p>No meetings.</p>") == 2


def test_issues_page_splits_and_orders_by_latest_activity():
    page = build_tuxedo_town_portal(_snapshot())[ISSUES_FILE]
    open_part, historical = page.split('<h2 id="historical">')
    assert open_part.index("issue-pb-2026-03") < open_part.index("issue-tb-2026-41")
    assert "<td>Tabled</td>" in open_part
    assert "issue-zba-2026-07" in historical
    assert "<td>2026-09-01</td><td>2026-11-12</td>" in historical


def test_ics_calendars():
    files = build_tuxedo_town_portal(_snapshot())
    ics = files[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 3
    assert "DTSTART;VALUE=DATE:20261214\r\nDTEND;VALUE=DATE:20261215\r\n" in ics
    assert "DTSTAMP:20261201T000000Z" in ics
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    town = files["calendar-town-board.ics"]
    assert town.count("BEGIN:VEVENT") == 2
    assert "X-WR-CALNAME:Town of Tuxedo Town Board" in town
    zba = files["calendar-zoning-board-of-appeals.ics"]
    assert "BEGIN:VEVENT" not in zba


def test_atom_feed_is_well_formed_and_ordered():
    feed = ET.fromstring(build_tuxedo_town_portal(_snapshot())[ATOM_FILE])
    assert feed.find(f"{ATOM}id").text == "https://portal.example.org/tuxedo/"
    assert feed.find(f"{ATOM}updated").text == "2026-12-01T00:00:00Z"
    entries = feed.findall(f"{ATOM}entry")
    assert len(entries) == 6
    updated = [entry.find(f"{ATOM}updated").text for entry in entries]
    assert updated == sorted(updated, reverse=True)
    titles = [entry.find(f"{ATOM}title").text for entry in entries]
    assert titles[0] == "Town Board: Regular Meeting"
    zba = entries[titles.index("Area variance")]
    assert zba.find(f"{ATOM}category").get("label") == "Zoning Board of Appeals"
    assert zba.find(f"{ATOM}summary").text.endswith("closed 2026-11-12.")


def test_markup_in_snapshot_text_is_escaped():
    snapshot = _snapshot()
    snapshot["issues"][0]["title"] = '<script>alert("x")</script> & co'
    snapshot["meetings"][0]["title"] = "<b>Special</b>"
    files = build_tuxedo_town_portal(snapshot)
    for name in (INDEX_FILE, MY_CALENDAR_FILE, ISSUES_FILE, ATOM_FILE):
        assert "<script>" not in files[name]
        assert "<b>Special</b>" not in files[name]
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; co" in files[ISSUES_FILE]
    ET.fromstring(files[ATOM_FILE])


def test_empty_snapshot_renders_placeholders():
    files = build_tuxedo_town_portal({"as_of": "2026-12-01"})
    assert "No upcoming meetings in this snapshot." in files[INDEX_FILE]
    assert files[ISSUES_FILE].count("<p>No issues.</p>") == 2
    assert files[ICS_FILE].count("BEGIN:VEVENT") == 0
    feed = ET.fromstring(files[ATOM_FILE])
    assert feed.find(f"{ATOM}id").text == DEFAULT_SITE_URL
    assert feed.findall(f"{ATOM}entry") == []


def test_duplicate_meetings_are_merged():
    snapshot = _snapshot()
    snapshot["meetings"].append(dict(snapshot["meetings"][0]))
    assert build_tuxedo_town_portal(snapshot)[ICS_FILE].count("BEGIN:VEVENT") == 3


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda s: s.pop("as_of"), "as_of"),
        (lambda s: s.update(as_of="12/01/2026"), "ISO date"),
        (lambda s: s.update(site_url="ftp://example.org"), "site_url"),
        (lambda s: s.update(max_source_age_days=-1), "max_source_age_days"),
        (lambda s: s.update(max_source_age_days=True), "max_source_age_days"),
        (lambda s: s.update(meetings="nope"), "meetings: must be a list"),
        (lambda s: s["meetings"].append("x"), "must be a mapping"),
        (lambda s: s["meetings"][0].update(body="village_board"), "body must be one of"),
        (lambda s: s["meetings"][0].update(url="javascript:alert(1)"), r"http\(s\) URL"),
        (lambda s: s["meetings"][0].update(title="  "), "title"),
        (lambda s: s["sources"].append(dict(s["sources"][0])), "duplicate source"),
        (lambda s: s["sources"][0].update(fetched_on="2026-12-02"), "after as_of"),
        (lambda s: s["issues"].append(dict(s["issues"][0])), "duplicate issue id"),
        (lambda s: s["issues"][0].update(id="Bad ID"), "id must be"),
        (lambda s: s["issues"][0].update(status="rumored"), "unknown status"),
        (lambda s: s["issues"][0].update(closed_on="2026-11-01"), "open issue"),
        (lambda s: s["issues"][1].update(closed_on="2026-08-01"), "before opened_on"),
        (lambda s: s["issues"][1].pop("url"), "url"),
    ],
)
def test_invalid_snapshots_are_rejected(mutate, message):
    snapshot = _snapshot()
    mutate(snapshot)
    with pytest.raises(ValueError, match=message):
        build_tuxedo_town_portal(snapshot)


def test_non_mapping_snapshot_is_rejected():
    with pytest.raises(ValueError, match="snapshot: must be a mapping"):
        build_tuxedo_town_portal(["as_of", "2026-12-01"])
