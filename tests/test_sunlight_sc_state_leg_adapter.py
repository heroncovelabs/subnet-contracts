import json

import pytest

from subnet_contracts.sunlight.sc_state_leg_adapter import (
    diff_sc_bills,
    normalize_sc_bill,
    normalize_sc_committee_meeting,
    normalize_sc_journal,
    normalize_sc_record,
)


def _bill(**overrides):
    base = {
        "session": 126,
        "bill_number": "H.3001",
        "title": "A bill to amend the Code of Laws relating to  public records",
        "status": "Referred to Committee on Judiciary",
        "introduced_date": "2025-01-14",
        "actions": [
            {"date": "2025-01-14", "chamber": "House", "description": "Referred to Committee on Judiciary"},
            {"date": "2024-12-05", "chamber": "House", "description": "Prefiled"},
        ],
        "sponsors": ["sponsor-a", "sponsor-b"],
    }
    base.update(overrides)
    return base


def _journal(**overrides):
    base = {"session": 126, "chamber": "senate", "date": "2025-02-04", "bills": ["S.12", "H 3001", "S 2"]}
    base.update(overrides)
    return base


def _meeting(**overrides):
    base = {
        "session": "126",
        "chamber": "joint",
        "committee": "Joint Bond Review Committee",
        "date": "2025-03-11",
        "time": "10:00",
        "location": "Room 105",
        "agenda": ["h3001"],
    }
    base.update(overrides)
    return base


# --- bills -----------------------------------------------------------------


def test_bill_normalizes_ids_session_and_url():
    record = normalize_sc_bill(_bill())
    assert record["record_type"] == "bill"
    assert record["jurisdiction"] == "SC"
    assert record["session"] == 126
    assert record["session_years"] == [2025, 2026]
    assert record["bill_id"] == "H 3001"
    assert record["chamber"] == "house"
    assert record["bill_number"] == 3001
    assert record["official_url"] == "https://www.scstatehouse.gov/sess126_2025-2026/bills/3001.htm"
    assert record["title"] == "A bill to amend the Code of Laws relating to public records"


def test_bill_actions_sorted_and_counted():
    record = normalize_sc_bill(_bill())
    assert [a["date"] for a in record["actions"]] == ["2024-12-05", "2025-01-14"]
    assert record["actions"][0]["chamber"] == "house"
    assert record["action_count"] == 2
    assert record["last_action_date"] == "2025-01-14"


def test_bill_reduces_sponsors_to_count_without_names():
    record = normalize_sc_bill(_bill())
    assert record["sponsor_count"] == 2
    assert "sponsor-a" not in json.dumps(record)
    assert normalize_sc_bill(_bill(sponsors=5))["sponsor_count"] == 5
    assert normalize_sc_bill(_bill(sponsors=None))["sponsor_count"] == 0


@pytest.mark.parametrize(
    "bill_number, chamber, expected",
    [
        ("H.3001", None, "H 3001"),
        ("h 3001", None, "H 3001"),
        ("S.0001", None, "S 1"),
        ("s1", "Senate", "S 1"),
        (3001, "house", "H 3001"),
        ("27", "S", "S 27"),
    ],
)
def test_bill_id_formats(bill_number, chamber, expected):
    payload = _bill(bill_number=bill_number, actions=[])
    if chamber is not None:
        payload["chamber"] = chamber
    assert normalize_sc_bill(payload)["bill_id"] == expected


def test_bill_defaults_without_optional_fields():
    record = normalize_sc_bill({"session": 125, "bill_number": "S 5", "title": "Joint resolution"})
    assert record["session_years"] == [2023, 2024]
    assert record["status"] == "Introduced"
    assert record["introduced_date"] is None
    assert record["last_action_date"] is None
    assert record["actions"] == []
    assert record["official_url"] == "https://www.scstatehouse.gov/sess125_2023-2024/bills/5.htm"


