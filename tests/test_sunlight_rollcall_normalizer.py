import copy
import json

import pytest

from subnet_contracts.sunlight.rollcall_normalizer import SOURCES, normalize_rollcall

NAME = "MEMBER-NAME-SENTINEL"
PARTY = "PARTY-SENTINEL"
MEMBER_ID = "MEMBER-ID-SENTINEL"


def congress_payload(**overrides):
    vote = {
        "congress": 118,
        "sessionNumber": 1,
        "rollCallNumber": "17",
        "legislationType": "HR",
        "legislationNumber": "21",
        "startDate": "2023-01-12T12:59:00-05:00",
        "voteQuestion": "  On   Passage ",
        "result": "Passed",
        "sourceDataURL": "https://clerk.house.gov/evs/2023/roll017.xml",
        "votePartyTotal": [
            {"voteParty": PARTY, "yeaTotal": 200, "nayTotal": 10,
             "presentTotal": 1, "notVotingTotal": 2},
            {"voteParty": PARTY, "yeaTotal": 21, "nayTotal": 190,
             "presentTotal": 0, "notVotingTotal": 9},
        ],
    }
    vote.update(overrides)
    return {"houseRollCallVote": vote, "request": {"format": "json"}}


def member():
    return {"memberId": MEMBER_ID, "fullName": NAME, "shortName": NAME, "party": PARTY}


def ny_payload(**overrides):
    vote = {
        "billId": {"basePrintNo": "S1234", "printNo": "S1234A", "session": 2023},
        "voteType": "FLOOR",
        "voteDate": "2023-06-07",
        "committee": None,
        "memberVotes": {
            "items": {
                "AYE": {"size": 2, "items": [member(), member()]},
                "AYEWR": {"items": [member()]},
                "NAY": {"size": 1, "items": [member()]},
                "ABD": {"size": 1, "items": [member()]},
                "EXC": {"size": 1, "items": [member()]},
                "ABS": {"size": 1, "items": [member()]},
            },
            "size": 6,
        },
        "url": "https://www.nysenate.gov/legislation/bills/2023/S1234",
    }
    vote.update(overrides)
    return vote


def sc_payload(**overrides):
    record = {
        "session": 125,
        "body": "House",
        "bill": "h3456",
        "rollcall": 88,
        "date": "2024-02-14",
        "question": "Second reading",
        "result": "Passed",
        "yeas": 100,
        "nays": "12",
        "excused": 3,
        "not_voting": 4,
        "url": "https://www.scstatehouse.gov/votehistory.php?KEY=88",
        "sponsor": NAME,
    }
    record.update(overrides)
    return record


def fl_payload(**overrides):
    record = {
        "session": "2024",
        "chamber": "Senate",
        "bill_number": "CS/CS/HB 0007",
        "sequence": 412,
        "vote_date": "2024-03-01",
        "motion": "Third Reading",
        "result": "Passed",
        "yeas": 30,
        "nays": 8,
        "not_voting": 2,
        "url": "https://www.flsenate.gov/Session/Bill/2024/7/Vote/412.PDF",
        "members": [{"name": NAME, "vote": "Y"}],
    }
    record.update(overrides)
    return record


def wy_payload(**overrides):
    record = {
        "year": 2025,
        "chamber": "H",
        "rollCallNumber": 5,
        "billNum": "HB12",
        "voteDate": "2025-01-20",
        "motion": "3rd Reading",
        "result": "Passed",
        "ayes": 50,
        "nays": 9,
        "conflicts": 1,
        "excused": 2,
        "absent": 0,
        "url": "https://wyoleg.gov/Legislation/2025/HB0012",
        "ayeNames": [NAME],
    }
    record.update(overrides)
    return record


def nyc_vote(value):
    return {"VoteId": 1, "VotePersonId": MEMBER_ID, "VotePersonName": NAME,
            "VoteValueName": value}


