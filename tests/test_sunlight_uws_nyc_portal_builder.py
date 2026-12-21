import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone

import pytest

from subnet_contracts.sunlight.uws_nyc_portal_builder import (
    DEFAULT_TITLE,
    PORTAL_FILES,
    build_uws_portal,
    event_from_legistar,
    matter_from_legistar,
    normalize_event,
    normalize_matter,
    write_portal,
)

GENERATED = "2026-12-01T17:00:00Z"
SITE = "https://uws.example.org/portal/"


def _matter(**overrides):
    base = {
        "id": "R-2026-11",
        "jurisdiction": "cb7",
        "file": "CB7 Res 11",
        "title": "Protected bike lane on Amsterdam Avenue",
        "status": "Under review",
        "intro_date": "2026-10-01",
        "action_date": "2026-11-20",
        "url": "https://www.nyc.gov/site/manhattancb7/resolution-11",
    }
    base.update(overrides)
    return base


def _event(**overrides):
    base = {
        "id": "E-1",
        "jurisdiction": "cb7",
        "title": "Transportation Committee",
        "start": "2026-12-03T18:30:00",
        "location": "250 West 87th Street",
        "url": "https://www.nyc.gov/site/manhattancb7/calendar",
    }
    base.update(overrides)
    return base


def _legistar_matter(**overrides):
    base = {
        "MatterId": 81234,
        "MatterGuid": "ABC-123",
        "MatterFile": "Int 0456-2026",
        "MatterName": "Street tree maintenance",
        "MatterStatusName": "Committee",
        "MatterBodyName": "Committee on Parks and Recreation",
        "MatterIntroDate": "2026-09-10T00:00:00",
        "MatterAgendaDate": "2026-11-25T00:00:00",
        "MatterPassedDate": None,
    }
    base.update(overrides)
    return base


def _legistar_event(**overrides):
    base = {
        "EventId": 9001,
        "EventBodyName": "Committee on Housing and Buildings",
        "EventDate": "2026-12-08T00:00:00",
        "EventTime": "10:00 AM",
        "EventLocation": "Council Chambers - City Hall",
        "EventInSiteURL": "https://legistar.council.nyc.gov/MeetingDetail.aspx?ID=9001",
    }
    base.update(overrides)
    return base


def _build(matters=(), events=(), **kwargs):
    kwargs.setdefault("generated_at", GENERATED)
    kwargs.setdefault("site_url", SITE)
    return build_uws_portal(list(matters), list(events), **kwargs)


def _sample_portal():
    matters = [
        _matter(),
        _matter(id="R-2026-02", title="Sidewalk cafe renewal", status="Approved", action_date="2026-03-01"),
        matter_from_legistar(_legistar_matter()),
        {"id": "S1234", "jurisdiction": "ny_state", "title": "Tenant protection act", "status": "Signed"},
        {"id": "HR-77", "jurisdiction": "ny12", "title": "Transit funding", "action_date": "2026-11-28"},
    ]
    events = [
        _event(),
        _event(id="E-0", title="Full Board", start="2026-11-04T18:30:00"),
        event_from_legistar(_legistar_event()),
    ]
    return _build(matters, events)


# --- normalisation ---------------------------------------------------------


def test_normalize_matter_happy_path():
    matter = normalize_matter(_matter())
    assert matter["id"] == "R-2026-11"
    assert matter["jurisdiction"] == "cb7"
    assert matter["intro_date"] == date(2026, 10, 1)
    assert matter["action_date"] == date(2026, 11, 20)
    assert matter["open"] is True


@pytest.mark.parametrize(
    "status, expected_open",
    [
        ("Adopted", False),
        ("Filed (End of Session)", False),
        ("Enacted", False),
        ("withdrawn", False),
        ("Committee", True),
        ("Laid Over in Committee", True),
        ("", True),
    ],
)
def test_open_status_derivation(status, expected_open):
    assert normalize_matter(_matter(status=status))["open"] is expected_open


