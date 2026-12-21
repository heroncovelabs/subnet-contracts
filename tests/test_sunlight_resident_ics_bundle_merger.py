"""Deterministic tests for the resident civic .ics bundle merger."""

import pytest

from subnet_contracts.sunlight.resident_ics_bundle_merger import merge_ics_feeds


def _calendar(*events, header=()):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//Feed//EN", *header]
    for event in events:
        lines += ["BEGIN:VEVENT", *event, "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _event(*extra, uid="town-1", summary="Town Council Meeting", start="DTSTART:20260310T230000Z"):
    return [f"UID:{uid}", "DTSTAMP:20260301T120000Z", start, f"SUMMARY:{summary}", *extra]


def _vevents(output):
    blocks, current = [], None
    for line in output.replace("\r\n ", "").split("\r\n"):
        if line == "BEGIN:VEVENT":
            current = []
        elif line == "END:VEVENT":
            blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)
    return blocks


def _props(block, name):
    return [line.split(":", 1)[1] for line in block if line.split(":", 1)[0].split(";")[0] == name]


def _prop(block, name):
    values = _props(block, name)
    return values[0] if values else None


def test_single_feed_renders_rfc5545_calendar():
    output = merge_ics_feeds([_calendar(_event("DTEND:20260311T010000Z"))])
    assert output.endswith("\r\n")
    lines = output.split("\r\n")[:-1]
    assert lines[:7] == [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sunlight on Government//Resident Civic Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:My Civic Calendar",
        "X-WR-TIMEZONE:UTC",
    ]
    assert lines[-1] == "END:VCALENDAR"
    (event,) = _vevents(output)
    assert _prop(event, "DTSTART") == "20260310T230000Z"
    assert _prop(event, "DTEND") == "20260311T010000Z"
    assert _prop(event, "DTSTAMP") == "20260301T120000Z"
    assert _prop(event, "SUMMARY") == "Town Council Meeting"
    assert _prop(event, "UID").endswith("@resident-calendar.sunlight.subnet-contracts")


def test_custom_calendar_name_is_escaped():
    output = merge_ics_feeds([], calendar_name="Home; Town, County")
    assert "X-WR-CALNAME:Home\\; Town\\, County\r\n" in output
    assert _vevents(output) == []


def test_tzid_times_are_converted_to_utc_across_dst():
    winter = _event(
        "DTEND;TZID=America/New_York:20260115T210000",
        uid="w",
        summary="Winter",
        start="DTSTART;TZID=America/New_York:20260115T190000",
    )
    summer = _event(
        uid="s", summary="Summer", start='DTSTART;TZID="America/New_York":20260715T190000'
    )
    events = _vevents(merge_ics_feeds([_calendar(winter, summer)]))
    assert [_prop(e, "DTSTART") for e in events] == ["20260116T000000Z", "20260715T230000Z"]
    assert _prop(events[0], "DTEND") == "20260116T020000Z"


def test_floating_times_use_feed_timezone():
    feed = _calendar(
        _event(start="DTSTART:20260310T180000"), header=["X-WR-TIMEZONE:America/Chicago"]
    )
    (event,) = _vevents(merge_ics_feeds([feed]))
    assert _prop(event, "DTSTART") == "20260310T230000Z"


def test_floating_time_without_feed_timezone_is_rejected():
    with pytest.raises(ValueError, match="floating"):
        merge_ics_feeds([_calendar(_event(start="DTSTART:20260310T180000"))])


def test_unknown_tzid_is_rejected():
    with pytest.raises(ValueError, match="unknown time zone"):
        merge_ics_feeds([_calendar(_event(start="DTSTART;TZID=Mars/Olympus:20260310T180000"))])


def test_duration_derives_dtend():
    (event,) = _vevents(merge_ics_feeds([_calendar(_event("DURATION:PT1H30M"))]))
    assert _prop(event, "DTEND") == "20260311T003000Z"


def test_all_day_events_keep_date_values():
    feed = _calendar(
        _event(
            "DTEND;VALUE=DATE:20260402",
            summary="Property tax deadline",
            start="DTSTART;VALUE=DATE:20260401",
        )
    )
    output = merge_ics_feeds([feed])
    assert "DTSTART;VALUE=DATE:20260401\r\n" in output
    assert "DTEND;VALUE=DATE:20260402\r\n" in output


