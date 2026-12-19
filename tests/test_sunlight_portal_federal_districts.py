import copy
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

import pytest

from subnet_contracts.sunlight.portal_federal_districts import (
    OUTPUT_FILES,
    PILOT_DISTRICTS,
    build_federal_districts_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"


def _snapshot():
    return {
        "generated_at": "2026-12-19T12:00:00Z",
        "site_url": "https://portal.example.org/federal",
        "freshness": {
            "congress": "2026-12-19T06:00:00Z",
            "federal_register": "2026-12-17T12:00:00Z",
            "usaspending": None,
        },
        "hearings": [
            {
                "id": "hhrg-119-ii00-20270112",
                "districts": ["ny-01", "NY-18"],
                "committee": "House Committee on Natural Resources",
                "title": "Coastal Resilience, Erosion & Fisheries",
                "start": "2027-01-12T15:00:00Z",
                "end": "2027-01-12T17:00:00Z",
                "location": "1324 Longworth House Office Building",
                "source_url": "https://www.congress.gov/event/119th-congress/house-event/118000",
                "party": "ignored",
            },
            {
                "id": "shrg-119-en-20270105",
                "districts": ["WY-AL"],
                "committee": "Senate Energy and Natural Resources",
                "title": "Federal Lands Grazing Permits",
                "start": "2027-01-05T14:00:00-05:00",
                "source_url": "https://www.energy.senate.gov/hearings/2027/1/grazing",
            },
        ],
        "rules": [
            {
                "document_number": "2026-24001",
                "districts": ["SC-01", "NY-01"],
                "agency": "National Oceanic and Atmospheric Administration",
                "title": "Atlantic Shark Fisheries; Amendment 16",
                "published_on": "2026-11-20",
                "comment_end": "2026-12-29",
                "source_url": "https://www.federalregister.gov/documents/2026/11/20/2026-24001/atlantic",
            },
            {
                "document_number": "2026-21000",
                "districts": ["NY-12"],
                "agency": "Federal Aviation Administration",
                "title": "Helicopter Routes Over Manhattan",
                "published_on": "2026-10-01",
                "comment_end": "2026-11-30",
                "source_url": "https://www.federalregister.gov/d/2026-21000",
            },
        ],
        "awards": [
            {
                "award_id": "CONT_AWD_W912DS27C0001",
                "districts": ["NY-12"],
                "recipient": "Harbor Works <LLC>",
                "agency": "Department of the Army",
                "amount": 1234567.5,
                "action_date": "2026-12-01",
                "description": "East River seawall repair",
                "source_url": "https://www.usaspending.gov/award/CONT_AWD_W912DS27C0001",
            },
            {
                "award_id": "ASST_NON_WY0042",
                "districts": ["WY-AL"],
                "recipient": "Teton County",
                "agency": "Department of Transportation",
                "amount": -5000,
                "action_date": "2026-12-10",
                "source_url": "https://www.usaspending.gov/award/ASST_NON_WY0042",
            },
        ],
    }


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.hrefs = []
        self.srcs = []
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if "href" in attrs:
            self.hrefs.append(attrs["href"])
        if "src" in attrs:
            self.srcs.append(attrs["src"])
        if tag == "script":
            self.scripts += 1


def _parse(page):
    collector = _Collector()
    collector.feed(page)
    return collector


def _section(page, district):
    start = page.index(f'<section id="district-{district.lower()}"')
    return page[start : page.index("</section>", start)]


def _unfold(ics):
    return ics.replace("\r\n ", "")


# ---------------------------------------------------------------- happy paths


def test_returns_all_output_files_as_text():
    files = build_federal_districts_portal(_snapshot())
    assert tuple(files) == OUTPUT_FILES
    assert all(isinstance(content, str) and content for content in files.values())


def test_output_is_deterministic_and_does_not_mutate_input():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    first = build_federal_districts_portal(snapshot)
    assert build_federal_districts_portal(snapshot) == first
    assert snapshot == original


def test_html_has_a_section_for_every_pilot_district_in_locked_order():
    page = build_federal_districts_portal(_snapshot())["index.html"]
    positions = [page.index(f'<section id="district-{d.lower()}"') for d in PILOT_DISTRICTS]
    assert positions == sorted(positions)
    assert PILOT_DISTRICTS == ("NY-18", "NY-01", "NY-12", "SC-01", "WY-AL")


def test_items_appear_under_each_of_their_districts_only():
    page = build_federal_districts_portal(_snapshot())["index.html"]
    assert "Coastal Resilience" in _section(page, "NY-18")
    assert "Coastal Resilience" in _section(page, "NY-01")
    assert "Coastal Resilience" not in _section(page, "NY-12")
    assert "Atlantic Shark" in _section(page, "SC-01")
    assert "Helicopter Routes" in _section(page, "NY-12")
    assert "Grazing Permits" in _section(page, "WY-AL")
    assert "Teton County" in _section(page, "WY-AL")


def test_html_is_self_contained_with_unique_ids_and_official_links():
    files = build_federal_districts_portal(_snapshot())
    parsed = _parse(files["index.html"])
    assert parsed.scripts == 0
    assert parsed.srcs == []
    assert len(parsed.ids) == len(set(parsed.ids))
    external = {href for href in parsed.hrefs if href.startswith("http")}
    for item in [*_snapshot()["hearings"], *_snapshot()["rules"], *_snapshot()["awards"]]:
        assert item["source_url"] in external
    assert "feed.atom" in parsed.hrefs and "calendar.ics" in parsed.hrefs


def test_html_escapes_text_and_ignores_unknown_keys():
    page = build_federal_districts_portal(_snapshot())["index.html"]
    assert "Harbor Works &lt;LLC&gt;" in page
    assert "<LLC>" not in page
    assert "Erosion &amp; Fisheries" in page
    assert "ignored" not in page


def test_freshness_banners_report_fresh_stale_and_missing_sources():
    page = build_federal_districts_portal(_snapshot())["index.html"]
    banners = re.findall(r'<div class="banner banner-(\w+)" role="status" data-source="(\w+)">', page)
    assert banners == [("fresh", "congress"), ("stale", "federal_register"), ("missing", "usaspending")]
    assert "(6 hours ago)" in page
    assert "(2 days ago). Stale: older than the 24 hours freshness target." in page
    assert "No successful fetch from usaspending.gov is recorded" in page


def test_freshness_boundary_is_inclusive_of_max_age():
    snapshot = _snapshot()
    snapshot["freshness"] = {"congress": "2026-12-18T12:00:00Z", "usaspending": "2026-12-12T11:59:00Z"}
    page = build_federal_districts_portal(snapshot)["index.html"]
    assert 'banner-fresh" role="status" data-source="congress"' in page
    assert 'banner-stale" role="status" data-source="usaspending"' in page
    assert 'banner-missing" role="status" data-source="federal_register"' in page


def test_ruleclock_windows_show_days_left_and_closed_status():
    page = build_federal_districts_portal(_snapshot())["index.html"]
    assert "Comment window open: 10 days left (closes 2026-12-29)." in page
    assert "Comment window closed 2026-11-30." in page
    assert 'data-status="open"' in page and 'data-status="closed"' in page


@pytest.mark.parametrize(
    "start, end, expected",
    [
        (None, "2026-12-19", "Comment window closes today (2026-12-19)."),
        (None, "2026-12-20", "Comment window open: 1 day left (closes 2026-12-20)."),
        ("2027-01-02", "2027-02-01", "Comment window opens 2027-01-02 and closes 2027-02-01."),
    ],
)
def test_ruleclock_edge_states(start, end, expected):
    snapshot = _snapshot()
    rule = snapshot["rules"][0]
    rule["comment_end"] = end
    if start:
        rule["comment_start"] = start
    assert expected in build_federal_districts_portal(snapshot)["index.html"]


def test_awards_format_amounts_and_sort_newest_first():
    page = build_federal_districts_portal(_snapshot())["index.html"]
    assert "Harbor Works &lt;LLC&gt;: $1,234,567.50" in page
    assert "Teton County: -$5,000.00" in page
    snapshot = _snapshot()
    for award in snapshot["awards"]:
        award["districts"] = ["NY-12"]
    section = _section(build_federal_districts_portal(snapshot)["index.html"], "NY-12")
    assert section.index("Teton County") < section.index("Harbor Works")


def test_empty_streams_render_placeholders():
    snapshot = {"generated_at": "2026-12-19T12:00:00Z"}
    files = build_federal_districts_portal(snapshot)
    assert files["index.html"].count("None in this snapshot.") == 3 * len(PILOT_DISTRICTS)
    assert files["index.html"].count('class="banner banner-missing"') == 3
    assert "BEGIN:VEVENT" not in files["calendar.ics"]
    root = ET.fromstring(files["feed.atom"])
    assert root.findall(f"{ATOM}entry") == []
    assert root.find(f"{ATOM}link[@rel='self']").get("href") == (
        "https://sunlight.example.org/federal-districts/feed.atom"
    )


# ---------------------------------------------------------------- calendar


def test_ics_has_hearings_and_open_comment_deadlines_only():
    ics = build_federal_districts_portal(_snapshot())["calendar.ics"]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    text = _unfold(ics)
    uids = re.findall(r"^UID:(.+)\r$", text, flags=re.M)
    assert uids == [
        "hearing-shrg-119-en-20270105@portal.example.org",
        "hearing-hhrg-119-ii00-20270112@portal.example.org",
        "comment-deadline-2026-24001@portal.example.org",
    ]
    assert "DTSTART:20270105T190000Z" in text
    assert "DTSTART:20270112T150000Z\r\nDTEND:20270112T170000Z" in text
    assert "DTSTART;VALUE=DATE:20261229\r\nDTEND;VALUE=DATE:20261230" in text
    assert "SUMMARY:Coastal Resilience\\, Erosion & Fisheries" in text
    assert "SUMMARY:Comments due: Atlantic Shark Fisheries\\; Amendment 16" in text
    assert "DTSTAMP:20261219T120000Z" in text
    assert "URL:https://www.congress.gov/event/119th-congress/house-event/118000" in text
    assert "Helicopter" not in text


# ---------------------------------------------------------------- atom


def test_atom_feed_lists_every_item_newest_first_with_source_links():
    root = ET.fromstring(build_federal_districts_portal(_snapshot())["feed.atom"])
    assert root.find(f"{ATOM}updated").text == "2026-12-19T12:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    assert [e.find(f"{ATOM}id").text for e in entries] == [
        "https://portal.example.org/federal/hearing/hhrg-119-ii00-20270112",
        "https://portal.example.org/federal/hearing/shrg-119-en-20270105",
        "https://portal.example.org/federal/award/ASST_NON_WY0042",
        "https://portal.example.org/federal/award/CONT_AWD_W912DS27C0001",
        "https://portal.example.org/federal/rule/2026-24001",
        "https://portal.example.org/federal/rule/2026-21000",
    ]
    first = entries[0]
    assert first.find(f"{ATOM}link[@rel='alternate']").get("href") == (
        "https://portal.example.org/federal/index.html#ny-18-hearing-hhrg-119-ii00-20270112"
    )
    assert first.find(f"{ATOM}link[@rel='related']").get("href").startswith("https://www.congress.gov/")
    assert [c.get("term") for c in first.findall(f"{ATOM}category")] == ["hearing", "NY-18", "NY-01"]
    award = entries[3]
    assert award.find(f"{ATOM}title").text == "Award: Harbor Works <LLC> $1,234,567.50"


