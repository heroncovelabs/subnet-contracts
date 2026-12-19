import hashlib
import xml.etree.ElementTree as ET
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.jackson_teton_portal_builder import (
    CALENDAR_FILE,
    CHECKSUM_FILE,
    HISTORICAL_DOSSIERS_FILE,
    ICS_FILE,
    INDEX_FILE,
    OPEN_DOSSIERS_FILE,
    RSS_FILE,
    build_portal,
    write_portal,
)

GENERATED_ON = date(2026, 3, 1)

DOCKETS = [
    {
        "jurisdiction": "Town of Jackson",
        "document_type": "agenda",
        "meeting_date": "2026-03-02",
        "items": [
            {"id": "4a", "title": "Housing <mitigation> rules"},
            {"id": "4b", "title": "Pathways, phase 2"},
        ],
    },
    {
        "jurisdiction": "Town of Jackson",
        "document_type": "voucher",
        "meeting_date": "2026-03-02",
        "items": [{"id": "v1", "title": "Snow removal", "amount": "1250.00"}],
    },
    {
        "jurisdiction": "Teton County",
        "document_type": "agenda",
        "meeting_date": "2026-02-17",
        "items": [{"id": 7, "title": "Road and bridge budget"}],
    },
]

DOSSIERS = [
    {
        "id": "wy-hb0042",
        "jurisdiction": "WY State",
        "title": "Property tax relief",
        "opened_on": "2026-01-12",
        "source_url": "https://wyoleg.gov/Legislation/2026/HB0042",
        "events": [
            {"date": "2026-03-10", "label": "Senate committee hearing"},
            {"date": "2026-02-10", "label": "House committee hearing"},
        ],
    },
    {
        "id": "wy-al-hr100",
        "jurisdiction": "WY-AL",
        "title": "Public lands bill",
        "opened_on": "2025-06-01",
        "closed_on": "2026-01-20",
        "source_url": "https://www.congress.gov/bill/119th-congress/house-bill/100",
    },
    {
        "id": "jim-start-bus",
        "jurisdiction": "JIM",
        "title": "START bus funding",
        "opened_on": "2026-02-01",
        "closed_on": "2026-04-01",
        "source_url": "https://www.tetoncountywy.gov/AgendaCenter/JIM",
    },
]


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


def _dossier(**overrides):
    base = {
        "id": "d1",
        "jurisdiction": "Teton County",
        "title": "Dossier",
        "opened_on": "2026-01-01",
        "source_url": "https://www.tetoncountywy.gov/x",
    }
    base.update(overrides)
    return base


@pytest.fixture(scope="module")
def site():
    return build_portal(DOCKETS, DOSSIERS, generated_on=GENERATED_ON)


def test_bundle_files(site):
    assert set(site) == {
        INDEX_FILE,
        CALENDAR_FILE,
        OPEN_DOSSIERS_FILE,
        HISTORICAL_DOSSIERS_FILE,
        ICS_FILE,
        RSS_FILE,
        CHECKSUM_FILE,
    }


def test_build_is_deterministic(site):
    assert build_portal(DOCKETS, DOSSIERS, generated_on=GENERATED_ON) == site


def test_index_counts_every_layer(site):
    index = site[INDEX_FILE]
    assert "<tr><td>Town of Jackson</td><td>1</td><td>3</td><td>0</td><td>0</td></tr>" in index
    assert "<tr><td>Teton County</td><td>1</td><td>1</td><td>0</td><td>0</td></tr>" in index
    assert "<td>Town &amp; County Joint Information Meeting</td><td>0</td><td>0</td><td>1</td><td>0</td>" in index
    assert "<tr><td>State of Wyoming</td><td>0</td><td>0</td><td>1</td><td>0</td></tr>" in index
    assert "(WY-AL)</td><td>0</td><td>0</td><td>0</td><td>1</td></tr>" in index
    assert "<tfoot><tr><th>Total</th><th>2</th><th>4</th><th>2</th><th>1</th></tr></tfoot>" in index
    # Town meeting on 03-02 plus the 03-10 Senate hearing.
    assert "Upcoming calendar entries: 2" in index
    for name in (CALENDAR_FILE, OPEN_DOSSIERS_FILE, HISTORICAL_DOSSIERS_FILE, ICS_FILE, RSS_FILE):
        assert f'href="{name}"' in index
    assert "<script" not in index


