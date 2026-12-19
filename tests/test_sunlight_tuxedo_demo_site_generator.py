import hashlib
import xml.etree.ElementTree as ET
from datetime import date, datetime
from urllib.parse import urlsplit

import pytest

from subnet_contracts.sunlight.tuxedo_adapter import normalize_tuxedo_packets
from subnet_contracts.sunlight.tuxedo_demo_site_generator import (
    CHECKSUM_FILE,
    DEFAULT_GENERATED_ON,
    DEMO_PAYLOADS,
    GENERATOR_VERSION,
    ICS_FILE,
    INDEX_FILE,
    JURISDICTION_PAGES,
    RSS_FILE,
    build_demo_site,
    write_demo_site,
)

VILLAGE_PAGE = "village-of-tuxedo-park.html"
TOWN_PAGE = "town-of-tuxedo.html"
EXPECTED_FILES = {INDEX_FILE, VILLAGE_PAGE, TOWN_PAGE, RSS_FILE, ICS_FILE, CHECKSUM_FILE}
OFFICIAL_HOSTS = {"www.tuxedopark-ny.gov", "www.tuxedogov.org"}


def _unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")


def _events(ics):
    events, current = [], None
    for line in _unfold(ics):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            events.append(current)
            current = None
        elif current is not None and line:
            key, _, value = line.partition(":")
            current[key] = value
    return events


@pytest.fixture(scope="module")
def site():
    return build_demo_site()


@pytest.fixture(scope="module")
def snapshot():
    return normalize_tuxedo_packets(DEMO_PAYLOADS)


def test_bundle_contains_expected_files(site):
    assert set(site) == EXPECTED_FILES
    assert set(JURISDICTION_PAGES.values()) == {VILLAGE_PAGE, TOWN_PAGE}


def test_build_is_deterministic():
    assert build_demo_site() == build_demo_site()
    assert build_demo_site(list(DEMO_PAYLOADS)) == build_demo_site()


def test_index_shows_counts_and_links(site, snapshot):
    index = site[INDEX_FILE]
    assert index.startswith("<!DOCTYPE html>")
    assert '<a href="village-of-tuxedo-park.html">Village of Tuxedo Park</a></td><td>6</td><td>6</td>' in index
    assert '<a href="town-of-tuxedo.html">Town of Tuxedo</a></td><td>5</td><td>4</td>' in index
    assert f"<th>Total</th><th>{len(snapshot.records)}</th><th>{snapshot.dated_count}</th>" in index
    assert "<tr><td>Agenda</td><td>5</td></tr>" in index
    assert "<tr><td>Board Packet</td><td>1</td></tr>" in index
    assert "<tr><td>Other</td><td>0</td></tr>" in index
    assert "<h2>Skipped entries</h2>\n<p>None.</p>" in index
    for target in (RSS_FILE, ICS_FILE, CHECKSUM_FILE):
        assert f'href="{target}"' in index
    assert f"Generated 2026-12-01 by {GENERATOR_VERSION}" in index


def test_pages_are_self_contained(site):
    for name in (INDEX_FILE, VILLAGE_PAGE, TOWN_PAGE):
        page = site[name]
        assert "<script" not in page
        assert "<link" not in page
        assert "<style>" in page
        assert 'src="' not in page


def test_jurisdiction_pages_list_ids_dates_and_official_urls(site, snapshot):
    for record in snapshot.records:
        own_name = JURISDICTION_PAGES[record.jurisdiction]
        other_name = TOWN_PAGE if own_name == VILLAGE_PAGE else VILLAGE_PAGE
        assert f"<code>{record.record_id}</code>" in site[own_name]
        assert f'href="{record.url}"' in site[own_name]
        assert record.record_id not in site[other_name]
    assert "<td>Undated</td><td>Zoning Board of Appeals</td><td>Resolution</td>" in site[TOWN_PAGE]
    assert "<td>2026-11-18</td><td>Board of Trustees</td><td>Board Packet</td>" in site[VILLAGE_PAGE]


def test_demo_payloads_use_official_hosts_only(snapshot):
    assert snapshot.records
    assert {urlsplit(record.url).hostname for record in snapshot.records} == OFFICIAL_HOSTS
    assert snapshot.skipped == {}


def test_rss_feed_lists_dated_records_newest_first(site, snapshot):
    channel = ET.fromstring(site[RSS_FILE]).find("channel")
    assert channel.findtext("link") == "https://sunlight.example.org/tuxedo/index.html"
    assert channel.findtext("lastBuildDate") == "Tue, 01 Dec 2026 00:00:00 +0000"
    items = channel.findall("item")
    assert len(items) == snapshot.dated_count == 10
    guids = [item.findtext("guid") for item in items]
    assert len(set(guids)) == len(guids)
    by_id = {record.record_id: record for record in snapshot.records}
    dates = [by_id[guid].meeting_date for guid in guids]
    assert dates == sorted(dates, reverse=True)
    first = items[0]
    assert first.findtext("title") == "Town of Tuxedo - Town Board - Agenda - 2026-11-23"
    assert first.findtext("link") == "https://www.tuxedogov.org/town-board/2026-11-23-agenda.pdf"
    assert first.findtext("pubDate") == "Mon, 23 Nov 2026 00:00:00 +0000"
    assert first.findtext("category") == "agenda"
    undated = [record.record_id for record in snapshot.records if record.meeting_date is None]
    assert undated and not set(undated) & set(guids)


