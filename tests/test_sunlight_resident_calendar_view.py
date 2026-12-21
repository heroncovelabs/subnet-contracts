import json
from datetime import datetime, timezone

import pytest

from subnet_contracts.sunlight.resident_calendar_view import (
    DEFAULT_HORIZON_DAYS,
    EVENT_KINDS,
    build_resident_calendar,
    render_resident_calendar,
    render_resident_calendar_html,
    render_resident_calendar_json,
)

NOW = "2026-03-01T12:00:00Z"


def _tuxedo_entries():
    return [
        {
            "jurisdiction_id": "ny-village-tuxedo-park",
            "kind": "meeting",
            "title": "Village Board of Trustees",
            "start": "2026-03-03T19:30:00-05:00",
            "end": "2026-03-03T21:00:00-05:00",
            "location": "Village Hall, 1 Tuxedo Park",
            "agenda_url": "https://records.example.gov/village/agenda",
            "agenda_changed": True,
            "change_summary": "Item 4 added",
            "event_id": "village-2026-03-03",
        },
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "kind": "hearing",
            "title": "Public hearing on zoning amendment",
            "start": "2026-03-03T18:00:00-05:00",
            "location": "Town Hall",
            "remote_url": "https://zoom.example.gov/j/1234",
            "agenda_url": "https://records.example.gov/town/agenda",
        },
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "kind": "comment_deadline",
            "title": "Written comment deadline: zoning amendment",
            "start": "2026-03-10T17:00:00-04:00",
            "agenda_url": "https://records.example.gov/town/docket",
        },
    ]


def _cb7_entries():
    return [
        {
            "jurisdiction_id": "ny-nyc-cb7-upper-west-side",
            "kind": "meeting",
            "title": "CB7 Full Board",
            "start": "2026-03-05T18:30:00-05:00",
            "location": "Community Board 7 office",
            "remote_url": "https://zoom.example.gov/j/777",
        },
        {
            "jurisdiction_id": "ny-nyc-city-council",
            "kind": "hearing",
            "title": "City Council hearing on land use",
            "start": "2026-03-05T10:00:00-05:00",
            "location": "City Hall",
            "agenda_changed": True,
        },
    ]


# --------------------------------------------------------------------------
# happy paths
# --------------------------------------------------------------------------
def test_merges_overlapping_jurisdictions_sorted_by_start():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    assert view["event_count"] == 3
    assert [e["jurisdiction_id"] for e in view["events"]] == [
        "ny-town-tuxedo",
        "ny-village-tuxedo-park",
        "ny-town-tuxedo",
    ]
    assert [e["kind"] for e in view["events"]] == [
        "hearing",
        "meeting",
        "comment_deadline",
    ]
    assert [j["jurisdiction_id"] for j in view["jurisdictions"]] == [
        "ny-town-tuxedo",
        "ny-village-tuxedo-park",
    ]
    assert view["jurisdictions"][0]["name"] == "Town of Tuxedo"
    assert view["generated_at"] == "2026-03-01T12:00:00Z"


def test_event_fields_include_time_location_remote_link_and_badges():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    hearing = view["events"][0]
    assert hearing["start_utc"] == "2026-03-03T23:00:00Z"
    assert hearing["local_date"] == "2026-03-03"
    assert hearing["local_time"] == "18:00"
    assert hearing["location"] == "Town Hall"
    assert hearing["remote_url"] == "https://zoom.example.gov/j/1234"
    assert hearing["agenda_url"] == "https://records.example.gov/town/agenda"
    assert hearing["agenda_changed"] is False
    assert hearing["badges"] == ["Public hearing", "Remote option"]

    meeting = view["events"][1]
    assert meeting["local_end_time"] == "21:00"
    assert meeting["agenda_changed"] is True
    assert meeting["change_summary"] == "Item 4 added"
    assert meeting["badges"] == ["Public meeting", "Agenda changed"]


def test_days_grouping_uses_local_calendar_day():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    assert [d["date"] for d in view["days"]] == ["2026-03-03", "2026-03-10"]
    assert view["days"][0]["weekday"] == "Tuesday"
    assert len(view["days"][0]["events"]) == 2
    assert len(view["days"][1]["events"]) == 1


def test_badge_counts_per_jurisdiction():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    assert view["badge_count"] == 1
    assert view["badges_by_jurisdiction"] == {
        "ny-town-tuxedo": 0,
        "ny-village-tuxedo-park": 1,
    }