def nyc_payload(**overrides):
    record = {
        "EventItemId": 345678,
        "EventDate": "2024-05-02T00:00:00",
        "EventItemMatterFile": " Int 0123-2024 ",
        "EventItemActionName": "Approved by Council",
        "EventItemPassedFlagName": "Pass",
        "EventItemMover": NAME,
        "votes": [nyc_vote("Affirmative"), nyc_vote("Affirmative"), nyc_vote("Negative"),
                  nyc_vote("Abstain"), nyc_vote("Absent"), nyc_vote("Excused")],
    }
    record.update(overrides)
    return record


PAYLOADS = {
    "congress": congress_payload,
    "ny": ny_payload,
    "sc": sc_payload,
    "fl": fl_payload,
    "wy": wy_payload,
    "nyc": nyc_payload,
}


def test_sources_cover_every_publisher():
    assert SOURCES == ("congress", "fl", "ny", "nyc", "sc", "wy")


def test_congress_house_vote_sums_party_totals():
    record = normalize_rollcall(congress_payload(), source="congress")
    assert record == {
        "rollcall_id": "US:118:1:17",
        "source": "congress",
        "jurisdiction": "US",
        "chamber": "house",
        "bill_id": "118-hr-21",
        "date": "2023-01-12",
        "roll_call_number": 17,
        "question": "On Passage",
        "result": "Passed",
        "url": "https://clerk.house.gov/evs/2023/roll017.xml",
        "counts": {"yeas": 221, "nays": 200, "abstain": 1, "absent": 11},
        "total": 433,
    }


def test_congress_procedural_vote_has_no_bill():
    vote = congress_payload()["houseRollCallVote"]
    del vote["legislationType"], vote["legislationNumber"]
    record = normalize_rollcall(vote, source="congress")
    assert record["bill_id"] is None


def test_ny_member_groups_are_counted_by_code():
    record = normalize_rollcall(ny_payload(), source="ny")
    assert record["rollcall_id"] == "US-NY:2023:S1234A:floor:2023-06-07"
    assert record["chamber"] == "senate"
    assert record["bill_id"] == "2023-S1234"
    assert record["roll_call_number"] is None
    assert record["url"] == "https://www.nysenate.gov/legislation/bills/2023/S1234"
    assert record["counts"] == {"yeas": 3, "nays": 1, "abstain": 1, "absent": 2}
    assert record["total"] == 7


def test_ny_committee_vote_uses_committee_chamber():
    payload = ny_payload(
        voteType="committee",
        committee={"chamber": "SENATE", "name": "Finance"},
        url=None,
    )
    record = normalize_rollcall(payload, source="ny")
    assert record["chamber"] == "senate"
    assert record["rollcall_id"].endswith(":committee:2023-06-07")
    assert record["url"] is None


def test_sc_rollcall_combines_excused_and_not_voting():
    record = normalize_rollcall(sc_payload(), source="sc")
    assert record["rollcall_id"] == "US-SC:125:house:88"
    assert record["bill_id"] == "H 3456"
    assert record["counts"] == {"yeas": 100, "nays": 12, "abstain": 0, "absent": 7}
    assert record["total"] == 119


def test_fl_bill_id_ignores_committee_substitute_prefixes():
    record = normalize_rollcall(fl_payload(), source="fl")
    assert record["rollcall_id"] == "US-FL:2024:senate:412"
    assert record["bill_id"] == "us-fl:2024:HB7"
    assert record["question"] == "Third Reading"
    assert record["counts"] == {"yeas": 30, "nays": 8, "abstain": 0, "absent": 2}


def test_wy_conflicts_are_abstentions_and_bill_number_is_padded():
    record = normalize_rollcall(wy_payload(), source="wy")
    assert record["rollcall_id"] == "US-WY:2025:house:5"
    assert record["bill_id"] == "2025-HB0012"
    assert record["counts"] == {"yeas": 50, "nays": 9, "abstain": 1, "absent": 2}
    assert record["total"] == 62


