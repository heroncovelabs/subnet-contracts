from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.public_hearing_reminder_ics import (
    HearingEvent,
    build_hearing_reminder_ics,
)

GENERATED_AT = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)
EASTERN = timezone(timedelta(hours=-5))


def make_event(**overrides):
    fields = {
        "hearing_id": "zba-2027-01",
        "title": "Zoning Board of Appeals Public Hearing",
        "level": "municipal",
        "body": "Town of Bluffton Zoning Board of Appeals",
        "start": datetime(2027, 1, 10, 18, 0, tzinfo=EASTERN),
        "end": datetime(2027, 1, 10, 20, 0, tzinfo=EASTERN),
        "address": "20 Bridge Street, Bluffton, SC 29910",
        "remote_url": "https://zoom.us/j/1234567890",
        "agenda_url": "https://www.townofbluffton.sc.gov/agendas/zba-2027-01.pdf",
    }
    fields.update(overrides)
    return HearingEvent(**fields)


def unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")


def vevents(lines):
    blocks, current = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            current = []
        elif line == "END:VEVENT":
            blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)
    return blocks


def test_calendar_envelope_and_crlf_endings():
    ics = build_hearing_reminder_ics([make_event()], generated_at=GENERATED_AT)
    assert ics.endswith("\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    lines = unfold(ics)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert any(line.startswith("PRODID:") for line in lines)
    assert lines[-2] == "END:VCALENDAR"
    assert lines[-1] == ""


def test_event_contains_schedule_location_and_links():
    lines = vevents(unfold(build_hearing_reminder_ics([make_event()], generated_at=GENERATED_AT)))[0]
    assert "DTSTAMP:20270105T120000Z" in lines
    assert "DTSTART:20270110T230000Z" in lines
    assert "DTEND:20270111T010000Z" in lines
    assert "SUMMARY:Zoning Board of Appeals Public Hearing" in lines
    assert "LOCATION:20 Bridge Street\\, Bluffton\\, SC 29910" in lines
    assert "URL:https://www.townofbluffton.sc.gov/agendas/zba-2027-01.pdf" in lines
    assert "CONFERENCE;VALUE=URI;FEATURE=VIDEO:https://zoom.us/j/1234567890" in lines
    assert "CATEGORIES:Public hearing,Municipal" in lines
    description = next(line for line in lines if line.startswith("DESCRIPTION:"))
    assert description == (
        "DESCRIPTION:Public body: Town of Bluffton Zoning Board of Appeals\\n"
        "Level: Municipal\\n"
        "Address: 20 Bridge Street\\, Bluffton\\, SC 29910\\n"
        "Remote access: https://zoom.us/j/1234567890\\n"
        "Official agenda: https://www.townofbluffton.sc.gov/agendas/zba-2027-01.pdf"
    )


def test_each_event_has_24h_and_2h_display_alarms():
    ics = build_hearing_reminder_ics([make_event()], generated_at=GENERATED_AT)
    lines = unfold(ics)
    assert lines.count("BEGIN:VALARM") == 2
    assert lines.count("END:VALARM") == 2
    assert lines.count("ACTION:DISPLAY") == 2
    assert "TRIGGER;RELATED=START:-PT24H" in lines
    assert "TRIGGER;RELATED=START:-PT2H" in lines
    assert "DESCRIPTION:Reminder: Zoning Board of Appeals Public Hearing starts in 24 hours" in lines
    assert "DESCRIPTION:Reminder: Zoning Board of Appeals Public Hearing starts in 2 hours" in lines
    # Alarms are nested inside the event.
    assert lines.index("END:VALARM", lines.index("BEGIN:VALARM")) < lines.index("END:VEVENT")


@pytest.mark.parametrize("level,label", [("municipal", "Municipal"), ("state", "State"), ("federal", "Federal")])
def test_all_government_levels_supported(level, label):
    ics = build_hearing_reminder_ics([make_event(level=level)], generated_at=GENERATED_AT)
    assert f"CATEGORIES:Public hearing,{label}" in unfold(ics)


def test_remote_only_hearing_uses_link_as_location():
    event = make_event(address=None, remote_url="https://www.youtube.com/live/abc123")
    lines = unfold(build_hearing_reminder_ics([event], generated_at=GENERATED_AT))
    assert "LOCATION:https://www.youtube.com/live/abc123" in lines
    description = next(line for line in lines if line.startswith("DESCRIPTION:Public body"))
    assert "Address:" not in description


def test_in_person_only_hearing_omits_conference():
    event = make_event(remote_url=None, end=None)
    lines = unfold(build_hearing_reminder_ics([event], generated_at=GENERATED_AT))
    assert not any(line.startswith("CONFERENCE") for line in lines)
    assert not any(line.startswith("DTEND") for line in lines)
    description = next(line for line in lines if line.startswith("DESCRIPTION:Public body"))
    assert "Remote access:" not in description


def test_output_is_deterministic_and_order_independent():
    first = make_event()
    second = make_event(
        hearing_id="hb-101",
        level="state",
        body="Senate Finance Committee",
        title="Senate Finance Committee Hearing on HB 101",
        start=datetime(2027, 1, 8, 14, 0, tzinfo=timezone.utc),
        end=None,
    )
    forward = build_hearing_reminder_ics([first, second], generated_at=GENERATED_AT)
    backward = build_hearing_reminder_ics([second, first], generated_at=GENERATED_AT)
    assert forward == backward
    starts = [line for line in unfold(forward) if line.startswith("DTSTART:")]
    assert starts == ["DTSTART:20270108T140000Z", "DTSTART:20270110T230000Z"]


def test_uid_is_stable_across_reschedule_and_unique_per_level():
    original = make_event()
    rescheduled = make_event(start=datetime(2027, 1, 12, 18, 0, tzinfo=EASTERN), end=None)
    assert original.uid == rescheduled.uid
    assert original.uid.endswith("@sunlight.subnet-contracts")
    assert make_event(level="state").uid != original.uid


def test_past_hearings_are_omitted():
    past = make_event(hearing_id="old", start=datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc), end=None)
    lines = unfold(build_hearing_reminder_ics([past, make_event()], generated_at=GENERATED_AT))
    assert len(vevents(lines)) == 1
    assert lines.count("BEGIN:VALARM") == 2


