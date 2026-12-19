import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_suffolk_county_ny import (
    ATOM_FILE,
    CALENDAR_FILE,
    DEFAULT_SITE_URL,
    HEARINGS_FILE,
    ICS_FILE,
    INDEX_FILE,
    RESOLUTIONS_FILE,
    build_suffolk_county_portal,
)

LEG = "https://www.scnylegislature.us"
EH = "https://ehamptonny.gov"
ATOM = "{http://www.w3.org/2005/Atom}"
HTML_FILES = (INDEX_FILE, CALENDAR_FILE, RESOLUTIONS_FILE, HEARINGS_FILE)


def _snapshot():
    return {
        "as_of": "2026-12-01",
        "site_url": "https://portal.example.org/suffolk",
        "sources": [
            {"body": "suffolk_legislature", "url": f"{LEG}/meetings", "fetched_on": "2026-11-30"},
            {"body": "east_hampton_town_board", "url": f"{EH}/agendas", "fetched_on": "2026-11-01"},
        ],
        "meetings": [
            {"body": "suffolk_legislature", "date": "2026-12-08", "url": f"{LEG}/gm/2026-12-08.pdf",
             "title": "General Meeting"},
            {"body": "east_hampton_town_board", "date": "2026-12-08", "url": f"{EH}/tb/2026-12-08.pdf",
             "title": "Work Session"},
            {"body": "montauk_cac", "date": "2026-11-16", "url": f"{EH}/cac/2026-11-16.pdf"},
            {"body": "east_hampton_town_board", "date": "2026-11-16", "url": f"{EH}/tb/2026-11-16.pdf"},
        ],
        "resolutions": [
            {"number": "IR 1987-2026", "body": "suffolk_legislature", "title": "Montauk dune funding",
             "status": "Hearing Scheduled", "introduced_on": "2026-11-10", "url": f"{LEG}/ir/1987.pdf",
             "sponsor": "Legislator Fleming"},
            {"number": "IR 1901-2026", "body": "suffolk_legislature", "title": "Bus route study",
             "status": "adopted", "introduced_on": "2026-09-01", "acted_on": "2026-11-18",
             "url": f"{LEG}/ir/1901.pdf"},
            {"number": "EH 2026-1204", "body": "east_hampton_town_board", "title": "Dock permit fees",
             "status": "introduced", "introduced_on": "2026-11-20", "url": f"{EH}/res/1204.pdf"},
        ],
        "hearings": [
            {"body": "suffolk_legislature", "date": "2026-12-15", "title": "Montauk dune funding hearing",
             "url": f"{LEG}/ph/2026-12-15.pdf", "resolution": "IR 1987-2026"},
            {"body": "east_hampton_town_board", "date": "2026-11-05", "title": "Montauk zoning code",
             "url": f"{EH}/ph/2026-11-05.pdf"},
        ],
    }


def _section(page, element_id):
    start = page.index(f'id="{element_id}"')
    return page[start:page.index("</section>", start)]


def test_bundle_file_names():
    assert sorted(build_suffolk_county_portal(_snapshot())) == sorted(
        [INDEX_FILE, CALENDAR_FILE, RESOLUTIONS_FILE, HEARINGS_FILE, ATOM_FILE, ICS_FILE]
    )


def test_output_is_deterministic_and_does_not_mutate_snapshot():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    assert build_suffolk_county_portal(snapshot) == build_suffolk_county_portal(_snapshot())
    assert snapshot == original