def test_explicit_open_flag_overrides_status():
    assert normalize_matter(_matter(status="Adopted", open=True))["open"] is True
    assert normalize_matter(_matter(status="Committee", open=False))["open"] is False


def test_action_date_falls_back_to_intro_date():
    matter = normalize_matter(_matter(action_date=None))
    assert matter["action_date"] == date(2026, 10, 1)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"id": "  "}, "matter.id"),
        ({"title": None}, "matter.title"),
        ({"jurisdiction": "brooklyn"}, "matter.jurisdiction"),
        ({"action_date": "next week"}, "matter.action_date"),
        ({"url": "javascript:alert(1)"}, "matter.url"),
    ],
)
def test_normalize_matter_rejects_bad_input(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_matter(_matter(**overrides))


def test_naive_event_times_use_new_york_daylight_rules():
    winter = normalize_event(_event(start="2026-12-03T18:30:00"))
    summer = normalize_event(_event(start="2026-07-01T18:30:00"))
    assert winter["start"] == datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
    assert summer["start"] == datetime(2026, 7, 1, 22, 30, tzinfo=timezone.utc)


def test_dst_transition_edges():
    # 2026 DST runs from 8 March to 1 November.
    before = normalize_event(_event(start="2026-03-08T01:30:00"))["start"]
    after = normalize_event(_event(start="2026-03-08T03:30:00"))["start"]
    ambiguous = normalize_event(_event(start="2026-11-01T01:30:00"))["start"]
    assert before == datetime(2026, 3, 8, 6, 30, tzinfo=timezone.utc)
    assert after == datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc)
    assert ambiguous == datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)


def test_aware_event_times_are_converted_to_utc():
    event = normalize_event(_event(start="2026-12-03T18:30:00-05:00", end="2026-12-04T01:00:00Z"))
    assert event["start"] == datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
    assert event["end"] == datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"start": "tomorrow"}, "event.start"),
        ({"start": None}, "event.start"),
        ({"end": "2026-12-03T17:00:00"}, "event.end"),
        ({"jurisdiction": ""}, "event.jurisdiction"),
    ],
)
def test_normalize_event_rejects_bad_input(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_event(_event(**overrides))


def test_matter_from_legistar():
    matter = matter_from_legistar(_legistar_matter())
    assert matter["id"] == "81234"
    assert matter["jurisdiction"] == "council"
    assert matter["file"] == "Int 0456-2026"
    assert matter["action_date"] == date(2026, 11, 25)
    assert matter["open"] is True
    assert matter["url"] == "https://legistar.council.nyc.gov/LegislationDetail.aspx?ID=81234&GUID=ABC-123"


def test_matter_from_legistar_prefers_passed_date_and_title_fallback():
    matter = matter_from_legistar(
        _legistar_matter(
            MatterName=None,
            MatterTitle="A Local Law about trees",
            MatterPassedDate="2026-11-30T00:00:00",
            MatterStatusName="Enacted",
            MatterGuid=None,
        )
    )
    assert matter["title"] == "A Local Law about trees"
    assert matter["action_date"] == date(2026, 11, 30)
    assert matter["open"] is False
    assert matter["url"] == ""


def test_event_from_legistar():
    event = event_from_legistar(_legistar_event())
    assert event["id"] == "9001"
    assert event["title"] == "Committee on Housing and Buildings"
    assert event["start"] == datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)


def test_event_from_legistar_rejects_bad_time_and_missing_date():
    with pytest.raises(ValueError, match="EventTime"):
        event_from_legistar(_legistar_event(EventTime="ten-ish"))
    with pytest.raises(ValueError, match="EventDate"):
        event_from_legistar(_legistar_event(EventDate=None))


# --- portal ----------------------------------------------------------------


def test_build_returns_every_portal_file():
    files = _sample_portal()
    assert tuple(files) == PORTAL_FILES
    for name in PORTAL_FILES:
        assert files[name]