def test_nyc_votes_are_counted_and_url_is_official_api():
    record = normalize_rollcall(nyc_payload(), source="nyc")
    assert record["rollcall_id"] == "US-NY-NYC:345678"
    assert record["chamber"] == "council"
    assert record["bill_id"] == "Int 0123-2024"
    assert record["date"] == "2024-05-02"
    assert record["result"] == "Pass"
    assert record["url"] == "https://webapi.legistar.com/v1/nyc/EventItems/345678/Votes"
    assert record["counts"] == {"yeas": 2, "nays": 1, "abstain": 1, "absent": 2}


def test_nyc_empty_vote_list_yields_zero_tally():
    record = normalize_rollcall(nyc_payload(votes=[]), source="nyc")
    assert record["counts"] == {"yeas": 0, "nays": 0, "abstain": 0, "absent": 0}
    assert record["total"] == 0


@pytest.mark.parametrize("source", sorted(PAYLOADS))
def test_no_names_party_labels_or_member_ids_are_copied(source):
    text = json.dumps(normalize_rollcall(PAYLOADS[source](), source=source))
    for sentinel in (NAME, PARTY, MEMBER_ID):
        assert sentinel not in text


@pytest.mark.parametrize("source", sorted(PAYLOADS))
def test_output_is_deterministic_and_input_is_untouched(source):
    payload = PAYLOADS[source]()
    original = copy.deepcopy(payload)
    first = normalize_rollcall(payload, source=source)
    reordered = json.loads(json.dumps(payload, sort_keys=True))
    assert normalize_rollcall(reordered, source=source) == first
    assert normalize_rollcall(json.dumps(payload), source=source) == first
    assert normalize_rollcall(json.dumps(payload).encode(), source=source) == first
    assert payload == original
    assert list(first) == [
        "rollcall_id", "source", "jurisdiction", "chamber", "bill_id", "date",
        "roll_call_number", "question", "result", "url", "counts", "total",
    ]


def test_unknown_source_is_rejected():
    with pytest.raises(ValueError, match="source"):
        normalize_rollcall(sc_payload(), source="tx")


@pytest.mark.parametrize("payload", ["not json", "[1, 2]", 7, None])
def test_non_object_payloads_are_rejected(payload):
    with pytest.raises(ValueError, match="payload"):
        normalize_rollcall(payload, source="sc")


@pytest.mark.parametrize(
    "source, overrides, field",
    [
        ("congress", {"rollCallNumber": 0}, "rollCallNumber"),
        ("congress", {"legislationType": "XB"}, "legislationType"),
        ("congress", {"votePartyTotal": []}, "votePartyTotal"),
        ("congress", {"startDate": "2023-13-40"}, "startDate"),
        ("congress", {"sourceDataURL": "ftp://clerk.house.gov/x"}, "sourceDataURL"),
        ("ny", {"voteType": "VOICE"}, "voteType"),
        ("ny", {"billId": {"basePrintNo": "1234", "session": 2023}}, "basePrintNo"),
        ("ny", {"memberVotes": {"items": {"MAYBE": {"size": 1}}}}, "memberVotes"),
        ("ny", {"memberVotes": {"items": {"AYE": {}}}}, "memberVotes.AYE"),
        ("sc", {"yeas": None}, "yeas"),
        ("sc", {"nays": -1}, "nays"),
        ("sc", {"excused": True}, "excused"),
        ("sc", {"body": "Assembly"}, "body"),
        ("sc", {"bill": "X 12"}, "bill"),
        ("fl", {"session": "24"}, "session"),
        ("fl", {"bill_number": "HZ 7"}, "bill_number"),
        ("fl", {"not_voting": "two"}, "not_voting"),
        ("wy", {"billNum": "12"}, "billNum"),
        ("wy", {"chamber": "Council"}, "chamber"),
        ("nyc", {"votes": [{"VoteValueName": "Maybe"}]}, "VoteValueName"),
        ("nyc", {"votes": None}, "votes"),
        ("nyc", {"EventDate": ""}, "EventDate"),
    ],
)
def test_malformed_fields_raise_value_error_naming_the_field(source, overrides, field):
    payload = PAYLOADS[source]()
    target = payload["houseRollCallVote"] if source == "congress" else payload
    target.update(overrides)
    with pytest.raises(ValueError, match=field):
        normalize_rollcall(payload, source=source)
