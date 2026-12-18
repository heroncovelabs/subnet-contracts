import copy
import json

import pytest

from subnet_contracts.sunlight.ny_state_leg_adapter import diff_ny_bills, normalize_ny_bill


def _payload(**overrides):
    bill = {
        "basePrintNo": "S1234",
        "session": 2025,
        "printNo": "S1234",
        "billType": {"chamber": "SENATE", "resolution": False},
        "title": "Relates to  public  records retention",
        "activeVersion": "",
        "status": {
            "statusType": "IN_SENATE_COMM",
            "statusDesc": "In Senate Committee",
            "actionDate": "2025-01-10",
            "committeeName": "Finance",
        },
        "sponsor": {"member": {"shortName": "MEMBER-X", "fullName": "Member X"}},
        "amendments": {
            "items": {
                "": {
                    "printNo": "S1234",
                    "version": "",
                    "publishDate": "2025-01-10",
                    "sameAs": {"items": [{"printNo": "A5678", "session": 2025}]},
                    "coSponsors": {"items": [{"shortName": "MEMBER-Y"}]},
                }
            }
        },
        "actions": {
            "items": [
                {
                    "billId": {"printNo": "S1234", "session": 2025, "version": ""},
                    "date": "2025-01-10",
                    "chamber": "SENATE",
                    "sequenceNo": 1,
                    "text": "REFERRED TO FINANCE",
                }
            ]
        },
        "committeeAgendas": {
            "items": [
                {
                    "agendaId": {"number": 3, "year": 2025},
                    "committeeId": {"chamber": "SENATE", "name": "Finance"},
                }
            ]
        },
        "calendars": {"items": []},
    }
    bill.update(overrides)
    return {"success": True, "message": "", "result": bill}


def _amended():
    payload = _payload()
    bill = payload["result"]
    bill["activeVersion"] = "A"
    bill["printNo"] = "S1234A"
    bill["status"] = {
        "statusType": "ADVANCED_TO_THIRD",
        "statusDesc": "Advanced to Third Reading",
        "actionDate": "2025-02-03",
        "committeeName": None,
    }
    bill["amendments"]["items"]["A"] = {
        "printNo": "S1234A",
        "version": "A",
        "publishDate": "2025-01-28",
        "sameAs": {"items": []},
    }
    bill["actions"]["items"] += [
        {
            "billId": {"printNo": "S1234A", "session": 2025, "version": "A"},
            "date": "2025-01-28",
            "chamber": "SENATE",
            "sequenceNo": 2,
            "text": "AMEND AND RECOMMIT TO FINANCE",
        },
        {
            "billId": {"printNo": "S1234A", "session": 2025, "version": "A"},
            "date": "2025-02-03",
            "chamber": "SENATE",
            "sequenceNo": 3,
            "text": "ADVANCED TO THIRD READING",
        },
    ]
    bill["calendars"] = {"items": [{"year": 2025, "calendarNumber": 112}]}
    return payload


def test_normalize_preserves_identity_status_and_urls():
    record = normalize_ny_bill(_payload())
    assert record["schema"] == "sunlight.ny_state_bill.v1"
    assert record["jurisdiction"] == "US-NY"
    assert record["session"] == 2025
    assert record["base_print_no"] == "S1234"
    assert record["print_no"] == "S1234"
    assert record["chamber"] == "senate"
    assert record["title"] == "Relates to public records retention"
    assert record["status"] == {
        "type": "IN_SENATE_COMM",
        "description": "In Senate Committee",
        "action_date": "2025-01-10",
        "committee": "Finance",
    }
    assert record["urls"] == {
        "official": "https://www.nysenate.gov/legislation/bills/2025/S1234",
        "api": "https://legislation.nysenate.gov/api/3/bills/2025/S1234",
    }
    assert record["amendments"] == [
        {
            "version": "",
            "print_no": "S1234",
            "publish_date": "2025-01-10",
            "same_as": ["A5678"],
            "url": "https://www.nysenate.gov/legislation/bills/2025/S1234/amendment/original",
        }
    ]
    assert record["actions"] == [
        {
            "sequence_no": 1,
            "date": "2025-01-10",
            "chamber": "senate",
            "print_no": "S1234",
            "text": "REFERRED TO FINANCE",
        }
    ]
    assert record["committee_agendas"] == [
        {"year": 2025, "agenda_no": 3, "chamber": "senate", "committee": "Finance"}
    ]
    assert record["calendars"] == []


def test_normalize_drops_personal_names():
    text = json.dumps(normalize_ny_bill(_payload()))
    assert "MEMBER" not in text
    assert "sponsor" not in text.lower()


def test_normalize_accepts_bare_bill_and_is_deterministic():
    wrapped = _payload()
    bare = copy.deepcopy(wrapped["result"])
    bare["actions"]["items"].append(
        {"date": "2025-01-09", "chamber": "SENATE", "sequenceNo": 0, "text": "INTRODUCED"}
    )
    shuffled = copy.deepcopy(bare)
    shuffled["actions"]["items"].reverse()
    record = normalize_ny_bill(bare)
    assert record == normalize_ny_bill(shuffled)
    assert [a["sequence_no"] for a in record["actions"]] == [0, 1]
    assert record["actions"][0]["print_no"] is None


def test_normalize_amended_bill_uses_active_print_number():
    record = normalize_ny_bill(_amended())
    assert record["print_no"] == "S1234A"
    assert record["active_version"] == "A"
    assert [a["print_no"] for a in record["amendments"]] == ["S1234", "S1234A"]
    assert record["amendments"][1]["url"].endswith("/2025/S1234/amendment/A")
    assert record["calendars"] == [{"year": 2025, "calendar_no": 112}]


