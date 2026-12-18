import copy
import json

import pytest

from subnet_contracts.sunlight.congress_v3_adapter import (
    PILOT_DISTRICTS,
    PILOT_STATES,
    diff_congress_bills,
    normalize_congress_bill,
)

NAME = "MEMBER-NAME-SENTINEL"
PARTY = "PARTY-SENTINEL"
MEMBER_ID = "MEMBER-ID-SENTINEL"


def sponsor(state, district=None):
    entry = {
        "bioguideId": MEMBER_ID,
        "firstName": NAME,
        "lastName": NAME,
        "fullName": NAME,
        "party": PARTY,
        "state": state,
    }
    if district is not None:
        entry["district"] = district
    return entry


def bill_payload(**overrides):
    bill = {
        "congress": 118,
        "type": "HR",
        "number": "1234",
        "title": "  Coastal   Flood Resilience Act ",
        "originChamber": "House",
        "introducedDate": "2023-03-01",
        "updateDate": "2023-04-02T08:15:00Z",
        "policyArea": {"name": "Water Resources Development"},
        "latestAction": {"actionDate": "2023-03-02", "text": "Referred to committee."},
        "cosponsors": {"count": 3, "url": "https://api.congress.gov/v3/x"},
        "sponsors": [sponsor("NY", 18)],
    }
    bill.update(overrides)
    return {"bill": bill, "request": {"format": "json"}}


def action(date="2023-03-01", text="Introduced in House", **extra):
    entry = {
        "actionDate": date,
        "text": text,
        "type": "IntroReferral",
        "actionCode": "Intro-H",
        "sourceSystem": {"code": 9, "name": "Library of Congress"},
    }
    entry.update(extra)
    return entry


def hearing(jacket=51234, **overrides):
    entry = {
        "congress": 118,
        "chamber": "House",
        "jacketNumber": jacket,
        "number": 7,
        "part": 1,
        "title": "Flood Mapping Oversight",
        "dates": [{"date": "2023-05-10"}, {"date": "2023-05-09"}],
        "committees": [
            {"name": "Transportation Committee", "systemCode": "HSPW00"},
            {"name": "Science Committee", "systemCode": "hssy00"},
        ],
        "formats": [
            {"type": "PDF", "url": "https://www.congress.gov/h.pdf"},
            {"type": "Formatted Text", "url": "https://www.congress.gov/h.htm"},
        ],
    }
    entry.update(overrides)
    return {"hearing": entry}


def test_normalizes_bill_actions_and_hearings():
    record = normalize_congress_bill(
        bill_payload(),
        actions={"actions": [
            action("2023-03-02", "Referred to the Committee.", actionCode="H11100",
                   committees=[{"name": "Transportation Committee", "systemCode": "hspw00"}]),
            action(),
        ]},
        hearings=[hearing()],
    )
    assert record["record_id"] == "118-hr-1234"
    assert record["congress"] == 118
    assert record["bill_type"] == "HR"
    assert record["number"] == 1234
    assert record["title"] == "Coastal Flood Resilience Act"
    assert record["origin_chamber"] == "House"
    assert record["introduced_date"] == "2023-03-01"
    assert record["update_date"] == "2023-04-02T08:15:00Z"
    assert record["policy_area"] == "Water Resources Development"
    assert record["latest_action"] == {"date": "2023-03-02", "text": "Referred to committee."}
    assert record["cosponsor_count"] == 3
    assert record["states"] == ["NY"]
    assert record["districts"] == ["NY-18"]
    assert record["pilot_states"] == ["NY"]
    assert record["pilot_districts"] == ["NY-18"]
    assert [entry["date"] for entry in record["actions"]] == ["2023-03-01", "2023-03-02"]
    assert record["actions"][1]["committees"] == ["hspw00"]
    assert record["actions"][0] == {
        "date": "2023-03-01",
        "time": None,
        "code": "Intro-H",
        "type": "IntroReferral",
        "source": "Library of Congress",
        "text": "Introduced in House",
        "committees": [],
    }
    (normalized_hearing,) = record["hearings"]
    assert normalized_hearing["hearing_id"] == "118-house-51234"
    assert normalized_hearing["dates"] == ["2023-05-09", "2023-05-10"]
    assert [c["code"] for c in normalized_hearing["committees"]] == ["hspw00", "hssy00"]
    assert [f["type"] for f in normalized_hearing["formats"]] == ["Formatted Text", "PDF"]
    assert json.loads(json.dumps(record)) == record


