import re
import xml.etree.ElementTree as ET
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.congress_v3_adapter import normalize_congress_bill
from subnet_contracts.sunlight.east_hampton_suffolk_adapter import (
    normalize_east_hampton_docket,
    normalize_suffolk_docket,
)
from subnet_contracts.sunlight.montauk_easthampton_portal_builder import (
    CALENDAR_FILE,
    HISTORICAL_FILE,
    ICS_FILE,
    INDEX_FILE,
    OPEN_FILE,
    RSS_FILE,
    build_portal,
    write_portal,
)

GENERATED_ON = date(2026, 3, 8)
EH_URL = "https://ehamptonny.gov/AgendaCenter/ViewFile/Item/"
SC_URL = "https://legis.suffolkcountyny.gov/resos2026/"


def east_hampton(meeting_date="2026-03-05", **overrides):
    item = {
        "resolution_number": "2026-412",
        "title": "Authorize Montauk Harbor dredging permit application",
        "status": "Adopted",
        "hamlet": "Montauk",
        "url": EH_URL + "412",
    }
    item.update(overrides)
    return normalize_east_hampton_docket({"meeting_date": meeting_date, "resolutions": [item]})


def suffolk(meeting_date="2026-03-10", **overrides):
    item = {
        "intro_number": "I.R. 1234-2026",
        "title": "Appropriate funds for coastal resiliency planning",
        "status": "Tabled",
        "district": 2,
        "url": SC_URL + "i1234-26.pdf",
    }
    item.update(overrides)
    return normalize_suffolk_docket({"meeting_date": meeting_date, "dockets": [item]})


def bill(number=1234, district=1, latest="Referred to committee.", hearings=()):
    payload = {
        "congress": 119,
        "type": "HR",
        "number": number,
        "title": "Montauk Point Shoreline Protection Act",
        "introducedDate": "2026-02-01",
        "latestAction": {"actionDate": "2026-02-03", "text": latest},
        "sponsors": [{"state": "NY", "district": district, "fullName": "NAME-SENTINEL"}],
    }
    actions = [{"actionDate": "2026-02-01", "text": "Introduced in House"}]
    return normalize_congress_bill(payload, actions=actions, hearings=list(hearings))


def hearing(day="2026-03-12"):
    return {
        "congress": 119,
        "chamber": "House",
        "jacketNumber": 55001,
        "title": "Coastal Erosion, Field Hearing",
        "dates": [{"date": day}],
        "formats": [{"type": "PDF", "url": "https://www.congress.gov/event/119/55001.pdf"}],
    }


def portal(**overrides):
    kwargs = {
        "local_records": [*east_hampton(), *suffolk()],
        "federal_bills": [bill(hearings=[hearing()])],
        "generated_on": GENERATED_ON,
    }
    kwargs.update(overrides)
    return build_portal(**kwargs)


def test_bundle_file_names():
    assert sorted(portal()) == sorted([
        INDEX_FILE,
        CALENDAR_FILE,
        OPEN_FILE,
        HISTORICAL_FILE,
        RSS_FILE,
        ICS_FILE,
        "dossiers/east-hampton-2026-0412.html",
        "dossiers/suffolk-ir-2026-1234.html",
        "dossiers/ny-01-119-hr-1234.html",
    ])


def test_index_counts_each_tier_and_montauk_tag():
    index = portal()[INDEX_FILE]
    assert "<tr><td>Town of East Hampton (incl. Montauk)</td><td>0</td><td>1</td></tr>" in index
    assert "<tr><td>Suffolk County Legislature</td><td>1</td><td>0</td></tr>" in index
    assert "<tr><td>Congressional District NY-01</td><td>1</td><td>0</td></tr>" in index
    assert f'<a href="{OPEN_FILE}">2</a>' in index
    assert f'<a href="{HISTORICAL_FILE}">1</a>' in index
    assert "Dossiers tagged for the hamlet of Montauk: 1" in index


def test_index_upcoming_meetings_exclude_past_dates():
    index = portal()[INDEX_FILE]
    upcoming = index.split("<h2>Upcoming meetings</h2>")[1].split("<h2>")[0]
    assert "2026-03-10" in upcoming and "2026-03-12" in upcoming
    assert "2026-03-05" not in upcoming


