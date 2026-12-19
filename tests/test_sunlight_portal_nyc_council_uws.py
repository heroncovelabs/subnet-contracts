import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_nyc_council_uws import (
    ATOM_FILE,
    ICS_FILE,
    INDEX_FILE,
    build_nyc_council_uws_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"
LEGISTAR = "https://legistar.council.nyc.gov/"


def _snapshot():
    return {
        "generated_at": "2026-12-01T12:00:00-05:00",
        "site_url": "https://portal.example.org/uws",
        "introductions": [
            {
                "file_number": "Int 0101-2026",
                "title": "Riverside Park lighting & safety",
                "introduced_on": "2026-10-02",
                "sponsors": ["Member A", "Member B"],
                "committee": "Committee on Parks and Recreation",
                "status": "Committee",
                "districts": [6],
                "url": LEGISTAR + "LegislationDetail.aspx?ID=101",
            },
            {
                "file_number": "Int 0202-2026",
                "title": "Citywide composting",
                "introduced_on": "2026-11-05",
                "url": LEGISTAR + "LegislationDetail.aspx?ID=202",
            },
            {
                "file_number": "Int 0303-2026",
                "title": "Staten Island ferry signage",
                "introduced_on": "2026-11-06",
                "districts": [49, 50],
                "url": LEGISTAR + "LegislationDetail.aspx?ID=303",
            },
        ],
        "hearings": [
            {
                "id": "parks-2026-12-10",
                "committee": "Committee on Parks and Recreation",
                "start": "2026-12-10T10:00:00-05:00",
                "end": "2026-12-10T12:00:00-05:00",
                "location": "Council Chambers, City Hall",
                "matters": ["Int 0101-2026", "Int 0999-2026"],
                "districts": [6, 7],
                "url": LEGISTAR + "MeetingDetail.aspx?ID=1",
            },
            {
                "id": "sanitation-2026-11-20",
                "committee": "Committee on Sanitation",
                "start": "2026-11-20T13:00:00Z",
                "url": LEGISTAR + "MeetingDetail.aspx?ID=2",
            },
            {
                "id": "transport-si",
                "committee": "Committee on Transportation",
                "start": "2026-12-11T10:00:00Z",
                "districts": [50],
                "url": LEGISTAR + "MeetingDetail.aspx?ID=3",
            },
        ],
        "votes": [
            {
                "id": "v-0202-stated",
                "file_number": "Int 0202-2026",
                "date": "2026-11-25",
                "body": "City Council",
                "action": "Approved by Council",
                "result": "Pass",
                "tally": {"affirmative": ["Member A", "Member B"], "negative": ["Member C"], "absent": ["Member D"]},
                "url": LEGISTAR + "HistoryDetail.aspx?ID=9",
            },
            {
                "id": "v-0303",
                "file_number": "Int 0303-2026",
                "date": "2026-11-26",
                "body": "City Council",
                "action": "Approved by Council",
                "result": "Pass",
                "tally": {"affirmative": ["Member A"]},
                "url": LEGISTAR + "HistoryDetail.aspx?ID=10",
            },
        ],
    }


def test_returns_three_files():
    files = build_nyc_council_uws_portal(_snapshot())
    assert sorted(files) == sorted([INDEX_FILE, ICS_FILE, ATOM_FILE])


def test_output_is_deterministic():
    assert build_nyc_council_uws_portal(_snapshot()) == build_nyc_council_uws_portal(_snapshot())


def test_html_includes_district_and_citywide_records_only():
    page = build_nyc_council_uws_portal(_snapshot())[INDEX_FILE]
    assert "Int 0101-2026" in page
    assert "Int 0202-2026" in page
    assert "Int 0303-2026" not in page
    assert "Committee on Sanitation" in page
    assert "Committee on Transportation" not in page
    assert "Citywide" in page and "District 6" in page


def test_html_escapes_text_and_links_official_sources():
    page = build_nyc_council_uws_portal(_snapshot())[INDEX_FILE]
    assert "Riverside Park lighting &amp; safety" in page
    assert 'href="https://legistar.council.nyc.gov/LegislationDetail.aspx?ID=101"' in page
    assert 'href="https://legistar.council.nyc.gov/MeetingDetail.aspx?ID=1"' in page
    assert "<script" not in page


def test_html_links_tracked_matters_and_leaves_untracked_plain():
    page = build_nyc_council_uws_portal(_snapshot())[INDEX_FILE]
    assert '<a href="#int-0101-2026">Int 0101-2026</a>' in page
    assert 'id="int-0101-2026"' in page
    assert "Int 0999-2026" in page
    assert 'href="#int-0999-2026"' not in page


def test_html_shows_vote_tally_for_tracked_introductions_only():
    page = build_nyc_council_uws_portal(_snapshot())[INDEX_FILE]
    assert 'id="vote-v-0202-stated"' in page
    assert "Affirmative 2, Negative 1, Abstain 0, Absent 1" in page
    assert "<li>Negative: Member C</li>" in page
    assert "<li>Abstain: None</li>" in page
    assert "vote-v-0303" not in page


def test_hearings_are_listed_chronologically():
    page = build_nyc_council_uws_portal(_snapshot())[INDEX_FILE]
    assert page.index("Committee on Sanitation") < page.index('id="hearing-parks-2026-12-10"')


def test_ics_events_for_in_scope_hearings():
    ics = build_nyc_council_uws_portal(_snapshot())[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert "UID:parks-2026-12-10@portal.example.org" in ics
    assert "DTSTART:20261210T150000Z" in ics
    assert "DTEND:20261210T170000Z" in ics
    assert "DTSTAMP:20261201T170000Z" in ics
    assert "LOCATION:Council Chambers\\, City Hall" in ics
    assert "transport-si" not in ics
    assert ics.index("sanitation-2026-11-20") < ics.index("parks-2026-12-10")


def test_ics_lines_are_crlf_and_folded():
    snapshot = _snapshot()
    snapshot["hearings"][0]["committee"] = "Committee on " + "Very Long Name " * 10
    ics = build_nyc_council_uws_portal(snapshot)[ICS_FILE]
    assert "\n" not in ics.replace("\r\n", "")
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75


def test_atom_feed_is_valid_and_ordered():
    atom = build_nyc_council_uws_portal(_snapshot())[ATOM_FILE]
    root = ET.fromstring(atom.encode("utf-8"))
    assert root.find(f"{ATOM}updated").text == "2026-12-01T17:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    ids = [entry.find(f"{ATOM}id").text for entry in entries]
    assert ids == [
        "https://portal.example.org/uws/index.html#hearing-parks-2026-12-10",
        "https://portal.example.org/uws/index.html#vote-v-0202-stated",
        "https://portal.example.org/uws/index.html#hearing-sanitation-2026-11-20",
        "https://portal.example.org/uws/index.html#int-0202-2026",
        "https://portal.example.org/uws/index.html#int-0101-2026",
    ]
    categories = [entry.find(f"{ATOM}category").get("term") for entry in entries]
    assert categories == ["hearing", "vote", "hearing", "introduction", "introduction"]
    related = entries[1].find(f"{ATOM}link[@rel='related']").get("href")
    assert related == LEGISTAR + "HistoryDetail.aspx?ID=9"


def test_empty_snapshot_renders_placeholders():
    files = build_nyc_council_uws_portal({"generated_at": "2026-12-01T00:00:00Z"})
    assert "No committee hearings in this snapshot." in files[INDEX_FILE]
    assert "No introductions in this snapshot." in files[INDEX_FILE]
    assert "No recorded votes in this snapshot." in files[INDEX_FILE]
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert "<entry>" not in files[ATOM_FILE]
    assert "https://sunlight.example.org/nyc-council-uws/" in files[ATOM_FILE]


def test_unknown_keys_are_ignored():
    snapshot = _snapshot()
    snapshot["introductions"][0]["party"] = "Example Party"
    assert "Example Party" not in build_nyc_council_uws_portal(snapshot)[INDEX_FILE]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/LegislationDetail.aspx?ID=101",
        "http://legistar.council.nyc.gov/LegislationDetail.aspx?ID=101",
        "https://legistar.council.nyc.gov.evil.example/x",
        "not a url",
    ],
)
def test_rejects_unofficial_sources(url):
    snapshot = _snapshot()
    snapshot["introductions"][0]["url"] = url
    with pytest.raises(ValueError, match="url"):
        build_nyc_council_uws_portal(snapshot)


