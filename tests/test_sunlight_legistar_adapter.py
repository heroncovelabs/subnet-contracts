import copy
import json

import pytest

from subnet_contracts.sunlight.legistar_adapter import (
    LegistarSchemaError,
    normalize_legistar_events,
    normalize_legistar_matters,
)


def _attachment(attachment_id, name="Hearing Testimony", url=None):
    return {
        "MatterAttachmentId": attachment_id,
        "MatterAttachmentName": name,
        "MatterAttachmentHyperlink": url
        or f"https://legistar.council.nyc.gov/View.ashx?M=F&ID={attachment_id}",
    }


def _item(item_id, sequence, matter_id=None, **overrides):
    item = {
        "EventItemId": item_id,
        "EventItemAgendaSequence": sequence,
        "EventItemAgendaNumber": str(sequence),
        "EventItemTitle": "A Local Law in relation to street trees",
        "EventItemMatterId": matter_id,
        "EventItemMatterFile": None if matter_id is None else f"Int {matter_id:04d}-2024",
        "EventItemMatterType": None if matter_id is None else "Introduction",
        "EventItemMatterStatus": None if matter_id is None else "Committee",
        "EventItemActionName": "Hearing Held by Committee",
        "EventItemPassedFlagName": None,
        "EventItemMover": "Council Member",
        "EventItemMatterAttachments": [],
    }
    item.update(overrides)
    return item


def _event(event_id=101, **overrides):
    event = {
        "EventId": event_id,
        "EventGuid": "00000000-0000-0000-0000-000000000000",
        "EventLastModifiedUtc": "2024-01-09T15:30:12.07",
        "EventBodyName": "Committee on Parks and Recreation",
        "EventDate": "2024-01-10T00:00:00",
        "EventTime": "1:30 PM",
        "EventLocation": "250 Broadway - Committee Room, 14th Floor",
        "EventAgendaStatusName": "Final",
        "EventMinutesStatusName": "Draft",
        "EventAgendaFile": "https://legistar.council.nyc.gov/View.ashx?M=A&ID=1",
        "EventMinutesFile": None,
        "EventInSiteURL": "https://legistar.council.nyc.gov/MeetingDetail.aspx?ID=1",
        "EventItems": [
            _item(9002, 2, matter_id=555, EventItemMatterAttachments=[_attachment(72), _attachment(71)]),
            _item(9001, 1),
        ],
    }
    event.update(overrides)
    return event


def _matter(matter_id=555, **overrides):
    matter = {
        "MatterId": matter_id,
        "MatterGuid": "00000000-0000-0000-0000-000000000000",
        "MatterFile": f"Int {matter_id:04d}-2024",
        "MatterName": "Street trees",
        "MatterTitle": "A Local Law in relation to street trees",
        "MatterTypeName": "Introduction",
        "MatterStatusName": "Committee",
        "MatterBodyName": "Committee on Parks and Recreation",
        "MatterIntroDate": "2024-01-08T00:00:00",
        "MatterAgendaDate": "2024-01-10T00:00:00",
        "MatterPassedDate": None,
        "MatterEnactmentDate": None,
        "MatterEnactmentNumber": None,
        "MatterLastModifiedUtc": "2024-01-09T10:00:00Z",
        "MatterSponsors": [{"MatterSponsorName": "Council Member"}],
        "MatterAttachments": [_attachment(81, name="Committee Report")],
    }
    matter.update(overrides)
    return matter


# --- events: normal cases -------------------------------------------------


