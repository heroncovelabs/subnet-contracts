from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.material_change_alerts import (
    build_material_change_alerts,
    render_alert,
)

NOW = "2026-03-01T12:00:00Z"


def _agenda(**overrides):
    change = {
        "kind": "agenda_posted",
        "id": "cc-2026-03-05",
        "body": "City Council",
        "title": "Regular Meeting",
        "meeting_at": "2026-03-05T18:00:00-05:00",
        "source_url": "https://city.example.gov/agendas/2026-03-05.pdf?v=2#page=1",
    }
    change.update(overrides)
    return change


def _reschedule(**overrides):
    change = {
        "kind": "hearing_rescheduled",
        "id": "zb-114",
        "body": "Zoning Board",
        "title": "Variance hearing 114",
        "previous_at": "2026-03-03T23:00:00Z",
        "new_at": "2026-03-10T23:00:00Z",
        "source_url": "https://city.example.gov/hearings/114",
    }
    change.update(overrides)
    return change


def _deadline(**overrides):
    change = {
        "kind": "comment_deadline",
        "id": "rule-7",
        "body": "Planning Department",
        "title": "Draft parking rule",
        "deadline": "2026-03-03T17:30:00Z",
        "source_url": "https://city.example.gov/comments/rule-7",
    }
    change.update(overrides)
    return change


def _vote(**overrides):
    change = {
        "kind": "vote_recorded",
        "id": "ord-2026-12",
        "body": "City Council",
        "title": "Ordinance 2026-12",
        "result": "Passed",
        "yes": 5,
        "no": 2,
        "abstain": 1,
        "voted_at": "2026-02-28T20:00:00Z",
        "source_url": "https://city.example.gov/votes/ord-2026-12",
    }
    change.update(overrides)
    return change


def test_agenda_alert_text_and_exact_link():
    alert = render_alert(_agenda(), NOW)
    assert alert["subject"] == "New agenda posted: City Council — Regular Meeting"
    assert alert["text"] == (
        "New agenda posted: City Council — Regular Meeting\n"
        "Meeting: 2026-03-05 23:00 UTC\n"
        "Source: https://city.example.gov/agendas/2026-03-05.pdf?v=2#page=1\n"
    )
    assert alert["source_url"] == "https://city.example.gov/agendas/2026-03-05.pdf?v=2#page=1"
    assert alert["when_utc"] == "2026-03-05T23:00:00Z"


def test_agenda_alert_html_escapes_content_and_link():
    alert = render_alert(_agenda(title="Budget <draft> & more"), NOW)
    html = alert["html"]
    assert html.startswith('<div class="material-change-alert" data-kind="agenda_posted">')
    assert "Budget &lt;draft&gt; &amp; more" in html
    assert "<draft>" not in html
    assert (
        '<a href="https://city.example.gov/agendas/2026-03-05.pdf?v=2#page=1">'
        "https://city.example.gov/agendas/2026-03-05.pdf?v=2#page=1</a>"
    ) in html


def test_html_link_quotes_are_escaped():
    alert = render_alert(_agenda(source_url='https://x.example/a?q="b"&c=1'), NOW)
    assert 'href="https://x.example/a?q=&quot;b&quot;&amp;c=1"' in alert["html"]
    assert alert["text"].endswith('Source: https://x.example/a?q="b"&c=1\n')


def test_reschedule_shows_old_and_new_times():
    alert = render_alert(_reschedule(), NOW)
    assert "Was: 2026-03-03 23:00 UTC\nNow: 2026-03-10 23:00 UTC\n" in alert["text"]
    assert "<li>Was: 2026-03-03 23:00 UTC</li><li>Now: 2026-03-10 23:00 UTC</li>" in alert["html"]
    assert alert["when_utc"] == "2026-03-10T23:00:00Z"


def test_reschedule_to_same_instant_rejected():
    with pytest.raises(ValueError, match="new_at"):
        render_alert(_reschedule(new_at="2026-03-03T18:00:00-05:00"), NOW)


def test_comment_deadline_reports_remaining_time():
    alert = render_alert(_deadline(), NOW)
    assert "Comments close: 2026-03-03 17:30 UTC\nTime remaining: 2d 5h\n" in alert["text"]
    soon = render_alert(_deadline(deadline="2026-03-01T15:45:00Z"), NOW)
    assert "Time remaining: 3h 45m" in soon["text"]


def test_closed_comment_deadline_rejected_by_render():
    with pytest.raises(ValueError, match="closed"):
        render_alert(_deadline(deadline="2026-03-01T11:59:59Z"), NOW)


def test_vote_tally_with_and_without_abstentions():
    alert = render_alert(_vote(), NOW)
    assert "Result: Passed (5-2-1)" in alert["text"]
    no_abstain = _vote()
    del no_abstain["abstain"]
    assert "Result: Passed (5-2)\n" in render_alert(no_abstain, NOW)["text"]


