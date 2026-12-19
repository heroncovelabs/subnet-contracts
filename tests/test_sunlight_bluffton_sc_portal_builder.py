import copy
import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.bluffton_sc_portal_builder import (
    CALENDAR_FILE,
    CHECKSUM_FILE,
    GENERATOR_VERSION,
    HISTORICAL_DOSSIERS_FILE,
    ICS_FILE,
    INDEX_FILE,
    OPEN_DOSSIERS_FILE,
    RSS_FILE,
    build_portal,
    write_portal,
)

GENERATED_ON = date(2026, 12, 10)
TOWN = "https://www.townofbluffton.sc.gov"
COUNTY = "https://www.beaufortcountysc.gov"
STATE = "https://www.scstatehouse.gov"
EXPECTED_FILES = {
    INDEX_FILE,
    CALENDAR_FILE,
    OPEN_DOSSIERS_FILE,
    HISTORICAL_DOSSIERS_FILE,
    ICS_FILE,
    RSS_FILE,
    CHECKSUM_FILE,
}

DOSSIERS = [
    {
        "dossier_id": "bluffton-zma-2026-04",
        "jurisdiction": "sc-town-bluffton",
        "title": "Buckwalter Place zoning map amendment",
        "opened_on": "2026-09-01",
        "url": f"{TOWN}/zoning/zma-2026-04",
        "events": [
            {"date": "2026-11-12", "summary": "Planning Commission recommends approval"},
            {"date": "2026-09-01", "summary": "Application filed", "url": f"{TOWN}/zoning/zma-2026-04/app.pdf"},
        ],
    },
    {
        "dossier_id": "beaufort-ord-2026-31",
        "jurisdiction": "sc-county-beaufort",
        "title": "Stormwater utility fee ordinance",
        "opened_on": "2026-06-02",
        "closed_on": "2026-10-27",
        "url": f"{COUNTY}/council/ordinances/2026-31",
        "events": [{"date": "2026-10-27", "summary": "Adopted on third reading"}],
    },
    {
        "dossier_id": "sc-h-4120",
        "jurisdiction": "state-sc",
        "title": "Coastal resilience grants, H. 4120",
        "opened_on": "2026-01-14",
        "url": f"{STATE}/billsearch.php?billnumbers=4120",
    },
]

MEETINGS = [
    {
        "jurisdiction": "sc-town-bluffton",
        "body": "Town Council",
        "date": "2026-12-15",
        "time": "18:00",
        "url": f"{TOWN}/agendas/2026-12-15",
        "dossiers": ["bluffton-zma-2026-04", "sc-h-4120"],
    },
    {
        "jurisdiction": "sc-town-bluffton",
        "body": "Planning Commission",
        "date": "2026-11-12",
        "url": f"{TOWN}/agendas/2026-11-12-pc",
        "dossiers": ["bluffton-zma-2026-04"],
    },
    {
        "jurisdiction": "sc-county-beaufort",
        "body": "County Council",
        "date": "2026-10-27",
        "time": "17:00",
        "url": f"{COUNTY}/council/agendas/2026-10-27",
        "dossiers": ["beaufort-ord-2026-31"],
    },
]


def _build(meetings=MEETINGS, dossiers=DOSSIERS, **kwargs):
    kwargs.setdefault("generated_on", GENERATED_ON)
    return build_portal(meetings, dossiers, **kwargs)


def _unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")


def _section(page, dossier_id):
    match = re.search(rf'<section id="{re.escape(dossier_id)}">(.*?)</section>', page, re.S)
    return match and match.group(1)


def test_bundle_has_expected_files_and_is_deterministic():
    files = _build()
    assert set(files) == EXPECTED_FILES
    assert _build() == files
    assert _build(list(reversed(MEETINGS)), list(reversed(DOSSIERS))) == files


def test_inputs_are_not_mutated():
    meetings, dossiers = copy.deepcopy(MEETINGS), copy.deepcopy(DOSSIERS)
    _build(meetings, dossiers)
    assert meetings == MEETINGS and dossiers == DOSSIERS


def test_index_counts_per_jurisdiction_and_links_every_file():
    index = _build()[INDEX_FILE]
    assert "<tr><td>Town of Bluffton</td><td>1</td><td>1</td><td>1</td><td>0</td></tr>" in index
    assert "<tr><td>Beaufort County</td><td>0</td><td>1</td><td>0</td><td>1</td></tr>" in index
    assert "<tr><td>State of South Carolina</td><td>0</td><td>0</td><td>1</td><td>0</td></tr>" in index
    assert "<tr><td>Congressional District SC-01</td><td>0</td><td>0</td><td>0</td><td>0</td></tr>" in index
    assert "<tfoot><tr><th>Total</th><th>1</th><th>2</th><th>2</th><th>1</th></tr></tfoot>" in index
    for name in EXPECTED_FILES - {INDEX_FILE}:
        assert f'href="{name}"' in index
    assert f"Generated 2026-12-10 by {GENERATOR_VERSION}." in index
    assert "<script" not in index