def test_event_is_normalized_into_canonical_agenda_record():
    [event] = normalize_legistar_events([_event()], client="nyc")

    assert event["event_id"] == "legistar:nyc:event:101"
    assert event["legistar_event_id"] == 101
    assert event["jurisdiction"] == "nyc"
    assert event["body"] == "Committee on Parks and Recreation"
    assert event["meeting_date"] == "2024-01-10"
    assert event["meeting_time"] == "13:30"
    assert event["meeting_start_local"] == "2024-01-10T13:30:00"
    assert event["last_modified_utc"] == "2024-01-09T15:30:12Z"
    assert event["source_url"] == "https://webapi.legistar.com/v1/nyc/events/101"
    assert event["site_url"] == "https://legistar.council.nyc.gov/MeetingDetail.aspx?ID=1"
    assert event["agenda_url"] == "https://legistar.council.nyc.gov/View.ashx?M=A&ID=1"
    assert event["minutes_url"] is None
    assert event["agenda_status"] == "Final"
    assert event["minutes_status"] == "Draft"
    assert event["matter_ids"] == ["legistar:nyc:matter:555"]


def test_agenda_items_are_sorted_and_attachments_ordered_by_id():
    [event] = normalize_legistar_events([_event()], client="nyc")
    first, second = event["agenda_items"]

    assert (first["item_id"], first["sequence"]) == (9001, 1)
    assert first["matter_id"] is None
    assert first["attachments"] == []
    assert second["matter_id"] == "legistar:nyc:matter:555"
    assert second["matter_file"] == "Int 0555-2024"
    assert second["matter_type"] == "Introduction"
    assert second["action"] == "Hearing Held by Committee"
    assert [a["attachment_id"] for a in second["attachments"]] == [71, 72]
    assert second["attachments"][0] == {
        "attachment_id": 71,
        "name": "Hearing Testimony",
        "url": "https://legistar.council.nyc.gov/View.ashx?M=F&ID=71",
    }


def test_person_level_fields_are_not_emitted():
    [event] = normalize_legistar_events([_event()], client="nyc")
    [matter] = normalize_legistar_matters([_matter()], client="nyc")

    assert all("mover" not in key.lower() for key in event["agenda_items"][1])
    assert "sponsors" not in matter
    assert "Council Member" not in json.dumps([event, matter])


def test_events_sorted_by_date_time_then_id_with_untimed_last():
    payload = [
        _event(3, EventDate="2024-02-01T00:00:00", EventTime="9:00 AM"),
        _event(2, EventDate="2024-01-15T00:00:00", EventTime=None),
        _event(4, EventDate="2024-01-15T00:00:00", EventTime="10:00 AM"),
        _event(1, EventDate="2024-01-15T00:00:00", EventTime="10:00 AM"),
    ]
    result = normalize_legistar_events(payload, client="nyc")

    assert [e["legistar_event_id"] for e in result] == [1, 4, 2, 3]
    assert result[2]["meeting_time"] is None
    assert result[2]["meeting_start_local"] is None


def test_output_is_independent_of_input_order_and_does_not_mutate_input():
    payload = [_event(1), _event(2, EventDate="2023-12-01T00:00:00")]
    snapshot = copy.deepcopy(payload)

    forward = normalize_legistar_events(payload, client="nyc")
    backward = normalize_legistar_events(list(reversed(payload)), client="nyc")

    assert forward == backward
    assert payload == snapshot
    assert json.dumps(forward, sort_keys=True) == json.dumps(backward, sort_keys=True)


def test_accepts_raw_json_text_and_bytes():
    payload = [_event()]
    expected = normalize_legistar_events(payload, client="nyc")

    assert normalize_legistar_events(json.dumps(payload), client="nyc") == expected
    assert normalize_legistar_events(json.dumps(payload).encode(), client="nyc") == expected


def test_other_legistar_jurisdiction_uses_its_own_namespace():
    [event] = normalize_legistar_events([_event(7)], client="seattle")

    assert event["event_id"] == "legistar:seattle:event:7"
    assert event["source_url"] == "https://webapi.legistar.com/v1/seattle/events/7"
    assert event["matter_ids"] == ["legistar:seattle:matter:555"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10:00 AM", "10:00"),
        ("12:00 PM", "12:00"),
        ("12:15 AM", "00:15"),
        ("1:05 p.m.", "13:05"),
        ("  11:59  PM ", "23:59"),
        ("13:45", "13:45"),
        ("", None),
    ],
)
def test_meeting_time_formats(raw, expected):
    [event] = normalize_legistar_events([_event(EventTime=raw)], client="nyc")
    assert event["meeting_time"] == expected