def test_no_personal_names_identifiers_or_party_labels():
    record = normalize_congress_bill(
        bill_payload(sponsors=[sponsor("SC", 1), sponsor("FL")])
    )
    text = json.dumps(record)
    for sentinel in (NAME, PARTY, MEMBER_ID):
        assert sentinel not in text
    assert "party" not in text.lower()


@pytest.mark.parametrize(
    ("sponsors", "districts", "pilot_states", "pilot_districts"),
    [
        ([sponsor("NY", 1)], ["NY-01"], ["NY"], ["NY-01"]),
        ([sponsor("NY", "12")], ["NY-12"], ["NY"], ["NY-12"]),
        ([sponsor("sc", 1)], ["SC-01"], ["SC"], ["SC-01"]),
        ([sponsor("WY", 0)], ["WY-AL"], ["WY"], ["WY-AL"]),
        ([sponsor("WY", "AL")], ["WY-AL"], ["WY"], ["WY-AL"]),
        ([sponsor("FL")], [], ["FL"], []),
        ([sponsor("NY", 3)], ["NY-03"], ["NY"], []),
        ([sponsor("CA", 12)], ["CA-12"], [], []),
        ([], [], [], []),
    ],
)
def test_pilot_tagging(sponsors, districts, pilot_states, pilot_districts):
    record = normalize_congress_bill(bill_payload(sponsors=sponsors))
    assert record["districts"] == districts
    assert record["pilot_states"] == pilot_states
    assert record["pilot_districts"] == pilot_districts


def test_pilot_constants():
    assert PILOT_DISTRICTS == {"NY-18", "NY-01", "NY-12", "SC-01", "WY-AL"}
    assert PILOT_STATES == {"NY", "SC", "FL", "WY"}


def test_bare_objects_and_optional_fields():
    bare = bill_payload()["bill"]
    for field in ("originChamber", "introducedDate", "updateDate", "policyArea",
                  "latestAction", "cosponsors", "sponsors"):
        del bare[field]
    record = normalize_congress_bill(bare, actions=[action()], hearings=[hearing()["hearing"]])
    assert record["origin_chamber"] is None
    assert record["latest_action"] is None
    assert record["cosponsor_count"] is None
    assert record["states"] == []
    assert len(record["actions"]) == 1
    assert len(record["hearings"]) == 1


def test_output_is_deterministic_regardless_of_input_order():
    actions = [action("2023-03-0%d" % day, "Step %d" % day) for day in (3, 1, 2)]
    hearings = [hearing(3), hearing(1), hearing(2)]
    sponsors = [sponsor("WY", 0), sponsor("NY", 1)]
    first = normalize_congress_bill(
        bill_payload(sponsors=sponsors), actions=actions, hearings=hearings
    )
    second = normalize_congress_bill(
        bill_payload(sponsors=sponsors[::-1]), actions=actions[::-1], hearings=hearings[::-1]
    )
    assert json.dumps(first) == json.dumps(second)
    assert [h["jacket_number"] for h in first["hearings"]] == [1, 2, 3]
    assert first["districts"] == ["NY-01", "WY-AL"]


def test_duplicate_actions_collapse_and_time_orders_same_day():
    record = normalize_congress_bill(
        bill_payload(),
        actions=[
            action(text="Passed", actionTime="15:00:00"),
            action(text="Considered", actionTime="09:30:00"),
            action(text="Passed", actionTime="15:00:00"),
        ],
    )
    assert [entry["text"] for entry in record["actions"]] == ["Considered", "Passed"]


