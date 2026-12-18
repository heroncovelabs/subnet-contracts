import json
from datetime import date

import pytest

from subnet_contracts.sunlight.nyc_cb7_adapter import (
    BODY,
    AgendaDiffItem,
    normalize_cb7_calendar,
    normalize_cb7_resolutions,
)

CB7_URL = "https://cbmanhattan.cityofnewyork.us/cb7/calendar/"


def _entry(**overrides):
    entry = {
        "title": "Transportation Committee Meeting",
        "committee": "Transportation",
        "date": "2026-01-06",
        "time": "6:30 PM",
        "location": "250 West 87th Street",
        "url": CB7_URL,
    }
    entry.update(overrides)
    return entry


def _resolution(**overrides):
    record = {
        "number": "2026-01-BCI-01",
        "title": "Application for a sidewalk cafe on Amsterdam Avenue",
        "committee": "Business & Consumer Issues",
        "date": "01/06/2026",
        "url": "https://cbmanhattan.cityofnewyork.us/cb7/resolutions/2026-01.pdf",
        "outcome": "Approved",
        "vote": {"for": 30, "against": 2, "abstain": 1, "present": 0},
    }
    record.update(overrides)
    return record


def test_calendar_entry_normalizes_to_canonical_item():
    [item] = normalize_cb7_calendar([_entry()])
    assert isinstance(item, AgendaDiffItem)
    assert item.body == BODY
    assert item.kind == "committee_meeting"
    assert item.title == "Transportation Committee Meeting"
    assert item.date == "2026-01-06"
    assert item.time == "18:30"
    assert item.location == "250 West 87th Street"
    assert item.committee_tags == ("transportation",)
    assert item.source_url == CB7_URL
    assert item.status == "scheduled"
    assert item.resolution_number is None
    assert item.vote == ()
    assert item.item_id.startswith(f"{BODY}:calendar:")


def test_public_hearing_detected_from_type_or_title():
    by_type, by_title = normalize_cb7_calendar(
        [
            _entry(type="Public Hearing", date="2026-02-03"),
            _entry(title="Public Hearing: District Needs Statement", date="2026-02-04"),
        ]
    )
    assert by_type.kind == "public_hearing"
    assert by_title.kind == "public_hearing"


def test_full_board_meeting_kind():
    [item] = normalize_cb7_calendar(
        [_entry(title="Monthly Full Board Meeting", committee="Full Board Meeting", type="meeting")]
    )
    assert item.kind == "full_board_meeting"
    assert item.committee_tags == ("full-board",)


@pytest.mark.parametrize(
    "raw, tags",
    [
        ("Parks & Environment", ("parks-environment",)),
        ("Parks and Environment Committee", ("parks-environment",)),
        ("BCI", ("business-consumer-issues",)),
        ("Youth, Education & Libraries", ("youth-education-libraries",)),
        ("Land Use / Transportation", ("land-use", "transportation")),
        ("Housing; Land Use; Housing", ("housing", "land-use")),
        (["Preservation", "Land Use"], ("preservation", "land-use")),
    ],
)
def test_committee_tags(raw, tags):
    [item] = normalize_cb7_calendar([_entry(committee=raw)])
    assert item.committee_tags == tags


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("6:30 PM", "18:30"),
        ("6:30pm", "18:30"),
        ("7 p.m.", "19:00"),
        ("12:00 AM", "00:00"),
        ("12:15 PM", "12:15"),
        ("18:45", "18:45"),
        (None, None),
        ("  ", None),
    ],
)
def test_time_parsing(raw, expected):
    [item] = normalize_cb7_calendar([_entry(time=raw)])
    assert item.time == expected


@pytest.mark.parametrize("raw", ["13:00 PM", "25:00", "6:75", "evening", "6:30 m"])
def test_invalid_time_rejected(raw):
    with pytest.raises(ValueError, match="time"):
        normalize_cb7_calendar([_entry(time=raw)])


