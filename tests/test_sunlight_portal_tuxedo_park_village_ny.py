import copy
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_tuxedo_park_village_ny import (
    BODY_LABELS,
    CALENDAR_FILE,
    FEED_FILE,
    ICS_FILE,
    INDEX_FILE,
    ISSUES_FILE,
    body_calendar_file,
    build_tuxedo_park_village_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"
SITE = "https://www.tuxedopark-ny.gov"


def _snapshot():
    return {
        "generated_at": "2026-12-01T15:00:00Z",
        "site_url": "https://portal.example.org/tp",
        "sources": [
            {
                "source_id": "bot-agendas",
                "body": "board_of_trustees",
                "title": "Board of Trustees agendas",
                "url": f"{SITE}/board-of-trustees/agendas",
                "checked_at": "2026-12-01T09:00:00Z",
            },
            {
                "source_id": "bar-agendas",
                "body": "board_of_architectural_review",
                "title": "BAR agendas",
                "url": f"{SITE}/bar/agendas",
                "checked_at": "2026-11-20T09:00:00Z",
            },
            {
                "source_id": "pb-agendas",
                "body": "planning_board",
                "title": "Planning Board agendas",
                "url": f"{SITE}/planning-board",
                "checked_at": "2026-12-01T08:00:00Z",
                "error": "HTTP 503",
            },
        ],
        "meetings": [
            {
                "meeting_id": "bot-2026-12-16",
                "body": "board_of_trustees",
                "date": "2026-12-16",
                "start_time": "19:00",
                "title": "Board of Trustees regular meeting",
                "location": "Village Office, 80 Lorillard Road",
                "source_url": f"{SITE}/board-of-trustees/agendas/2026-12-16",
            },
            {
                "meeting_id": "bot-2026-11-18",
                "body": "board_of_trustees",
                "date": "2026-11-18",
                "start_time": "19:00",
                "source_url": f"{SITE}/board-of-trustees/agendas/2026-11-18",
            },
            {
                "meeting_id": "bar-2026-12-10",
                "body": "board_of_architectural_review",
                "date": "2026-12-10",
                "status": "cancelled",
                "source_url": f"{SITE}/bar/agendas/2026-12-10",
            },
        ],
        "issues": [
            {
                "issue_id": "local-law-3-2026",
                "body": "board_of_trustees",
                "title": "Local Law 3 of 2026: short-term rentals",
                "status": "pending",
                "opened_on": "2026-10-01",
                "last_action_on": "2026-11-18",
                "summary": "Public hearing continued to December.",
                "source_url": f"{SITE}/local-laws/3-2026",
                "meeting_ids": ["bot-2026-12-16", "bot-2026-11-18"],
            },
            {
                "issue_id": "bar-12-weewah",
                "body": "board_of_architectural_review",
                "title": "Fence application, 12 Weewah Road",
                "status": "approved",
                "opened_on": "2026-09-01",
                "last_action_on": "2026-10-08",
                "source_url": f"{SITE}/bar/decisions/12-weewah",
            },
        ],
    }


def _build(**changes):
    snapshot = _snapshot()
    snapshot.update(changes)
    return build_tuxedo_park_village_portal(snapshot)


def _section(page, start, end):
    return page[page.index(start):page.index(end)]


def test_bundle_lists_expected_files():
    files = _build()
    expected = {INDEX_FILE, CALENDAR_FILE, ISSUES_FILE, ICS_FILE, FEED_FILE}
    expected |= {body_calendar_file(body) for body in BODY_LABELS}
    assert set(files) == expected
    assert body_calendar_file("zoning_board") == "calendars/zoning-board.ics"


def test_build_is_deterministic_and_does_not_mutate_snapshot():
    snapshot = _snapshot()
    original = copy.deepcopy(snapshot)
    first = build_tuxedo_park_village_portal(snapshot)
    assert build_tuxedo_park_village_portal(snapshot) == first
    assert snapshot == original


def test_index_counts_per_body_and_upcoming_meetings():
    index = _build()[INDEX_FILE]
    assert "<tr><td>Board of Trustees</td><td>1</td><td>1</td><td>0</td></tr>" in index
    assert "<tr><td>Board of Architectural Review</td><td>1</td><td>0</td><td>1</td></tr>" in index
    assert "<tr><td>Zoning Board of Appeals</td><td>0</td><td>0</td><td>0</td></tr>" in index
    upcoming = index[index.index("<h2>Upcoming meetings</h2>"):]
    assert "bot-2026-12-16" in upcoming
    assert "bot-2026-11-18" not in upcoming
    assert upcoming.index("2026-12-10") < upcoming.index("2026-12-16 19:00")


def test_freshness_banners_on_every_page():
    files = _build()
    for name in (INDEX_FILE, CALENDAR_FILE, ISSUES_FILE):
        page = files[name]
        assert 'class="banner banner-fresh"' in page
        assert "Board of Trustees: Board of Trustees agendas, checked 2026-12-01 09:00 UTC." in page
        assert "BAR agendas, checked 2026-11-20 09:00 UTC. Records shown may be incomplete." in page
        assert "banner banner-stale" in page
        assert "Planning Board agendas, last check failed (HTTP 503)" in page
        assert "Zoning Board of Appeals: no official source is tracked" in page


def test_freshness_threshold_is_configurable_and_inclusive():
    page = _build(max_source_age_hours=6)[INDEX_FILE]
    assert '<div class="banner banner-fresh"' in page
    assert page.count("banner banner-stale") == 1
    page = _build(max_source_age_hours=5.5)[INDEX_FILE]
    assert "banner banner-fresh" not in page
    page = _build(max_source_age_hours=24 * 30)[INDEX_FILE]
    assert page.count("banner banner-fresh") == 2


def test_source_never_checked_is_unavailable():
    snapshot = _snapshot()
    del snapshot["sources"][0]["checked_at"]
    page = build_tuxedo_park_village_portal(snapshot)[INDEX_FILE]
    assert "Board of Trustees agendas, never checked." in page


def test_my_calendar_groups_meetings_by_body_with_subscriptions():
    calendar = _build()[CALENDAR_FILE]
    assert "<title>My Calendar</title>" in calendar
    for body, label in BODY_LABELS.items():
        assert f'<a href="{body_calendar_file(body)}">Subscribe to {label} meetings</a>' in calendar
    trustees = _section(calendar, 'id="board_of_trustees"', 'id="board_of_architectural_review"')
    assert trustees.index("bot-2026-11-18") < trustees.index("bot-2026-12-16")
    assert "Board of Trustees meeting" in trustees
    assert "Not posted" in trustees
    review = _section(calendar, 'id="board_of_architectural_review"', 'id="planning_board"')
    assert "<td>Cancelled</td>" in review
    assert "<p>No meetings.</p>" in calendar[calendar.index('id="zoning_board"'):]


def test_issues_page_splits_open_and_historical():
    page = _build()[ISSUES_FILE]
    open_part = _section(page, "<h2>Open issues</h2>", "<h2>Historical issues</h2>")
    historical = page[page.index("<h2>Historical issues</h2>"):]
    assert "Local Law 3 of 2026" in open_part and "Weewah" not in open_part
    assert "Weewah" in historical and "Local Law 3" not in historical
    assert f'href="{CALENDAR_FILE}#meeting-bot-2026-11-18"' in open_part
    assert open_part.index("bot-2026-11-18") < open_part.index("bot-2026-12-16")
    assert "Public hearing continued to December." in open_part
    assert "<td>None</td>" in historical


def test_issues_sorted_by_latest_action_then_id():
    snapshot = _snapshot()
    for issue_id, last in (("b-issue", "2026-11-01"), ("a-issue", "2026-11-01"), ("c-issue", "2026-11-30")):
        snapshot["issues"].append({
            "issue_id": issue_id, "body": "planning_board", "title": issue_id,
            "status": "open", "opened_on": "2026-10-01", "last_action_on": last,
            "source_url": f"{SITE}/planning-board/{issue_id}",
        })
    page = build_tuxedo_park_village_portal(snapshot)[ISSUES_FILE]
    positions = [page.index(f'id="issue-{name}"') for name in
                 ("c-issue", "local-law-3-2026", "a-issue", "b-issue")]
    assert positions == sorted(positions)


def test_empty_snapshot_renders_placeholders():
    files = build_tuxedo_park_village_portal({"generated_at": "2026-12-01T00:00:00+00:00"})
    assert files[ISSUES_FILE].count("<p>No issues.</p>") == 2
    assert files[INDEX_FILE].count("no official source is tracked") == 4
    assert "BEGIN:VEVENT" not in files[ICS_FILE]
    assert ET.fromstring(files[FEED_FILE]).findall(f"{ATOM}entry") == []


def test_html_escapes_record_text():
    snapshot = _snapshot()
    snapshot["issues"][0]["title"] = "<script>alert('x')</script> & more"
    page = build_tuxedo_park_village_portal(snapshot)[ISSUES_FILE]
    assert "<script>" not in page
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; more" in page


def test_ics_combined_calendar():
    ics = _build()[ICS_FILE]
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    unfolded = ics.replace("\r\n ", "")
    assert unfolded.count("BEGIN:VEVENT") == 3
    assert "UID:bot-2026-12-16@tuxedo-park-village.sunlight" in unfolded
    assert "DTSTAMP:20261201T150000Z" in unfolded
    assert "DTSTART:20261216T190000" in unfolded
    assert "DTSTART;VALUE=DATE:20261210\r\nDTEND;VALUE=DATE:20261211" in unfolded
    assert "STATUS:CANCELLED" in unfolded
    assert "LOCATION:Village Office\\, 80 Lorillard Road" in unfolded
    assert f"URL:{SITE}/bar/agendas/2026-12-10" in unfolded
    assert unfolded.index("20261118") < unfolded.index("20261210") < unfolded.index("20261216")


def test_per_body_calendars_hold_only_their_meetings():
    files = _build()
    trustees = files[body_calendar_file("board_of_trustees")]
    assert trustees.count("BEGIN:VEVENT") == 2
    assert "X-WR-CALNAME:Village of Tuxedo Park Board of Trustees" in trustees
    assert "bar-2026-12-10" not in trustees
    assert "BEGIN:VEVENT" not in files[body_calendar_file("zoning_board")]


def test_atom_feed_entries():
    feed = ET.fromstring(_build()[FEED_FILE])
    assert feed.find(f"{ATOM}id").text == "https://portal.example.org/tp/feed.xml"
    assert feed.find(f"{ATOM}updated").text == "2026-12-01T15:00:00Z"
    entries = feed.findall(f"{ATOM}entry")
    ids = [entry.find(f"{ATOM}id").text for entry in entries]
    assert ids == [
        "urn:tuxedo-park-village.sunlight:meeting:bar-2026-12-10",
        "urn:tuxedo-park-village.sunlight:meeting:bot-2026-12-16",
        "urn:tuxedo-park-village.sunlight:issue:local-law-3-2026",
        "urn:tuxedo-park-village.sunlight:meeting:bot-2026-11-18",
        "urn:tuxedo-park-village.sunlight:issue:bar-12-weewah",
    ]
    future = entries[1]
    assert future.find(f"{ATOM}updated").text == "2026-12-01T15:00:00Z"
    issue = entries[2]
    assert issue.find(f"{ATOM}updated").text == "2026-11-18T00:00:00Z"
    assert issue.find(f"{ATOM}link").get("href") == f"{SITE}/local-laws/3-2026"
    assert issue.find(f"{ATOM}category").get("label") == "Board of Trustees"
    for entry in entries:
        assert entry.find(f"{ATOM}link").get("href").startswith(SITE + "/")


def test_official_subdomain_and_offset_timestamp_accepted():
    snapshot = _snapshot()
    snapshot["generated_at"] = "2026-12-01T10:00:00-05:00"
    snapshot["sources"][0]["url"] = "https://docs.tuxedopark-ny.gov/agendas"
    files = build_tuxedo_park_village_portal(snapshot)
    assert "DTSTAMP:20261201T150000Z" in files[ICS_FILE]


@pytest.mark.parametrize("url", [
    "https://www.tuxedogov.org/agendas",
    "https://tuxedopark-ny.gov.evil.example/agendas",
    "ftp://www.tuxedopark-ny.gov/agendas",
    "www.tuxedopark-ny.gov/agendas",
])
def test_rejects_unofficial_urls(url):
    snapshot = _snapshot()
    snapshot["meetings"][0]["source_url"] = url
    with pytest.raises(ValueError, match="official tuxedopark-ny.gov URL"):
        build_tuxedo_park_village_portal(snapshot)


@pytest.mark.parametrize("mutate, message", [
    (lambda s: s.pop("generated_at"), "generated_at"),
    (lambda s: s.update(generated_at="2026-12-01T15:00:00"), "UTC offset"),
    (lambda s: s.update(generated_at="yesterday"), "ISO 8601"),
    (lambda s: s.update(site_url="file:///tmp"), "site_url"),
    (lambda s: s.update(max_source_age_hours=0), "max_source_age_hours"),
    (lambda s: s.update(max_source_age_hours=True), "max_source_age_hours"),
    (lambda s: s.update(meetings="bot-2026-12-16"), "meetings must be a list"),
    (lambda s: s["meetings"].append("bot"), r"meetings\[3\] must be a mapping"),
    (lambda s: s["meetings"][0].update(body="town_board"), "body must be one of"),
    (lambda s: s["meetings"][0].update(date="12/16/2026"), "YYYY-MM-DD"),
    (lambda s: s["meetings"][0].update(start_time="7pm"), "HH:MM"),
    (lambda s: s["meetings"][0].update(status="postponed"), "status must be one of"),
    (lambda s: s["meetings"][0].update(meeting_id="bot 12/16"), "may only hold"),
    (lambda s: s["meetings"][1].update(meeting_id="bot-2026-12-16"), "duplicate meeting_id"),
    (lambda s: s["sources"][1].update(source_id="bot-agendas"), "duplicate source_id"),
    (lambda s: s["sources"][0].update(checked_at="2026-12-02T00:00:00Z"), "later than generated_at"),
    (lambda s: s["sources"][0].update(title="  "), "title must be a non-empty string"),
    (lambda s: s["issues"][0].update(status="maybe"), "status must be one of"),
    (lambda s: s["issues"][0].update(last_action_on="2026-09-01"), "earlier than opened_on"),
    (lambda s: s["issues"][0].update(meeting_ids=["nope"]), "unknown meetings: nope"),
    (lambda s: s["issues"][0].update(meeting_ids="bot-2026-12-16"), "meeting_ids must be a list"),
    (lambda s: s["issues"][1].update(issue_id="local-law-3-2026"), "duplicate issue_id"),
    (lambda s: s["issues"][0].pop("source_url"), "source_url must be a non-empty string"),
])
def test_rejects_malformed_snapshots(mutate, message):
    snapshot = _snapshot()
    mutate(snapshot)
    with pytest.raises(ValueError, match=message):
        build_tuxedo_park_village_portal(snapshot)


def test_rejects_non_mapping_snapshot():
    with pytest.raises(ValueError, match="snapshot must be a mapping"):
        build_tuxedo_park_village_portal([])
