"""Deterministic tests for the public hearings iCalendar feed."""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.hearing_calendar_ics import (
    EVENT_KINDS,
    render_public_hearings_ics,
)

GENERATED_AT = "2026-03-01T12:00:00Z"


def _event(**overrides):
    event = {
        "jurisdiction_id": "sc-town-bluffton",
        "kind": "hearing",
        "title": "Planning Commission Public Hearing",
        "start": "2026-03-10T18:00:00-05:00",
        "end": "2026-03-10T20:00:00-05:00",
        "agenda_url": "https://www.townofbluffton.sc.gov/agendas/2026-03-10.pdf",
        "location": "Town Hall, Council Chambers",
        "event_id": "pc-2026-03-10",
    }
    event.update(overrides)
    return event


def _render(events, **kwargs):
    kwargs.setdefault("generated_at", GENERATED_AT)
    return render_public_hearings_ics(events, **kwargs)


def _unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")[:-1]


def _vevents(ics):
    events, current = [], None
    for line in _unfold(ics):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            events.append(current)
            current = None
        elif current is not None:
            key, _, value = line.partition(":")
            current[key] = value
    return events


# --- calendar structure --------------------------------------------------


def test_empty_feed_is_valid_calendar():
    ics = _render([])
    assert ics == (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//Sunlight on Government//Public Hearings Calendar//EN\r\n"
        "CALSCALE:GREGORIAN\r\n"
        "METHOD:PUBLISH\r\n"
        "X-WR-CALNAME:Sunlight on Government - Public Hearings\r\n"
        "X-WR-TIMEZONE:UTC\r\n"
        "END:VCALENDAR\r\n"
    )


def test_single_hearing_full_output():
    (vevent,) = _vevents(_render([_event()]))
    assert vevent["UID"].endswith("@sunlight.subnet-contracts")
    assert len(vevent["UID"].split("@")[0]) == 32
    assert vevent["DTSTAMP"] == "20260301T120000Z"
    assert vevent["DTSTART"] == "20260310T230000Z"
    assert vevent["DTEND"] == "20260311T010000Z"
    assert vevent["SUMMARY"] == "Planning Commission Public Hearing"
    assert vevent["LOCATION"] == "Town Hall\\, Council Chambers"
    assert vevent["URL"] == "https://www.townofbluffton.sc.gov/agendas/2026-03-10.pdf"
    assert vevent["CATEGORIES"] == "Public hearing"
    assert vevent["X-SUNLIGHT-JURISDICTION"] == "sc-town-bluffton"
    assert vevent["X-SUNLIGHT-EVENT-KIND"] == "hearing"
    assert vevent["DESCRIPTION"] == (
        "Jurisdiction: Town of Bluffton\\n"
        "Type: Public hearing\\n"
        "Official agenda: https://www.townofbluffton.sc.gov/agendas/2026-03-10.pdf"
    )


