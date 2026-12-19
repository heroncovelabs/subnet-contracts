"""Deterministic tests for per-resident-bundle calendar subscription feeds."""

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.calendar_subscription_feed import (
    EVENT_STATUSES,
    FeedResult,
    ResidentBundle,
    build_subscription_feed,
    event_uid,
)

GENERATED_AT = "2026-03-01T12:00:00Z"


def _event(**overrides):
    event = {
        "event_id": "pc-2026-03-10",
        "jurisdiction_id": "sc-town-bluffton",
        "title": "Planning Commission Public Hearing",
        "start": "2026-03-10T18:00:00-05:00",
        "end": "2026-03-10T20:00:00-05:00",
        "topics": ["Zoning", "housing"],
        "location": "Town Hall, Council Chambers",
        "url": "https://www.townofbluffton.sc.gov/agendas/2026-03-10.pdf",
    }
    event.update(overrides)
    return event


def _bundle(**overrides):
    kwargs = {
        "bundle_id": "resident-42",
        "jurisdictions": {"sc-town-bluffton"},
        "topics": {"zoning"},
    }
    kwargs.update(overrides)
    return ResidentBundle(**kwargs)


def _build(events, bundle=None, **kwargs):
    kwargs.setdefault("generated_at", GENERATED_AT)
    return build_subscription_feed(bundle or _bundle(), events, **kwargs)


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


# --- happy paths -----------------------------------------------------------


def test_renders_calendar_envelope_and_event():
    result = _build([_event()])
    assert isinstance(result, FeedResult)
    lines = _unfold(result.ics)
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines[-1] == "END:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert "METHOD:PUBLISH" in lines
    assert "X-WR-CALNAME:Sunlight on Government - resident-42" in lines
    assert "REFRESH-INTERVAL;VALUE=DURATION:PT60M" in lines
    assert "X-PUBLISHED-TTL:PT60M" in lines

    (vevent,) = _vevents(result.ics)
    assert vevent["UID"] == event_uid("sc-town-bluffton", "pc-2026-03-10")
    assert vevent["SEQUENCE"] == "0"
    assert vevent["DTSTAMP"] == "20260301T120000Z"
    assert vevent["DTSTART"] == "20260310T230000Z"
    assert vevent["DTEND"] == "20260311T010000Z"
    assert vevent["SUMMARY"] == "Planning Commission Public Hearing"
    assert vevent["LOCATION"] == "Town Hall\\, Council Chambers"
    assert vevent["URL"] == "https://www.townofbluffton.sc.gov/agendas/2026-03-10.pdf"
    assert vevent["CATEGORIES"] == "housing,zoning"
    assert vevent["X-SUNLIGHT-JURISDICTION"] == "sc-town-bluffton"
    assert vevent["STATUS"] == "CONFIRMED"


def test_custom_name_and_refresh_interval():
    result = _build([_event()], bundle=_bundle(name="My civic feed"), refresh_minutes=15)
    lines = _unfold(result.ics)
    assert "NAME:My civic feed" in lines
    assert "X-WR-CALNAME:My civic feed" in lines
    assert "REFRESH-INTERVAL;VALUE=DURATION:PT15M" in lines


def test_crlf_line_endings_and_trailing_newline():
    ics = _build([_event()]).ics
    assert ics.endswith("\r\n")
    assert "\n" not in ics.replace("\r\n", "")


def test_output_is_deterministic_regardless_of_input_order():
    events = [
        _event(),
        _event(event_id="b", start="2026-03-05T10:00:00Z", end=None),
        _event(event_id="c", start="2026-03-20T10:00:00Z", end=None),
    ]
    first = _build(events)
    second = _build(list(reversed(events)))
    assert first == second
    starts = [v["DTSTART"] for v in _vevents(first.ics)]
    assert starts == sorted(starts)


def test_does_not_mutate_input_events():
    events = [_event()]
    snapshot = copy.deepcopy(events)
    _build(events)
    assert events == snapshot


def test_uid_is_shared_across_bundles():
    other = _bundle(bundle_id="resident-7", topics=set())
    assert _build([_event()]).uids == _build([_event()], bundle=other).uids


def test_uid_depends_on_jurisdiction_and_event_id_only():
    base = event_uid("sc-town-bluffton", "pc-1")
    assert event_uid("SC-Town-Bluffton ", "pc-1") == base
    assert event_uid("ny-east-hampton", "pc-1") != base
    assert event_uid("sc-town-bluffton", "pc-2") != base
    assert base.endswith("@sunlight.subnet-contracts")


# --- filtering --------------------------------------------------------------


def test_filters_by_jurisdiction():
    events = [_event(), _event(event_id="x", jurisdiction_id="ny-east-hampton")]
    result = _build(events)
    assert result.uids == (event_uid("sc-town-bluffton", "pc-2026-03-10"),)