def test_build_is_deterministic():
    assert _sample_portal() == _sample_portal()


def test_dossiers_split_open_and_historical():
    files = _sample_portal()
    open_page = files["dossiers/open.html"]
    historical = files["dossiers/historical.html"]
    assert "Protected bike lane on Amsterdam Avenue" in open_page
    assert "Int 0456-2026: Street tree maintenance" in open_page
    assert "Transit funding" in open_page
    assert "Sidewalk cafe renewal" in historical
    assert "Tenant protection act" in historical
    assert "Sidewalk cafe renewal" not in open_page
    assert 'id="m-cb7-R-2026-11"' in open_page
    # Sections follow jurisdiction order: CB7, Council, NY-12.
    assert open_page.index('id="cb7"') < open_page.index('id="council"') < open_page.index('id="ny12"')
    assert 'href="../calendar.html"' in open_page


def test_calendar_splits_upcoming_and_past():
    page = _sample_portal()["calendar.html"]
    upcoming, past = page.split("<h2>Past meetings</h2>")
    assert "Transportation Committee" in upcoming
    assert "Committee on Housing and Buildings" in upcoming
    assert upcoming.index("Transportation Committee") < upcoming.index("Committee on Housing")
    assert "18:30 EST" in upcoming
    assert "Full Board" in past and "Full Board" not in upcoming


def test_index_summarises_coverage():
    page = _sample_portal()["index.html"]
    assert "<h1>Upper West Side Civic Portal</h1>" in page
    assert "<tr><td>Manhattan Community Board 7</td><td>1</td><td>1</td><td>1</td></tr>" in page
    assert "<tr><td>New York State Legislature</td><td>0</td><td>1</td><td>0</td></tr>" in page
    # Latest action first: HR-77 (2026-11-28) precedes the Council matter (2026-11-25).
    assert page.index("Transit funding") < page.index("Street tree maintenance")
    assert 'href="dossiers/open.html#m-ny12-HR-77"' in page


def test_html_escapes_untrusted_values():
    files = _build(
        [_matter(title="<script>alert(1)</script>", file='A&B "1"')],
        [_event(title="<b>Board</b>", location="Room <1>")],
    )
    for name in ("index.html", "calendar.html", "dossiers/open.html"):
        assert "<script>alert" not in files[name]
        assert "<b>Board</b>" not in files[name]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in files["dossiers/open.html"]
    assert "A&amp;B &quot;1&quot;" in files["dossiers/open.html"]


def test_empty_portal_renders_placeholders():
    files = _build()
    assert "No open matters." in files["dossiers/open.html"]
    assert "No historical matters." in files["dossiers/historical.html"]
    assert "No upcoming meetings." in files["calendar.html"]
    assert "No past meetings." in files["calendar.html"]
    assert "No matters on record." in files["index.html"]
    assert files["calendar.ics"].count("BEGIN:VEVENT") == 0
    assert ET.fromstring(files["feed.xml"]).find("channel/item") is None


def test_later_duplicate_records_replace_earlier_ones():
    files = _build(
        [_matter(title="Old title"), _matter(title="New title", status="Adopted")],
        [_event(title="Old meeting"), _event(title="New meeting")],
    )
    assert "Old title" not in files["dossiers/historical.html"]
    assert "New title" in files["dossiers/historical.html"]
    assert "No open matters." in files["dossiers/open.html"]
    assert files["calendar.ics"].count("BEGIN:VEVENT") == 1
    assert "New meeting" in files["calendar.ics"]


def test_same_id_in_different_jurisdictions_is_kept():
    files = _build([_matter(), _matter(jurisdiction="council")])
    assert 'id="m-cb7-R-2026-11"' in files["dossiers/open.html"]
    assert 'id="m-council-R-2026-11"' in files["dossiers/open.html"]


