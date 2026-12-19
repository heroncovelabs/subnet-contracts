from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.resident_digest_composer import (
    DigestInput,
    compose_resident_digest_html,
    compose_resident_digest_md,
)

GENERATED = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)
RETRIEVED = "2026-12-20T23:15:00Z"
SOURCE = "https://springfield.example.gov/meetings/cc-2026-12-22"


def _meeting(**overrides):
    base = {
        "body": "City Council",
        "starts_at": "2026-12-22T18:30:00-05:00",
        "location": "City Hall, 100 Main St, Room 201",
        "remote_url": "https://springfield.example.gov/live/cc",
        "source_url": SOURCE,
        "retrieved_at": RETRIEVED,
    }
    base.update(overrides)
    return base


def _agenda(**overrides):
    base = {
        "item_id": "2026-101",
        "title": "Resurfacing contract for Elm Street",
        "body": "City Council",
        "meeting_date": "2026-12-22",
        "source_url": "https://springfield.example.gov/agenda/2026-101",
        "retrieved_at": RETRIEVED,
    }
    base.update(overrides)
    return base


def _vote(**overrides):
    base = {
        "item_id": "ORD-2026-55",
        "body": "City Council",
        "vote_date": "2026-12-15",
        "result": "Adopted",
        "yes": 5,
        "no": 2,
        "abstain": 0,
        "absent": 0,
        "source_url": "https://springfield.example.gov/votes/ord-2026-55",
        "retrieved_at": RETRIEVED,
    }
    base.update(overrides)
    return base


def _deadline(**overrides):
    base = {
        "title": "Draft Parks Master Plan",
        "closes_at": "2026-12-24T17:00:00-05:00",
        "comment_url": "https://springfield.example.gov/comment/parks",
        "source_url": "https://springfield.example.gov/notices/parks-plan",
        "retrieved_at": RETRIEVED,
    }
    base.update(overrides)
    return base


def _input(**overrides):
    base = {
        "jurisdiction": "Springfield, IL",
        "week_start": date(2026, 12, 21),
        "generated_at": GENERATED,
        "meetings": [_meeting()],
        "agenda_items": [_agenda()],
        "votes": [_vote()],
        "comment_deadlines": [_deadline()],
    }
    base.update(overrides)
    return DigestInput(**base)


def test_markdown_happy_path_exact_output():
    assert compose_resident_digest_md(_input()) == (
        "# Weekly public-record digest: Springfield, IL\n"
        "\n"
        "Week of Mon 2026-12-21 to Sun 2026-12-27. Generated Mon 2026-12-21 06:00 UTC.\n"
        "\n"
        "## Upcoming meetings (1)\n"
        "\n"
        "- **City Council**\n"
        "  - When: Tue 2026-12-22 18:30 UTC-05:00\n"
        "  - Location: City Hall, 100 Main St, Room 201\n"
        "  - Remote access: <https://springfield.example.gov/live/cc>\n"
        f"  - Source: <{SOURCE}>\n"
        "  - Source retrieved: Sun 2026-12-20 23:15 UTC\n"
        "\n"
        "## New agenda items (1)\n"
        "\n"
        "- **2026-101: Resurfacing contract for Elm Street**\n"
        "  - Body: City Council\n"
        "  - Meeting date: Tue 2026-12-22\n"
        "  - Source: <https://springfield.example.gov/agenda/2026-101>\n"
        "  - Source retrieved: Sun 2026-12-20 23:15 UTC\n"
        "\n"
        "## Recorded votes (1)\n"
        "\n"
        "- **ORD-2026-55**\n"
        "  - Body: City Council\n"
        "  - Vote date: Tue 2026-12-15\n"
        "  - Result: Adopted\n"
        "  - Tally: Yes 5, No 2, Abstain 0, Absent 0\n"
        "  - Source: <https://springfield.example.gov/votes/ord-2026-55>\n"
        "  - Source retrieved: Sun 2026-12-20 23:15 UTC\n"
        "\n"
        "## Public-comment deadlines closing this week (1)\n"
        "\n"
        "- **Draft Parks Master Plan**\n"
        "  - Comments close: Thu 2026-12-24 17:00 UTC-05:00\n"
        "  - Submit comments: <https://springfield.example.gov/comment/parks>\n"
        "  - Source: <https://springfield.example.gov/notices/parks-plan>\n"
        "  - Source retrieved: Sun 2026-12-20 23:15 UTC\n"
    )