def test_all_lines_end_with_crlf_and_no_bare_newlines():
    ics = _render([_event()])
    assert ics.endswith("\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert "\r" not in ics.replace("\r\n", "")


def test_custom_calendar_name_is_escaped():
    ics = _render([], calendar_name="Pilot feeds; NY, SC")
    assert "X-WR-CALNAME:Pilot feeds\\; NY\\, SC\r\n" in ics


def test_event_kinds_constant():
    assert EVENT_KINDS == ("meeting", "hearing", "comment_deadline")


def test_comment_deadline_without_end_or_location():
    event = _event(
        jurisdiction_id="fed-ruleclock",
        kind="comment_deadline",
        title="Comment period closes: Docket EPA-HQ-OAR-2026-0001",
        start="2026-04-15T23:59:00-04:00",
        end=None,
        location=None,
        agenda_url="https://www.regulations.gov/docket/EPA-HQ-OAR-2026-0001",
        event_id=None,
    )
    (vevent,) = _vevents(_render([event]))
    assert vevent["DTSTART"] == "20260416T035900Z"
    assert "DTEND" not in vevent
    assert "LOCATION" not in vevent
    assert vevent["CATEGORIES"] == "Public comment deadline"
    assert "RuleClock (Federal Register / Regulations.gov)" in vevent["DESCRIPTION"]


def test_multiple_jurisdictions_and_kinds():
    events = [
        _event(),
        _event(
            jurisdiction_id="ny-nyc-cb7-upper-west-side",
            kind="meeting",
            title="Full Board Meeting",
            start="2026-03-03T18:30:00-05:00",
            end=None,
            agenda_url="https://www.nyc.gov/site/manhattancb7/meetings/2026-03-03.page",
            event_id="cb7-full-2026-03",
        ),
        _event(
            jurisdiction_id="wy-county-teton",
            kind="meeting",
            title="Board of County Commissioners Regular Meeting",
            start="2026-03-05T09:00:00-07:00",
            agenda_url="https://www.tetoncountywy.gov/agenda/2026-03-05",
            event_id="bcc-2026-03-05",
            end=None,
        ),
    ]
    vevents = _vevents(_render(events))
    assert [v["X-SUNLIGHT-JURISDICTION"] for v in vevents] == [
        "ny-nyc-cb7-upper-west-side",
        "wy-county-teton",
        "sc-town-bluffton",
    ]


# --- determinism and UIDs ----------------------------------------------


def test_output_is_deterministic_and_order_independent():
    events = [
        _event(),
        _event(kind="meeting", title="Town Council Meeting", start="2026-03-11T18:00:00Z", end=None, event_id="tc-1"),
        _event(jurisdiction_id="wy-town-jackson", start="2026-03-10T23:00:00Z", end=None, event_id="j-1"),
    ]
    first = _render(events)
    assert _render(list(reversed(events))) == first
    assert _render(copy.deepcopy(events)) == first


def test_input_is_not_mutated():
    events = [_event()]
    snapshot = copy.deepcopy(events)
    _render(events)
    assert events == snapshot


def test_uid_stable_across_reschedule_when_event_id_given():
    before = _vevents(_render([_event()]))[0]["UID"]
    after = _vevents(_render([_event(start="2026-03-12T18:00:00Z", end=None, title="Rescheduled")]))[0]["UID"]
    assert before == after


def test_uid_scoped_by_jurisdiction():
    a = _vevents(_render([_event()]))[0]["UID"]
    b = _vevents(_render([_event(jurisdiction_id="wy-town-jackson")]))[0]["UID"]
    assert a != b


def test_auto_uid_depends_on_schedule_facts():
    base = _event(event_id=None)
    uid = _vevents(_render([base]))[0]["UID"]
    assert _vevents(_render([dict(base)]))[0]["UID"] == uid
    assert _vevents(_render([_event(event_id=None, start="2026-03-10T23:00:01Z")]))[0]["UID"] != uid
    assert _vevents(_render([_event(event_id=None, kind="meeting")]))[0]["UID"] != uid


def test_equivalent_offsets_give_same_output():
    utc = _render([_event(start="2026-03-10T23:00:00Z", end="2026-03-11T01:00:00Z")])
    local = _render([_event()])
    assert utc == local


def test_datetime_inputs_accepted_and_microseconds_dropped():
    start = datetime(2026, 3, 10, 23, 0, 0, 999_999, tzinfo=timezone.utc)
    ics = render_public_hearings_ics(
        [_event(start=start, end=start + timedelta(hours=2))],
        generated_at=datetime(2026, 3, 1, 7, 0, tzinfo=timezone(timedelta(hours=-5))),
    )
    (vevent,) = _vevents(ics)
    assert vevent["DTSTART"] == "20260310T230000Z"
    assert vevent["DTEND"] == "20260311T010000Z"
    assert vevent["DTSTAMP"] == "20260301T120000Z"


def test_duplicate_uid_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        _render([_event(), _event(start="2026-04-01T18:00:00Z", end=None)])


# --- text escaping and folding -----------------------------------------


def test_text_escaping_and_newline_normalization():
    event = _event(title="Budget; Zoning, Item 4\\B\r\nContinued", location="Room 1\rAnnex")
    (vevent,) = _vevents(_render([event]))
    assert vevent["SUMMARY"] == "Budget\\; Zoning\\, Item 4\\\\B\\nContinued"
    assert vevent["LOCATION"] == "Room 1\\nAnnex"


def test_long_lines_are_folded_at_75_octets():
    title = "Public Hearing on Proposed Amendments to the Unified Development Ordinance " * 3
    ics = _render([_event(title=title.strip())])
    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    (vevent,) = _vevents(ics)
    assert vevent["SUMMARY"] == title.strip()


def test_folding_does_not_split_multibyte_characters():
    title = "Audiencia pública sobre zonificación — " + "é" * 80
    ics = _render([_event(title=title)])
    physical = ics.split("\r\n")
    for line in physical:
        assert len(line.encode("utf-8")) <= 75
        line.encode("utf-8").decode("utf-8")
    assert any(line.startswith(" ") for line in physical)
    assert _vevents(ics)[0]["SUMMARY"] == title


def test_url_is_not_text_escaped():
    url = "https://example.gov/agenda?meeting=12,13;draft=no"
    (vevent,) = _vevents(_render([_event(agenda_url=url)]))
    assert vevent["URL"] == url


# --- validation ----------------------------------------------------------


@pytest.mark.parametrize("missing", ["jurisdiction_id", "kind", "title", "start", "agenda_url"])
def test_missing_required_field(missing):
    event = _event()
    del event[missing]
    with pytest.raises(ValueError, match=missing):
        _render([event])


def test_unknown_jurisdiction_rejected():
    with pytest.raises(KeyError):
        _render([_event(jurisdiction_id="ca-city-nowhere")])


def test_unknown_kind_rejected():
    with pytest.raises(ValueError, match="kind"):
        _render([_event(kind="workshop")])


@pytest.mark.parametrize("title", ["", "   ", "\n"])
def test_blank_title_rejected(title):
    with pytest.raises(ValueError, match="title"):
        _render([_event(title=title)])


def test_non_string_title_rejected():
    with pytest.raises(TypeError):
        _render([_event(title=42)])


def test_control_characters_rejected():
    with pytest.raises(ValueError, match="control"):
        _render([_event(title="Hearing\x00")])


def test_blank_optional_location_is_omitted():
    (vevent,) = _vevents(_render([_event(location="  ")]))
    assert "LOCATION" not in vevent


@pytest.mark.parametrize("start", ["2026-03-10T18:00:00", "not a date", "2026-13-01T00:00:00Z"])
def test_invalid_or_naive_start_rejected(start):
    with pytest.raises(ValueError, match="start"):
        _render([_event(start=start, end=None)])


def test_naive_datetime_rejected():
    with pytest.raises(ValueError, match="timezone"):
        _render([_event(start=datetime(2026, 3, 10, 18, 0), end=None)])


def test_non_timestamp_type_rejected():
    with pytest.raises(TypeError):
        _render([_event(start=1773169200, end=None)])


@pytest.mark.parametrize("end", ["2026-03-10T23:00:00Z", "2026-03-10T22:00:00Z"])
def test_end_not_after_start_rejected(end):
    with pytest.raises(ValueError, match="end"):
        _render([_event(start="2026-03-10T23:00:00Z", end=end)])


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.gov/agenda.pdf",
        "/agendas/2026-03-10.pdf",
        "https://",
        "https://example.gov/agenda 2026.pdf",
        "https://example.gov/agenda\r\nX-INJECT:1",
        "javascript:alert(1)",
    ],
)
def test_invalid_agenda_url_rejected(url):
    with pytest.raises(ValueError, match="agenda_url"):
        _render([_event(agenda_url=url)])


def test_non_string_agenda_url_rejected():
    with pytest.raises(TypeError):
        _render([_event(agenda_url=None)])


@pytest.mark.parametrize("events", [{"a": 1}, "events", b"events"])
def test_events_must_be_iterable_of_mappings(events):
    with pytest.raises(TypeError):
        _render(events)


def test_non_mapping_event_rejected():
    with pytest.raises(TypeError, match="event 0"):
        _render([["not", "a", "mapping"]])


def test_generated_at_required_and_validated():
    with pytest.raises(TypeError):
        render_public_hearings_ics([])
    with pytest.raises(ValueError, match="generated_at"):
        render_public_hearings_ics([], generated_at="2026-03-01T12:00:00")


def test_blank_calendar_name_rejected():
    with pytest.raises(ValueError, match="calendar_name"):
        _render([], calendar_name=" ")