def test_out_of_scope_records_are_still_validated():
    snapshot = _snapshot()
    snapshot["hearings"][2]["url"] = "https://example.com/meeting"
    with pytest.raises(ValueError, match=r"hearings\[2\]\.url"):
        build_nyc_council_uws_portal(snapshot)


@pytest.mark.parametrize(
    ("section", "index", "key", "value", "error", "match"),
    [
        ("introductions", 0, "file_number", "0101-2026", ValueError, "file_number"),
        ("introductions", 0, "title", "   ", ValueError, "title"),
        ("introductions", 0, "introduced_on", "2026-13-01", ValueError, "introduced_on"),
        ("introductions", 0, "districts", [0], ValueError, "districts"),
        ("introductions", 0, "districts", [True], ValueError, "districts"),
        ("introductions", 0, "sponsors", "Member A", TypeError, "sponsors"),
        ("hearings", 0, "id", "Parks Hearing", ValueError, "id"),
        ("hearings", 0, "start", "2026-12-10T10:00:00", ValueError, "UTC offset"),
        ("hearings", 0, "end", "2026-12-10T09:00:00-05:00", ValueError, "precede"),
        ("hearings", 0, "matters", ["Res 1"], ValueError, "matters"),
        ("votes", 0, "tally", {"yes": ["Member A"]}, ValueError, "unknown position"),
        ("votes", 0, "tally", {"affirmative": ["Member A"], "negative": ["Member A"]}, ValueError, "more than once"),
        ("votes", 0, "date", 20261125, TypeError, "date"),
    ],
)
def test_rejects_invalid_fields(section, index, key, value, error, match):
    snapshot = _snapshot()
    snapshot[section][index][key] = value
    with pytest.raises(error, match=match):
        build_nyc_council_uws_portal(snapshot)