def test_empty_input_produces_empty_calendar():
    lines = unfold(build_hearing_reminder_ics([], generated_at=GENERATED_AT))
    assert "BEGIN:VEVENT" not in lines
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines[-2] == "END:VCALENDAR"


def test_long_lines_are_folded_at_75_octets_without_splitting_utf8():
    title = "Audiencia pública sobre el presupuesto municipal — " * 4
    ics = build_hearing_reminder_ics([make_event(title=title)], generated_at=GENERATED_AT)
    for physical in ics.split("\r\n"):
        assert len(physical.encode("utf-8")) <= 75
    assert f"SUMMARY:{title.strip()}" in unfold(ics)


def test_text_values_are_escaped():
    event = make_event(title="Hearing; Budget, FY2028\\Capital", address="Room 1\nCity Hall")
    lines = unfold(build_hearing_reminder_ics([event], generated_at=GENERATED_AT))
    assert "SUMMARY:Hearing\\; Budget\\, FY2028\\\\Capital" in lines
    assert "LOCATION:Room 1\\nCity Hall" in lines


def test_no_editorial_commentary_is_added():
    ics = build_hearing_reminder_ics([make_event()], generated_at=GENERATED_AT)
    lowered = ics.lower()
    for word in ("democrat", "republican", "liberal", "conservative", "corrupt", "vote for"):
        assert word not in lowered


def test_duplicate_uid_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        build_hearing_reminder_ics([make_event(), make_event(title="Other")], generated_at=GENERATED_AT)


def test_non_event_items_rejected():
    with pytest.raises(TypeError):
        build_hearing_reminder_ics([{"hearing_id": "x"}], generated_at=GENERATED_AT)


def test_naive_generated_at_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        build_hearing_reminder_ics([make_event()], generated_at=datetime(2027, 1, 5))


@pytest.mark.parametrize(
    "overrides,error",
    [
        ({"level": "county"}, ValueError),
        ({"title": "   "}, ValueError),
        ({"title": None}, TypeError),
        ({"body": "Council\x07"}, ValueError),
        ({"start": datetime(2027, 1, 10, 18, 0)}, ValueError),
        ({"start": "2027-01-10T18:00:00Z"}, TypeError),
        ({"end": datetime(2027, 1, 10, 17, 0, tzinfo=EASTERN)}, ValueError),
        ({"agenda_url": "ftp://example.gov/agenda.pdf"}, ValueError),
        ({"agenda_url": "/agendas/relative.pdf"}, ValueError),
        ({"remote_url": "https://zoom.us/j/1 2"}, ValueError),
        ({"address": None, "remote_url": None}, ValueError),
    ],
)
def test_invalid_hearing_fields_rejected(overrides, error):
    with pytest.raises(error):
        make_event(**overrides)