@pytest.mark.parametrize(
    "raw", ["2026-01-06", "01/06/2026", "January 6, 2026", "Jan 6, 2026", date(2026, 1, 6)]
)
def test_date_formats(raw):
    [item] = normalize_cb7_calendar([_entry(date=raw)])
    assert item.date == "2026-01-06"


def test_invalid_date_rejected():
    with pytest.raises(ValueError, match="date"):
        normalize_cb7_calendar([_entry(date="next Tuesday")])


@pytest.mark.parametrize(
    "url, expected",
    [
        (
            "https://CBManhattan.cityofnewyork.us/cb7/calendar/#jan",
            "https://cbmanhattan.cityofnewyork.us/cb7/calendar/",
        ),
        ("https://www.nyc.gov/html/mancb7/html/calendar.shtml", None),
        ("https://nyc.gov/site/manhattancb7/index.page", None),
    ],
)
def test_official_urls_accepted_and_canonicalized(url, expected):
    [item] = normalize_cb7_calendar([_entry(url=url)])
    assert item.source_url == (expected or url)


@pytest.mark.parametrize(
    "url",
    [
        "http://cbmanhattan.cityofnewyork.us/cb7/calendar/",
        "https://cbmanhattan.cityofnewyork.us/cb5/calendar/",
        "https://cbmanhattan.cityofnewyork.us/cb70/",
        "https://example.org/cb7/calendar/",
        "https://user@cbmanhattan.cityofnewyork.us/cb7/",
        "https://cbmanhattan.cityofnewyork.us:8443/cb7/",
        "javascript:alert(1)",
        "",
    ],
)
def test_unofficial_urls_rejected(url):
    with pytest.raises(ValueError, match="url"):
        normalize_cb7_calendar([_entry(url=url)])


def test_status_normalization():
    [item] = normalize_cb7_calendar([_entry(status="CANCELED")])
    assert item.status == "cancelled"
    with pytest.raises(ValueError, match="status"):
        normalize_cb7_calendar([_entry(status="maybe")])


def test_unknown_type_rejected():
    with pytest.raises(ValueError, match="type"):
        normalize_cb7_calendar([_entry(type="party")])


@pytest.mark.parametrize("field", ["title", "committee", "date", "url"])
def test_missing_required_calendar_fields(field):
    entry = _entry()
    del entry[field]
    with pytest.raises(ValueError, match=field):
        normalize_cb7_calendar([entry])


def test_whitespace_collapsed_and_empty_location_dropped():
    [item] = normalize_cb7_calendar([_entry(title="  Land   Use\nCommittee ", location="")])
    assert item.title == "Land Use Committee"
    assert item.location is None


def test_output_sorted_deterministically():
    entries = [
        _entry(date="2026-03-01", time="7:00 PM"),
        _entry(date="2026-01-06", committee="Land Use", time=None),
        _entry(date="2026-01-06", time="6:00 PM"),
    ]
    first = normalize_cb7_calendar(entries)
    second = normalize_cb7_calendar(list(reversed(entries)))
    assert first == second
    assert [(item.date, item.time) for item in first] == [
        ("2026-01-06", None),
        ("2026-01-06", "18:00"),
        ("2026-03-01", "19:00"),
    ]


def test_exact_duplicates_collapse_and_conflicts_raise():
    assert len(normalize_cb7_calendar([_entry(), _entry()])) == 1
    with pytest.raises(ValueError, match="conflicting"):
        normalize_cb7_calendar([_entry(), _entry(location="Elsewhere")])


def test_item_id_stable_and_content_derived():
    [a] = normalize_cb7_calendar([_entry()])
    [b] = normalize_cb7_calendar([_entry(location="Other room")])
    [c] = normalize_cb7_calendar([_entry(date="2026-01-07")])
    assert a.item_id == b.item_id
    assert a.item_id != c.item_id