def test_calendar_splits_upcoming_and_past(site):
    page = site[CALENDAR_FILE]
    upcoming, past = page.split("<h2>Past</h2>")
    assert upcoming.index("2026-03-02") < upcoming.index("2026-03-10")
    assert "Town of Jackson Town Council" in upcoming
    assert "2026-02-17" not in upcoming
    # Past entries are newest first.
    assert past.index("2026-02-17") < past.index("2026-02-10")
    assert "Property tax relief: House committee hearing" in past


def test_dossiers_split_open_and_historical(site):
    open_page = site[OPEN_DOSSIERS_FILE]
    historical = site[HISTORICAL_DOSSIERS_FILE]
    assert 'id="dossier-wy-hb0042"' in open_page
    assert 'id="dossier-jim-start-bus"' in open_page
    assert "wy-al-hr100" not in open_page
    assert 'id="dossier-wy-al-hr100"' in historical
    assert "<dt>Closed</dt><dd>2026-01-20</dd>" in historical
    assert "<li>2025-06-01: Opened</li>" in historical
    assert "<li>2026-01-20: Closed</li>" in historical
    # Closing after generated_on keeps the dossier open.
    assert "<dt>Closed</dt><dd>2026-04-01</dd>" in open_page
    # Timeline events are sorted by date.
    assert open_page.index("House committee hearing") < open_page.index("Senate committee hearing")


def test_dossier_closed_on_generation_day_is_historical():
    site = build_portal(dossiers=[_dossier(closed_on="2026-03-01")], generated_on=GENERATED_ON)
    assert 'id="dossier-d1"' in site[HISTORICAL_DOSSIERS_FILE]
    assert "<p>None.</p>" in site[OPEN_DOSSIERS_FILE]


