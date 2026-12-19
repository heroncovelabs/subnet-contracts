import copy
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.portal_east_hampton_ny import (
    ATOM_FILE,
    BODY_LABELS,
    CALENDAR_FILE,
    ICS_FILE,
    INDEX_FILE,
    MONTAUK_FILE,
    build_east_hampton_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"
AGENDA = "https://ehamptonny.gov/AgendaCenter/ViewFile/Agenda/"


def meeting(body="town-board", day="2026-12-03", **overrides):
    record = {
        "body": body,
        "date": day,
        "time": "18:30",
        "location": "Town Hall, 159 Pantigo Road",
        "url": f"{AGENDA}{body}-{day}",
        "items": [],
    }
    record.update(overrides)
    return record


def snapshot(**overrides):
    data = {
        "generated_on": "2026-12-10",
        "meetings": [
            meeting("town-board", "2026-12-03", items=[
                {"id": "2026-1401", "title": "Montauk Harbor dredging contract", "hamlet": "Montauk",
                 "url": "https://ehamptonny.gov/DocumentCenter/View/1401"},
                {"id": "2026-1402", "title": "Springs fire district budget", "hamlet": "Springs"},
            ]),
            meeting("planning-board", "2026-12-16", time="18:00", items=[
                {"id": "PB-31", "title": "Montauk Shores site plan", "hamlet": " montauk "},
            ]),
            meeting("zba", "2026-12-22", time=None),
            meeting("trustees", "2026-11-24"),
            meeting("arb", "2026-12-10", time="16:00", location=None),
        ],
    }
    data.update(overrides)
    return data


def portal(**overrides):
    return build_east_hampton_portal(snapshot(**overrides))


def test_bundle_file_names():
    assert sorted(portal()) == sorted([
        INDEX_FILE, CALENDAR_FILE, MONTAUK_FILE, ICS_FILE, ATOM_FILE,
        "town-board.html", "trustees.html", "planning-board.html", "zba.html", "arb.html",
    ])


def test_board_labels_cover_the_five_boards():
    assert list(BODY_LABELS.values()) == [
        "Town Board", "Town Trustees", "Planning Board",
        "Zoning Board of Appeals", "Architectural Review Board",
    ]


def test_index_counts_per_board():
    index = portal()[INDEX_FILE]
    assert '<tr><td><a href="town-board.html">Town Board</a></td><td>0</td><td>1</td><td>2</td></tr>' in index
    assert '<tr><td><a href="trustees.html">Town Trustees</a></td><td>0</td><td>1</td><td>0</td></tr>' in index
    assert '<tr><td><a href="planning-board.html">Planning Board</a></td><td>1</td><td>0</td><td>1</td></tr>' in index
    # A meeting on generated_on counts as upcoming.
    assert '<a href="arb.html">Architectural Review Board</a></td><td>1</td><td>0</td>' in index
    assert "<tfoot><tr><th>Total</th><th>3</th><th>2</th><th>3</th></tr></tfoot>" in index
    assert f'<a href="{MONTAUK_FILE}">Montauk agenda items</a>: 2' in index


def test_index_next_meetings_are_upcoming_only():
    index = portal()[INDEX_FILE]
    upcoming = index.split("<h2>Next meetings</h2>")[1].split("<h2>")[0]
    assert re.findall(r"<tr><td>(\d{4}-\d{2}-\d{2})</td>", upcoming) == ["2026-12-10", "2026-12-16", "2026-12-22"]


def test_calendar_orders_upcoming_and_past():
    calendar = portal()[CALENDAR_FILE]
    upcoming, past = calendar.split("<h2>Past meetings (2)</h2>")
    assert "<h2>Upcoming meetings (3)</h2>" in upcoming
    assert re.findall(r"<tr><td>(\d{4}-\d{2}-\d{2})</td>", past) == ["2026-12-03", "2026-11-24"]
    assert "<td>TBA</td>" in upcoming  # ZBA meeting without a time
    assert f'href="{AGENDA}zba-2026-12-22"' in upcoming


def test_board_page_lists_agenda_items_with_official_links():
    page = portal()["town-board.html"]
    assert "<title>East Hampton Town Board</title>" in page
    assert "<code>2026-1401</code>" in page
    assert 'href="https://ehamptonny.gov/DocumentCenter/View/1401"' in page
    # Items without a URL link to their meeting's agenda.
    assert f'<a href="{AGENDA}town-board-2026-12-03">Springs fire district budget</a> (Springs)' in page
    assert "planning-board-2026" not in page


def test_board_without_meetings_says_none():
    page = portal(meetings=[meeting("zba")])["arb.html"]
    assert page.count("<p>None.</p>") == 2


def test_montauk_page_matches_hamlet_case_insensitively():
    page = portal()[MONTAUK_FILE]
    assert "Montauk Harbor dredging contract" in page
    assert "Montauk Shores site plan" in page
    assert "Springs fire district budget" not in page
    assert page.index("PB-31") < page.index("2026-1401")  # newest first


def test_montauk_page_empty():
    assert "<p>None.</p>" in portal(meetings=[meeting()])[MONTAUK_FILE]


def test_ics_events_timed_and_all_day():
    ics = portal()[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert ics.count("BEGIN:VEVENT") == 5
    assert "BEGIN:VTIMEZONE\r\nTZID:America/New_York" in ics
    assert "DTSTART;TZID=America/New_York:20261203T183000" in ics
    assert "DTSTART;VALUE=DATE:20261222\r\nDTEND;VALUE=DATE:20261223" in ics
    assert "DTSTAMP:20261210T000000Z" in ics
    unfolded = ics.replace("\r\n ", "")
    assert "LOCATION:Town Hall\\, 159 Pantigo Road" in unfolded
    assert "DESCRIPTION:2026-1401: Montauk Harbor dredging contract\\n2026-1402: Springs fire district budget" in unfolded
    assert "SUMMARY:East Hampton Zoning Board of Appeals" in unfolded
    uids = re.findall(r"UID:(\S+)", unfolded)
    assert len(uids) == len(set(uids)) == 5
    assert "UID:town-board-2026-12-03-1830@east-hampton.sunlight" in unfolded


def test_ics_omits_empty_location_and_description():
    ics = portal(meetings=[meeting(location=None)])[ICS_FILE]
    assert "LOCATION:" not in ics
    assert "DESCRIPTION:" not in ics


def test_atom_feed_is_valid_and_newest_first():
    root = ET.fromstring(portal()[ATOM_FILE])
    assert root.tag == f"{ATOM}feed"
    assert root.findtext(f"{ATOM}updated") == "2026-12-10T00:00:00Z"
    assert root.findtext(f"{ATOM}id") == "https://sunlight.example.org/east-hampton/feed.atom"
    assert root.find(f"{ATOM}author/{ATOM}name").text == "Sunlight"
    entries = root.findall(f"{ATOM}entry")
    assert [e.find(f"{ATOM}category").get("term") for e in entries] == [
        "zba", "planning-board", "arb", "town-board", "trustees",
    ]
    town = entries[3]
    assert town.findtext(f"{ATOM}title") == "Town Board meeting 2026-12-03"
    assert town.findtext(f"{ATOM}id") == "urn:sunlight:east-hampton-ny:town-board-2026-12-03-1830"
    assert town.find(f"{ATOM}link").get("href") == f"{AGENDA}town-board-2026-12-03"
    assert town.findtext(f"{ATOM}updated") == "2026-12-03T00:00:00Z"
    assert town.findtext(f"{ATOM}summary").startswith("2 agenda item(s): Montauk Harbor")


def test_site_url_is_normalized():
    atom = portal(site_url="  https://civic.example.net/eh  ")[ATOM_FILE]
    assert '<link rel="self" href="https://civic.example.net/eh/feed.atom"/>' in atom


def test_html_and_xml_are_escaped():
    files = portal(meetings=[meeting(items=[{"id": "1", "title": "Fees <script>x</script> & permits"}])])
    page = files["town-board.html"]
    assert "<script>" not in page
    assert "Fees &lt;script&gt;x&lt;/script&gt; &amp; permits" in page
    root = ET.fromstring(files[ATOM_FILE])
    assert "Fees <script>x</script> & permits" in root.find(f"{ATOM}entry/{ATOM}summary").text


def test_empty_snapshot():
    files = build_east_hampton_portal({"generated_on": date(2026, 12, 10)})
    assert "<p>None.</p>" in files[CALENDAR_FILE]
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert ET.fromstring(files[ATOM_FILE]).findall(f"{ATOM}entry") == []
    assert "<tfoot><tr><th>Total</th><th>0</th><th>0</th><th>0</th></tr></tfoot>" in files[INDEX_FILE]


def test_output_is_deterministic_and_order_independent():
    data = snapshot()
    first = build_east_hampton_portal(data)
    shuffled = copy.deepcopy(data)
    shuffled["meetings"].reverse()
    assert build_east_hampton_portal(shuffled) == first
    assert build_east_hampton_portal(copy.deepcopy(data)) == first
    assert data == snapshot()  # input is not mutated


def test_generated_on_accepts_date_and_drives_footer():
    files = portal(generated_on=date(2027, 1, 5))
    assert "Generated 2027-01-05" in files[INDEX_FILE]
    assert "<h2>Upcoming meetings (0)</h2>" in files[CALENDAR_FILE]


def test_body_names_are_case_insensitive():
    files = portal(meetings=[meeting(" ZBA ")])
    assert "<h2>Past meetings (1)</h2>" in files["zba.html"]


def test_same_board_and_day_at_different_times_are_distinct():
    files = portal(meetings=[meeting(time="10:00"), meeting(time="18:30")])
    assert files[ICS_FILE].count("BEGIN:VEVENT") == 2


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"generated_on": None}, "generated_on"),
        ({"generated_on": "12/10/2026"}, "generated_on"),
        ({"generated_on": datetime(2026, 12, 10)}, "generated_on"),
        ({"site_url": "ftp://example.org/"}, "site_url"),
        ({"site_url": None}, "site_url"),
        ({"meetings": "town-board"}, "meetings: must be a list"),
        ({"meetings": ["town-board"]}, r"meetings\[0\]: must be an object"),
        ({"meetings": [meeting("village-board")]}, r"meetings\[0\].body: unsupported body"),
        ({"meetings": [meeting(day="2026-02-30")]}, r"meetings\[0\].date"),
        ({"meetings": [meeting(time="6:30pm")]}, r"meetings\[0\].time"),
        ({"meetings": [meeting(url=None)]}, r"meetings\[0\].url"),
        ({"meetings": [meeting(), meeting()]}, r"meetings\[1\]: duplicate meeting"),
        ({"meetings": [meeting(items=[{"id": "1"}])]}, r"items\[0\].title"),
        ({"meetings": [meeting(items=[{"id": "1", "title": "a"}, {"id": "1", "title": "b"}])]},
         r"items\[1\]: duplicate item id"),
        ({"meetings": [meeting(items={"id": "1"})]}, r"items: must be a list"),
    ],
)
def test_rejects_malformed_snapshots(bad, message):
    with pytest.raises(ValueError, match=message):
        portal(**bad)


@pytest.mark.parametrize(
    "url",
    [
        "http://ehamptonny.gov/AgendaCenter/1",
        "https://ehamptonny.gov.example.com/1",
        "https://notehamptonny.gov/1",
        "https://www.easthamptonstar.com/1",
    ],
)
def test_rejects_unofficial_record_urls(url):
    with pytest.raises(ValueError, match="official"):
        portal(meetings=[meeting(url=url)])
    with pytest.raises(ValueError, match="official"):
        portal(meetings=[meeting(items=[{"id": "1", "title": "x", "url": url}])])


def test_accepts_official_subdomain():
    url = "https://www.ehamptonny.gov/AgendaCenter/1"
    assert url in portal(meetings=[meeting(url=url)])[CALENDAR_FILE]


def test_rejects_non_mapping_snapshot():
    with pytest.raises(ValueError, match="snapshot"):
        build_east_hampton_portal(["not", "a", "snapshot"])