def test_open_and_historical_pages_split_by_status():
    files = portal()
    open_page, historical = files[OPEN_FILE], files[HISTORICAL_FILE]
    assert "dossiers/suffolk-ir-2026-1234.html" in open_page
    assert "dossiers/ny-01-119-hr-1234.html" in open_page
    assert "east-hampton" not in open_page
    assert "dossiers/east-hampton-2026-0412.html" in historical
    assert "suffolk-ir" not in historical
    # Latest activity first: federal hearing (03-12) before county meeting (03-10).
    assert open_page.index("ny-01-119-hr-1234") < open_page.index("suffolk-ir-2026-1234")


def test_dossier_page_shows_record_and_relative_nav():
    page = portal()["dossiers/east-hampton-2026-0412.html"]
    assert "<title>Authorize Montauk Harbor dredging permit application</title>" in page
    assert "<code>east-hampton:2026-0412</code>" in page
    assert "Adopted (historical)" in page
    assert "hamlet:montauk" in page
    assert f'href="{EH_URL}412"' in page
    assert '<a href="../index.html">Home</a>' in page
    assert "<li>2026-03-05: East Hampton Town Board meeting: adopted</li>" in page


def test_records_across_meetings_merge_into_one_dossier():
    records = [*suffolk("2026-03-10", status="Tabled"), *suffolk("2026-04-07", status="Adopted")]
    files = portal(local_records=list(reversed(records)), federal_bills=[])
    page = files["dossiers/suffolk-ir-2026-1234.html"]
    assert "Adopted (historical)" in page
    assert page.index("2026-03-10: Suffolk County Legislature meeting: tabled") < page.index(
        "2026-04-07: Suffolk County Legislature meeting: adopted"
    )
    assert "suffolk-ir-2026-1234" in files[HISTORICAL_FILE]
    assert files[CALENDAR_FILE].count("Suffolk County Legislature meeting</a>") == 2


def test_identical_duplicate_records_collapse():
    records = [*east_hampton(), *east_hampton()]
    assert portal(local_records=records) == portal(local_records=records[:1])


def test_conflicting_records_on_same_date_rejected():
    records = [*east_hampton(status="Adopted"), *east_hampton(status="Failed")]
    with pytest.raises(ValueError, match="conflicting"):
        portal(local_records=records)


def test_federal_bills_outside_ny01_are_left_out():
    files = portal(federal_bills=[bill(number=99, district=18)])
    assert not any("ny-01" in name for name in files)
    assert "<tr><td>Congressional District NY-01</td><td>0</td><td>0</td></tr>" in files[INDEX_FILE]


@pytest.mark.parametrize(
    "latest, status, is_open",
    [
        ("Referred to committee.", "Pending", True),
        ("Became Public Law No: 119-12.", "Enacted", False),
        ("Vetoed by President.", "Vetoed", False),
        ("On passage Failed by the Yeas and Nays: 180 - 240.", "Failed", False),
    ],
)
def test_federal_status_from_latest_action(latest, status, is_open):
    files = portal(local_records=[], federal_bills=[bill(latest=latest)])
    page = files["dossiers/ny-01-119-hr-1234.html"]
    assert f"{status} ({'open' if is_open else 'historical'})" in page
    assert ("ny-01-119-hr-1234" in files[OPEN_FILE]) is is_open


def test_federal_dossier_links_congress_gov_and_lists_timeline():
    page = portal()["dossiers/ny-01-119-hr-1234.html"]
    assert 'href="https://www.congress.gov/bill/119th-congress/house-bill/1234"' in page
    assert "<li>2026-02-01: Introduced in House</li>" in page
    assert "<li>2026-03-12: Hearing: Coastal Erosion, Field Hearing</li>" in page
    assert "district:ny-01" in page
    assert "NAME-SENTINEL" not in page


def test_calendar_page_lists_events_in_date_order():
    calendar = portal()[CALENDAR_FILE]
    days = re.findall(r"<tr><td>(\d{4}-\d{2}-\d{2})</td>", calendar)
    assert days == ["2026-03-05", "2026-03-10", "2026-03-12"]
    assert "U.S. House hearing: Coastal Erosion, Field Hearing" in calendar
    assert 'href="https://www.congress.gov/event/119/55001.pdf"' in calendar


