import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_beaufort_county_sc import (
    ATOM_FILE,
    DEFAULT_SITE_URL,
    ICS_FILE,
    INDEX_FILE,
    build_beaufort_county_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"


def _snapshot():
    return {
        "generated_at": "2026-12-10T12:00:00Z",
        "site_url": "https://portal.example.org/beaufort",
        "records": [
            {
                "id": "cc-2026-12-08",
                "body": "county-council",
                "kind": "meeting",
                "title": "County Council regular meeting",
                "start": "2026-12-08T17:00:00-05:00",
                "end": "2026-12-08T19:30:00-05:00",
                "location": "Council Chambers, 100 Ribaut Road, Beaufort",
                "source_url": "https://beaufortcountysc.gov/council/agendas/2026-12-08.pdf",
            },
            {
                "id": "pc-2027-01-05",
                "body": "planning-commission",
                "kind": "public-hearing",
                "title": "Rezoning near Bluffton Parkway",
                "start": "2027-01-05T18:00:00-05:00",
                "summary": "Zoning map amendment for parcels adjoining the Town of Bluffton.",
                "source_url": "https://www.beaufortcountysc.gov/planning/hearings/pc-2027-01",
                "bluffton": True,
            },
            {
                "id": "zba-2026-12-17",
                "body": "zoning-board-of-appeals",
                "kind": "meeting",
                "title": "ZBA variance requests",
                "start": "2026-12-17T14:00:00-05:00",
                "source_url": "https://beaufortcountysc.gov/zba/2026-12-17",
                "ignored_party": "unused",
            },
        ],
    }


def _record(**overrides):
    record = {
        "id": "r1",
        "body": "county-council",
        "kind": "meeting",
        "title": "Meeting",
        "start": "2026-12-20T18:00:00-05:00",
        "source_url": "https://beaufortcountysc.gov/r1",
    }
    record.update(overrides)
    return record


def _build_one(**overrides):
    return build_beaufort_county_portal({"generated_at": "2026-12-10T12:00:00Z", "records": [_record(**overrides)]})


# --- happy paths ------------------------------------------------------------


def test_returns_the_three_portal_files():
    files = build_beaufort_county_portal(_snapshot())
    assert set(files) == {INDEX_FILE, ICS_FILE, ATOM_FILE}
    assert all(isinstance(text, str) for text in files.values())


def test_output_is_deterministic_and_does_not_mutate_input():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    assert build_beaufort_county_portal(snapshot) == build_beaufort_county_portal(snapshot)
    assert snapshot == original


def test_html_splits_upcoming_and_past_in_order():
    page = build_beaufort_county_portal(_snapshot())[INDEX_FILE]
    assert page.startswith("<!DOCTYPE html>")
    assert "Upcoming (2)" in page and "Past (1)" in page
    upcoming, past = page.split('id="past-heading"')
    assert upcoming.index("record-zba-2026-12-17") < upcoming.index("record-pc-2027-01-05")
    assert "record-cc-2026-12-08" in past


def test_html_cites_official_record_and_labels_bodies():
    page = build_beaufort_county_portal(_snapshot())[INDEX_FILE]
    assert 'href="https://beaufortcountysc.gov/council/agendas/2026-12-08.pdf"' in page
    assert "Beaufort County Planning Commission &middot; Public hearing" in page
    assert "Beaufort County Zoning Board of Appeals &middot; Meeting" in page
    assert "2026-12-08 17:00 (UTC-0500)" in page
    assert '<time datetime="2026-12-08T22:00:00Z">' in page
    assert "Council Chambers, 100 Ribaut Road, Beaufort" in page


def test_html_marks_bluffton_overlap_and_ignores_unknown_keys():
    page = build_beaufort_county_portal(_snapshot())[INDEX_FILE]
    assert page.count('<span class="badge">Town of Bluffton</span>') == 1
    assert "Records marked Town of Bluffton: 1" in page
    assert "ignored_party" not in page and "unused" not in page


def test_html_is_self_contained():
    page = build_beaufort_county_portal(_snapshot())[INDEX_FILE]
    assert "<script" not in page
    assert "<link rel=\"stylesheet\"" not in page
    assert "default-src 'none'" in page


def test_html_escapes_text():
    page = _build_one(title='<script>alert("x")</script> & co')[INDEX_FILE]
    assert "<script>" not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; co" in page


def test_empty_records_render_placeholders():
    files = build_beaufort_county_portal({"generated_at": "2026-12-10T12:00:00Z", "records": []})
    assert files[INDEX_FILE].count("<p>None.</p>") == 2
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert ET.fromstring(files[ATOM_FILE]).findall(f"{ATOM}entry") == []


def test_default_site_url_is_used():
    feed = ET.fromstring(_build_one()[ATOM_FILE])
    assert feed.find(f"{ATOM}id").text == DEFAULT_SITE_URL


def test_ics_events_in_utc_with_crlf():
    ics = build_beaufort_county_portal(_snapshot())[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert ics.count("BEGIN:VEVENT") == 3
    assert "UID:cc-2026-12-08@portal.example.org" in ics
    assert "DTSTAMP:20261210T120000Z" in ics
    assert "DTSTART:20261208T220000Z\r\nDTEND:20261209T003000Z" in ics
    assert "URL:https://beaufortcountysc.gov/zba/2026-12-17" in ics
    assert ics.index("UID:cc-") < ics.index("UID:zba-") < ics.index("UID:pc-")


def test_ics_escapes_and_categorises():
    ics = build_beaufort_county_portal(_snapshot())[ICS_FILE]
    unfolded = ics.replace("\r\n ", "")
    assert "LOCATION:Council Chambers\\, 100 Ribaut Road\\, Beaufort" in unfolded
    assert (
        "CATEGORIES:Beaufort County Planning Commission,Public hearing,Town of Bluffton" in unfolded
    )
    assert "CATEGORIES:Beaufort County Council,Meeting\r\n" in unfolded


def test_ics_folds_long_lines_to_75_octets():
    ics = _build_one(title="Évaluation " * 30)[ICS_FILE]
    lines = ics.split("\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in lines)
    assert any(line.startswith(" ") for line in lines)
    assert "SUMMARY:" + ("Évaluation " * 30).strip() in ics.replace("\r\n ", "")


def test_ics_omits_optional_properties():
    ics = _build_one()[ICS_FILE]
    assert "DTEND" not in ics
    assert "LOCATION" not in ics


def test_atom_is_well_formed_newest_first():
    feed = ET.fromstring(build_beaufort_county_portal(_snapshot())[ATOM_FILE])
    assert feed.find(f"{ATOM}updated").text == "2026-12-10T12:00:00Z"
    assert feed.find(f"{ATOM}link[@rel='self']").get("href") == "https://portal.example.org/beaufort/feed.atom"
    entries = feed.findall(f"{ATOM}entry")
    ids = [entry.find(f"{ATOM}id").text for entry in entries]
    assert ids == [
        "https://portal.example.org/beaufort/index.html#record-pc-2027-01-05",
        "https://portal.example.org/beaufort/index.html#record-zba-2026-12-17",
        "https://portal.example.org/beaufort/index.html#record-cc-2026-12-08",
    ]
    first = entries[0]
    assert first.find(f"{ATOM}link").get("href") == "https://www.beaufortcountysc.gov/planning/hearings/pc-2027-01"
    assert first.find(f"{ATOM}updated").text == "2027-01-05T23:00:00Z"
    terms = [category.get("term") for category in first.findall(f"{ATOM}category")]
    assert terms == ["planning-commission", "public-hearing", "bluffton"]
    assert "Town of Bluffton" in first.find(f"{ATOM}summary").text


def test_atom_escapes_text():
    feed_text = _build_one(title="A & B <c>", summary="x < y")[ATOM_FILE]
    entry = ET.fromstring(feed_text).find(f"{ATOM}entry")
    assert entry.find(f"{ATOM}title").text == "A & B <c>"
    assert entry.find(f"{ATOM}summary").text.endswith("x < y")


def test_whitespace_and_control_characters_are_normalised():
    page = _build_one(title="  Budget\x00\n  workshop  ", summary="   ", location="")[INDEX_FILE]
    assert "<h3>Budget workshop</h3>" in page
    assert "Scheduled:" in page and "&middot;  " not in page


def test_record_starting_exactly_at_generation_is_upcoming():
    page = _build_one(start="2026-12-10T07:00:00-05:00")[INDEX_FILE]
    assert "Upcoming (1)" in page and "Past (0)" in page


# --- edge cases: rejection -----------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.townofbluffton.sc.gov/agenda",
        "https://beaufortcountysc.gov.evil.example/agenda",
        "https://notbeaufortcountysc.gov/agenda",
        "http://beaufortcountysc.gov/agenda",
        "ftp://beaufortcountysc.gov/agenda",
        "beaufortcountysc.gov/agenda",
        "https://beaufortcountysc.gov/a b",
    ],
)
def test_rejects_non_official_sources(url):
    with pytest.raises(ValueError, match="source_url"):
        _build_one(source_url=url)


def test_accepts_official_subdomain():
    ics = _build_one(source_url="https://records.beaufortcountysc.gov/doc/1")[ICS_FILE]
    assert "URL:https://records.beaufortcountysc.gov/doc/1" in ics


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"body": "town-council"}, "body"),
        ({"kind": "workshop"}, "kind"),
        ({"id": "Bad ID"}, "id"),
        ({"title": "   "}, "title"),
        ({"start": "2026-12-20T18:00:00"}, "UTC offset"),
        ({"start": "next tuesday"}, "ISO 8601"),
        ({"end": "2026-12-20T17:00:00-05:00"}, "must not precede"),
    ],
)
def test_rejects_invalid_record_fields(overrides, message):
    with pytest.raises(ValueError, match=message):
        _build_one(**overrides)


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"title": 5}, "title"),
        ({"start": None}, "start"),
        ({"bluffton": "yes"}, "bluffton"),
    ],
)
def test_rejects_wrong_types(overrides, field):
    with pytest.raises(TypeError, match=field):
        _build_one(**overrides)


def test_rejects_duplicate_ids():
    snapshot = {"generated_at": "2026-12-10T12:00:00Z", "records": [_record(), _record()]}
    with pytest.raises(ValueError, match="duplicate"):
        build_beaufort_county_portal(snapshot)


@pytest.mark.parametrize(
    "snapshot, error",
    [
        ([], TypeError),
        ({"generated_at": "2026-12-10T12:00:00Z"}, TypeError),
        ({"generated_at": "2026-12-10T12:00:00Z", "records": [["not", "a", "mapping"]]}, TypeError),
        ({"generated_at": "2026-12-10T12:00:00", "records": []}, ValueError),
        ({"records": []}, TypeError),
        ({"generated_at": "2026-12-10T12:00:00Z", "site_url": "javascript:x", "records": []}, ValueError),
    ],
)
def test_rejects_malformed_snapshots(snapshot, error):
    with pytest.raises(error):
        build_beaufort_county_portal(snapshot)