def test_input_is_not_mutated():
    payload = bill_payload()
    actions = [action()]
    snapshot = copy.deepcopy((payload, actions))
    normalize_congress_bill(payload, actions=actions)
    assert (payload, actions) == snapshot


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"congress": 0}, "bill.congress"),
        ({"congress": True}, "bill.congress"),
        ({"type": "XR"}, "bill.type"),
        ({"number": "12a"}, "bill.number"),
        ({"title": "  "}, "bill.title"),
        ({"originChamber": "Assembly"}, "bill.originChamber"),
        ({"introducedDate": "2023-13-01"}, "bill.introducedDate"),
        ({"latestAction": "Referred"}, "bill.latestAction"),
        ({"cosponsors": {"count": -1}}, "bill.cosponsors.count"),
        ({"sponsors": [{"state": "New York"}]}, "bill.sponsors.state"),
        ({"sponsors": [{"state": "NY", "district": -2}]}, "bill.sponsors.district"),
        ({"sponsors": ["NY-18"]}, "bill.sponsors"),
    ],
)
def test_invalid_bill_fields_are_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_congress_bill(bill_payload(**overrides))


def test_invalid_payload_shapes_are_rejected():
    with pytest.raises(ValueError, match="bill"):
        normalize_congress_bill([])
    with pytest.raises(ValueError, match="actions"):
        normalize_congress_bill(bill_payload(), actions={"items": []})
    with pytest.raises(ValueError, match="actions.actionDate"):
        normalize_congress_bill(bill_payload(), actions=[action(date="yesterday")])
    with pytest.raises(ValueError, match="actions.text"):
        normalize_congress_bill(bill_payload(), actions=[action(text="")])
    with pytest.raises(ValueError, match="hearings.chamber"):
        normalize_congress_bill(bill_payload(), hearings=[hearing(chamber="Lobby")])
    with pytest.raises(ValueError, match="duplicate hearing"):
        normalize_congress_bill(bill_payload(), hearings=[hearing(), hearing()])


def test_diff_identical_records_is_empty():
    record = normalize_congress_bill(bill_payload(), actions=[action()], hearings=[hearing()])
    assert diff_congress_bills(record, copy.deepcopy(record)) == []


def test_diff_reports_field_action_and_hearing_changes_in_order():
    before = normalize_congress_bill(
        bill_payload(),
        actions=[action()],
        hearings=[hearing(1), hearing(2)],
    )
    after = normalize_congress_bill(
        bill_payload(
            title="Coastal Flood Resilience Act of 2023",
            latestAction={"actionDate": "2023-06-01", "text": "Passed House."},
            sponsors=[sponsor("NY", 18), sponsor("WY", 0)],
        ),
        actions=[action(), action("2023-06-01", "Passed House.")],
        hearings=[hearing(2, title="Revised Title"), hearing(3)],
    )
    changes = diff_congress_bills(before, after)
    summary = [(c["field"], c["kind"], c["key"]) for c in changes]
    assert summary == [
        ("actions", "added", summary[0][2]),
        ("districts", "modified", None),
        ("hearings", "removed", "118-house-1"),
        ("hearings", "modified", "118-house-2"),
        ("hearings", "added", "118-house-3"),
        ("latest_action", "modified", None),
        ("pilot_districts", "modified", None),
        ("pilot_states", "modified", None),
        ("states", "modified", None),
        ("title", "modified", None),
    ]
    assert changes[0]["after"]["text"] == "Passed House."
    assert changes[6]["before"] == ["NY-18"]
    assert changes[6]["after"] == ["NY-18", "WY-AL"]
    assert all(c["record_id"] == "118-hr-1234" for c in changes)
    assert diff_congress_bills(before, after) == changes
    assert json.loads(json.dumps(changes)) == changes


def test_diff_removed_action():
    before = normalize_congress_bill(bill_payload(), actions=[action(), action("2023-03-05", "X")])
    after = normalize_congress_bill(bill_payload(), actions=[action()])
    (change,) = diff_congress_bills(before, after)
    assert change["kind"] == "removed"
    assert change["before"]["text"] == "X"
    assert change["after"] is None


def test_diff_rejects_mismatched_or_invalid_records():
    record = normalize_congress_bill(bill_payload())
    other = normalize_congress_bill(bill_payload(number=99))
    with pytest.raises(ValueError, match="same bill"):
        diff_congress_bills(record, other)
    with pytest.raises(ValueError, match="normalized"):
        diff_congress_bills(record, None)
    with pytest.raises(ValueError, match="finite"):
        diff_congress_bills(record, {**record, "cosponsor_count": float("nan")})
