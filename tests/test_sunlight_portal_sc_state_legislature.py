import copy
import hashlib
import posixpath
import re
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_sc_state_legislature import build_sc_state_portal

STATE = "https://www.scstatehouse.gov"
ATOM = "{http://www.w3.org/2005/Atom}"

SNAPSHOT = {
    "session": 126,
    "generated_at": "2026-04-01T12:00:00-04:00",
    "bills": [
        {
            "bill_number": "H.3001",
            "title": "Coastal resilience grants",
            "actions": [
                {"date": "2026-01-13", "chamber": "H", "description": "Introduced and read first time"},
                {"date": "2026-03-04", "chamber": "H", "description": "Read second time"},
            ],
        },
        {"bill_number": "S 2", "title": "Road funding"},
    ],
    "meetings": [
        {"chamber": "house", "committee": "Ways and Means", "date": "2026-04-14", "time": "10:00",
         "location": "Blatt Building, Room 521", "agenda": ["H.3001", "H.9999"]},
        {"chamber": "senate", "committee": "Finance", "date": "2026-02-10"},
        {"chamber": "joint", "committee": "Bond Review", "date": "2026-05-05", "cancelled": True},
    ],
    "votes": [
        {"chamber": "H", "date": "2026-03-04", "roll_call": 212, "bill_number": "H.3001",
         "question": "Second reading", "result": "Passed", "yeas": 80, "nays": 30, "not_voting": 8,
         "source_url": f"{STATE}/sess126_2025-2026/hj26/20260304.htm"},
        {"chamber": "senate", "date": "2026-03-11", "roll_call": 7, "question": "Motion to adjourn",
         "result": "Failed", "source_url": f"{STATE}/sess126_2025-2026/sj26/20260311.htm",
         "members": [{"name": "Member B", "vote": "nay"}, {"name": "Member A", "vote": "yea"},
                     {"name": "Member C", "vote": "nay"}]},
    ],
}


def _build(**changes):
    return build_sc_state_portal({**copy.deepcopy(SNAPSHOT), **changes})


def _events(ics):
    return re.findall(r"BEGIN:VEVENT\r\n(.*?)END:VEVENT", ics.replace("\r\n ", ""), re.S)


def test_bundle_files_and_determinism():
    files = _build()
    assert set(files) == {
        "index.html", "calendar-house.html", "calendar-senate.html", "bills.html",
        "bills/h-3001.html", "bills/s-2.html", "votes.html", "house.ics", "senate.ics",
        "calendar.ics", "feed.xml", "SHA256SUMS",
    }
    reordered = {key: list(reversed(SNAPSHOT[key])) for key in ("bills", "meetings", "votes")}
    assert _build(**reordered) == files


def test_input_is_not_mutated():
    snapshot = copy.deepcopy(SNAPSHOT)
    build_sc_state_portal(snapshot)
    assert snapshot == SNAPSHOT


def test_html_is_self_contained_and_relative_links_resolve():
    files = _build()
    for name, page in files.items():
        if not name.endswith(".html"):
            continue
        assert "<script" not in page and "<link" not in page and "src=" not in page
        for href in re.findall(r'href="([^"]+)"', page):
            if href.startswith("https://"):
                assert href.startswith(STATE)
            else:
                assert posixpath.normpath(posixpath.join(posixpath.dirname(name), href)) in files


def test_chamber_calendars_share_joint_meetings():
    files = _build()
    house, senate = files["calendar-house.html"], files["calendar-senate.html"]
    assert "Ways and Means" in house and "Finance" not in house
    assert "Finance" in senate and "Ways and Means" not in senate
    assert "Bond Review" in house and "Bond Review" in senate
    upcoming, past = senate.split("<h2>Past meetings")
    assert "Bond Review" in upcoming and "Finance" in past


def test_dossier_collects_actions_meetings_and_votes():
    files = _build()
    dossier = files["bills/h-3001.html"]
    assert "<dt>Status</dt><dd>Read second time</dd>" in dossier
    assert "Ways and Means" in dossier and "house-2026-03-04-212" in dossier
    assert "Motion to adjourn" not in dossier
    # Agenda bills without a dossier are not linked.
    assert '<a href="../bills/h-3001.html">H 3001</a>, H 9999' in dossier
    assert files["bills/s-2.html"].count("<p>None.</p>") == 3


def test_member_tallies_are_counted():
    votes = _build()["votes.html"]
    assert "<tr><td>1</td><td>2</td><td>0</td><td>0</td><td>0</td></tr>" in votes
    assert votes.index("Member A") < votes.index("Member B")
    assert votes.index("senate-2026-03-11-7") < votes.index("house-2026-03-04-212")


def test_ics_feeds():
    files = _build()
    for name in ("calendar.ics", "house.ics", "senate.ics"):
        ics = files[name]
        assert "\n" not in ics.replace("\r\n", "")
        assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert [len(_events(files[n])) for n in ("calendar.ics", "house.ics", "senate.ics")] == [3, 2, 2]
    finance, ways, bond = _events(files["calendar.ics"])
    assert "DTSTART;VALUE=DATE:20260210\r\n" in finance
    assert "DTSTART;TZID=America/New_York:20260414T100000\r\n" in ways
    assert "LOCATION:Blatt Building\\, Room 521\r\n" in ways
    assert "DESCRIPTION:Bills: H 3001\\, H 9999\r\n" in ways
    assert "STATUS:CANCELLED\r\n" in bond
    assert "DTSTAMP:20260401T160000Z\r\n" in bond


