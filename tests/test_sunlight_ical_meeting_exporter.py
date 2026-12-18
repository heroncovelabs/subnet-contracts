from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.federal_ruleclock import normalize_federal_rule
from subnet_contracts.sunlight.ical_meeting_exporter import (
    escape_text,
    export_ical,
    fold_line,
)

GENERATED_AT = "2026-03-01T12:00:00Z"


def _meeting(**overrides):
    event = {
        "body": "Town Board",
        "title": "Regular Meeting",
        "start": "2026-03-10T19:00:00-05:00",
        "end": "2026-03-10T21:00:00-05:00",
        "location": "Town Hall, Room 1",
        "url": "https://example.gov/agenda/42",
        "event_id": "mtg-42",
    }
    event.update(overrides)
    return event


def _hearing(**overrides):
    event = {
        "body": "Planning Board",
        "title": "Public Hearing: Site Plan; Lot 7",
        "start": "2026-03-05T18:30:00-05:00",
    }
    event.update(overrides)
    return event


def _rule(**overrides):
    rule = {
        "source": "federal_register",
        "document_id": "2026-01234",
        "title": "Water Quality Standards",
        "agencies": ["Environmental Protection Agency"],
        "docket_ids": ["EPA-HQ-OW-2026-0001"],
        "comment_close_utc": "2026-04-01T03:59:59Z",
    }
    rule.update(overrides)
    return rule


def _unfold(text):
    return text.replace("\r\n ", "")


def _lines(text):
    return _unfold(text).split("\r\n")


def _blocks(text):
    blocks, current = [], None
    for line in _lines(text):
        if line == "BEGIN:VEVENT":
            current = []
        elif line == "END:VEVENT":
            blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)
    return blocks


def _prop(block, name):
    for line in block:
        if line.startswith(name + ":"):
            return line[len(name) + 1 :]
    return None


def test_calendar_envelope_and_crlf():
    text = export_ical(generated_at=GENERATED_AT)
    assert text.endswith("\r\n")
    assert "\n" not in text.replace("\r\n", "")
    lines = _lines(text)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines[-2] == "END:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert "METHOD:PUBLISH" in lines
    assert any(line.startswith("PRODID:") for line in lines)
    assert "BEGIN:VEVENT" not in lines


def test_meeting_happy_path():
    text = export_ical([_meeting()], generated_at=GENERATED_AT)
    (block,) = _blocks(text)
    assert _prop(block, "DTSTAMP") == "20260301T120000Z"
    assert _prop(block, "DTSTART") == "20260311T000000Z"
    assert _prop(block, "DTEND") == "20260311T020000Z"
    assert _prop(block, "SUMMARY") == "Regular Meeting"
    assert _prop(block, "LOCATION") == "Town Hall\\, Room 1"
    assert _prop(block, "URL") == "https://example.gov/agenda/42"
    assert _prop(block, "CATEGORIES") == "Board meeting"
    assert _prop(block, "X-SUNLIGHT-EVENT-KIND") == "meeting"
    assert "Body: Town Board" in _prop(block, "DESCRIPTION")
    assert _prop(block, "UID").endswith("@sunlight.subnet-contracts")


def test_hearing_optional_fields_omitted_and_text_escaped():
    text = export_ical(hearings=[_hearing()], generated_at=GENERATED_AT)
    (block,) = _blocks(text)
    assert _prop(block, "SUMMARY") == "Public Hearing: Site Plan\\; Lot 7"
    assert _prop(block, "CATEGORIES") == "Public hearing"
    assert _prop(block, "DTEND") is None
    assert _prop(block, "LOCATION") is None
    assert _prop(block, "URL") is None


def test_rule_deadline_from_record():
    text = export_ical(rule_deadlines=[_rule()], generated_at=GENERATED_AT)
    (block,) = _blocks(text)
    assert _prop(block, "SUMMARY") == "Comment deadline: Water Quality Standards"
    assert _prop(block, "DTSTART") == "20260401T035959Z"
    assert _prop(block, "URL") == "https://www.federalregister.gov/d/2026-01234"
    description = _prop(block, "DESCRIPTION")
    assert "Agencies: Environmental Protection Agency" in description
    assert "Dockets: EPA-HQ-OW-2026-0001" in description
    assert _prop(block, "X-SUNLIGHT-EVENT-KIND") == "rule_deadline"


def test_rule_deadline_from_ruleclock_normalizer():
    rule = normalize_federal_rule(
        {
            "data": {
                "id": "FDA-2026-N-0001-0001",
                "attributes": {
                    "title": "Food Labeling",
                    "agencyId": "FDA",
                    "docketId": "FDA-2026-N-0001",
                    "commentEndDate": "2026-05-01T03:59:59Z",
                },
            }
        }
    )
    (block,) = _blocks(export_ical(rule_deadlines=[rule], generated_at=GENERATED_AT))
    assert _prop(block, "DTSTART") == "20260501T035959Z"
    assert _prop(block, "URL") == "https://www.regulations.gov/document/FDA-2026-N-0001-0001"


def test_rule_without_close_date_is_skipped():
    text = export_ical(rule_deadlines=[_rule(comment_close_utc=None)], generated_at=GENERATED_AT)
    assert _blocks(text) == []


def test_events_sorted_by_start():
    text = export_ical(
        [_meeting()], [_hearing()], [_rule()], generated_at=GENERATED_AT
    )
    kinds = [_prop(block, "X-SUNLIGHT-EVENT-KIND") for block in _blocks(text)]
    assert kinds == ["hearing", "meeting", "rule_deadline"]