def test_custom_title():
    files = _build(title="  UWS Watch ")
    assert "<h1>UWS Watch</h1>" in files["index.html"]
    assert "X-WR-CALNAME:UWS Watch" in files["calendar.ics"]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"site_url": "ftp://uws.example.org"}, "site_url"),
        ({"site_url": ""}, "site_url"),
        ({"generated_at": "soon"}, "generated_at"),
        ({"rss_limit": 0}, "rss_limit"),
        ({"rss_limit": True}, "rss_limit"),
    ],
)
def test_build_rejects_bad_arguments(kwargs, message):
    with pytest.raises(ValueError, match=message):
        _build(**kwargs)


# --- feeds -----------------------------------------------------------------


def test_ics_feed_structure():
    ics = _sample_portal()["calendar.ics"]
    assert ics.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 3
    assert "UID:cb7-E-1@uws.example.org" in ics
    assert "DTSTAMP:20261201T170000Z" in ics
    assert "DTSTART:20261203T233000Z" in ics
    assert "SUMMARY:[Council] Committee on Housing and Buildings" in ics
    # Events are chronological.
    assert ics.index("DTSTART:20261104") < ics.index("DTSTART:20261203") < ics.index("DTSTART:20261208")
    assert "\n" not in ics.replace("\r\n", "")


def test_ics_escapes_and_folds_long_lines():
    long_location = "Room 1, Floor 2; " + "é" * 60
    ics = _build([], [_event(location=long_location, end="2026-12-03T20:00:00")])["calendar.ics"]
    assert "DTEND:20261204T010000Z" in ics
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    unfolded = ics.replace("\r\n ", "")
    assert "LOCATION:Room 1\\, Floor 2\\; " + "é" * 60 in unfolded


def test_rss_feed_items():
    feed = ET.fromstring(_sample_portal()["feed.xml"])
    channel = feed.find("channel")
    assert feed.get("version") == "2.0"
    assert channel.findtext("title") == DEFAULT_TITLE
    assert channel.findtext("lastBuildDate") == "Tue, 01 Dec 2026 17:00:00 GMT"
    items = channel.findall("item")
    assert [item.findtext("guid") for item in items] == [
        "ny12-HR-77",
        "council-81234",
        "cb7-R-2026-11",
        "cb7-R-2026-02",
        "ny_state-S1234",
    ]
    first = items[0]
    assert first.findtext("link") == "https://uws.example.org/portal/dossiers/open.html#m-ny12-HR-77"
    assert first.findtext("pubDate") == "Sat, 28 Nov 2026 00:00:00 GMT"
    assert first.findtext("description") == "Status: unknown"
    # Undated matters sort last and carry no pubDate.
    assert items[-1].find("pubDate") is None
    assert items[-1].findtext("link").endswith("dossiers/historical.html#m-ny_state-S1234")


def test_rss_limit_and_escaping():
    files = _build([_matter(id=f"R{i}", title=f"A & B {i}") for i in range(5)], rss_limit=2)
    items = ET.fromstring(files["feed.xml"]).findall("channel/item")
    assert len(items) == 2
    assert items[0].findtext("title").startswith("[CB7] CB7 Res 11: A & B")


# --- writing ---------------------------------------------------------------


def test_write_portal(tmp_path):
    files = _sample_portal()
    written = write_portal(files, tmp_path)
    assert [path.relative_to(tmp_path).as_posix() for path in written] == sorted(PORTAL_FILES)
    assert (tmp_path / "dossiers" / "open.html").read_text(encoding="utf-8") == files["dossiers/open.html"]
    assert (tmp_path / "calendar.ics").read_bytes() == files["calendar.ics"].encode("utf-8")


@pytest.mark.parametrize("name", ["../escape.html", "/abs/escape.html"])
def test_write_portal_rejects_paths_outside_output(tmp_path, name):
    with pytest.raises(ValueError, match="output directory"):
        write_portal({name: "x"}, tmp_path / "out")
