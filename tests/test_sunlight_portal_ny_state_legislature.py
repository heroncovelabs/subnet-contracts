import copy
import hashlib
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_ny_state_legislature import (
    AGENDAS_FILE,
    ATOM_FILE,
    BILLS_FILE,
    CALENDARS_FILE,
    CHECKSUM_FILE,
    ICS_FILE,
    INDEX_FILE,
    VOTES_FILE,
    build_ny_state_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"

SNAPSHOT = {
    "generated_on": "2026-03-01",
    "site_url": "https://portal.example.org/ny",
    "calendars": [
        {
            "chamber": "Assembly",
            "calendar_no": 7,
            "date": "2026-03-02",
            "source_url": "https://nyassembly.gov/leg/?sh=calendar",
            "entries": [{"bill": "a567b", "title": "Tenant <notice> rules"}],
        },
        {
            "chamber": "senate",
            "calendar_no": 12,
            "date": "2026-03-02",
            "source_url": "https://legislation.nysenate.gov/api/3/calendars/2026/12",
            "entries": [{"bill": "S1234A", "title": "Clean water grants"}],
        },
        {
            "chamber": "senate",
            "calendar_no": 9,
            "date": "2026-02-10",
            "source_url": "https://legislation.nysenate.gov/api/3/calendars/2026/9",
        },
    ],
    "agendas": [
        {
            "chamber": "senate",
            "committee": "Finance",
            "date": "2026-03-03",
            "time": "10:00",
            "location": "Room 124, Capitol",
            "source_url": "https://legislation.nysenate.gov/api/3/agendas/2026/9",
            "items": [{"bill": "S1234A", "title": "Clean water grants"}],
        },
    ],
    "bills": [
        {
            "print_no": "S1234A",
            "title": "Clean water grants",
            "source_url": "https://www.nysenate.gov/legislation/bills/2025/S1234/amendment/A",
            "actions": [
                {"date": "2026-02-20", "chamber": "SENATE", "text": "AMENDED AND RECOMMITTED TO FINANCE"},
                {"date": "2026-01-07", "chamber": "senate", "text": "REFERRED TO FINANCE"},
                {"date": "2026-02-20", "chamber": "senate", "text": "PRINT NUMBER 1234A"},
            ],
        },
        {
            "print_no": "A567B",
            "title": "Tenant notice rules",
            "source_url": "https://nyassembly.gov/leg/?bn=A00567",
        },
    ],
    "votes": [
        {
            "bill": "S1234A",
            "chamber": "senate",
            "date": "2026-02-25",
            "vote_type": "FLOOR",
            "counts": {"AYE": 50, "NAY": 10, "EXC": 2, "ABS": 1},
            "source_url": "https://legislation.nysenate.gov/api/3/bills/2025/S1234",
        },
        {
            "bill": "S1234A",
            "chamber": "senate",
            "date": "2026-02-18",
            "vote_type": "committee",
            "counts": {"AYE": 9, "NAY": 3},
            "source_url": "https://legislation.nysenate.gov/api/3/bills/2025/S1234",
        },
    ],
}


def snapshot(**changes):
    data = copy.deepcopy(SNAPSHOT)
    data.update(changes)
    return data


def test_builds_expected_file_set():
    files = build_ny_state_portal(SNAPSHOT)
    assert sorted(files) == sorted(
        [INDEX_FILE, CALENDARS_FILE, AGENDAS_FILE, BILLS_FILE, VOTES_FILE, ICS_FILE, ATOM_FILE, CHECKSUM_FILE]
    )


def test_output_is_deterministic_and_does_not_mutate_input():
    original = copy.deepcopy(SNAPSHOT)
    assert build_ny_state_portal(SNAPSHOT) == build_ny_state_portal(copy.deepcopy(SNAPSHOT))
    assert SNAPSHOT == original


def test_record_order_does_not_change_output():
    shuffled = snapshot(
        calendars=list(reversed(SNAPSHOT["calendars"])), bills=list(reversed(SNAPSHOT["bills"]))
    )
    assert build_ny_state_portal(shuffled) == build_ny_state_portal(SNAPSHOT)


def test_index_counts_per_chamber_and_links():
    page = build_ny_state_portal(SNAPSHOT)[INDEX_FILE]
    assert "<tr><td>Senate</td><td>2</td><td>1</td><td>1</td><td>1</td></tr>" in page
    assert "<tr><td>Assembly</td><td>1</td><td>0</td><td>1</td><td>0</td></tr>" in page
    assert "Upcoming sessions and meetings: 3" in page
    for name in (CALENDARS_FILE, AGENDAS_FILE, BILLS_FILE, VOTES_FILE, ICS_FILE, ATOM_FILE, CHECKSUM_FILE):
        assert f'href="{name}"' in page


def test_pages_are_self_contained():
    for name, text in build_ny_state_portal(SNAPSHOT).items():
        if name.endswith(".html"):
            assert "<script" not in text
            assert "<link" not in text
            assert "src=" not in text
            assert text.startswith("<!DOCTYPE html>")


def test_calendars_page_orders_and_escapes():
    page = build_ny_state_portal(SNAPSHOT)[CALENDARS_FILE]
    old = page.index("2026-02-10: Senate Calendar No. 9")
    senate = page.index("2026-03-02: Senate Calendar No. 12")
    assembly = page.index("2026-03-02: Assembly Calendar No. 7")
    assert old < senate < assembly
    assert "Tenant &lt;notice&gt; rules" in page
    assert '<a href="bills.html#bill-A567B">A567B</a>' in page
    assert "No bills listed." in page


def test_agendas_page_shows_time_location_and_source():
    page = build_ny_state_portal(SNAPSHOT)[AGENDAS_FILE]
    assert "2026-03-03 10:00: Senate Finance Committee" in page
    assert "Location: Room 124, Capitol" in page
    assert "https://legislation.nysenate.gov/api/3/agendas/2026/9" in page


def test_bill_timeline_sorted_by_date_keeping_official_order():
    page = build_ny_state_portal(SNAPSHOT)[BILLS_FILE]
    referred = page.index("2026-01-07 (Senate): REFERRED TO FINANCE")
    amended = page.index("2026-02-20 (Senate): AMENDED AND RECOMMITTED TO FINANCE")
    printed = page.index("2026-02-20 (Senate): PRINT NUMBER 1234A")
    assert referred < amended < printed
    assert page.index('id="bill-S1234A"') < page.index('id="bill-A567B"')
    assert "No recorded actions." in page


def test_votes_page_lists_floor_votes_only():
    page = build_ny_state_portal(SNAPSHOT)[VOTES_FILE]
    assert page.count("<tr><td>2026-") == 1
    assert "2026-02-18" not in page
    assert (
        '<td><a href="bills.html#bill-S1234A">S1234A</a></td>'
        "<td>50</td><td>0</td><td>10</td><td>2</td><td>1</td><td>0</td>"
    ) in page


def test_vote_on_unknown_bill_is_not_linked():
    data = snapshot(bills=[])
    page = build_ny_state_portal(data)[VOTES_FILE]
    assert "<td>S1234A</td>" in page
    assert "bills.html#" not in page


def test_ics_events_and_format():
    ics = build_ny_state_portal(SNAPSHOT)[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 4
    assert "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    unfolded = ics.replace("\r\n ", "")
    assert "SUMMARY:NY Senate Finance Committee at 10:00" in unfolded
    assert "DESCRIPTION:Location: Room 124\\, Capitol\\nS1234A: Clean water grants" in unfolded
    assert "DTSTART;VALUE=DATE:20260303\r\nDTEND;VALUE=DATE:20260304" in unfolded
    assert "DTSTAMP:20260301T000000Z" in unfolded
    uids = [line for line in unfolded.split("\r\n") if line.startswith("UID:")]
    assert len(set(uids)) == 4


def test_atom_feed_is_valid_and_newest_first():
    feed = build_ny_state_portal(SNAPSHOT)[ATOM_FILE]
    root = ET.fromstring(feed.encode("utf-8"))
    assert root.tag == f"{ATOM}feed"
    assert root.findtext(f"{ATOM}id") == "https://portal.example.org/ny/"
    assert root.findtext(f"{ATOM}updated") == "2026-03-01T00:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    # 3 calendars + 1 agenda + 3 actions + 1 floor vote.
    assert len(entries) == 8
    updated = [entry.findtext(f"{ATOM}updated") for entry in entries]
    assert updated == sorted(updated, reverse=True)
    ids = [entry.findtext(f"{ATOM}id") for entry in entries]
    assert len(set(ids)) == 8
    assert all(entry_id.startswith("tag:portal.example.org,2026:") for entry_id in ids)
    titles = [entry.findtext(f"{ATOM}title") for entry in entries]
    assert "Senate floor vote on S1234A: Aye 50, Nay 10, Excused 2, Absent 1" in titles


def test_checksums_cover_every_other_file():
    files = build_ny_state_portal(SNAPSHOT)
    lines = files[CHECKSUM_FILE].splitlines()
    assert len(lines) == len(files) - 1
    for line in lines:
        digest, name = line.split("  ")
        assert hashlib.sha256(files[name].encode("utf-8")).hexdigest() == digest


def test_empty_snapshot_renders_placeholders():
    files = build_ny_state_portal({"generated_on": "2026-03-01"})
    for name in (CALENDARS_FILE, AGENDAS_FILE, BILLS_FILE, VOTES_FILE):
        assert "<p>None.</p>" in files[name]
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert "<entry>" not in files[ATOM_FILE]
    assert "<id>https://sunlight.example.org/ny-state-legislature/</id>" in files[ATOM_FILE]


@pytest.mark.parametrize(
    "url",
    [
        "http://legislation.nysenate.gov/api/3/bills/2025/S1234",
        "https://example.com/bills/S1234",
        "https://nysenate.gov.evil.example/bills",
        "https://user@nysenate.gov/bills",
        "ftp://nyassembly.gov/leg",
    ],
)
def test_rejects_unofficial_source_urls(url):
    data = snapshot()
    data["bills"][0]["source_url"] = url
    with pytest.raises(ValueError, match=r"bills\[0\]\.source_url"):
        build_ny_state_portal(data)


@pytest.mark.parametrize(
    ("section", "field", "value", "message"),
    [
        ("calendars", "chamber", "council", r"calendars\[0\]\.chamber"),
        ("calendars", "calendar_no", 0, r"calendar_no: must be a positive"),
        ("calendars", "calendar_no", True, r"calendar_no: must be a non-negative"),
        ("calendars", "date", "03/02/2026", r"calendars\[0\]\.date"),
        ("agendas", "time", "9am", r"agendas\[0\]\.time"),
        ("agendas", "committee", "  ", r"agendas\[0\]\.committee"),
        ("agendas", "items", "S1234A", r"agendas\[0\]\.items: must be a list"),
        ("bills", "print_no", "X99", r"bills\[0\]\.print_no"),
        ("bills", "actions", [{"date": "2026-01-07", "chamber": "senate"}], r"actions\[0\]\.text"),
        ("votes", "counts", {"YES": 3}, r"unknown vote codes"),
        ("votes", "counts", {"AYE": -1}, r"counts\.AYE"),
        ("votes", "vote_type", "voice", r"vote_type"),
    ],
)
def test_rejects_malformed_fields(section, field, value, message):
    data = snapshot()
    data[section][0][field] = value
    with pytest.raises(ValueError, match=message):
        build_ny_state_portal(data)


def test_rejects_duplicate_records():
    data = snapshot()
    data["bills"].append(dict(data["bills"][0], print_no="s1234a"))
    with pytest.raises(ValueError, match=r"bills\[2\]: duplicate"):
        build_ny_state_portal(data)


def test_duplicate_committee_vote_is_ignored():
    data = snapshot()
    data["votes"].append(copy.deepcopy(data["votes"][1]))
    assert build_ny_state_portal(data) == build_ny_state_portal(SNAPSHOT)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "snapshot: must be a JSON object"),
        ({}, "generated_on"),
        ({"generated_on": "2026-02-30"}, "generated_on"),
        ({"generated_on": "2026-03-01", "site_url": "ftp://x.org"}, "site_url"),
        ({"generated_on": "2026-03-01", "votes": {}}, "votes: must be a list"),
        ({"generated_on": "2026-03-01", "bills": ["S1"]}, r"bills\[0\]: must be a JSON object"),
    ],
)
def test_rejects_malformed_snapshots(data, message):
    with pytest.raises(ValueError, match=message):
        build_ny_state_portal(data)
