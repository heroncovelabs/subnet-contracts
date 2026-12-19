import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_florida_state import (
    DEFAULT_TITLE,
    OUTPUT_FILES,
    build_florida_state_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"


def _snapshot():
    return {
        "base_url": "https://sunlight.example.org/fl",
        "generated_at": "2027-02-01T12:00:00-05:00",
        "committee_meetings": [
            {
                "id": "sen-ap-0203",
                "chamber": "senate",
                "committee": "Appropriations",
                "start": "2027-02-03T13:30:00-05:00",
                "end": "2027-02-03T15:30:00-05:00",
                "location": "412 Knott Building",
                "bill_ids": ["sb-12"],
                "source_url": "https://www.flsenate.gov/Committees/Show/AP",
            },
            {
                "id": "house-ed-0202",
                "chamber": "house",
                "committee": "Education & Employment",
                "start": "2027-02-02T09:00:00-05:00",
                "source_url": "https://www.myfloridahouse.gov/Sections/Committees/committees.aspx",
            },
        ],
        "bills": [
            {
                "id": "sb-12",
                "number": "SB 12",
                "title": "Public Records",
                "chamber": "senate",
                "source_url": "https://www.flsenate.gov/Session/Bill/2027/12",
                "actions": [
                    {"date": "2027-01-20", "action": "Referred to Appropriations"},
                    {"date": "2027-01-10", "action": "Filed"},
                    {"date": "2027-01-20", "action": "Introduced"},
                ],
            },
            {
                "id": "hb-7",
                "number": "HB 7",
                "title": "Water Quality",
                "chamber": "house",
                "source_url": "https://www.myfloridahouse.gov/Sections/Bills/billsdetail.aspx?BillId=7",
            },
        ],
        "votes": [
            {
                "id": "sb-12-ap",
                "bill_id": "sb-12",
                "chamber": "senate",
                "date": "2027-01-25",
                "motion": "Favorable",
                "yeas": 15,
                "nays": 3,
                "not_voting": 2,
                "result": "Passed",
                "source_url": "https://www.flsenate.gov/Session/Bill/2027/12/?Tab=VoteHistory",
            },
            {
                "id": "procedural-1",
                "chamber": "house",
                "date": "2027-01-28",
                "motion": "Adopt rules of procedure",
                "yeas": 110,
                "nays": 0,
                "result": "Adopted",
                "source_url": "https://www.myfloridahouse.gov/Sections/Journals/journals.aspx",
            },
        ],
        "rules": [
            {
                "id": "62-330-010",
                "rule_number": "62-330.010",
                "agency": "Department of Environmental Protection",
                "title": "Environmental Resource Permits",
                "notice_date": "2027-01-15",
                "comment_deadline": "2027-02-05",
                "source_url": "https://www.flrules.org/gateway/ruleNo.asp?id=62-330.010",
            },
            {
                "id": "64b-1-001",
                "rule_number": "64B-1.001",
                "agency": "Department of Health",
                "title": "Board Procedures",
                "notice_date": "2027-01-02",
                "comment_deadline": "2027-01-23",
                "source_url": "https://www.flrules.org/gateway/ruleNo.asp?id=64B-1.001",
            },
        ],
    }


@pytest.fixture
def portal():
    return build_florida_state_portal(_snapshot())


def _unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")


# --------------------------------------------------------------------------
# Happy paths


def test_returns_all_output_files_as_text(portal):
    assert tuple(portal) == OUTPUT_FILES == ("index.html", "calendar.ics", "feed.atom")
    assert all(isinstance(text, str) and text for text in portal.values())


def test_output_is_deterministic():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    assert build_florida_state_portal(snapshot) == build_florida_state_portal(snapshot)
    assert snapshot == original


def test_html_lists_every_section_with_official_citations(portal):
    page = portal["index.html"]
    assert page.startswith("<!DOCTYPE html>")
    assert f"<title>{DEFAULT_TITLE.replace('&', '&amp;')}</title>" in page
    for heading in ("Committee schedules", "Bill status timelines", "Recorded votes", "Rule comment deadlines"):
        assert heading in page
    for url in (
        "https://www.flsenate.gov/Committees/Show/AP",
        "https://www.flsenate.gov/Session/Bill/2027/12",
        "https://www.myfloridahouse.gov/Sections/Journals/journals.aspx",
        "https://www.flrules.org/gateway/ruleNo.asp?id=62-330.010",
    ):
        assert f'href="{url.replace("&", "&amp;")}"' in page
    assert "<script" not in page
    assert "Content-Security-Policy" in page


def test_html_escapes_text(portal):
    page = portal["index.html"]
    assert "Education &amp; Employment" in page
    assert "Education & Employment" not in page


def test_meetings_are_chronological_and_link_agenda_bills(portal):
    page = portal["index.html"]
    assert page.index('id="meeting-house-ed-0202"') < page.index('id="meeting-sen-ap-0203"')
    assert '<a href="#bill-sb-12">SB 12</a>' in page
    assert "2027-02-03 13:30 (UTC-05:00)" in page


def test_bill_timeline_is_sorted_by_date_keeping_same_day_order(portal):
    page = portal["index.html"]
    filed = page.index("Filed")
    referred = page.index('id="bill-sb-12-action-2"')
    introduced = page.index('id="bill-sb-12-action-3"')
    assert filed < referred < introduced
    assert "Referred to Appropriations" in page[referred:introduced]
    assert "Latest recorded action (" in page
    assert '2027-01-20</time>): Introduced' in page


def test_bill_without_actions_says_so(portal):
    page = portal["index.html"]
    section = page[page.index('id="bill-hb-7"'):]
    assert "No actions recorded in this snapshot." in section


def test_action_source_defaults_to_bill_page_and_can_be_overridden():
    snapshot = _snapshot()
    snapshot["bills"][0]["actions"][1]["source_url"] = "https://www.flsenate.gov/Session/Bill/2027/12/BillText"
    page = build_florida_state_portal(snapshot)["index.html"]
    assert 'href="https://www.flsenate.gov/Session/Bill/2027/12/BillText"' in page
    assert page.count('href="https://www.flsenate.gov/Session/Bill/2027/12"') == 3


def test_votes_show_tallies_newest_first(portal):
    page = portal["index.html"]
    assert page.index('id="vote-procedural-1"') < page.index('id="vote-sb-12-ap"')
    row = page[page.index('id="vote-sb-12-ap"'):]
    row = row[: row.index("</tr>")]
    assert '<td class="num">15</td><td class="num">3</td><td class="num">2</td><td>Passed</td>' in row
    house_row = page[page.index('id="vote-procedural-1"'):]
    assert '<td class="num">110</td><td class="num">0</td><td class="num">&ndash;</td>' in house_row


def test_rule_comment_status_relative_to_snapshot_date(portal):
    page = portal["index.html"]
    open_row = page[page.index('id="rule-62-330-010"'):]
    closed_row = page[page.index('id="rule-64b-1-001"'):]
    assert "<td>Open</td>" in open_row[: open_row.index("</tr>")]
    assert "<td>Closed</td>" in closed_row[: closed_row.index("</tr>")]
    assert page.index('id="rule-64b-1-001"') < page.index('id="rule-62-330-010"')
    assert "status as of 2027-02-01" in page


def test_deadline_on_snapshot_day_is_open():
    snapshot = _snapshot()
    snapshot["rules"][0]["comment_deadline"] = "2027-02-01"
    page = build_florida_state_portal(snapshot)["index.html"]
    row = page[page.index('id="rule-62-330-010"'):]
    assert "<td>Open</td>" in row[: row.index("</tr>")]


def test_ics_has_meetings_and_all_day_deadlines(portal):
    ics = portal["calendar.ics"]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    lines = _unfold(ics)
    assert lines.count("BEGIN:VEVENT") == 4
    assert "UID:meeting-sen-ap-0203@sunlight.example.org" in lines
    assert "DTSTART:20270203T183000Z" in lines
    assert "DTEND:20270203T203000Z" in lines
    assert "SUMMARY:Senate Appropriations" in lines
    assert "DESCRIPTION:Bills on agenda: SB 12" in lines
    assert "DTSTART;VALUE=DATE:20270205" in lines
    assert "DTEND;VALUE=DATE:20270206" in lines
    assert "SUMMARY:Comment deadline: Rule 62-330.010 (Department of Environmental Protection)" in lines
    assert "DTSTAMP:20270201T170000Z" in lines
    assert "URL:https://www.flrules.org/gateway/ruleNo.asp?id=62-330.010" in lines


def test_ics_lines_are_folded_to_75_octets():
    snapshot = _snapshot()
    snapshot["rules"][0]["title"] = "Ünïcödé " * 30
    ics = build_florida_state_portal(snapshot)["calendar.ics"]
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert "DESCRIPTION:" + ("Ünïcödé " * 30).strip() in _unfold(ics)


def test_ics_escapes_text():
    snapshot = _snapshot()
    snapshot["committee_meetings"][0]["location"] = "Room 1; Building A, Tallahassee"
    lines = _unfold(build_florida_state_portal(snapshot)["calendar.ics"])
    assert "LOCATION:Room 1\\; Building A\\, Tallahassee" in lines


def test_atom_is_well_formed_and_newest_first(portal):
    root = ET.fromstring(portal["feed.atom"])
    assert root.tag == f"{ATOM}feed"
    assert root.find(f"{ATOM}updated").text == "2027-02-01T17:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    assert len(entries) == 2 + 3 + 2 + 2
    updated = [entry.find(f"{ATOM}updated").text for entry in entries]
    assert updated == sorted(updated, reverse=True)
    categories = {entry.find(f"{ATOM}category").get("term") for entry in entries}
    assert categories == {"committee-meeting", "bill-action", "recorded-vote", "rule-notice"}
    for entry in entries:
        via = [link for link in entry.findall(f"{ATOM}link") if link.get("rel") == "via"]
        assert len(via) == 1
        assert via[0].get("href").startswith("https://www.")
        assert entry.find(f"{ATOM}id").text.startswith("https://sunlight.example.org/fl/index.html#")


def test_atom_vote_entry_reports_tally(portal):
    root = ET.fromstring(portal["feed.atom"])
    entry = next(e for e in root.findall(f"{ATOM}entry") if e.find(f"{ATOM}id").text.endswith("#vote-sb-12-ap"))
    assert entry.find(f"{ATOM}title").text == "Senate vote: SB 12 Favorable"
    assert entry.find(f"{ATOM}summary").text.startswith("Yeas 15, Nays 3. Result: Passed.")


def test_empty_snapshot_renders_placeholders():
    files = build_florida_state_portal(
        {"base_url": "https://example.org/", "generated_at": "2027-01-01T00:00:00Z", "title": "FL"}
    )
    page = files["index.html"]
    for text in (
        "No committee meetings in this snapshot.",
        "No bills in this snapshot.",
        "No recorded votes in this snapshot.",
        "No rule comment deadlines in this snapshot.",
    ):
        assert text in page
    assert "<title>FL</title>" in page
    assert "BEGIN:VEVENT" not in files["calendar.ics"]
    assert ET.fromstring(files["feed.atom"]).findall(f"{ATOM}entry") == []


def test_unknown_keys_never_reach_output():
    snapshot = _snapshot()
    snapshot["votes"][0]["party_breakdown"] = "SECRET-LABEL"
    snapshot["bills"][0]["sponsor"] = "SECRET-LABEL"
    files = build_florida_state_portal(snapshot)
    assert all("SECRET-LABEL" not in text for text in files.values())


def test_control_characters_are_removed():
    snapshot = _snapshot()
    snapshot["bills"][0]["title"] = "Public\x00 Records\n\tAct"
    files = build_florida_state_portal(snapshot)
    assert "SB 12: Public Records Act" in files["index.html"]
    ET.fromstring(files["feed.atom"])


# --------------------------------------------------------------------------
# Validation


def _with(path, value):
    snapshot = _snapshot()
    target = snapshot
    for key in path[:-1]:
        target = target[key]
    if value is _DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return snapshot


_DELETE = object()


@pytest.mark.parametrize(
    "path, value, error",
    [
        (("base_url",), "ftp://example.org/", ValueError),
        (("generated_at",), "2027-02-01T12:00:00", ValueError),
        (("generated_at",), "yesterday", ValueError),
        (("title",), "   ", ValueError),
        (("bills",), "not-a-list", TypeError),
        (("bills", 0, "id"), "SB 12", ValueError),
        (("bills", 1, "id"), "sb-12", ValueError),
        (("bills", 0, "chamber"), "senate-floor", ValueError),
        (("bills", 0, "source_url"), "http://www.flsenate.gov/Session/Bill/2027/12", ValueError),
        (("bills", 0, "source_url"), "https://flsenate.gov.example.com/x", ValueError),
        (("bills", 0, "actions", 0, "date"), "2027-13-01", ValueError),
        (("bills", 0, "actions", 0, "action"), "", ValueError),
        (("bills", 0, "actions"), "Filed", TypeError),
        (("committee_meetings", 0, "start"), _DELETE, TypeError),
        (("committee_meetings", 0, "end"), "2027-02-03T12:00:00-05:00", ValueError),
        (("committee_meetings", 0, "bill_ids"), ["sb-99"], ValueError),
        (("committee_meetings", 1, "committee"), None, TypeError),
        (("votes", 0, "bill_id"), "hb-404", ValueError),
        (("votes", 0, "yeas"), -1, ValueError),
        (("votes", 0, "nays"), True, TypeError),
        (("votes", 0, "not_voting"), 1.5, TypeError),
        (("votes", 1, "id"), "sb-12-ap", ValueError),
        (("rules", 0, "comment_deadline"), "2027-01-01", ValueError),
        (("rules", 0, "source_url"), "https://www.example.com/rule", ValueError),
        (("rules", 0, "notice_date"), 20270115, TypeError),
    ],
)
def test_invalid_snapshots_are_rejected(path, value, error):
    with pytest.raises(error):
        build_florida_state_portal(_with(path, value))


def test_snapshot_must_be_mapping():
    with pytest.raises(TypeError):
        build_florida_state_portal([])


def test_official_subdomains_are_accepted():
    snapshot = _snapshot()
    snapshot["bills"][0]["source_url"] = "https://laws.flrules.org/2027/12"
    snapshot["rules"][0]["source_url"] = "https://flrules.org/gateway/ruleNo.asp?id=62-330.010"
    page = build_florida_state_portal(snapshot)["index.html"]
    assert 'href="https://laws.flrules.org/2027/12"' in page