def test_normalize_assembly_bill_and_list_containers():
    payload = _payload(
        basePrintNo="a0042",
        billType={"chamber": "ASSEMBLY"},
        amendments=[{"printNo": "A42", "publishDate": "2025-03-01"}],
        actions=[],
        committeeAgendas=None,
        calendars=None,
        status=None,
        title=None,
    )
    record = normalize_ny_bill(payload)
    assert record["base_print_no"] == "A42"
    assert record["chamber"] == "assembly"
    assert record["title"] is None
    assert record["status"] == {
        "type": None, "description": None, "action_date": None, "committee": None,
    }
    assert record["committee_agendas"] == [] and record["calendars"] == []


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"basePrintNo": "X12"}, "basePrintNo"),
        ({"basePrintNo": "S"}, "basePrintNo"),
        ({"session": "2025"}, "session"),
        ({"session": True}, "session"),
        ({"billType": {"chamber": "ASSEMBLY"}}, "billType.chamber"),
        ({"activeVersion": "B"}, "activeVersion"),
        ({"status": {"actionDate": "2025-13-40"}}, "status.actionDate"),
        ({"amendments": [{"printNo": "S999"}]}, "does not belong"),
        ({"amendments": [{"printNo": "S1234A", "version": "B"}]}, "version"),
        ({"actions": [{"sequenceNo": 1, "chamber": "SENATE", "text": ""}]}, "text"),
        ({"actions": [{"sequenceNo": -1, "chamber": "SENATE", "text": "X"}]}, "sequenceNo"),
        ({"actions": [{"sequenceNo": 1, "chamber": "HOUSE", "text": "X"}]}, "chamber"),
        ({"actions": "nope"}, "actions"),
        ({"calendars": [{"year": 2025}]}, "calendarNumber"),
        ({"committeeAgendas": [{"agendaId": {"number": 1, "year": 2025}}]}, "committeeId"),
    ],
)
def test_normalize_rejects_invalid_payloads(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_ny_bill(_payload(**overrides))


def test_normalize_rejects_conflicting_duplicates_and_failures():
    duplicate = _payload()
    duplicate["result"]["actions"]["items"].append(
        {"sequenceNo": 1, "chamber": "SENATE", "date": "2025-01-11", "text": "OTHER"}
    )
    with pytest.raises(ValueError, match="conflicting"):
        normalize_ny_bill(duplicate)
    with pytest.raises(ValueError, match="failure"):
        normalize_ny_bill({"success": False, "result": {}})
    with pytest.raises(ValueError, match="payload"):
        normalize_ny_bill(["S1234"])


def test_diff_identical_bills_has_no_changes():
    result = diff_ny_bills(_payload(), _payload())
    assert result["schema"] == "sunlight.ny_state_bill_diff.v1"
    assert result["change_count"] == 0
    assert result["changes"] == []
    assert result["print_no"] == {"old": "S1234", "new": "S1234"}
    assert result["urls"]["official"] == "https://www.nysenate.gov/legislation/bills/2025/S1234"


def test_diff_reports_amendment_status_actions_and_calendar():
    result = diff_ny_bills(_payload(), _amended())
    summary = [(c["kind"], c["path"]) for c in result["changes"]]
    assert summary == [
        ("changed", "print_no"),
        ("changed", "active_version"),
        ("changed", "status.action_date"),
        ("removed", "status.committee"),
        ("changed", "status.description"),
        ("changed", "status.type"),
        ("added", "amendments[A]"),
        ("added", "actions[2]"),
        ("added", "actions[3]"),
        ("added", "calendars[2025/112]"),
    ]
    assert result["change_count"] == len(summary)
    assert result["print_no"] == {"old": "S1234", "new": "S1234A"}
    status_type = result["changes"][5]
    assert (status_type["old"], status_type["new"]) == ("IN_SENATE_COMM", "ADVANCED_TO_THIRD")
    assert result["changes"][6]["new"]["print_no"] == "S1234A"


def test_diff_reports_field_level_changes_and_removals():
    old = _payload()
    new = _payload()
    new["result"]["actions"]["items"][0]["text"] = "REFERRED TO RULES"
    new["result"]["amendments"]["items"][""]["sameAs"] = {"items": []}
    new["result"]["committeeAgendas"] = {"items": []}
    result = diff_ny_bills(old, new)
    assert [(c["kind"], c["path"], c["old"], c["new"]) for c in result["changes"]] == [
        ("changed", "amendments[original].same_as", ["A5678"], []),
        ("changed", "actions[1].text", "REFERRED TO FINANCE", "REFERRED TO RULES"),
        ("removed", "committee_agendas[2025/3/senate/Finance]",
         {"year": 2025, "agenda_no": 3, "chamber": "senate", "committee": "Finance"}, None),
    ]


def test_diff_accepts_normalized_records_and_matches_raw_diff():
    raw_diff = diff_ny_bills(_payload(), _amended())
    record_diff = diff_ny_bills(normalize_ny_bill(_payload()), normalize_ny_bill(_amended()))
    assert raw_diff == record_diff
    assert json.dumps(raw_diff, sort_keys=True) == json.dumps(record_diff, sort_keys=True)


def test_diff_rejects_different_bills():
    with pytest.raises(ValueError, match="base_print_no"):
        diff_ny_bills(_payload(), _payload(basePrintNo="S99", amendments=None, actions=None))
    with pytest.raises(ValueError, match="session"):
        diff_ny_bills(_payload(), _payload(session=2023))