def test_filters_by_topic_case_insensitively():
    events = [
        _event(event_id="z", topics=["ZONING"]),
        _event(event_id="b", topics=["budget"]),
        _event(event_id="none", topics=None),
    ]
    result = _build(events)
    assert result.uids == (event_uid("sc-town-bluffton", "z"),)


def test_empty_topic_selection_includes_every_topic():
    events = [
        _event(event_id="z", topics=["zoning"]),
        _event(event_id="none", topics=None),
    ]
    result = _build(events, bundle=_bundle(topics=()))
    assert len(result.uids) == 2


def test_multiple_jurisdictions_and_topics():
    bundle = _bundle(jurisdictions=["SC-Town-Bluffton", "ny-east-hampton"], topics=["budget", "Zoning"])
    events = [
        _event(event_id="a", topics=["zoning"]),
        _event(event_id="b", jurisdiction_id="ny-east-hampton", topics=["budget"]),
        _event(event_id="c", jurisdiction_id="ny-east-hampton", topics=["parks"]),
        _event(event_id="d", jurisdiction_id="wy-jackson", topics=["zoning"]),
    ]
    result = _build(events, bundle=bundle)
    assert set(result.uids) == {
        event_uid("sc-town-bluffton", "a"),
        event_uid("ny-east-hampton", "b"),
    }


def test_no_matching_events_yields_empty_calendar():
    result = _build([_event(topics=["parks"])])
    assert _vevents(result.ics) == []
    assert result.uids == ()
    assert result.state == {}


# --- sequence numbers --------------------------------------------------------


def test_unchanged_event_keeps_sequence():
    first = _build([_event()])
    second = _build([_event()], previous_state=first.state)
    assert _vevents(second.ics)[0]["SEQUENCE"] == "0"
    assert second.state == first.state


def test_reschedule_bumps_sequence_and_keeps_uid():
    first = _build([_event()])
    moved = _event(start="2026-03-12T18:00:00-05:00", end="2026-03-12T20:00:00-05:00")
    second = _build([moved], previous_state=first.state)
    third = _build([moved], previous_state=second.state)
    fourth = _build([_event()], previous_state=third.state)

    assert second.uids == first.uids
    assert _vevents(second.ics)[0]["SEQUENCE"] == "1"
    assert _vevents(third.ics)[0]["SEQUENCE"] == "1"
    assert _vevents(fourth.ics)[0]["SEQUENCE"] == "2"


@pytest.mark.parametrize(
    "change",
    [
        {"end": "2026-03-10T21:00:00-05:00"},
        {"end": None},
        {"location": "Library annex"},
        {"status": "cancelled"},
    ],
)
def test_schedule_changes_bump_sequence(change):
    first = _build([_event()])
    second = _build([_event(**change)], previous_state=first.state)
    assert _vevents(second.ics)[0]["SEQUENCE"] == "1"


def test_cosmetic_changes_do_not_bump_sequence():
    first = _build([_event()])
    edited = _event(title="Renamed hearing", description="New notes", topics=["zoning"])
    second = _build([edited], previous_state=first.state)
    assert _vevents(second.ics)[0]["SEQUENCE"] == "0"


def test_same_instant_in_other_offset_is_not_a_reschedule():
    first = _build([_event()])
    same = _event(start="2026-03-10T23:00:00Z", end="2026-03-11T01:00:00+00:00")
    second = _build([same], previous_state=first.state)
    assert _vevents(second.ics)[0]["SEQUENCE"] == "0"


def test_state_carries_forward_events_that_leave_the_feed():
    first = _build([_event()])
    moved = _event(start="2026-03-12T18:00:00-05:00", end=None)
    second = _build([moved], previous_state=first.state)
    gone = _build([], previous_state=second.state)
    assert gone.state == second.state
    back = _build([_event()], previous_state=gone.state)
    assert _vevents(back.ics)[0]["SEQUENCE"] == "2"


def test_state_is_json_serialisable_and_round_trips():
    first = _build([_event()])
    restored = json.loads(json.dumps(first.state))
    moved = _event(start="2026-03-12T18:00:00-05:00", end=None)
    second = _build([moved], previous_state=restored)
    assert _vevents(second.ics)[0]["SEQUENCE"] == "1"


def test_previous_state_is_not_mutated():
    first = _build([_event()])
    snapshot = copy.deepcopy(first.state)
    _build([_event(start="2026-03-12T18:00:00Z", end=None)], previous_state=first.state)
    assert first.state == snapshot