def test_ics_feed_is_valid_and_folded():
    ics = portal()[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert ics.count("BEGIN:VEVENT") == 3
    assert "DTSTART;VALUE=DATE:20260310\r\nDTEND;VALUE=DATE:20260311" in ics
    assert "DTSTAMP:20260308T000000Z" in ics
    unfolded = ics.replace("\r\n ", "")
    assert "SUMMARY:U.S. House hearing: Coastal Erosion\\, Field Hearing" in unfolded
    assert "https://sunlight.example.org/montauk/dossiers/suffolk-ir-2026-1234.html" in unfolded
    uids = re.findall(r"UID:(\S+)", unfolded)
    assert len(set(uids)) == 3


def test_rss_feed_items_newest_first():
    root = ET.fromstring(portal()[RSS_FILE])
    items = root.findall("channel/item")
    assert [item.findtext("category") for item in items] == ["federal", "county", "town"]
    county = items[1]
    assert county.findtext("link") == "https://sunlight.example.org/montauk/dossiers/suffolk-ir-2026-1234.html"
    assert county.findtext("guid") == "suffolk-ir-2026-1234:2026-03-10:tabled"
    assert county.findtext("pubDate") == "Tue, 10 Mar 2026 00:00:00 +0000"
    assert root.findtext("channel/lastBuildDate") == "Sun, 08 Mar 2026 00:00:00 +0000"


def test_site_url_is_normalized():
    rss = portal(site_url="  https://civic.example.net/eh  ")[RSS_FILE]
    assert "<link>https://civic.example.net/eh/index.html</link>" in rss


def test_html_is_escaped():
    files = portal(local_records=east_hampton(title="Fees <script>alert(1)</script> & permits"))
    page = files["dossiers/east-hampton-2026-0412.html"]
    assert "<script>" not in page
    assert "Fees &lt;script&gt;alert(1)&lt;/script&gt; &amp; permits" in page


def test_empty_portal():
    files = build_portal(generated_on=GENERATED_ON)
    assert sorted(files) == sorted([INDEX_FILE, CALENDAR_FILE, OPEN_FILE, HISTORICAL_FILE, RSS_FILE, ICS_FILE])
    assert "<p>No dossiers.</p>" in files[OPEN_FILE]
    assert "<p>No meetings.</p>" in files[CALENDAR_FILE]
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert ET.fromstring(files[RSS_FILE]).findall("channel/item") == []


def test_output_is_deterministic_and_order_independent():
    records = [*east_hampton(), *suffolk()]
    bills = [bill(hearings=[hearing()]), bill(number=7, latest="Became Public Law No: 119-3.")]
    first = portal(local_records=records, federal_bills=bills)
    second = portal(local_records=list(reversed(records)), federal_bills=list(reversed(bills)))
    assert first == second


def test_generated_on_controls_footer_only_via_argument():
    assert "Generated 2026-03-08" in portal()[INDEX_FILE]
    assert "Generated 2027-01-01" in portal(generated_on=date(2027, 1, 1))[INDEX_FILE]


@pytest.mark.parametrize("site_url", ["ftp://example.org/", "not a url", None])
def test_rejects_bad_site_url(site_url):
    with pytest.raises(ValueError, match="site_url"):
        portal(site_url=site_url)


@pytest.mark.parametrize("generated_on", ["2026-03-08", datetime(2026, 3, 8), None])
def test_rejects_bad_generated_on(generated_on):
    with pytest.raises(ValueError, match="generated_on"):
        portal(generated_on=generated_on)


@pytest.mark.parametrize("record", [{"record_id": "x"}, "east-hampton:2026-0412"])
def test_rejects_non_agenda_records(record):
    with pytest.raises(ValueError, match="local_records"):
        portal(local_records=[record])


@pytest.mark.parametrize("federal", [{"title": "no id"}, "119-hr-1"])
def test_rejects_malformed_federal_bills(federal):
    with pytest.raises(ValueError, match="federal_bills"):
        portal(federal_bills=[federal])


def test_write_portal_creates_nested_files(tmp_path):
    written = write_portal(tmp_path / "site", local_records=east_hampton(), generated_on=GENERATED_ON)
    names = [path.relative_to(tmp_path / "site").as_posix() for path in written]
    assert names == sorted(names)
    assert "dossiers/east-hampton-2026-0412.html" in names
    files = portal(local_records=east_hampton(), federal_bills=[])
    assert (tmp_path / "site" / ICS_FILE).read_bytes() == files[ICS_FILE].encode("utf-8")
    assert b"\r\n" in (tmp_path / "site" / ICS_FILE).read_bytes()