def test_manhattan_cb7_and_city_council_merge():
    view = build_resident_calendar(_cb7_entries(), now=NOW)
    assert view["event_count"] == 2
    assert [e["title"] for e in view["events"]] == [
        "City Council hearing on land use",
        "CB7 Full Board",
    ]
    assert view["badge_count"] == 1
    assert view["badges_by_jurisdiction"] == {
        "ny-nyc-city-council": 1,
        "ny-nyc-cb7-upper-west-side": 0,
    }


def test_jurisdiction_filter_restricts_view():
    view = build_resident_calendar(
        _tuxedo_entries(), now=NOW, jurisdiction_ids=["ny-village-tuxedo-park"]
    )
    assert view["event_count"] == 1
    assert view["excluded"]["not_selected"] == 2
    assert [j["jurisdiction_id"] for j in view["jurisdictions"]] == [
        "ny-village-tuxedo-park"
    ]


def test_unknown_filter_jurisdiction_raises_key_error():
    with pytest.raises(KeyError):
        build_resident_calendar(
            _tuxedo_entries(), now=NOW, jurisdiction_ids=["ny-nowhere"]
        )


def test_horizon_days_bounds_window():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW, horizon_days=3)
    assert view["event_count"] == 2
    assert view["excluded"]["beyond_horizon"] == 1
    assert view["window"]["end_utc"] == "2026-03-04T12:00:00Z"


def test_horizon_none_keeps_everything_upcoming():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW, horizon_days=None)
    assert view["event_count"] == 3
    assert view["window"]["end_utc"] is None
    assert view["window"]["horizon_days"] is None


def test_default_horizon_is_thirty_days():
    assert DEFAULT_HORIZON_DAYS == 30
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    assert view["window"]["horizon_days"] == 30


def test_past_events_excluded_unless_requested():
    entries = _tuxedo_entries() + [
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "kind": "meeting",
            "title": "Past Town Board",
            "start": "2026-02-01T19:00:00-05:00",
        }
    ]
    view = build_resident_calendar(entries, now=NOW)
    assert view["event_count"] == 3
    assert view["excluded"]["past"] == 1

    with_past = build_resident_calendar(entries, now=NOW, include_past=True)
    assert with_past["event_count"] == 4
    assert with_past["events"][0]["title"] == "Past Town Board"


def test_duplicate_entries_collapse():
    entries = _tuxedo_entries()
    view = build_resident_calendar(entries + [dict(entries[0])], now=NOW)
    assert view["event_count"] == 3


def test_conflicting_duplicate_event_id_raises():
    entries = _tuxedo_entries()
    conflicting = dict(entries[0])
    conflicting["title"] = "Village Board of Trustees (rescheduled)"
    with pytest.raises(ValueError):
        build_resident_calendar(entries + [conflicting], now=NOW)


def test_empty_input_renders_empty_view():
    view = build_resident_calendar([], now=NOW)
    assert view["event_count"] == 0
    assert view["days"] == []
    assert view["events"] == []
    assert view["jurisdictions"] == []
    assert view["badge_count"] == 0
    page = render_resident_calendar_html(view)
    assert "No upcoming public items" in page


def test_accepts_datetime_now_and_aware_datetimes():
    entries = [
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "kind": "meeting",
            "title": "Town Board",
            "start": datetime(2026, 3, 4, 19, 0, tzinfo=timezone.utc),
        }
    ]
    view = build_resident_calendar(
        entries, now=datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    )
    assert view["event_count"] == 1
    assert view["events"][0]["start_utc"] == "2026-03-04T19:00:00Z"


def test_timezone_argument_changes_local_day():
    entries = [
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "kind": "meeting",
            "title": "Late meeting",
            "start": "2026-03-04T02:00:00Z",
        }
    ]
    ny = build_resident_calendar(entries, now=NOW)
    utc = build_resident_calendar(entries, now=NOW, timezone_name="UTC")
    assert ny["events"][0]["local_date"] == "2026-03-03"
    assert utc["events"][0]["local_date"] == "2026-03-04"
    assert utc["window"]["timezone"] == "UTC"


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------
def test_json_render_is_stable_and_round_trips():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    text = render_resident_calendar_json(view)
    assert json.loads(text) == view
    assert text == render_resident_calendar_json(
        build_resident_calendar(_tuxedo_entries(), now=NOW)
    )