def test_ics_folds_multibyte_text():
    meeting = dict(SNAPSHOT["meetings"][0], committee="Éducation " * 20)
    ics = _build(meetings=[meeting])["calendar.ics"]
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert ("Éducation " * 20).strip() in ics.replace("\r\n ", "")


def test_atom_feed():
    feed = ET.fromstring(_build()["feed.xml"])
    assert feed.findtext(f"{ATOM}updated") == "2026-04-01T16:00:00Z"
    entries = feed.findall(f"{ATOM}entry")
    # Two bill actions, two votes and three meetings.
    assert len(entries) == 7
    ids = [e.findtext(f"{ATOM}id") for e in entries]
    assert len(set(ids)) == 7
    updated = [e.findtext(f"{ATOM}updated") for e in entries]
    assert max(updated) == "2026-04-01T16:00:00Z"
    titles = [e.findtext(f"{ATOM}title") for e in entries]
    assert "House roll call 212 on H 3001: Passed (80-30)" in titles
    assert "Bond Review (joint) cancelled 2026-05-05" in titles


def test_checksums():
    files = _build()
    lines = files["SHA256SUMS"].splitlines()
    assert len(lines) == len(files) - 1
    for line in lines:
        digest, name = line.split("  ")
        assert hashlib.sha256(files[name].encode("utf-8")).hexdigest() == digest


def test_untrusted_text_is_escaped():
    bill = dict(SNAPSHOT["bills"][0], title="<script>x</script> & more")
    files = _build(bills=[bill])
    for name in ("bills.html", "bills/h-3001.html"):
        assert "<script>" not in files[name]
        assert "&lt;script&gt;x&lt;/script&gt; &amp; more" in files[name]


def test_empty_snapshot():
    files = build_sc_state_portal({"session": "126", "generated_at": "2026-04-01T00:00:00Z"})
    assert "<p>None.</p>" in files["bills.html"] and "<p>None.</p>" in files["votes.html"]
    assert not _events(files["calendar.ics"])
    assert ET.fromstring(files["feed.xml"]).findall(f"{ATOM}entry") == []


@pytest.mark.parametrize("url", [
    "http://www.scstatehouse.gov/x",
    "https://scstatehouse.gov.example.com/x",
    "https://user@www.scstatehouse.gov/x",
    "https://www.scstatehouse.gov:444/x",
    "https://www.scstatehouse.gov/a b",
    "javascript:alert(1)",
    None,
])
def test_non_official_vote_source_is_rejected(url):
    vote = dict(SNAPSHOT["votes"][0], source_url=url)
    with pytest.raises(ValueError, match=r"votes\[0\]\.source_url"):
        _build(votes=[vote])


@pytest.mark.parametrize("key", ["bills", "meetings"])
def test_non_official_override_is_rejected(key):
    record = dict(SNAPSHOT[key][0], source_url="https://example.com/x")
    with pytest.raises(ValueError, match="scstatehouse.gov"):
        _build(**{key: [record]})


def _changed(key, **changes):
    return {key: [{**SNAPSHOT[key][0], **changes}]}


@pytest.mark.parametrize("changes, message", [
    ({"session": "abc"}, "session"),
    ({"generated_at": "2026-04-01T12:00:00"}, "UTC offset"),
    ({"generated_at": "yesterday"}, "invalid ISO timestamp"),
    ({"vote": []}, "unknown keys"),
    ({"bills": {}}, "bills: must be a list"),
    ({"bills": SNAPSHOT["bills"] * 2}, "duplicate bill"),
    ({"meetings": SNAPSHOT["meetings"] * 2}, "duplicate meeting"),
    ({"votes": SNAPSHOT["votes"] * 2}, "duplicate roll call"),
    (_changed("bills", session=125), "does not match the snapshot session"),
    (_changed("bills", title="bad\x00title"), "control"),
    (_changed("meetings", date="2030-01-01"), r"meetings\[0\].*outside session"),
    (_changed("meetings", cancelled="yes"), "must be a boolean"),
    (_changed("votes", date="2024-03-04"), r"votes\[0\].*outside session"),
    (_changed("votes", chamber="joint"), "house or senate"),
    (_changed("votes", yeas=-1), "non-negative"),
    (_changed("votes", yeas=True), "non-negative"),
    (_changed("votes", result=""), "result"),
    (_changed("votes", members=[{"name": "A", "vote": "yea"}]), "does not match 1 listed"),
    (_changed("votes", members=[{"name": "A", "vote": "maybe"}]), "must be one of"),
    (_changed("votes", members=[{"name": "A", "vote": "yea"}] * 2), "duplicate member"),
])
def test_invalid_snapshots_raise(changes, message):
    with pytest.raises(ValueError, match=message):
        _build(**changes)


def test_missing_tally_without_members_raises():
    vote = {k: v for k, v in SNAPSHOT["votes"][0].items() if k != "nays"}
    with pytest.raises(ValueError, match="nays: is required"):
        _build(votes=[vote])