def test_index_banners():
    index = build_suffolk_county_portal(_snapshot())[INDEX_FILE]
    upcoming = _section(index, "upcoming")
    assert "2 upcoming meetings and 1 upcoming public hearings." in upcoming
    assert "Next: 2026-12-08, East Hampton Town Board: Work Session." in upcoming
    overlaps = _section(index, "overlaps")
    assert "<li>2026-12-08: Suffolk County Legislature, East Hampton Town Board</li>" in overlaps
    assert "2026-11-16" not in overlaps
    resolutions = _section(index, "resolutions")
    assert "<tr><td>Suffolk County Legislature</td><td>1</td><td>1</td></tr>" in resolutions
    assert "<tr><td>East Hampton Town Board</td><td>1</td><td>0</td></tr>" in resolutions
    assert "<tr><td>Montauk Citizens Advisory Committee</td><td>0</td><td>0</td></tr>" in resolutions
    assert f'<a href="{RESOLUTIONS_FILE}#pending">2</a>' in resolutions
    assert f'<a href="{RESOLUTIONS_FILE}#final">1</a>' in resolutions


def test_source_freshness_banner_on_every_page():
    files = build_suffolk_county_portal(_snapshot())
    for name in HTML_FILES:
        banner = _section(files[name], "source-freshness")
        assert "Snapshot as of 2026-12-01." in banner
        assert "Suffolk County Legislature: fresh, fetched 2026-11-30 (1 days before snapshot)" in banner
        assert "East Hampton Town Board: stale, fetched 2026-11-01 (30 days before snapshot)" in banner
        assert f'<a href="{LEG}/meetings">' in banner
        assert "Montauk Citizens Advisory Committee: missing (no source in this snapshot)" in banner


def test_max_source_age_controls_staleness():
    snapshot = _snapshot()
    snapshot["max_source_age_days"] = 30
    banner = _section(build_suffolk_county_portal(snapshot)[INDEX_FILE], "source-freshness")
    assert "East Hampton Town Board: fresh" in banner
    snapshot["max_source_age_days"] = 0
    banner = _section(build_suffolk_county_portal(snapshot)[INDEX_FILE], "source-freshness")
    assert "Suffolk County Legislature: stale" in banner


def test_calendar_flags_overlaps_and_splits_upcoming_and_past():
    page = build_suffolk_county_portal(_snapshot())[CALENDAR_FILE]
    overlapping = page[page.index('id="overlapping"'):page.index('<h2 id="upcoming">')]
    assert "<li>2026-11-16: East Hampton Town Board, Montauk Citizens Advisory Committee</li>" in overlapping
    assert "<li>2026-12-08: Suffolk County Legislature, East Hampton Town Board</li>" in overlapping
    upcoming, past = page.split('<h2 id="past">')
    assert upcoming.count('<tr class="overlap"><td>2026-12-08</td>') == 2
    assert "<tr><td>2026-12-15</td><td>Suffolk County Legislature</td><td>Public hearing</td>" in upcoming
    assert f'<a href="{EH}/cac/2026-11-16.pdf">Meeting</a>' in past
    assert past.index("2026-11-16") < past.index("2026-11-05")
    assert "<tr><td>2026-11-05</td>" in past


def test_hearing_and_meeting_of_different_bodies_on_same_day_overlap():
    snapshot = _snapshot()
    snapshot["meetings"] = [snapshot["meetings"][0]]
    snapshot["hearings"][1]["date"] = "2026-12-08"
    overlaps = _section(build_suffolk_county_portal(snapshot)[INDEX_FILE], "overlaps")
    assert "<li>2026-12-08: Suffolk County Legislature, East Hampton Town Board</li>" in overlaps


def test_same_body_twice_on_one_day_is_not_an_overlap():
    snapshot = _snapshot()
    snapshot["meetings"] = [snapshot["meetings"][0]]
    snapshot["hearings"] = [dict(snapshot["hearings"][0], date="2026-12-08")]
    files = build_suffolk_county_portal(snapshot)
    assert "<p>No overlapping dates.</p>" in _section(files[INDEX_FILE], "overlaps")
    assert 'class="overlap"' not in files[CALENDAR_FILE]