def test_zero_length_event_drops_dtend_and_reversed_is_rejected():
    (event,) = _vevents(merge_ics_feeds([_calendar(_event("DTEND:20260310T230000Z"))]))
    assert _prop(event, "DTEND") is None
    with pytest.raises(ValueError, match="earlier than DTSTART"):
        merge_ics_feeds([_calendar(_event("DTEND:20260310T220000Z"))])


def test_mixed_date_and_datetime_bounds_are_rejected():
    with pytest.raises(ValueError, match="both be dates or both date-times"):
        merge_ics_feeds([_calendar(_event("DTEND;VALUE=DATE:20260312"))])


def test_cross_feed_duplicates_collapse_by_summary_and_start():
    town = _calendar(_event(uid="town-42", summary="Joint Budget Hearing"))
    county = _calendar(
        _event(
            "LOCATION:County Annex",
            uid="county-99",
            summary="  joint   BUDGET hearing ",
            start="DTSTART;TZID=America/New_York:20260310T190000",
        )
    )
    (event,) = _vevents(merge_ics_feeds([town, county]))
    assert _prop(event, "LOCATION") == "County Annex"


def test_same_uid_keeps_highest_sequence_version():
    original = _calendar(_event("LOCATION:Old Hall", uid="state-7", summary="Hearing"))
    updated = _calendar(
        _event(
            "SEQUENCE:2",
            "LOCATION:New Hall",
            uid="state-7",
            summary="Hearing (rescheduled)",
            start="DTSTART:20260312T150000Z",
        )
    )
    for feeds in ([original, updated], [updated, original]):
        (event,) = _vevents(merge_ics_feeds(feeds))
        assert _prop(event, "SUMMARY") == "Hearing (rescheduled)"
        assert _prop(event, "DTSTART") == "20260312T150000Z"
        assert _prop(event, "LOCATION") == "New Hall"
        assert _prop(event, "SEQUENCE") == "2"


def test_last_modified_breaks_sequence_ties_and_missing_fields_are_filled():
    older = _calendar(
        _event("LAST-MODIFIED:20260101T000000Z", "DESCRIPTION:Agenda attached", "DTEND:20260311T000000Z")
    )
    newer = _calendar(_event("LAST-MODIFIED:20260201T000000Z", "STATUS:CANCELLED"))
    (event,) = _vevents(merge_ics_feeds([older, newer]))
    assert _prop(event, "STATUS") == "CANCELLED"
    assert _prop(event, "DESCRIPTION") == "Agenda attached"
    assert _prop(event, "DTEND") == "20260311T000000Z"


def test_duplicate_grouping_is_transitive():
    a = _calendar(_event(uid="a", summary="Planning Board"))
    b = _calendar(_event(uid="a", summary="Planning Board Work Session"))
    c = _calendar(_event(uid="c", summary="planning board work session"))
    assert len(_vevents(merge_ics_feeds([a, b, c]))) == 1


def test_distinct_events_are_kept_and_sorted():
    feed_a = _calendar(_event(uid="late", summary="Zoning Board", start="DTSTART:20260320T230000Z"))
    feed_b = _calendar(
        _event(uid="early", summary="School Board", start="DTSTART:20260305T230000Z"),
        _event(uid="same-time", summary="Library Board", start="DTSTART:20260305T230000Z"),
    )
    events = _vevents(merge_ics_feeds([feed_a, feed_b]))
    assert [_prop(e, "SUMMARY") for e in events] == ["Library Board", "School Board", "Zoning Board"]


def test_output_and_uids_are_independent_of_feed_order():
    town = _calendar(_event(uid="town-1"), _event(uid="town-2", summary="Parks Committee"))
    county = _calendar(_event(uid="county-1", summary="TOWN COUNCIL MEETING"))
    first = merge_ics_feeds([town, county])
    assert first == merge_ics_feeds([county, town])
    uids = [_prop(e, "UID") for e in _vevents(first)]
    assert len(set(uids)) == 2


def test_uid_is_stable_when_event_is_rescheduled():
    before = _vevents(merge_ics_feeds([_calendar(_event(uid="fed-1"))]))
    after = _vevents(
        merge_ics_feeds([_calendar(_event(uid="fed-1", start="DTSTART:20260401T140000Z"))])
    )
    assert _prop(before[0], "UID") == _prop(after[0], "UID")