def test_missing_optional_fields_become_none_or_empty():
    minimal = {"EventId": 5, "EventDate": "2024-03-04"}
    [event] = normalize_legistar_events([minimal], client="nyc")

    assert event["meeting_date"] == "2024-03-04"
    assert event["meeting_time"] is None
    assert event["body"] is None
    assert event["agenda_url"] is None
    assert event["last_modified_utc"] is None
    assert event["agenda_items"] == []
    assert event["matter_ids"] == []


def test_whitespace_in_text_fields_is_collapsed():
    [event] = normalize_legistar_events(
        [_event(EventBodyName="  City   Council \n", EventLocation="   ")], client="nyc"
    )
    assert event["body"] == "City Council"
    assert event["location"] is None


def test_empty_payload_returns_empty_list():
    assert normalize_legistar_events([], client="nyc") == []
    assert normalize_legistar_matters("[]", client="nyc") == []


# --- matters ---------------------------------------------------------------


def test_matter_is_normalized_with_stable_id_and_source_url():
    [matter] = normalize_legistar_matters([_matter()], client="nyc")

    assert matter == {
        "matter_id": "legistar:nyc:matter:555",
        "legistar_matter_id": 555,
        "jurisdiction": "nyc",
        "file_number": "Int 0555-2024",
        "name": "Street trees",
        "title": "A Local Law in relation to street trees",
        "type": "Introduction",
        "status": "Committee",
        "body": "Committee on Parks and Recreation",
        "intro_date": "2024-01-08",
        "agenda_date": "2024-01-10",
        "passed_date": None,
        "enactment_date": None,
        "enactment_number": None,
        "last_modified_utc": "2024-01-09T10:00:00Z",
        "source_url": "https://webapi.legistar.com/v1/nyc/matters/555",
        "attachments": [
            {
                "attachment_id": 81,
                "name": "Committee Report",
                "url": "https://legistar.council.nyc.gov/View.ashx?M=F&ID=81",
            }
        ],
    }


def test_matters_sorted_by_id_and_ids_match_event_references():
    matters = normalize_legistar_matters([_matter(900), _matter(555)], client="nyc")
    [event] = normalize_legistar_events([_event()], client="nyc")

    assert [m["legistar_matter_id"] for m in matters] == [555, 900]
    assert event["matter_ids"][0] == matters[0]["matter_id"]


# --- schema drift -----------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "path"),
    [
        ({"EventId": 1}, "events"),
        ("not json", "events"),
        ([["EventId", 1]], "events[0]"),
    ],
)
def test_non_array_payloads_are_rejected(payload, path):
    with pytest.raises(LegistarSchemaError) as exc:
        normalize_legistar_events(payload, client="nyc")
    assert exc.value.path == path