def test_bill_status_and_introduced_fall_back_to_actions():
    record = normalize_sc_bill(_bill(status=None, introduced_date=None))
    assert record["introduced_date"] == "2024-12-05"
    assert record["status"] == "Referred to Committee on Judiciary"


def test_bill_is_independent_of_key_and_action_order():
    payload = _bill()
    reordered = dict(reversed(list(payload.items())))
    reordered["actions"] = list(reversed(payload["actions"]))
    assert normalize_sc_bill(payload) == normalize_sc_bill(reordered)


def test_bill_does_not_mutate_input():
    payload = _bill()
    snapshot = json.dumps(payload, sort_keys=True)
    normalize_sc_bill(payload)
    assert json.dumps(payload, sort_keys=True) == snapshot


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"session": 12}, "session"),
        ({"session": True}, "session"),
        ({"session": "abc"}, "session"),
        ({"bill_number": "X.12"}, "bill_number"),
        ({"bill_number": "H.0"}, "bill_number"),
        ({"bill_number": 12}, "chamber is required"),
        ({"bill_number": "H.12", "chamber": "senate"}, "does not match"),
        ({"chamber": "assembly"}, "chamber"),
        ({"title": "   "}, "title"),
        ({"title": 5}, "title"),
        ({"introduced_date": "2025-13-01"}, "introduced_date"),
        ({"introduced_date": "2030-01-01"}, "outside session"),
        ({"introduced_date": "2024-11-30"}, "outside session"),
        ({"actions": "Prefiled"}, "actions"),
        ({"actions": [{"date": "2025-01-14", "chamber": "House"}]}, "actions\\[0\\]"),
        ({"sponsors": -1}, "sponsors"),
        ({"sponsors": "sponsor-a"}, "sponsors"),
    ],
)
def test_bill_rejects_invalid_input(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_sc_bill(_bill(**overrides))


def test_bill_requires_core_fields():
    with pytest.raises(ValueError, match="missing required fields \\['title'\\]"):
        normalize_sc_bill({"session": 126, "bill_number": "H 1"})
    with pytest.raises(ValueError, match="mapping"):
        normalize_sc_bill(["H 1"])


# --- journals --------------------------------------------------------------


def test_journal_normalization():
    record = normalize_sc_journal(_journal(page_count=42))
    assert record == {
        "record_type": "journal",
        "jurisdiction": "SC",
        "session": 126,
        "session_years": [2025, 2026],
        "journal_id": "SJ 2025-02-04",
        "chamber": "senate",
        "date": "2025-02-04",
        "bill_ids": ["H 3001", "S 2", "S 12"],
        "page_count": 42,
        "official_url": "https://www.scstatehouse.gov/sess126_2025-2026/sj25/20250204.htm",
    }


def test_journal_house_second_year_and_duplicate_bills():
    record = normalize_sc_journal(
        {"session": 126, "chamber": "H", "date": "2026-01-13", "bills": ["H.4", "H 4"]}
    )
    assert record["official_url"] == "https://www.scstatehouse.gov/sess126_2025-2026/hj26/20260113.htm"
    assert record["bill_ids"] == ["H 4"]
    assert record["page_count"] is None


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"chamber": "joint"}, "chamber"),
        ({"date": "2024-06-01"}, "outside session"),
        ({"bills": "S.12"}, "bills"),
        ({"bills": ["Z 1"]}, "bill_number"),
        ({"page_count": -3}, "page_count"),
    ],
)
def test_journal_rejects_invalid_input(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_sc_journal(_journal(**overrides))


# --- committee meetings ----------------------------------------------------


def test_committee_meeting_normalization():
    record = normalize_sc_committee_meeting(_meeting())
    assert record["record_type"] == "committee_meeting"
    assert record["session"] == 126
    assert record["chamber"] == "joint"
    assert record["meeting_id"] == "J:joint-bond-review-committee:2025-03-11T10:00"
    assert record["bill_ids"] == ["H 3001"]
    assert record["official_url"] == "https://www.scstatehouse.gov/meetings.php?chamber=J"


def test_committee_meeting_optional_fields():
    record = normalize_sc_committee_meeting(
        {"session": 126, "chamber": "house", "committee": "Ways and Means", "date": "2025-04-01"}
    )
    assert record["time"] is None
    assert record["location"] is None
    assert record["bill_ids"] == []
    assert record["meeting_id"] == "H:ways-and-means:2025-04-01"


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"time": "25:00"}, "time"),
        ({"time": "9am"}, "time"),
        ({"committee": ""}, "committee"),
        ({"chamber": "council"}, "chamber"),
        ({"date": "not-a-date"}, "date"),
    ],
)
def test_committee_meeting_rejects_invalid_input(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_sc_committee_meeting(_meeting(**overrides))


# --- dispatch --------------------------------------------------------------


def test_normalize_record_dispatches_on_type():
    assert normalize_sc_record({"type": "bill", **_bill()}) == normalize_sc_bill(_bill())
    assert normalize_sc_record({"type": "journal", **_journal()})["record_type"] == "journal"
    meeting = normalize_sc_record({"type": "committee_meeting", **_meeting()})
    assert meeting["record_type"] == "committee_meeting"
    with pytest.raises(ValueError, match="unknown record type"):
        normalize_sc_record({"type": "resolution"})
    with pytest.raises(ValueError, match="type"):
        normalize_sc_record({})


def test_records_are_json_serializable_and_deterministic():
    for record in (normalize_sc_bill(_bill()), normalize_sc_journal(_journal()),
                   normalize_sc_committee_meeting(_meeting())):
        encoded = json.dumps(record, sort_keys=True)
        assert json.loads(encoded) == record


# --- diff ------------------------------------------------------------------


def test_diff_reports_added_removed_and_changed():
    old = [_bill(), _bill(bill_number="S 2", actions=[], introduced_date="2025-01-14")]
    new_action = {"date": "2025-02-20", "chamber": "House", "description": "Committee report: Favorable"}
    new = [
        _bill(status="Committee report: Favorable", actions=_bill()["actions"] + [new_action]),
        _bill(bill_number="H 3010", actions=[]),
    ]
    result = diff_sc_bills(old, new)
    assert result["jurisdiction"] == "SC"
    assert result["added"] == ["126:H 3010"]
    assert result["removed"] == ["126:S 2"]
    assert result["unchanged"] == 0
    fields = [(c["bill"], c["field"], c["old"], c["new"]) for c in result["changed"]]
    assert fields == [
        ("126:H 3001", "status", "Referred to Committee on Judiciary", "Committee report: Favorable"),
        ("126:H 3001", "last_action_date", "2025-01-14", "2025-02-20"),
        ("126:H 3001", "action_count", 2, 3),
        ("126:H 3001", "actions", [], [
            {"date": "2025-02-20", "chamber": "house", "description": "Committee report: Favorable"},
        ]),
    ]


def test_diff_identical_inputs_reports_nothing():
    result = diff_sc_bills([_bill()], [_bill(actions=list(reversed(_bill()["actions"])))])
    assert result["added"] == [] and result["removed"] == [] and result["changed"] == []
    assert result["unchanged"] == 1


def test_diff_keys_bills_by_session():
    result = diff_sc_bills([_bill()], [_bill(session=127, actions=[], introduced_date="2027-01-12")])
    assert result["added"] == ["127:H 3001"]
    assert result["removed"] == ["126:H 3001"]


def test_diff_orders_keys_numerically_and_handles_empty():
    new = [_bill(bill_number=n, chamber="house", actions=[]) for n in ("10", "2", "100")]
    assert diff_sc_bills([], new)["added"] == ["126:H 2", "126:H 10", "126:H 100"]
    assert diff_sc_bills([], [])["unchanged"] == 0


def test_diff_rejects_duplicates():
    with pytest.raises(ValueError, match="new: duplicate bill H 3001"):
        diff_sc_bills([], [_bill(), _bill(bill_number="h.3001")])