def test_output_is_deterministic_regardless_of_input_order():
    meetings = [_meeting(), _meeting(event_id="mtg-43", start="2026-03-17T19:00:00-04:00", end=None)]
    first = export_ical(meetings, [_hearing()], [_rule()], generated_at=GENERATED_AT)
    second = export_ical(
        list(reversed(meetings)), [_hearing()], [_rule()], generated_at=GENERATED_AT
    )
    assert first == second


def test_uid_stable_across_reschedule_with_event_id():
    before = _blocks(export_ical([_meeting()], generated_at=GENERATED_AT))[0]
    after = _blocks(
        export_ical(
            [_meeting(start="2026-03-12T19:00:00-05:00", end=None, title="Rescheduled")],
            generated_at=GENERATED_AT,
        )
    )[0]
    assert _prop(before, "UID") == _prop(after, "UID")


def test_uid_without_event_id_depends_on_start_and_title():
    base = _prop(_blocks(export_ical(hearings=[_hearing()], generated_at=GENERATED_AT))[0], "UID")
    moved = _prop(
        _blocks(
            export_ical(hearings=[_hearing(start="2026-03-06T18:30:00-05:00")], generated_at=GENERATED_AT)
        )[0],
        "UID",
    )
    assert base != moved


def test_meeting_and_hearing_with_same_id_get_distinct_uids():
    text = export_ical(
        [_meeting(event_id="x")], [_hearing(body="Town Board", event_id="x")], generated_at=GENERATED_AT
    )
    uids = [_prop(block, "UID") for block in _blocks(text)]
    assert len(set(uids)) == 2


def test_duplicate_uid_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        export_ical([_meeting(), _meeting()], generated_at=GENERATED_AT)


def test_datetime_inputs_accepted_and_microseconds_dropped():
    start = datetime(2026, 3, 10, 19, 0, 0, 123456, tzinfo=timezone(timedelta(hours=-5)))
    generated = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    (block,) = _blocks(export_ical([_meeting(start=start, end=None)], generated_at=generated))
    assert _prop(block, "DTSTART") == "20260311T000000Z"
    assert _prop(block, "DTSTAMP") == "20260301T120000Z"


def test_long_lines_folded_at_75_octets():
    title = "Budget Hearing " + "é" * 120
    text = export_ical([_meeting(title=title)], generated_at=GENERATED_AT)
    for physical in text.split("\r\n"):
        assert len(physical.encode("utf-8")) <= 75
    (block,) = _blocks(text)
    assert _prop(block, "SUMMARY") == title


def test_fold_line_edges():
    assert fold_line("A" * 75) == ["A" * 75]
    folded = fold_line("A" * 76)
    assert folded == ["A" * 75, " A"]
    folded = fold_line("A" * 74 + "€")
    assert folded == ["A" * 74, " €"]
    assert "".join(part[1:] if i else part for i, part in enumerate(folded)) == "A" * 74 + "€"


def test_escape_text():
    assert escape_text("a\\b;c,d\ne") == "a\\\\b\\;c\\,d\\ne"


def test_multiline_description_normalized():
    (block,) = _blocks(
        export_ical([_meeting(description="Line one\r\nLine two")], generated_at=GENERATED_AT)
    )
    assert "Line one\\nLine two" in _prop(block, "DESCRIPTION")


def test_custom_calendar_name_escaped():
    text = export_ical(generated_at=GENERATED_AT, calendar_name="Town, County; Feeds")
    assert "X-WR-CALNAME:Town\\, County\\; Feeds" in _lines(text)


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"title": "   "}, ValueError),
        ({"title": 5}, TypeError),
        ({"body": ""}, ValueError),
        ({"start": "2026-03-10T19:00:00"}, ValueError),
        ({"start": "not a date"}, ValueError),
        ({"start": 12345}, TypeError),
        ({"end": "2026-03-10T18:00:00-05:00"}, ValueError),
        ({"end": "2026-03-10T19:00:00-05:00"}, ValueError),
        ({"url": "ftp://example.gov/a"}, ValueError),
        ({"url": "https://example.gov/a b"}, ValueError),
        ({"location": "Hall\x07"}, ValueError),
    ],
)
def test_invalid_meeting_fields(overrides, error):
    with pytest.raises(error):
        export_ical([_meeting(**overrides)], generated_at=GENERATED_AT)


def test_missing_required_key():
    event = _meeting()
    del event["start"]
    with pytest.raises(ValueError, match="start"):
        export_ical([event], generated_at=GENERATED_AT)


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"source": "unknown"}, ValueError),
        ({"document_id": ""}, ValueError),
        ({"comment_close_utc": "2026-04-01"}, ValueError),
        ({"agencies": "EPA"}, TypeError),
    ],
)
def test_invalid_rule_fields(overrides, error):
    with pytest.raises(error):
        export_ical(rule_deadlines=[_rule(**overrides)], generated_at=GENERATED_AT)


def test_invalid_collections_and_generated_at():
    with pytest.raises(TypeError):
        export_ical(_meeting(), generated_at=GENERATED_AT)
    with pytest.raises(TypeError):
        export_ical(["not a mapping"], generated_at=GENERATED_AT)
    with pytest.raises(ValueError):
        export_ical(generated_at="2026-03-01T12:00:00")
    with pytest.raises(ValueError):
        export_ical(generated_at=GENERATED_AT, calendar_name=" ")