def test_vote_without_timestamp_uses_now():
    change = _vote()
    del change["voted_at"]
    assert render_alert(change, NOW)["when_utc"] == "2026-03-01T12:00:00Z"


@pytest.mark.parametrize("field,value", [("yes", -1), ("no", True), ("abstain", 1.5), ("yes", "5")])
def test_vote_counts_must_be_non_negative_ints(field, value):
    with pytest.raises(ValueError, match=field):
        render_alert(_vote(**{field: value}), NOW)


@pytest.mark.parametrize(
    "overrides,label",
    [
        ({"kind": "minutes_posted"}, "kind"),
        ({"id": "  "}, "id"),
        ({"body": None}, "body"),
        ({"title": ""}, "title"),
        ({"source_url": "http://city.example.gov/a"}, "source_url"),
        ({"source_url": "https://"}, "source_url"),
        ({"source_url": "https://city.example.gov/a b"}, "source_url"),
        ({"meeting_at": "2026-03-05T18:00:00"}, "meeting_at"),
        ({"meeting_at": "next tuesday"}, "meeting_at"),
    ],
)
def test_invalid_fields_rejected(overrides, label):
    with pytest.raises(ValueError, match=label):
        render_alert(_agenda(**overrides), NOW)


def test_render_rejects_non_mapping():
    with pytest.raises(ValueError, match="change"):
        render_alert(["agenda_posted"], NOW)


def test_whitespace_normalized_and_kind_case_insensitive():
    alert = render_alert(_agenda(kind="Agenda_Posted", title="  Regular \n Meeting "), NOW)
    assert alert["kind"] == "agenda_posted"
    assert alert["subject"].endswith("— Regular Meeting")


def test_datetime_inputs_accepted():
    now = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)
    meeting = datetime(2026, 3, 5, 18, tzinfo=timezone(timedelta(hours=-5)))
    alert = render_alert(_agenda(meeting_at=meeting), now)
    assert alert["when_utc"] == "2026-03-05T23:00:00Z"


def test_build_sorts_and_filters_deadlines():
    alerts = build_material_change_alerts(
        [
            _agenda(),
            _reschedule(),
            _deadline(),
            _deadline(id="far", deadline="2026-03-20T00:00:00Z"),
            _deadline(id="closed", deadline="2026-02-01T00:00:00Z"),
            _vote(),
        ],
        NOW,
    )
    assert [(a["kind"], a["id"]) for a in alerts] == [
        ("vote_recorded", "ord-2026-12"),
        ("comment_deadline", "rule-7"),
        ("agenda_posted", "cc-2026-03-05"),
        ("hearing_rescheduled", "zb-114"),
    ]


def test_build_deadline_window_is_configurable_and_inclusive():
    exactly_one_day = _deadline(deadline="2026-03-02T12:00:00Z")
    assert len(build_material_change_alerts([exactly_one_day], NOW, deadline_window_s=86_400)) == 1
    assert build_material_change_alerts([exactly_one_day], NOW, deadline_window_s=86_399) == []
    at_now = _deadline(deadline=NOW)
    assert "Time remaining: 0h 0m" in build_material_change_alerts([at_now], NOW)[0]["text"]


def test_build_ties_break_by_kind_then_id():
    when = "2026-03-05T23:00:00Z"
    alerts = build_material_change_alerts(
        [_reschedule(id="b", new_at=when), _agenda(id="z", meeting_at=when), _agenda(id="a", meeting_at=when)],
        NOW,
    )
    assert [(a["kind"], a["id"]) for a in alerts] == [
        ("agenda_posted", "a"),
        ("agenda_posted", "z"),
        ("hearing_rescheduled", "b"),
    ]


def test_build_collapses_duplicates_and_rejects_conflicts():
    assert len(build_material_change_alerts([_agenda(), _agenda()], NOW)) == 1
    with pytest.raises(ValueError, match="conflicting"):
        build_material_change_alerts([_agenda(), _agenda(title="Special Meeting")], NOW)


def test_build_is_deterministic_regardless_of_input_order():
    changes = [_vote(), _agenda(), _deadline(), _reschedule()]
    assert build_material_change_alerts(changes, NOW) == build_material_change_alerts(changes[::-1], NOW)


def test_build_empty_input():
    assert build_material_change_alerts([], NOW) == []


@pytest.mark.parametrize("bad", ["agenda", b"agenda", {"kind": "agenda_posted"}])
def test_build_rejects_non_iterable_of_changes(bad):
    with pytest.raises(ValueError, match="changes"):
        build_material_change_alerts(bad, NOW)


@pytest.mark.parametrize("window", [-1, True, 1.5])
def test_build_rejects_bad_window(window):
    with pytest.raises(ValueError, match="deadline_window_s"):
        build_material_change_alerts([], NOW, deadline_window_s=window)


def test_build_rejects_naive_now():
    with pytest.raises(ValueError, match="now_utc"):
        build_material_change_alerts([], "2026-03-01T12:00:00")