def test_html_happy_path_contains_links_and_freshness():
    out = compose_resident_digest_html(_input())
    assert out.startswith('<article class="resident-digest">\n')
    assert out.endswith("</article>\n")
    assert "<h1>Weekly public-record digest: Springfield, IL</h1>" in out
    assert "<h2>Upcoming meetings (1)</h2>" in out
    assert f'<li>Source: <a href="{SOURCE}">{SOURCE}</a></li>' in out
    assert (
        '<li>Remote access: <a href="https://springfield.example.gov/live/cc">'
        "https://springfield.example.gov/live/cc</a></li>"
    ) in out
    assert "<li>Location: City Hall, 100 Main St, Room 201</li>" in out
    assert out.count("<li>Source retrieved: Sun 2026-12-20 23:15 UTC</li>") == 4
    assert "<li>Tally: Yes 5, No 2, Abstain 0, Absent 0</li>" in out


def test_output_is_deterministic_regardless_of_input_order():
    meetings = [
        _meeting(body="Planning Commission", starts_at="2026-12-23T19:00:00-05:00"),
        _meeting(),
    ]
    votes = [_vote(item_id="RES-9", vote_date="2026-12-16"), _vote()]
    first = _input(meetings=meetings, votes=votes)
    second = _input(meetings=list(reversed(meetings)), votes=list(reversed(votes)))
    md = compose_resident_digest_md(first)
    assert md == compose_resident_digest_md(second)
    assert compose_resident_digest_html(first) == compose_resident_digest_html(second)
    assert md.index("**City Council**") < md.index("**Planning Commission**")
    assert md.index("**ORD-2026-55**") < md.index("**RES-9**")


def test_meetings_outside_week_are_excluded():
    data = _input(
        meetings=[
            _meeting(body="Before", starts_at="2026-12-20T23:59:00Z"),
            _meeting(body="First minute", starts_at="2026-12-21T00:00:00Z"),
            _meeting(body="Last minute", starts_at="2026-12-27T23:59:00Z"),
            _meeting(body="After", starts_at="2026-12-28T00:00:00Z"),
        ]
    )
    md = compose_resident_digest_md(data)
    assert "## Upcoming meetings (2)" in md
    assert "First minute" in md and "Last minute" in md
    assert "Before" not in md and "After" not in md


def test_week_window_uses_local_calendar_date():
    data = _input(
        meetings=[
            _meeting(body="Sunday evening", starts_at="2026-12-27T19:00:00-08:00"),
            _meeting(body="Next Monday", starts_at="2026-12-28T00:30:00+01:00"),
        ]
    )
    md = compose_resident_digest_md(data)
    assert "## Upcoming meetings (1)" in md
    assert "Sunday evening" in md and "Next Monday" not in md


def test_deadlines_already_closed_or_beyond_week_are_excluded():
    data = _input(
        generated_at=datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc),
        comment_deadlines=[
            _deadline(title="Closed yesterday", closes_at="2026-12-22T17:00:00Z"),
            _deadline(title="Open today", closes_at="2026-12-23T17:00:00Z"),
            _deadline(title="Next week", closes_at="2026-12-29T17:00:00Z"),
        ],
    )
    md = compose_resident_digest_md(data)
    assert "## Public-comment deadlines closing this week (1)" in md
    assert "Open today" in md
    assert "Closed yesterday" not in md and "Next week" not in md


def test_empty_sections_render_placeholder():
    data = _input(meetings=[], agenda_items=[], votes=[], comment_deadlines=[])
    md = compose_resident_digest_md(data)
    assert md.count("None recorded for this period.") == 4
    assert "## Recorded votes (0)" in md
    out = compose_resident_digest_html(data)
    assert out.count("<p>None recorded for this period.</p>") == 4
    assert "<ul>" not in out


def test_default_sections_are_empty():
    data = DigestInput("Springfield, IL", date(2026, 12, 21), GENERATED)
    assert compose_resident_digest_md(data).count("None recorded for this period.") == 4


def test_optional_meeting_and_deadline_fields_are_omitted():
    data = _input(
        meetings=[_meeting(location=None, remote_url=None)],
        comment_deadlines=[_deadline(comment_url=None)],
    )
    md = compose_resident_digest_md(data)
    assert "Location:" not in md
    assert "Remote access:" not in md
    assert "Submit comments:" not in md


def test_partial_and_missing_tallies():
    keys = ("yes", "no", "abstain", "absent")
    data = _input(
        votes=[
            _vote(abstain=None, absent=None),
            _vote(item_id="RES-1", **dict.fromkeys(keys)),
        ]
    )
    md = compose_resident_digest_md(data)
    assert "  - Tally: Yes 5, No 2\n" in md
    assert md.count("Tally:") == 1