def test_remote_meeting_urls_are_collected_as_conference():
    town = _calendar(
        _event(
            "DESCRIPTION:Join via Zoom: https://us02web.zoom.us/j/81234567890?pwd=abc.\\nOr in person.",
            "URL:https://town.example.gov/agendas/42",
        )
    )
    county = _calendar(
        _event(
            "X-MICROSOFT-SKYPETEAMSMEETINGURL:https://teams.microsoft.com/l/meetup-join/xyz",
            "LOCATION:https://meet.google.com/abc-defg-hij",
            uid="county-5",
        )
    )
    (event,) = _vevents(merge_ics_feeds([town, county]))
    assert _props(event, "CONFERENCE") == [
        "https://meet.google.com/abc-defg-hij",
        "https://teams.microsoft.com/l/meetup-join/xyz",
        "https://us02web.zoom.us/j/81234567890?pwd=abc",
    ]
    assert _prop(event, "URL") == "https://town.example.gov/agendas/42"


def test_remote_url_used_as_url_when_none_given_and_lookalikes_ignored():
    feed = _calendar(
        _event("DESCRIPTION:https://notzoom.us/j/1 and https://zoomgov.com/j/1610000000")
    )
    (event,) = _vevents(merge_ics_feeds([feed]))
    assert _props(event, "CONFERENCE") == ["https://zoomgov.com/j/1610000000"]
    assert _prop(event, "URL") == "https://zoomgov.com/j/1610000000"


def test_folded_input_escaped_text_and_bytes_feed():
    raw = (
        "\N{ZERO WIDTH NO-BREAK SPACE}BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:x-1\n"
        "DTSTART:20260310T230000Z\nSUMMARY:Budget\\, Finance\\; and Audit\n"
        "  Committee\nDESCRIPTION:Line one\\nLine two\nBEGIN:VALARM\nACTION:DISPLAY\n"
        "TRIGGER:-PT15M\nEND:VALARM\nEND:VEVENT\nEND:VCALENDAR\n"
    )
    (event,) = _vevents(merge_ics_feeds([raw.encode("utf-8")]))
    assert _prop(event, "SUMMARY") == "Budget\\, Finance\\; and Audit Committee"
    assert _prop(event, "DESCRIPTION") == "Line one\\nLine two"
    assert _prop(event, "DTSTAMP") == "20260310T230000Z"
    assert _prop(event, "ACTION") is None


def test_long_unicode_lines_are_folded_within_75_octets():
    summary = "Comité de planificación " * 8
    output = merge_ics_feeds([_calendar(_event(summary=summary))])
    assert all(len(line.encode("utf-8")) <= 75 for line in output.split("\r\n"))
    (event,) = _vevents(output)
    assert _prop(event, "SUMMARY") == summary.strip()


def test_recurring_events_are_rejected():
    with pytest.raises(ValueError, match="RRULE"):
        merge_ics_feeds([_calendar(_event("RRULE:FREQ=MONTHLY;BYDAY=2TU"))])


@pytest.mark.parametrize(
    "feed, message",
    [
        ("BEGIN:VEVENT\r\nEND:VEVENT\r\n", "not a VCALENDAR"),
        ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20260310T230000Z\r\n", "missing END:VEVENT"),
        ("BEGIN:VCALENDAR\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", "unbalanced"),
        ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n", "DTSTART"),
        ("BEGIN:VCALENDAR\r\nno colon here\r\nEND:VCALENDAR\r\n", "malformed"),
    ],
)
def test_malformed_feeds_are_rejected(feed, message):
    with pytest.raises(ValueError, match=message):
        merge_ics_feeds([feed])


@pytest.mark.parametrize(
    "line, message",
    [
        ("DTEND:2026-03-10", "not a valid date"),
        ("DURATION:1H", "not a valid duration"),
        ("SEQUENCE:-1", "SEQUENCE"),
    ],
)
def test_malformed_event_values_are_rejected(line, message):
    with pytest.raises(ValueError, match=message):
        merge_ics_feeds([_calendar(_event(line))])


def test_invalid_arguments_are_rejected():
    with pytest.raises(TypeError):
        merge_ics_feeds(_calendar(_event()))
    with pytest.raises(TypeError, match="feed 0"):
        merge_ics_feeds([42])
    with pytest.raises(ValueError, match="calendar_name"):
        merge_ics_feeds([], calendar_name="  ")