def test_personal_names_and_commentary_never_emitted():
    entry = _entry(
        chair="<person-placeholder-1>",
        contact="<person-placeholder-2>",
        commentary="<commentary-placeholder>",
        party="<affiliation-placeholder>",
    )
    [item] = normalize_cb7_calendar([entry])
    serialized = json.dumps(item.as_dict())
    for text in ("person-placeholder", "commentary-placeholder", "affiliation-placeholder"):
        assert text not in serialized


def test_empty_input_and_bad_containers():
    assert normalize_cb7_calendar([]) == []
    assert normalize_cb7_resolutions(iter([])) == []
    with pytest.raises(TypeError):
        normalize_cb7_calendar(_entry())
    with pytest.raises(TypeError):
        normalize_cb7_resolutions(["not a mapping"])


def test_resolution_normalizes_to_canonical_item():
    [item] = normalize_cb7_resolutions([_resolution()])
    assert item.kind == "resolution"
    assert item.body == BODY
    assert item.date == "2026-01-06"
    assert item.time is None
    assert item.location is None
    assert item.committee_tags == ("business-consumer-issues",)
    assert item.status == "approved"
    assert item.resolution_number == "2026-01-BCI-01"
    assert item.vote == (("for", 30), ("against", 2), ("abstain", 1), ("present", 0))
    assert item.item_id.startswith(f"{BODY}:resolution:")
    assert item.as_dict()["vote"] == {"for": 30, "against": 2, "abstain": 1, "present": 0}


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("adopted", "approved"),
        ("Approved with Conditions", "approved_with_conditions"),
        ("DISAPPROVED", "disapproved"),
        ("Tabled", "tabled"),
        ("withdrawn", "withdrawn"),
    ],
)
def test_resolution_outcomes(raw, expected):
    [item] = normalize_cb7_resolutions([_resolution(outcome=raw)])
    assert item.status == expected


@pytest.mark.parametrize("outcome", [None, "", "excellent"])
def test_resolution_bad_outcome_rejected(outcome):
    with pytest.raises(ValueError, match="outcome"):
        normalize_cb7_resolutions([_resolution(outcome=outcome)])


def test_resolution_vote_optional_and_partial():
    [none] = normalize_cb7_resolutions([_resolution(vote=None)])
    assert none.vote == ()
    [partial] = normalize_cb7_resolutions([_resolution(vote={"against": 3, "for": 20})])
    assert partial.vote == (("for", 20), ("against", 3))


@pytest.mark.parametrize(
    "vote", [{"for": -1}, {"for": True}, {"for": 2.0}, {"yes": 3}, [("for", 1)]]
)
def test_resolution_invalid_vote_rejected(vote):
    with pytest.raises(ValueError, match="vote"):
        normalize_cb7_resolutions([_resolution(vote=vote)])


def test_resolution_id_uses_number_or_content():
    [a] = normalize_cb7_resolutions([_resolution()])
    [b] = normalize_cb7_resolutions([_resolution(number="2026-01-BCI-02")])
    assert a.item_id != b.item_id
    [c] = normalize_cb7_resolutions([_resolution(number=None)])
    [d] = normalize_cb7_resolutions([_resolution(number=None)])
    assert c.resolution_number is None
    assert c.item_id == d.item_id != a.item_id


def test_resolution_conflicting_duplicate_number_raises():
    with pytest.raises(ValueError, match="conflicting"):
        normalize_cb7_resolutions([_resolution(), _resolution(outcome="disapproved")])


def test_resolution_requires_official_url():
    with pytest.raises(ValueError, match="url"):
        normalize_cb7_resolutions([_resolution(url="https://example.com/res.pdf")])


def test_resolution_ignores_personal_name_fields():
    [item] = normalize_cb7_resolutions(
        [
            _resolution(
                sponsor="<person-placeholder-1>",
                moved_by="<person-placeholder-2>",
                notes="<commentary-placeholder>",
            )
        ]
    )
    serialized = json.dumps(item.as_dict())
    for text in ("person-placeholder", "commentary-placeholder"):
        assert text not in serialized
