import copy
import re
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_teton_county_wy import (
    BODY_LABELS,
    build_teton_county_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"
COUNTY = "https://www.tetoncountywy.gov/AgendaCenter"
TOWN = "https://www.jacksonwy.gov/AgendaCenter"


def _snapshot():
    return {
        "generated_at": "2026-12-19T15:00:00Z",
        "site_url": "https://civic.example.org/teton",
        "meetings": [
            {
                "id": "bcc-2027-01-05",
                "body": "Board of County Commissioners",
                "title": "Regular Meeting",
                "start": "2027-01-05T09:00:00-07:00",
                "location": "Teton County Administration Building, 200 S Willow St",
                "source_url": f"{COUNTY}/BCC-2027-01-05",
                "documents": [{"label": "Agenda", "url": f"{COUNTY}/ViewFile/Agenda/_01052027-1"}],
            },
            {
                "id": "tc-2026-12-15",
                "body": "Town Council",
                "title": "Regular Meeting",
                "start": "2026-12-15T18:00:00-07:00",
                "source_url": f"{TOWN}/TC-2026-12-15",
                "documents": [
                    {"label": "Agenda", "url": f"{TOWN}/ViewFile/Agenda/_12152026-1"},
                    {"label": "Minutes", "url": f"{TOWN}/ViewFile/Minutes/_12152026-1"},
                ],
            },
            {
                "id": "jim-2027-01-12",
                "body": "JIM",
                "title": "Joint Information Meeting",
                "start": "2027-01-12T08:00:00-07:00",
                "status": "Cancelled",
                "source_url": f"{TOWN}/JIM-2027-01-12",
            },
            {
                "id": "pc-2026-12-08",
                "body": "planning-commission",
                "title": "Planning Commission",
                "start": "2026-12-08T18:00:00-07:00",
                "source_url": f"{COUNTY}/PC-2026-12-08",
            },
        ],
    }


def _ics_lines(text):
    return text.replace("\r\n ", "").split("\r\n")


def test_bundle_lists_expected_files():
    files = build_teton_county_portal(_snapshot())
    assert sorted(files) == sorted(
        [
            "index.html",
            "board-of-county-commissioners.html",
            "town-council.html",
            "joint-information-meeting.html",
            "planning-commission.html",
            "calendar.ics",
            "feed.xml",
        ]
    )


def test_output_is_deterministic_and_does_not_mutate_input():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    first = build_teton_county_portal(snapshot)
    second = build_teton_county_portal(copy.deepcopy(snapshot))
    assert first == second
    assert snapshot == original


def test_meeting_order_in_input_does_not_matter():
    snapshot = _snapshot()
    reordered = _snapshot()
    reordered["meetings"].reverse()
    assert build_teton_county_portal(snapshot) == build_teton_county_portal(reordered)


def test_index_splits_upcoming_and_past_meetings():
    index = build_teton_county_portal(_snapshot())["index.html"]
    upcoming, past = index.split("<h2>Past meetings</h2>")
    assert "bcc-2027-01-05" in upcoming and "jim-2027-01-12" in upcoming
    assert "tc-2026-12-15" in past and "pc-2026-12-08" in past
    assert upcoming.index("bcc-2027-01-05") < upcoming.index("jim-2027-01-12")
    # Past meetings are listed most recent first.
    assert past.index("tc-2026-12-15") < past.index("pc-2026-12-08")
    for label in BODY_LABELS.values():
        assert label.replace("&", "&amp;") in index
    assert '<a href="calendar.ics">' in index and '<a href="feed.xml">' in index


def test_pages_are_self_contained():
    for name, text in build_teton_county_portal(_snapshot()).items():
        if name.endswith(".html"):
            assert text.startswith("<!DOCTYPE html>")
            assert "<script" not in text
            assert "<link" not in text
            assert 'src="' not in text


def test_body_pages_only_list_their_own_meetings():
    files = build_teton_county_portal(_snapshot())
    bcc = files["board-of-county-commissioners.html"]
    assert "bcc-2027-01-05" in bcc and "tc-2026-12-15" not in bcc
    town = files["town-council.html"]
    assert "Minutes" in town and f"{TOWN}/ViewFile/Minutes/_12152026-1" in town
    assert "None." in files["planning-commission.html"]  # no upcoming PC meetings
    jim = files["joint-information-meeting.html"]
    assert 'class="cancelled"' in jim and "<td>Cancelled</td>" in jim


def test_html_escapes_record_text():
    snapshot = _snapshot()
    snapshot["meetings"][0]["title"] = "Budget <Workshop> & \"Hearing\""
    bcc = build_teton_county_portal(snapshot)["board-of-county-commissioners.html"]
    assert "Budget &lt;Workshop&gt; &amp; &quot;Hearing&quot;" in bcc
    assert "<Workshop>" not in bcc


def test_ics_events():
    ics = build_teton_county_portal(_snapshot())["calendar.ics"]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    for raw_line in ics.split("\r\n"):
        assert len(raw_line.encode("utf-8")) <= 75
    lines = _ics_lines(ics)
    assert lines.count("BEGIN:VEVENT") == 4
    # Times are converted to UTC: 09:00 MST is 16:00Z.
    assert "DTSTART:20270105T160000Z" in lines
    assert "DTSTAMP:20261219T150000Z" in lines
    assert "STATUS:CANCELLED" in lines
    assert lines.count("STATUS:CONFIRMED") == 3
    assert "SUMMARY:CANCELLED: Town & County Joint Information Meeting - Joint Information Meeting" in lines
    assert "LOCATION:Teton County Administration Building\\, 200 S Willow St" in lines
    assert f"URL:{COUNTY}/BCC-2027-01-05" in lines
    uids = [line for line in lines if line.startswith("UID:")]
    assert len(set(uids)) == 4


def test_atom_feed_is_valid_xml_newest_first():
    feed = build_teton_county_portal(_snapshot())["feed.xml"]
    root = ET.fromstring(feed.encode("utf-8"))
    assert root.tag == f"{ATOM}feed"
    assert root.find(f"{ATOM}updated").text == "2026-12-19T15:00:00Z"
    assert root.find(f"{ATOM}id").text == "https://civic.example.org/teton/feed.xml"
    entries = root.findall(f"{ATOM}entry")
    ids = [entry.find(f"{ATOM}id").text for entry in entries]
    assert ids == [
        "https://civic.example.org/teton/joint-information-meeting.html#meeting-jim-2027-01-12",
        "https://civic.example.org/teton/board-of-county-commissioners.html#meeting-bcc-2027-01-05",
        "https://civic.example.org/teton/town-council.html#meeting-tc-2026-12-15",
        "https://civic.example.org/teton/planning-commission.html#meeting-pc-2026-12-08",
    ]
    town = entries[2]
    assert town.find(f"{ATOM}link[@rel='alternate']").get("href") == f"{TOWN}/TC-2026-12-15"
    related = [link.get("title") for link in town.findall(f"{ATOM}link[@rel='related']")]
    assert related == ["Agenda", "Minutes"]
    assert town.find(f"{ATOM}category").get("term") == "town-council"


def test_empty_snapshot_renders_empty_portal():
    files = build_teton_county_portal({"generated_at": "2026-12-19T00:00:00+00:00"})
    assert "BEGIN:VEVENT" not in files["calendar.ics"]
    assert ET.fromstring(files["feed.xml"].encode("utf-8")).find(f"{ATOM}entry") is None
    assert "https://sunlight.example.org/teton-county-wy/feed.xml" in files["feed.xml"]
    assert files["index.html"].count("<p>None.</p>") == 2


def test_jim_and_planning_accept_either_official_domain():
    snapshot = _snapshot()
    snapshot["meetings"][2]["source_url"] = f"{COUNTY}/JIM-2027-01-12"
    snapshot["meetings"][3]["source_url"] = f"{TOWN}/PC-2026-12-08"
    build_teton_county_portal(snapshot)


@pytest.mark.parametrize(
    "path, value, message",
    [
        (("generated_at",), None, "generated_at"),
        (("generated_at",), "2026-12-19T15:00:00", "UTC offset"),
        (("generated_at",), "yesterday", "ISO 8601"),
        (("site_url",), "ftp://example.org/", "site_url"),
        (("meetings",), {"id": "x"}, "meetings: must be a list"),
        (("meetings", 0), "bcc", "must be a JSON object"),
        (("meetings", 0, "id"), "bad id!", "meetings[0].id"),
        (("meetings", 0, "body"), "Parks Board", "unsupported body"),
        (("meetings", 0, "title"), "  ", "meetings[0].title"),
        (("meetings", 0, "start"), "2027-01-05T09:00:00", "UTC offset"),
        (("meetings", 0, "status"), "tentative", "meetings[0].status"),
        (("meetings", 0, "location"), 5, "meetings[0].location"),
        (("meetings", 0, "documents"), "Agenda", "must be a list"),
        (("meetings", 0, "documents", 0, "label"), "", "documents[0].label"),
    ],
)
def test_rejects_malformed_snapshots(path, value, message):
    snapshot = _snapshot()
    target = snapshot
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match=re.escape(message)):
        build_teton_county_portal(snapshot)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.tetoncountywy.gov/AgendaCenter/x",  # not HTTPS
        "https://www.jacksonwy.gov/AgendaCenter/x",  # town domain for a county body
        "https://tetoncountywy.gov.example.com/x",  # lookalike domain
        "https://user@www.tetoncountywy.gov/x",  # embedded credentials
        "https://www.facebook.com/tetoncountywy",  # unofficial source
    ],
)
def test_rejects_unofficial_urls(url):
    for field in ("source_url", "document"):
        snapshot = _snapshot()
        if field == "source_url":
            snapshot["meetings"][0]["source_url"] = url
        else:
            snapshot["meetings"][0]["documents"][0]["url"] = url
        with pytest.raises(ValueError, match="official domain"):
            build_teton_county_portal(snapshot)


def test_rejects_duplicate_meeting_ids():
    snapshot = _snapshot()
    snapshot["meetings"].append(copy.deepcopy(snapshot["meetings"][0]))
    with pytest.raises(ValueError, match="duplicate meeting ID"):
        build_teton_county_portal(snapshot)


def test_rejects_non_mapping_snapshot():
    with pytest.raises(ValueError, match="snapshot"):
        build_teton_county_portal(["not", "a", "snapshot"])