def test_ics_has_one_all_day_event_per_meeting(site):
    ics = site[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    events = _events(ics)
    # Village BoT x2, Village PB x1, Town Board x2, Town ZBA notice x1.
    assert len(events) == 6
    assert len({event["UID"] for event in events}) == 6
    starts = [event["DTSTART;VALUE=DATE"] for event in events]
    assert starts == sorted(starts)
    assert all(event["DTSTAMP"] == "20261201T000000Z" for event in events)
    trustees = next(
        event for event in events
        if event["DTSTART;VALUE=DATE"] == "20261118"
    )
    assert trustees["DTEND;VALUE=DATE"] == "20261119"
    assert trustees["SUMMARY"] == "Village of Tuxedo Park - Board of Trustees"
    assert trustees["URL"] == "https://www.tuxedopark-ny.gov/agendas/2026-11-18-bot-agenda.pdf"
    assert "Board Packet tuxedo-" in trustees["DESCRIPTION"]
    assert "\\n" in trustees["DESCRIPTION"]


def test_checksums_cover_every_other_file(site):
    lines = site[CHECKSUM_FILE].splitlines()
    assert [line.split("  ")[1] for line in lines] == sorted(EXPECTED_FILES - {CHECKSUM_FILE})
    for line in lines:
        digest, name = line.split("  ")
        assert digest == hashlib.sha256(site[name].encode("utf-8")).hexdigest()


def test_custom_site_url_and_generated_on():
    site = build_demo_site(site_url="http://demo.example.org/sub", generated_on=date(2027, 1, 5))
    assert "<link>http://demo.example.org/sub/index.html</link>" in site[RSS_FILE]
    assert "DTSTAMP:20270105T000000Z" in site[ICS_FILE]
    assert "Generated 2027-01-05" in site[INDEX_FILE]
    assert DEFAULT_GENERATED_ON == date(2026, 12, 1)


@pytest.mark.parametrize("bad", ["ftp://example.org/", "not a url", "", None, 42, "https://"])
def test_rejects_invalid_site_url(bad):
    with pytest.raises(ValueError, match="site_url"):
        build_demo_site(site_url=bad)


@pytest.mark.parametrize("bad", ["2026-12-01", None, datetime(2026, 12, 1)])
def test_rejects_invalid_generated_on(bad):
    with pytest.raises(ValueError, match="generated_on"):
        build_demo_site(generated_on=bad)


def test_empty_payloads_render_empty_bundle():
    site = build_demo_site([])
    assert set(site) == EXPECTED_FILES
    assert "<p>No records.</p>" in site[VILLAGE_PAGE]
    assert "<p>No records.</p>" in site[TOWN_PAGE]
    assert "<th>Total</th><th>0</th><th>0</th>" in site[INDEX_FILE]
    assert ET.fromstring(site[RSS_FILE]).find("channel").findall("item") == []
    assert "BEGIN:VEVENT" not in site[ICS_FILE]


def test_skipped_entries_are_counted_on_index():
    payloads = [
        "not a mapping",
        {"jurisdiction": "Town of Tuxedo", "body": "Town Board", "documents": ["mailto:x", 7]},
    ]
    index = build_demo_site(payloads)[INDEX_FILE]
    assert "<li><code>invalid_url</code>: 1</li>" in index
    assert "<li><code>malformed_entry</code>: 1</li>" in index
    assert "<li><code>malformed_payload</code>: 1</li>" in index


def test_single_mapping_payload_and_free_text_is_not_published():
    payload = {
        "jurisdiction": "Village of Tuxedo Park",
        "body": "Board of Trustees",
        "documents": [
            {
                "url": "https://www.tuxedopark-ny.gov/a.pdf?x=1&y=<2>",
                "title": "Agenda prepared by Jane Q. Resident",
                "date": "2026-05-06",
            }
        ],
    }
    site = build_demo_site(payload)
    combined = "".join(site.values())
    assert "Jane" not in combined
    assert "<2>" not in site[VILLAGE_PAGE]
    assert "x=1&amp;y=&lt;2&gt;" in site[VILLAGE_PAGE]
    ET.fromstring(site[RSS_FILE])
    assert "Village of Tuxedo Park - Board of Trustees - Agenda - 2026-05-06" in site[RSS_FILE]


def test_long_ics_lines_are_folded():
    long_url = "https://www.tuxedogov.org/town-board/" + "x" * 120 + "-2026-03-10-agenda.pdf"
    payload = {"jurisdiction": "Town of Tuxedo", "body": "Town Board", "documents": [long_url]}
    ics = build_demo_site(payload)[ICS_FILE]
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert _events(ics)[0]["URL"] == long_url


def test_write_demo_site(tmp_path):
    target = tmp_path / "out" / "site"
    written = write_demo_site(target)
    assert [path.name for path in written] == sorted(EXPECTED_FILES)
    expected = build_demo_site()
    for path in written:
        assert path.read_bytes() == expected[path.name].encode("utf-8")
    assert b"\r\n" in (target / ICS_FILE).read_bytes()
    # Rewriting into an existing directory is idempotent.
    write_demo_site(target)
    assert sorted(p.name for p in target.iterdir()) == sorted(EXPECTED_FILES)