def test_calendar_splits_upcoming_and_past_and_links_dossiers():
    calendar = _build()[CALENDAR_FILE]
    upcoming, past = calendar.split("<h2>Past meetings")
    assert "<h2>Upcoming meetings (1)</h2>" in upcoming
    assert f"{TOWN}/agendas/2026-12-15" in upcoming
    assert past.startswith(" (2)</h2>")
    # Past meetings are newest first.
    assert past.index("2026-11-12") < past.index("2026-10-27")
    assert '<a href="dossiers-open.html#bluffton-zma-2026-04">' in upcoming
    assert '<a href="dossiers-open.html#sc-h-4120">' in upcoming
    assert '<a href="dossiers-historical.html#beaufort-ord-2026-31">' in past
    assert "<td>18:00</td>" in upcoming and "<td>TBA</td>" in past


def test_meeting_on_generated_on_counts_as_upcoming():
    calendar = _build(generated_on=date(2026, 11, 12))[CALENDAR_FILE]
    assert "<h2>Upcoming meetings (2)</h2>" in calendar


def test_open_and_historical_dossier_pages():
    files = _build()
    open_page, historical = files[OPEN_DOSSIERS_FILE], files[HISTORICAL_DOSSIERS_FILE]
    assert "<p>Dossiers: 2</p>" in open_page and "<p>Dossiers: 1</p>" in historical
    # Open dossiers are listed most recently opened first.
    assert open_page.index('id="bluffton-zma-2026-04"') < open_page.index('id="sc-h-4120"')
    zma = _section(open_page, "bluffton-zma-2026-04")
    assert "<dt>Closed</dt><dd>-</dd>" in zma
    assert zma.index("Application filed") < zma.index("Planning Commission recommends")
    # Events without a URL fall back to the dossier URL.
    assert f'<a href="{TOWN}/zoning/zma-2026-04">Planning Commission recommends approval</a>' in zma
    assert "Town Council" in zma and "Planning Commission:" in zma
    # A state bill taken up by the town council appears with that meeting.
    bill = _section(open_page, "sc-h-4120")
    assert "State of South Carolina" in bill and f"{TOWN}/agendas/2026-12-15" in bill
    assert "<h3>Timeline</h3>" not in bill
    ordinance = _section(historical, "beaufort-ord-2026-31")
    assert "<dt>Closed</dt><dd>2026-10-27</dd>" in ordinance
    assert _section(historical, "bluffton-zma-2026-04") is None


def test_dossier_closing_after_generated_on_is_still_open():
    dossiers = copy.deepcopy(DOSSIERS)
    dossiers[2]["closed_on"] = "2026-12-31"
    files = _build(dossiers=dossiers)
    assert _section(files[OPEN_DOSSIERS_FILE], "sc-h-4120") is not None
    dossiers[2]["closed_on"] = "2026-12-10"
    files = _build(dossiers=dossiers)
    assert _section(files[HISTORICAL_DOSSIERS_FILE], "sc-h-4120") is not None


def test_ics_events_timed_and_all_day():
    ics = _build()[ICS_FILE]
    assert ics.endswith("\r\n") and "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    lines = _unfold(ics)
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-2] == "END:VCALENDAR"
    assert "TZID:America/New_York" in lines
    assert lines.count("BEGIN:VEVENT") == 3
    assert "DTSTART;TZID=America/New_York:20261215T180000" in lines
    assert "DTSTART;TZID=America/New_York:20261027T170000" in lines
    assert "DTSTART;VALUE=DATE:20261112" in lines and "DTEND;VALUE=DATE:20261113" in lines
    assert "SUMMARY:Town of Bluffton - Town Council" in lines
    assert (
        "DESCRIPTION:Dossier bluffton-zma-2026-04: Buckwalter Place zoning map amendment"
        "\\nDossier sc-h-4120: Coastal resilience grants\\, H. 4120"
    ) in lines
    assert all(line == "DTSTAMP:20261210T000000Z" for line in lines if line.startswith("DTSTAMP"))
    uids = [line for line in lines if line.startswith("UID:")]
    assert len(set(uids)) == 3


def test_rss_feed_is_valid_and_newest_first():
    rss = _build(site_url="https://portal.example.org/bluffton")[RSS_FILE]
    channel = ET.fromstring(rss).find("channel")
    assert channel.findtext("link") == "https://portal.example.org/bluffton/index.html"
    items = channel.findall("item")
    # Three meetings and three dossier events.
    assert len(items) == 6
    dates = [datetime.strptime(item.findtext("pubDate"), "%a, %d %b %Y %H:%M:%S %z") for item in items]
    assert dates == sorted(dates, reverse=True)
    assert items[0].findtext("title") == "Town of Bluffton - Town Council meeting 2026-12-15"
    titles = [item.findtext("title") for item in items]
    assert "Stormwater utility fee ordinance: Adopted on third reading" in titles
    guids = [item.findtext("guid") for item in items]
    assert len(set(guids)) == len(guids)