@pytest.mark.parametrize(
    ("overrides", "path"),
    [
        ({"EventId": None}, "events[0].EventId"),
        ({"EventId": "101"}, "events[0].EventId"),
        ({"EventId": True}, "events[0].EventId"),
        ({"EventId": 0}, "events[0].EventId"),
        ({"EventDate": None}, "events[0].EventDate"),
        ({"EventDate": "01/10/2024"}, "events[0].EventDate"),
        ({"EventDate": "2024-13-01T00:00:00"}, "events[0].EventDate"),
        ({"EventDate": "2023-02-29T00:00:00"}, "events[0].EventDate"),
        ({"EventTime": "noon"}, "events[0].EventTime"),
        ({"EventTime": "13:00 PM"}, "events[0].EventTime"),
        ({"EventTime": 1330}, "events[0].EventTime"),
        ({"EventBodyName": 42}, "events[0].EventBodyName"),
        ({"EventLastModifiedUtc": "2024-01-09T15:30:12-05:00"}, "events[0].EventLastModifiedUtc"),
        ({"EventAgendaFile": "javascript:alert(1)"}, "events[0].EventAgendaFile"),
        ({"EventInSiteURL": "/MeetingDetail.aspx?ID=1"}, "events[0].EventInSiteURL"),
        ({"EventItems": {"EventItemId": 1}}, "events[0].EventItems"),
        ({"EventItems": ["item"]}, "events[0].EventItems[0]"),
        ({"EventItems": [{"EventItemTitle": "x"}]}, "events[0].EventItems[0].EventItemId"),
        (
            {"EventItems": [_item(1, 1, EventItemMatterId="555")]},
            "events[0].EventItems[0].EventItemMatterId",
        ),
        (
            {"EventItems": [_item(1, "1")]},
            "events[0].EventItems[0].EventItemAgendaSequence",
        ),
        (
            {"EventItems": [_item(1, 1), _item(1, 2)]},
            "events[0].EventItems[1]",
        ),
        (
            {"EventItems": [_item(1, 1, EventItemMatterAttachments=[{"MatterAttachmentId": 3}])]},
            "events[0].EventItems[0].EventItemMatterAttachments[0].MatterAttachmentHyperlink",
        ),
        (
            {"EventItems": [_item(1, 1, EventItemMatterAttachments=[_attachment(3), _attachment(3)])]},
            "events[0].EventItems[0].EventItemMatterAttachments[1]",
        ),
    ],
)
def test_event_schema_drift_raises_with_path(overrides, path):
    with pytest.raises(LegistarSchemaError) as exc:
        normalize_legistar_events([_event(**overrides)], client="nyc")
    assert exc.value.path == path
    assert str(exc.value).startswith(f"{path}: ")


def test_missing_required_event_field_is_reported():
    event = _event()
    del event["EventDate"]
    with pytest.raises(LegistarSchemaError, match=r"EventDate: missing required field"):
        normalize_legistar_events([event], client="nyc")


def test_duplicate_event_ids_are_rejected():
    with pytest.raises(LegistarSchemaError) as exc:
        normalize_legistar_events([_event(1), _event(1)], client="nyc")
    assert exc.value.path == "events[1]"


@pytest.mark.parametrize(
    ("overrides", "path"),
    [
        ({"MatterId": "555"}, "matters[0].MatterId"),
        ({"MatterIntroDate": "January 8, 2024"}, "matters[0].MatterIntroDate"),
        ({"MatterTitle": ["x"]}, "matters[0].MatterTitle"),
        ({"MatterAttachments": "file.pdf"}, "matters[0].MatterAttachments"),
        (
            {"MatterAttachments": [_attachment(1, url="ftp://example.org/a.pdf")]},
            "matters[0].MatterAttachments[0].MatterAttachmentHyperlink",
        ),
    ],
)
def test_matter_schema_drift_raises_with_path(overrides, path):
    with pytest.raises(LegistarSchemaError) as exc:
        normalize_legistar_matters([_matter(**overrides)], client="nyc")
    assert exc.value.path == path


def test_duplicate_matter_ids_are_rejected():
    with pytest.raises(LegistarSchemaError) as exc:
        normalize_legistar_matters([_matter(1), _matter(1)], client="nyc")
    assert exc.value.path == "matters[1]"


def test_schema_error_is_a_value_error():
    assert issubclass(LegistarSchemaError, ValueError)


@pytest.mark.parametrize("client", ["", "NYC", "nyc/../x", None, "-nyc"])
def test_invalid_client_slug_is_rejected(client):
    with pytest.raises(ValueError, match="client"):
        normalize_legistar_events([], client=client)
    with pytest.raises(ValueError, match="client"):
        normalize_legistar_matters([], client=client)