def test_atom_alternate_links_resolve_to_html_anchors():
    files = build_federal_districts_portal(_snapshot())
    ids = set(_parse(files["index.html"]).ids)
    root = ET.fromstring(files["feed.atom"])
    for entry in root.findall(f"{ATOM}entry"):
        href = entry.find(f"{ATOM}link[@rel='alternate']").get("href")
        assert href.split("#", 1)[1] in ids


# ---------------------------------------------------------------- validation


def _with(mutate):
    snapshot = _snapshot()
    mutate(snapshot)
    return snapshot


@pytest.mark.parametrize(
    "mutate, error, match",
    [
        (lambda s: s["hearings"][0].update(districts=["CA-12"]), ValueError, "not a pilot district"),
        (lambda s: s["hearings"][0].update(districts=[]), ValueError, "at least one pilot district"),
        (lambda s: s["rules"][0].update(districts=[18]), TypeError, "must be a string"),
        (lambda s: s["hearings"][0].update(source_url="https://example.com/x"), ValueError, "congress.gov"),
        (lambda s: s["hearings"][0].update(source_url="http://www.congress.gov/x"), ValueError, "https"),
        (lambda s: s["hearings"][0].update(source_url="https://evilcongress.gov/x"), ValueError, "congress.gov"),
        (lambda s: s["rules"][0].update(source_url="https://www.usaspending.gov/x"), ValueError, "federalregister"),
        (lambda s: s["awards"][0].update(source_url="javascript:alert(1)"), ValueError, "http"),
        (lambda s: s["hearings"][1].update(id=s["hearings"][0]["id"]), ValueError, "duplicate"),
        (lambda s: s["hearings"][0].update(id="bad id"), ValueError, "identifier"),
        (lambda s: s["hearings"][0].update(start="2027-01-12T15:00:00"), ValueError, "UTC offset"),
        (lambda s: s["hearings"][0].update(end="2027-01-12T14:00:00Z"), ValueError, "precede"),
        (lambda s: s["hearings"][0].update(title="   "), ValueError, "must not be empty"),
        (lambda s: s["rules"][0].update(comment_end="2026-11-01"), ValueError, "precede"),
        (lambda s: s["rules"][0].update(published_on="20/11/2026"), ValueError, "YYYY-MM-DD"),
        (lambda s: s["awards"][0].update(amount=True), TypeError, "number"),
        (lambda s: s["awards"][0].update(amount=float("nan")), ValueError, "finite"),
        (lambda s: s["awards"][0].update(amount="100"), TypeError, "number"),
        (lambda s: s.update(awards={"a": 1}), TypeError, "list"),
        (lambda s: s.update(hearings=["x"]), TypeError, "mapping"),
        (lambda s: s.update(generated_at=None), TypeError, "ISO 8601"),
        (lambda s: s.update(site_url="ftp://example.org/"), ValueError, "http"),
        (lambda s: s["freshness"].update(congress="2026-12-20T00:00:00Z"), ValueError, "after generated_at"),
        (lambda s: s["freshness"].update(fec="2026-12-19T00:00:00Z"), ValueError, "unknown source"),
        (lambda s: s.update(freshness=["congress"]), TypeError, "mapping"),
    ],
)
def test_invalid_snapshots_are_rejected(mutate, error, match):
    with pytest.raises(error, match=match):
        build_federal_districts_portal(_with(mutate))


def test_snapshot_must_be_a_mapping():
    with pytest.raises(TypeError, match="snapshot"):
        build_federal_districts_portal([])