def test_feed_limit_truncates_newest_first():
    items = ET.fromstring(_build(feed_limit=2)[RSS_FILE]).find("channel").findall("item")
    assert [item.findtext("pubDate")[5:16] for item in items] == ["15 Dec 2026", "12 Nov 2026"]


def test_checksums_cover_every_other_file():
    files = _build()
    lines = files[CHECKSUM_FILE].splitlines()
    assert [line.split("  ")[1] for line in lines] == sorted(EXPECTED_FILES - {CHECKSUM_FILE})
    for line in lines:
        digest, name = line.split("  ")
        assert hashlib.sha256(files[name].encode("utf-8")).hexdigest() == digest


def test_html_escapes_untrusted_text():
    dossiers = copy.deepcopy(DOSSIERS)
    dossiers[0]["title"] = "<script>alert(1)</script> & more"
    files = _build(dossiers=dossiers)
    for name in (CALENDAR_FILE, OPEN_DOSSIERS_FILE):
        assert "<script>" not in files[name]
        assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in files[name]
    ET.fromstring(files[RSS_FILE])


def test_empty_inputs_render_empty_portal():
    files = _build([], [])
    assert set(files) == EXPECTED_FILES
    assert "<h2>Upcoming meetings (0)</h2>\n<p>None.</p>" in files[CALENDAR_FILE]
    assert "<p>None.</p>" in files[OPEN_DOSSIERS_FILE]
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert ET.fromstring(files[RSS_FILE]).find("channel").findall("item") == []


def test_accepts_date_objects_and_duplicate_dossier_links():
    meetings = [dict(MEETINGS[1], date=date(2026, 11, 12), dossiers=["bluffton-zma-2026-04"] * 2)]
    dossiers = [dict(DOSSIERS[0], opened_on=date(2026, 9, 1))]
    calendar = _build(meetings, dossiers)[CALENDAR_FILE]
    assert calendar.count('href="dossiers-open.html#bluffton-zma-2026-04"') == 1


def test_write_portal(tmp_path):
    target = tmp_path / "site"
    written = write_portal(target, MEETINGS, DOSSIERS, generated_on=GENERATED_ON)
    assert [path.name for path in written] == sorted(EXPECTED_FILES)
    files = _build()
    for path in written:
        assert path.read_bytes() == files[path.name].encode("utf-8")
    assert b"\r\n" in (target / ICS_FILE).read_bytes()


def _with(index, **changes):
    meetings = copy.deepcopy(MEETINGS)
    meetings[index].update(changes)
    return meetings


def _with_dossier(index, **changes):
    dossiers = copy.deepcopy(DOSSIERS)
    dossiers[index].update(changes)
    return dossiers


@pytest.mark.parametrize(
    "meetings, dossiers, message",
    [
        (_with(0, jurisdiction="us-ny-tuxedo"), DOSSIERS, "unsupported jurisdiction"),
        (_with(0, body="  "), DOSSIERS, "body: must be a non-empty string"),
        (_with(0, date="12/15/2026"), DOSSIERS, "must be an ISO date"),
        (_with(0, time="6pm"), DOSSIERS, "HH:MM"),
        (_with(0, time="24:00"), DOSSIERS, "HH:MM"),
        (_with(0, url="javascript:alert(1)"), DOSSIERS, "absolute http(s) URL"),
        (_with(0, url="/agendas/2026-12-15"), DOSSIERS, "absolute http(s) URL"),
        (_with(0, dossiers=["missing"]), DOSSIERS, "unknown dossier"),
        (_with(0, dossiers="bluffton-zma-2026-04"), DOSSIERS, "must be a list"),
        (MEETINGS + [MEETINGS[0]], DOSSIERS, "duplicate meeting"),
        (["not a meeting"], DOSSIERS, "meetings[0]: must be an object"),
        (MEETINGS, _with_dossier(0, dossier_id="bad id"), "dossier_id: must contain only"),
        (MEETINGS, DOSSIERS + [DOSSIERS[0]], "duplicate dossier_id"),
        (MEETINGS, _with_dossier(1, closed_on="2026-01-01"), "must not precede opened_on"),
        (MEETINGS, _with_dossier(0, events=[{"date": "2026-09-01"}]), "summary"),
        (MEETINGS, _with_dossier(0, title=42), "title: must be a string"),
        (MEETINGS, {"dossier_id": "x"}, "dossiers: must be a list"),
    ],
)
def test_invalid_payloads_raise(meetings, dossiers, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        _build(meetings, dossiers)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"site_url": "ftp://example.org/"}, "site_url"),
        ({"generated_on": datetime(2026, 12, 10)}, "generated_on"),
        ({"generated_on": "2026-12-10"}, "generated_on"),
        ({"feed_limit": 0}, "feed_limit"),
        ({"feed_limit": True}, "feed_limit"),
    ],
)
def test_invalid_options_raise(kwargs, message):
    with pytest.raises(ValueError, match=message):
        _build(**kwargs)