def test_extra_fields_such_as_commentary_are_never_rendered():
    data = _input(
        meetings=[_meeting(summary="A controversial and wasteful proposal")],
        votes=[_vote(notes="Council caved to special interests")],
    )
    md = compose_resident_digest_md(data)
    html_out = compose_resident_digest_html(data)
    for phrase in ("controversial", "wasteful", "caved"):
        assert phrase not in md
        assert phrase not in html_out


def test_html_escapes_untrusted_text():
    data = _input(agenda_items=[_agenda(title='<script>alert("x")</script> & more')])
    out = compose_resident_digest_html(data)
    assert "<script>" not in out
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; more" in out


def test_markdown_escapes_formatting_characters():
    data = _input(agenda_items=[_agenda(title="Fund *all* [parks]_now")])
    md = compose_resident_digest_md(data)
    assert "Fund \\*all\\* \\[parks\\]\\_now" in md


def test_whitespace_in_text_is_collapsed():
    location = " " * 2 + "City" + " " * 3 + "Hall" + " " * 2
    data = _input(meetings=[_meeting(location=location)])
    assert "  - Location: City Hall\n" in compose_resident_digest_md(data)


def test_accepts_datetime_objects_and_preserves_local_offset():
    est = timezone(timedelta(hours=-5))
    data = _input(
        meetings=[
            _meeting(
                starts_at=datetime(2026, 12, 22, 18, 30, tzinfo=est),
                retrieved_at=datetime(2026, 12, 20, 23, 15, tzinfo=timezone.utc),
            )
        ]
    )
    assert compose_resident_digest_md(data) == compose_resident_digest_md(_input())


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"source_url": None}, r"meetings\[0\]\.source_url: is required"),
        ({"source_url": "http://insecure.example.gov/x"}, "must be an https:// URL"),
        ({"remote_url": "https://example.gov/a b"}, "remote_url: must be an https:// URL"),
        ({"retrieved_at": None}, "retrieved_at: must be a non-empty string"),
        ({"retrieved_at": "2026-12-20T23:15:00"}, "retrieved_at: must include a UTC offset"),
        ({"starts_at": "next Tuesday"}, "starts_at: must be an ISO 8601 timestamp"),
        ({"body": "   "}, r"meetings\[0\]\.body: must be a non-empty string"),
        ({"location": "Room\n201"}, "location: must not contain control characters"),
    ],
)
def test_invalid_meeting_fields_raise(overrides, message):
    with pytest.raises(ValueError, match=message):
        compose_resident_digest_md(_input(meetings=[_meeting(**overrides)]))


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"yes": -1}, r"votes\[0\]\.yes: must be a non-negative integer"),
        ({"no": True}, r"votes\[0\]\.no: must be a non-negative integer"),
        ({"absent": "2"}, r"votes\[0\]\.absent: must be a non-negative integer"),
        ({"vote_date": "2026-12-15T10:00:00Z"}, "vote_date: must be an ISO 8601 date"),
        ({"vote_date": datetime(2026, 12, 15)}, "vote_date: must be a date, not a datetime"),
        ({"result": ""}, "result: must be a non-empty string"),
    ],
)
def test_invalid_vote_fields_raise(overrides, message):
    with pytest.raises(ValueError, match=message):
        compose_resident_digest_html(_input(votes=[_vote(**overrides)]))


def test_invalid_collections_raise():
    with pytest.raises(ValueError, match="agenda_items: must be an iterable of objects"):
        compose_resident_digest_md(_input(agenda_items=_agenda()))
    with pytest.raises(ValueError, match=r"comment_deadlines\[0\]: must be an object"):
        compose_resident_digest_md(_input(comment_deadlines=["not a record"]))


def test_invalid_top_level_fields_raise():
    with pytest.raises(ValueError, match="jurisdiction: must be a non-empty string"):
        compose_resident_digest_md(_input(jurisdiction=" "))
    with pytest.raises(ValueError, match="generated_at: must include a UTC offset"):
        compose_resident_digest_md(_input(generated_at=datetime(2026, 12, 21)))
    with pytest.raises(ValueError, match="week_start: must be an ISO 8601 date"):
        compose_resident_digest_md(_input(week_start="Dec 21"))
    with pytest.raises(TypeError, match="data: must be a DigestInput"):
        compose_resident_digest_md({"jurisdiction": "Springfield, IL"})


def test_digest_input_is_frozen():
    data = _input()
    with pytest.raises(AttributeError):
        data.jurisdiction = "Elsewhere"
    assert replace(data, jurisdiction="Shelbyville").jurisdiction == "Shelbyville"