@pytest.mark.parametrize(("section", "key"), [("introductions", "file_number"), ("hearings", "id"), ("votes", "id")])
def test_rejects_duplicates(section, key):
    snapshot = _snapshot()
    snapshot[section].append(copy.deepcopy(snapshot[section][0]))
    with pytest.raises(ValueError, match="duplicate"):
        build_nyc_council_uws_portal(snapshot)


@pytest.mark.parametrize(
    ("snapshot", "error"),
    [
        ([], TypeError),
        ({}, TypeError),
        ({"generated_at": "2026-12-01"}, ValueError),
        ({"generated_at": "2026-12-01T00:00:00Z", "introductions": {}}, TypeError),
        ({"generated_at": "2026-12-01T00:00:00Z", "site_url": "ftp://x"}, ValueError),
        ({"generated_at": "2026-12-01T00:00:00Z", "hearings": ["x"]}, TypeError),
    ],
)
def test_rejects_malformed_snapshots(snapshot, error):
    with pytest.raises(error):
        build_nyc_council_uws_portal(snapshot)


def test_control_characters_are_stripped():
    snapshot = _snapshot()
    snapshot["introductions"][0]["title"] = "Park\x00 lighting\n\tplan"
    page = build_nyc_council_uws_portal(snapshot)[INDEX_FILE]
    assert "Park lighting plan" in page
    assert "\x00" not in page