def test_html_render_contains_events_links_and_badges():
    view = build_resident_calendar(_tuxedo_entries(), now=NOW)
    page = render_resident_calendar_html(view)
    assert page.startswith("<!DOCTYPE html>")
    assert "<title>My Calendar</title>" in page
    assert "Village Board of Trustees" in page
    assert "Public hearing on zoning amendment" in page
    assert "Village Hall, 1 Tuxedo Park" in page
    assert 'href="https://zoom.example.gov/j/1234"' in page
    assert 'href="https://records.example.gov/village/agenda"' in page
    assert "badge-changed" in page
    assert "Agenda changed" in page
    assert "Item 4 added" in page
    assert 'data-date="2026-03-03"' in page
    assert 'data-jurisdiction="ny-town-tuxedo"' in page
    assert page == render_resident_calendar_html(view)


def test_html_escapes_untrusted_text():
    entries = [
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "kind": "meeting",
            "title": '<script>alert("x")</script>',
            "start": "2026-03-04T19:00:00Z",
            "location": "Hall & Annex",
        }
    ]
    page = render_resident_calendar_html(build_resident_calendar(entries, now=NOW))
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "Hall &amp; Annex" in page


def test_render_resident_calendar_returns_view_json_and_html():
    result = render_resident_calendar(_tuxedo_entries(), now=NOW)
    assert set(result) == {"view", "json", "html"}
    assert json.loads(result["json"]) == result["view"]
    assert "Village Board of Trustees" in result["html"]


def test_custom_title_appears_in_both_renders():
    result = render_resident_calendar(
        _tuxedo_entries(), now=NOW, title="Tuxedo Park &amp; Town"
    )
    assert result["view"]["title"] == "Tuxedo Park &amp; Town"
    assert "Tuxedo Park &amp;amp; Town" in result["html"]


# --------------------------------------------------------------------------
# validation / edge cases
# --------------------------------------------------------------------------
def test_event_kinds_constant():
    assert EVENT_KINDS == ("meeting", "hearing", "comment_deadline")


@pytest.mark.parametrize(
    "entry, error",
    [
        ({"kind": "meeting", "title": "x", "start": NOW}, ValueError),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "party",
                "title": "x",
                "start": NOW,
            },
            ValueError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "   ",
                "start": NOW,
            },
            ValueError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "x",
                "start": "2026-03-04T19:00:00",
            },
            ValueError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "x",
                "start": "not-a-date",
            },
            ValueError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "x",
                "start": "2026-03-04T19:00:00Z",
                "end": "2026-03-04T18:00:00Z",
            },
            ValueError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "x",
                "start": "2026-03-04T19:00:00Z",
                "remote_url": "ftp://example.gov/x",
            },
            ValueError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "x",
                "start": "2026-03-04T19:00:00Z",
                "agenda_changed": "yes",
            },
            TypeError,
        ),
        (
            {
                "jurisdiction_id": "ny-town-tuxedo",
                "kind": "meeting",
                "title": "x",
                "start": 12345,
            },
            TypeError,
        ),
        ("not-a-mapping", TypeError),
    ],
)
def test_invalid_entries_raise(entry, error):
    with pytest.raises(error):
        build_resident_calendar([entry], now=NOW)


def test_unknown_jurisdiction_raises_key_error():
    with pytest.raises(KeyError):
        build_resident_calendar(
            [
                {
                    "jurisdiction_id": "ny-nowhere",
                    "kind": "meeting",
                    "title": "x",
                    "start": "2026-03-04T19:00:00Z",
                }
            ],
            now=NOW,
        )


def test_naive_now_rejected():
    with pytest.raises(ValueError):
        build_resident_calendar([], now="2026-03-01T12:00:00")


def test_negative_horizon_rejected():
    with pytest.raises(ValueError):
        build_resident_calendar([], now=NOW, horizon_days=-1)


def test_unknown_timezone_rejected():
    with pytest.raises(ValueError):
        build_resident_calendar([], now=NOW, timezone_name="Mars/Olympus")


def test_entries_must_be_iterable_of_mappings():
    with pytest.raises(TypeError):
        build_resident_calendar({"a": 1}, now=NOW)


def test_render_helpers_validate_view():
    with pytest.raises(TypeError):
        render_resident_calendar_json("nope")
    with pytest.raises(TypeError):
        render_resident_calendar_html("nope")
    with pytest.raises(ValueError):
        render_resident_calendar_html({"title": "x"})