def test_resolutions_page_splits_orders_and_links_hearings():
    page = build_suffolk_county_portal(_snapshot())[RESOLUTIONS_FILE]
    pending, final = page.split('<h2 id="final">')
    assert pending.index('id="res-eh-2026-1204"') < pending.index('id="res-ir-1987-2026"')
    assert "<td>Legislator Fleming</td><td>Hearing scheduled</td><td>2026-11-10</td>" in pending
    assert f'<a href="{LEG}/ph/2026-12-15.pdf">2026-12-15</a>' in pending
    assert f'<a href="{LEG}/ir/1987.pdf">Montauk dune funding</a>' in pending
    assert 'id="res-ir-1901-2026"' in final
    assert "<td>2026-09-01</td><td>2026-11-18</td>" in final


def test_hearings_page_links_resolution_and_official_notice():
    page = build_suffolk_county_portal(_snapshot())[HEARINGS_FILE]
    upcoming, past = page.split('<h2 id="past">')
    assert f'<a href="{LEG}/ph/2026-12-15.pdf">Montauk dune funding hearing</a>' in upcoming
    assert f'<a href="{RESOLUTIONS_FILE}#res-ir-1987-2026">IR 1987-2026</a>' in upcoming
    assert "Montauk zoning code" in past and "Montauk zoning code" not in upcoming


def test_ics_calendar():
    ics = build_suffolk_county_portal(_snapshot())[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 6
    assert "DTSTART;VALUE=DATE:20261215\r\nDTEND;VALUE=DATE:20261216\r\n" in ics
    assert "DTSTAMP:20261201T000000Z" in ics
    assert "CATEGORIES:Suffolk County Legislature,Public Hearing" in ics
    unfolded = ics.replace("\r\n ", "")
    assert "SUMMARY:Suffolk County Legislature public hearing: Montauk dune funding hearing" in unfolded
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))


def test_atom_feed_is_well_formed_and_ordered():
    feed = ET.fromstring(build_suffolk_county_portal(_snapshot())[ATOM_FILE])
    assert feed.find(f"{ATOM}id").text == "https://portal.example.org/suffolk/"
    assert feed.find(f"{ATOM}updated").text == "2026-12-01T00:00:00Z"
    entries = feed.findall(f"{ATOM}entry")
    assert len(entries) == 9
    updated = [entry.find(f"{ATOM}updated").text for entry in entries]
    assert updated == sorted(updated, reverse=True)
    titles = [entry.find(f"{ATOM}title").text for entry in entries]
    assert titles[0] == "Suffolk County Legislature public hearing: Montauk dune funding hearing"
    assert entries[0].find(f"{ATOM}summary").text.endswith("resolution IR 1987-2026.")
    adopted = entries[titles.index("IR 1901-2026: Bus route study")]
    assert adopted.find(f"{ATOM}category").get("label") == "Suffolk County Legislature"
    assert adopted.find(f"{ATOM}summary").text.endswith("acted on 2026-11-18.")
    assert adopted.find(f"{ATOM}link").get("href") == f"{LEG}/ir/1901.pdf"


def test_markup_in_snapshot_text_is_escaped():
    snapshot = _snapshot()
    snapshot["resolutions"][0]["title"] = '<script>alert("x")</script> & co'
    snapshot["hearings"][1]["title"] = "<b>Special</b>"
    files = build_suffolk_county_portal(snapshot)
    for name in (*HTML_FILES, ATOM_FILE):
        assert "<script>" not in files[name]
        assert "<b>Special</b>" not in files[name]
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; co" in files[RESOLUTIONS_FILE]
    ET.fromstring(files[ATOM_FILE])


def test_empty_snapshot_renders_placeholders():
    files = build_suffolk_county_portal({"as_of": "2026-12-01"})
    assert "Nothing upcoming in this snapshot." in files[INDEX_FILE]
    assert "<p>No overlapping dates.</p>" in files[INDEX_FILE]
    assert files[CALENDAR_FILE].count("<p>No meetings or hearings.</p>") == 2
    assert files[RESOLUTIONS_FILE].count("<p>No resolutions.</p>") == 2
    assert files[HEARINGS_FILE].count("<p>No public hearings.</p>") == 2
    assert files[ICS_FILE].count("BEGIN:VEVENT") == 0
    feed = ET.fromstring(files[ATOM_FILE])
    assert feed.find(f"{ATOM}id").text == DEFAULT_SITE_URL
    assert feed.findall(f"{ATOM}entry") == []