def test_invalid_previous_sequence_rejected():
    uid = event_uid("sc-town-bluffton", "pc-2026-03-10")
    with pytest.raises(ValueError, match="invalid sequence"):
        _build([_event()], previous_state={uid: {"sequence": -1, "fingerprint": "x"}})


def test_cancelled_event_published_with_cancelled_status():
    (vevent,) = _vevents(_build([_event(status="cancelled")]).ics)
    assert vevent["STATUS"] == "CANCELLED"


# --- text handling ------------------------------------------------------------


def test_text_escaping():
    event = _event(title="Budget; FY27, part\\1", description="Line one\nLine two")
    (vevent,) = _vevents(_build([event]).ics)
    assert vevent["SUMMARY"] == "Budget\\; FY27\\, part\\\\1"
    assert vevent["DESCRIPTION"] == "Line one\\nLine two"


def test_long_lines_folded_within_75_octets_without_splitting_utf8():
    event = _event(title="Audiencia pública sobre zonificación " * 6)
    ics = _build([event]).ics
    for physical in ics.split("\r\n"):
        assert len(physical.encode("utf-8")) <= 75
    (vevent,) = _vevents(ics)
    assert vevent["SUMMARY"] == ("Audiencia pública sobre zonificación " * 6).strip()


def test_datetime_objects_accepted():
    start = datetime(2026, 3, 10, 23, 0, tzinfo=timezone.utc)
    event = _event(start=start, end=start + timedelta(hours=2))
    (vevent,) = _vevents(_build([event], generated_at=datetime(2026, 3, 1, tzinfo=timezone.utc)).ics)
    assert vevent["DTSTART"] == "20260310T230000Z"
    assert vevent["DTEND"] == "20260311T010000Z"
    assert vevent["DTSTAMP"] == "20260301T000000Z"


# --- validation ----------------------------------------------------------------


@pytest.mark.parametrize("missing", ["event_id", "jurisdiction_id", "title", "start"])
def test_missing_required_field(missing):
    event = _event()
    del event[missing]
    with pytest.raises(ValueError, match=missing):
        _build([event])


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"start": "2026-03-10T18:00:00"}, ValueError),
        ({"start": "not a date"}, ValueError),
        ({"start": 12345}, TypeError),
        ({"end": "2026-03-10T17:00:00-05:00"}, ValueError),
        ({"end": "2026-03-10T18:00:00-05:00"}, ValueError),
        ({"status": "postponed"}, ValueError),
        ({"url": "ftp://example.org/agenda"}, ValueError),
        ({"url": "https://example.org/a b"}, ValueError),
        ({"title": "   "}, ValueError),
        ({"title": "bad\x07title"}, ValueError),
        ({"topics": "zoning"}, TypeError),
        ({"topics": [""]}, ValueError),
        ({"topics": [3]}, TypeError),
    ],
)
def test_invalid_events_rejected(overrides, error):
    with pytest.raises(error):
        _build([_event(**overrides)])


def test_invalid_events_rejected_even_if_filtered_out():
    with pytest.raises(ValueError):
        _build([_event(jurisdiction_id="elsewhere", start="garbage")])


def test_duplicate_uid_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        _build([_event(), _event(title="Copy")])


def test_non_mapping_event_rejected():
    with pytest.raises(TypeError):
        _build(["not an event"])


@pytest.mark.parametrize("events", [{"event_id": "x"}, "events"])
def test_events_must_be_iterable_of_mappings(events):
    with pytest.raises(TypeError):
        _build(events)


@pytest.mark.parametrize("refresh", [0, -5, True, 1.5])
def test_invalid_refresh_minutes(refresh):
    with pytest.raises(ValueError):
        _build([_event()], refresh_minutes=refresh)


def test_naive_generated_at_rejected():
    with pytest.raises(ValueError):
        _build([_event()], generated_at="2026-03-01T12:00:00")


def test_bundle_type_checked():
    with pytest.raises(TypeError):
        build_subscription_feed({"bundle_id": "x"}, [_event()], generated_at=GENERATED_AT)


def test_bundle_validation():
    with pytest.raises(ValueError):
        ResidentBundle(bundle_id="r", jurisdictions=set())
    with pytest.raises(ValueError):
        ResidentBundle(bundle_id=" ", jurisdictions={"a"})
    with pytest.raises(TypeError):
        ResidentBundle(bundle_id="r", jurisdictions="sc-town-bluffton")


def test_bundle_normalises_selection():
    bundle = ResidentBundle(bundle_id=" r1 ", jurisdictions=["A", " a "], topics=("Zoning",))
    assert bundle.bundle_id == "r1"
    assert bundle.jurisdictions == frozenset({"a"})
    assert bundle.topics == frozenset({"zoning"})


def test_event_statuses_constant():
    assert EVENT_STATUSES == ("confirmed", "tentative", "cancelled")