def test_html_is_escaped(site):
    assert "Housing &lt;mitigation&gt; rules" in site[RSS_FILE]
    assert "<mitigation>" not in site[RSS_FILE]
    hostile = _dossier(title="<script>alert(1)</script>")
    page = build_portal(dossiers=[hostile], generated_on=GENERATED_ON)[OPEN_DOSSIERS_FILE]
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_ics_events(site):
    ics = site[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    events = _events(ics)
    # Two docket meetings plus two dossier events; opened/closed are not events.
    assert [event["DTSTART;VALUE=DATE"] for event in events] == [
        "20260210",
        "20260217",
        "20260302",
        "20260310",
    ]
    town = events[2]
    assert town["DTEND;VALUE=DATE"] == "20260303"
    assert town["SUMMARY"] == "Town of Jackson - Town of Jackson Town Council"
    assert "Voucher v1: Snow removal" in town["DESCRIPTION"]
    assert "Agenda 4b: Pathways\\, phase 2" in town["DESCRIPTION"]
    assert town["URL"] == "https://www.jacksonwy.gov/AgendaCenter"
    assert len({event["UID"] for event in events}) == 4
    assert all(event["DTSTAMP"] == "20260301T000000Z" for event in events)


def test_rss_items(site):
    channel = ET.fromstring(site[RSS_FILE]).find("channel")
    assert channel.findtext("link") == "https://sunlight.example.org/jackson-hole/index.html"
    assert channel.findtext("lastBuildDate") == "Sun, 01 Mar 2026 00:00:00 +0000"
    items = channel.findall("item")
    # 4 docket records + timelines: 3 + 2 + 2.
    assert len(items) == 11
    dates = [item.findtext("pubDate") for item in items]
    assert dates[0] == "Wed, 01 Apr 2026 00:00:00 +0000"
    assert dates[-1] == "Sun, 01 Jun 2025 00:00:00 +0000"
    guids = [item.findtext("guid") for item in items]
    assert len(set(guids)) == len(guids)
    assert "teton_county_wy:agenda:2026-02-17:7" in guids
    categories = {item.findtext("category") for item in items}
    assert "Wyoming At-Large Congressional District (WY-AL)" in categories


def test_checksums_match(site):
    lines = site[CHECKSUM_FILE].splitlines()
    assert len(lines) == len(site) - 1
    for line in lines:
        digest, name = line.split("  ")
        assert hashlib.sha256(site[name].encode("utf-8")).hexdigest() == digest


def test_empty_portal():
    site = build_portal(generated_on=GENERATED_ON)
    assert "<tfoot><tr><th>Total</th><th>0</th><th>0</th><th>0</th><th>0</th></tr></tfoot>" in site[INDEX_FILE]
    assert site[CALENDAR_FILE].count("<p>None.</p>") == 2
    assert _events(site[ICS_FILE]) == []
    assert ET.fromstring(site[RSS_FILE]).find("channel").findall("item") == []


def test_site_url_normalized():
    site = build_portal(generated_on=GENERATED_ON, site_url=" https://example.org/jh ")
    assert "<link>https://example.org/jh/index.html</link>" in site[RSS_FILE]


@pytest.mark.parametrize("site_url", ["ftp://example.org/", "example.org", None])
def test_invalid_site_url(site_url):
    with pytest.raises(ValueError, match="site_url"):
        build_portal(generated_on=GENERATED_ON, site_url=site_url)


@pytest.mark.parametrize("generated_on", [datetime(2026, 3, 1), "2026-03-01", None])
def test_invalid_generated_on(generated_on):
    with pytest.raises(ValueError, match="generated_on"):
        build_portal(generated_on=generated_on)


@pytest.mark.parametrize(
    "alias, label",
    [
        ("town_of_jackson_wy", "Town of Jackson"),
        ("Teton County, WY", "Teton County"),
        ("Joint Information Meeting", "Joint Information Meeting"),
        ("Wyoming", "State of Wyoming"),
        ("WY at-large", "(WY-AL)"),
    ],
)
def test_dossier_layer_aliases(alias, label):
    urls = {
        "Town of Jackson": "https://www.jacksonwy.gov/x",
        "State of Wyoming": "https://wyoleg.gov/x",
        "(WY-AL)": "https://hageman.house.gov/x",
    }
    dossier = _dossier(jurisdiction=alias, source_url=urls.get(label, "https://www.tetoncountywy.gov/x"))
    page = build_portal(dossiers=[dossier], generated_on=GENERATED_ON)[OPEN_DOSSIERS_FILE]
    assert label in page


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"id": ""}, r"dossiers\[0\]\.id"),
        ({"id": "has space"}, r"dossiers\[0\]\.id"),
        ({"jurisdiction": "Lincoln County"}, "unsupported layer"),
        ({"title": None}, r"\.title"),
        ({"opened_on": "03/01/2026"}, "ISO date"),
        ({"closed_on": "2025-12-31"}, "must not precede"),
        ({"source_url": "http://www.tetoncountywy.gov/x"}, "official domain"),
        ({"source_url": "https://tetoncountywy.gov.evil.example/x"}, "official domain"),
        ({"source_url": "https://wyoleg.gov/x"}, "official domain"),
        ({"events": "soon"}, r"events: must be a list"),
        ({"events": ["2026-02-01"]}, r"events\[0\]: must be a JSON object"),
        ({"events": [{"date": "2026-02-01"}]}, r"events\[0\]\.label"),
    ],
)
def test_invalid_dossiers(overrides, message):
    with pytest.raises(ValueError, match=message):
        build_portal(dossiers=[_dossier(**overrides)], generated_on=GENERATED_ON)


def test_dossier_must_be_mapping():
    with pytest.raises(ValueError, match=r"dossiers\[0\]: must be a JSON object"):
        build_portal(dossiers=["d1"], generated_on=GENERATED_ON)


def test_duplicate_dossier_ids_rejected():
    with pytest.raises(ValueError, match="duplicate dossier ID"):
        build_portal(dossiers=[_dossier(), _dossier(title="Other")], generated_on=GENERATED_ON)


def test_duplicate_docket_rejected():
    with pytest.raises(ValueError, match=r"dockets\[1\]: duplicate docket"):
        build_portal([DOCKETS[0], DOCKETS[0]], generated_on=GENERATED_ON)


def test_invalid_docket_reports_index():
    bad = dict(DOCKETS[2], source_url="https://example.com/agenda")
    with pytest.raises(ValueError, match=r"dockets\[1\]: source_url"):
        build_portal([DOCKETS[0], bad], generated_on=GENERATED_ON)


def test_empty_docket_is_skipped():
    empty = dict(DOCKETS[2], items=[])
    site = build_portal([empty, empty], generated_on=GENERATED_ON)
    assert _events(site[ICS_FILE]) == []


def test_write_portal(tmp_path, site):
    target = tmp_path / "out"
    written = write_portal(target, DOCKETS, DOSSIERS, generated_on=GENERATED_ON)
    assert [path.name for path in written] == sorted(site)
    for path in written:
        assert path.read_bytes() == site[path.name].encode("utf-8")
    assert b"\r\n" in (target / ICS_FILE).read_bytes()