def test_duplicate_events_are_merged():
    snapshot = _snapshot()
    snapshot["meetings"].append(dict(snapshot["meetings"][0]))
    snapshot["hearings"].append(dict(snapshot["hearings"][0]))
    assert build_suffolk_county_portal(snapshot)[ICS_FILE].count("BEGIN:VEVENT") == 6


def test_official_subdomains_are_accepted():
    snapshot = _snapshot()
    snapshot["meetings"][0]["url"] = "https://legislature.suffolkcountyny.gov/gm.pdf"
    assert "https://legislature.suffolkcountyny.gov/gm.pdf" in build_suffolk_county_portal(snapshot)[CALENDAR_FILE]


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda s: s.pop("as_of"), "as_of"),
        (lambda s: s.update(as_of="12/01/2026"), "ISO date"),
        (lambda s: s.update(site_url="ftp://example.org"), "site_url"),
        (lambda s: s.update(max_source_age_days=-1), "max_source_age_days"),
        (lambda s: s.update(max_source_age_days=True), "max_source_age_days"),
        (lambda s: s.update(hearings="nope"), "hearings: must be a list"),
        (lambda s: s["meetings"].append("x"), "must be a mapping"),
        (lambda s: s["meetings"][0].update(body="southampton_town_board"), "body must be one of"),
        (lambda s: s["meetings"][0].update(url="javascript:alert(1)"), r"http\(s\) URL"),
        (lambda s: s["meetings"][0].update(url="http://www.scnylegislature.us/gm.pdf"), "official https"),
        (lambda s: s["meetings"][1].update(url=f"{LEG}/gm.pdf"), "ehamptonny.gov"),
        (lambda s: s["meetings"][0].update(url="https://scnylegislature.us.evil.example/x"), "official"),
        (lambda s: s["meetings"][0].update(title="  "), "title"),
        (lambda s: s["sources"].append(dict(s["sources"][0])), "duplicate source"),
        (lambda s: s["sources"][0].update(fetched_on="2026-12-02"), "after as_of"),
        (lambda s: s["sources"][1].update(url="https://example.org/agendas"), "official"),
        (lambda s: s["resolutions"].append(dict(s["resolutions"][0])), "duplicate resolution number"),
        (lambda s: s["resolutions"][1].update(number="ir-1987 2026"), "distinct"),
        (lambda s: s["resolutions"][0].update(number="--"), "letters or digits"),
        (lambda s: s["resolutions"][0].update(status="rumored"), "unknown status"),
        (lambda s: s["resolutions"][0].update(acted_on="2026-11-20"), "pending resolution"),
        (lambda s: s["resolutions"][1].update(acted_on="2026-08-01"), "before introduced_on"),
        (lambda s: s["resolutions"][1].pop("url"), "url"),
        (lambda s: s["resolutions"][0].update(sponsor=7), "sponsor"),
        (lambda s: s["hearings"][0].update(resolution="IR 9999-2026"), "not in this snapshot"),
        (lambda s: s["hearings"][0].pop("title"), "title"),
        (lambda s: s["hearings"][0].update(date="2026-13-01"), "ISO date"),
    ],
)
def test_invalid_snapshots_are_rejected(mutate, message):
    snapshot = _snapshot()
    mutate(snapshot)
    with pytest.raises(ValueError, match=message):
        build_suffolk_county_portal(snapshot)


def test_non_mapping_snapshot_is_rejected():
    with pytest.raises(ValueError, match="snapshot: must be a mapping"):
        build_suffolk_county_portal(["as_of", "2026-12-01"])
