"""Deterministic tests for Sunlight minutes action normalization and linkage.

Fixtures describe public meeting records only.  Personal names and free-form
commentary must never appear in normalized output.
"""
import copy
import json

import pytest

import subnet_contracts.sunlight.minutes_actions as minutes_actions
from subnet_contracts.sunlight.agenda_diff import (
    AgendaDiffResult,
    diff_agendas,
)
from subnet_contracts.sunlight.minutes_actions import (
    link_agenda_to_minutes,
    normalize_minutes_record,
)


RECORD_KEYS = {"meeting_date", "body", "source_url", "actions"}
ACTION_KEYS = {
    "item_id",
    "resolution_number",
    "title",
    "motion",
    "outcome",
    "tally",
}
LINK_KEYS = {
    "agenda_item_id",
    "action_id",
    "match",
    "outcome",
    "resolution_number",
    "title",
    "action",
    "agenda_item",
}
AGENDA_ITEM_KEYS = {
    "item_id",
    "title",
    "status",
    "position",
    "resolution_number",
}


def _meeting_record():
    return {
        "meeting_date": "03/10/2026",
        "body": "Town Council",
        "source_url": "https://records.example.gov/minutes",
        "actions": [
            {
                "item_id": "7.1",
                "resolution_number": "R-2026-001",
                "title": "  Adopt   the   annual   budget  ",
                "motion": "approve",
                "outcome": "approved",
                "tally": {"aye": 5, "nay": 1, "abstain": 1},
            },
            {
                "item_id": "7.2",
                "resolution_number": "R-2026-002",
                "title": "Table   the   variance request",
                "motion": "laid on the table",
                "outcome": "tabled",
                "tally": {"for": 4, "against": 2},
            },
        ],
    }


def _agenda_items():
    return [
        {"item_id": "7.1", "title": "Adopt the annual budget"},
        {"item_id": "7.2", "title": "Table the variance request"},
    ]


def test_exports_and_mapping_access():
    assert set(minutes_actions.__all__) == {
        "normalize_minutes_record",
        "link_agenda_to_minutes",
    }

    result = normalize_minutes_record(_meeting_record())
    assert isinstance(result, dict)
    assert result.actions is result["actions"]
    assert result["items"] is result["actions"]

    action = result.actions[0]
    assert isinstance(action, dict)
    assert action.tally == {"yes": 5, "no": 1, "abstain": 1}
    assert action["roll_call"] == {"yes": 5, "no": 1, "abstain": 1}
    assert action["votes"] == action.tally


def test_full_meeting_record_normalization():
    result = normalize_minutes_record(_meeting_record())

    assert result["meeting_date"] == "2026-03-10"
    assert result["body"] == "Town Council"
    assert result["source_url"] == "https://records.example.gov/minutes"
    assert len(result["actions"]) == 2

    first, second = result["actions"]
    assert first["item_id"] == "7.1"
    assert first["resolution_number"] == "R-2026-001"
    assert first["title"] == "Adopt the annual budget"
    assert first["motion"] == "adopt"
    assert first["outcome"] == "adopted"
    assert first["tally"] == {"yes": 5, "no": 1, "abstain": 1}

    assert second["item_id"] == "7.2"
    assert second["resolution_number"] == "R-2026-002"
    assert second["title"] == "Table the variance request"
    assert second["motion"] == "table"
    assert second["outcome"] == "tabled"
    assert second["tally"] == {"yes": 4, "no": 2}


def test_single_action_mapping_and_json_string():
    single = {
        "motion": "pass",
        "outcome": "passed",
        "resolution_number": "R-9",
        "title": "  A   single   action ",
    }
    result = normalize_minutes_record(single)

    assert isinstance(result, dict)
    assert set(result) == ACTION_KEYS
    assert result["motion"] == "adopt"
    assert result["outcome"] == "adopted"
    assert result["title"] == "A single action"
    assert result["resolution_number"] == "R-9"

    from_json = normalize_minutes_record(json.dumps(single))
    assert json.dumps(from_json, sort_keys=True) == json.dumps(
        result, sort_keys=True
    )

    with pytest.raises(ValueError):
        normalize_minutes_record('{"actions": [}')
    with pytest.raises(TypeError):
        normalize_minutes_record("[1, 2, 3]")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("approve", "adopt"),
        ("adopt", "adopt"),
        ("pass", "adopt"),
        ("table", "table"),
        ("laid on the table", "table"),
        ("defer", "defer"),
        ("postpone", "defer"),
        ("continue", "defer"),
        ("deny", "reject"),
        ("fail", "reject"),
        ("withdraw", "withdraw"),
        ("amend", "amend"),
        ("refer", "refer"),
        ("receive", "receive"),
        ("file", "receive"),
        ("something else entirely", "other"),
    ],
)
def test_motion_aliases(raw, expected):
    result = normalize_minutes_record({"actions": [{"motion": raw}]})
    assert result["actions"][0]["motion"] == expected


def test_missing_motion_is_none():
    result = normalize_minutes_record({"actions": [{"outcome": "pending"}]})
    assert result["actions"][0]["motion"] is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("approved", "adopted"),
        ("passed", "adopted"),
        ("adopted", "adopted"),
        ("tabled", "tabled"),
        ("deferred", "deferred"),
        ("continued", "deferred"),
        ("postponed", "deferred"),
        ("failed", "rejected"),
        ("defeated", "rejected"),
        ("denied", "rejected"),
        ("withdrawn", "withdrawn"),
        ("referred", "referred"),
        ("received", "received"),
        ("pending", "pending"),
        ("no action", "no_action"),
    ],
)
def test_outcome_aliases(raw, expected):
    result = normalize_minutes_record({"actions": [{"outcome": raw}]})
    assert result["actions"][0]["outcome"] == expected


def test_unknown_outcome_raises():
    with pytest.raises(ValueError):
        normalize_minutes_record({"actions": [{"outcome": "banana"}]})


def test_roll_call_mapping_counts_and_aliases():
    result = normalize_minutes_record(
        {
            "actions": [
                {"tally": {"yes": 5, "no": 1, "abstain": 2}},
                {"tally": {"aye": 3, "nay": 1, "for": 2, "against": 1,
                           "abstain": 1}},
            ]
        }
    )
    assert result["actions"][0]["tally"] == {
        "yes": 5,
        "no": 1,
        "abstain": 2,
    }
    assert result["actions"][1]["tally"] == {
        "yes": 5,
        "no": 2,
        "abstain": 1,
    }


def test_roll_call_name_to_vote_mapping_drops_names():
    result = normalize_minutes_record(
        {
            "actions": [
                {
                    "tally": {
                        "VOTER_ALPHA": "aye",
                        "VOTER_BETA": "nay",
                        "VOTER_GAMMA": "aye",
                    }
                }
            ]
        }
    )
    assert result["actions"][0]["tally"] == {"yes": 2, "no": 1}


def test_roll_call_category_lists_count_lengths_and_drop_names():
    result = normalize_minutes_record(
        {
            "actions": [
                {
                    "tally": {
                        "aye": ["VOTER_ALPHA", "VOTER_BETA"],
                        "nay": ["VOTER_GAMMA"],
                    }
                }
            ]
        }
    )
    assert result["actions"][0]["tally"] == {"yes": 2, "no": 1}


def test_roll_call_list_forms():
    from_strings = normalize_minutes_record(
        {"actions": [{"tally": ["aye", "nay", "aye"]}]}
    )
    assert from_strings["actions"][0]["tally"] == {"yes": 2, "no": 1}

    from_dicts = normalize_minutes_record(
        {
            "actions": [
                {
                    "tally": [
                        {"name": "VOTER_ALPHA", "vote": "aye"},
                        {"name": "VOTER_BETA", "vote": "nay"},
                    ]
                }
            ]
        }
    )
    assert from_dicts["actions"][0]["tally"] == {"yes": 1, "no": 1}


def test_roll_call_nested_votes_and_pairs():
    nested = normalize_minutes_record(
        {"actions": [{"tally": {"votes": {"yes": 4, "no": 2}}}]}
    )
    assert nested["actions"][0]["tally"] == {"yes": 4, "no": 2}

    pairs = normalize_minutes_record(
        {"actions": [{"tally": [["aye", 3], ["nay", 1]]}]}
    )
    assert pairs["actions"][0]["tally"] == {"yes": 3, "no": 1}

    string_pairs = normalize_minutes_record(
        {"actions": [{"tally": [["yes", "4"], ["no", "0"]]}]}
    )
    assert string_pairs["actions"][0]["tally"] == {"yes": 4, "no": 0}


def test_roll_call_zero_and_numeric_string_counts():
    result = normalize_minutes_record(
        {"actions": [{"tally": {"yes": 0, "no": "0", "abstain": "3"}}]}
    )
    assert result["actions"][0]["tally"] == {
        "yes": 0,
        "no": 0,
        "abstain": 3,
    }


@pytest.mark.parametrize(
    "tally",
    [
        {"yes": -1},
        {"yes": True},
        {"yes": "many"},
        ["aye", "perhaps"],
        [["aye", -2]],
    ],
)
def test_invalid_roll_calls_raise(tally):
    with pytest.raises(ValueError):
        normalize_minutes_record({"actions": [{"tally": tally}]})


def test_personal_names_and_commentary_are_excluded():
    secrets = [
        "MOVER_NAME",
        "SECONDER_NAME",
        "SPONSOR_ONE",
        "SPONSOR_TWO",
        "CLERK_NAME",
        "NOTES_COMMENTARY",
        "COMMENTS_COMMENTARY",
        "SUMMARY_COMMENTARY",
        "DESCRIPTION_COMMENTARY",
        "VOTER_ALPHA",
        "VOTER_BETA",
        "VOTER_GAMMA",
    ]
    record = {
        "meeting_date": "03/10/2026",
        "body": "Town Council",
        "source_url": "https://records.example.gov/minutes",
        "moved_by": "MOVER_NAME",
        "seconded_by": "SECONDER_NAME",
        "sponsors": ["SPONSOR_ONE", "SPONSOR_TWO"],
        "clerk": "CLERK_NAME",
        "notes": "NOTES_COMMENTARY",
        "comments": "COMMENTS_COMMENTARY",
        "summary": "SUMMARY_COMMENTARY",
        "description": "DESCRIPTION_COMMENTARY",
        "actions": [
            {
                "item_id": "7.1",
                "resolution_number": "R-2026-001",
                "title": "Budget adoption",
                "motion": "approve",
                "outcome": "approved",
                "moved_by": "MOVER_NAME",
                "seconded_by": "SECONDER_NAME",
                "sponsors": ["SPONSOR_ONE"],
                "clerk": "CLERK_NAME",
                "notes": "NOTES_COMMENTARY",
                "comments": "COMMENTS_COMMENTARY",
                "summary": "SUMMARY_COMMENTARY",
                "description": "DESCRIPTION_COMMENTARY",
                "tally": {
                    "aye": ["VOTER_ALPHA", "VOTER_BETA"],
                    "nay": ["VOTER_GAMMA"],
                },
            }
        ],
    }
    agenda = [{"item_id": "7.1", "title": "Budget adoption"}]

    normalized = normalize_minutes_record(record)
    links = link_agenda_to_minutes(agenda, record)

    normalized_json = json.dumps(normalized)
    links_json = json.dumps(links)
    for secret in secrets:
        assert secret not in normalized_json
        assert secret not in links_json

    assert set(normalized) <= RECORD_KEYS
    for action in normalized["actions"]:
        assert set(action) <= ACTION_KEYS
    for link in links:
        assert set(link) <= LINK_KEYS
        assert set(link["agenda_item"]) <= AGENDA_ITEM_KEYS
    assert set(links.to_dict()) == {
        "links",
        "unmatched_agenda_items",
        "unmatched_actions",
    }


def test_keyed_actions_are_order_independent_and_lists_preserve_order():
    first = {
        "actions": {
            "b": {"title": "Bee", "motion": "approve"},
            "a": {"title": "Ay", "motion": "deny"},
        }
    }
    second = {
        "actions": {
            "a": {"title": "Ay", "motion": "deny"},
            "b": {"title": "Bee", "motion": "approve"},
        }
    }
    assert json.dumps(
        normalize_minutes_record(first), sort_keys=True
    ) == json.dumps(normalize_minutes_record(second), sort_keys=True)

    listed = normalize_minutes_record(
        {"actions": [{"title": "Second"}, {"title": "First"}]}
    )
    assert [action["title"] for action in listed["actions"]] == [
        "Second",
        "First",
    ]


def test_link_by_exact_item_id():
    links = link_agenda_to_minutes(
        [{"item_id": "7.1", "title": "Anything"}],
        {"actions": [{"item_id": "7.1", "outcome": "adopted"}]},
    )
    assert len(links) == 1
    assert links[0]["agenda_item_id"] == "7.1"
    assert links[0]["action_id"] == "7.1"
    assert links[0]["match"] == "item_id"


def test_link_by_resolution_number():
    links = link_agenda_to_minutes(
        [{"item_id": "7.2", "resolution_number": "R-2026-002"}],
        {"actions": [{"resolution_number": "R-2026-002"}]},
    )
    assert len(links) == 1
    assert links[0]["match"] == "resolution_number"
    assert links[0]["resolution_number"] == "R-2026-002"


def test_link_by_cross_reference_in_both_directions():
    forward = link_agenda_to_minutes(
        [{"item_id": "7.3", "resolution_number": "R-2026-003"}],
        {"actions": [{"item_id": "R-2026-003"}]},
    )
    assert len(forward) == 1
    assert forward[0]["match"] == "cross_reference"

    reverse = link_agenda_to_minutes(
        [{"item_id": "7.3"}],
        {"actions": [{"resolution_number": "7.3"}]},
    )
    assert len(reverse) == 1
    assert reverse[0]["match"] == "cross_reference"


def test_link_by_title_fallback_ignores_case_and_punctuation():
    links = link_agenda_to_minutes(
        [{"item_id": "7.4", "title": "Approve 2026 Budget!"}],
        {"actions": [{"title": "approve 2026 budget"}]},
    )
    assert len(links) == 1
    assert links[0]["match"] == "title"
    assert links[0]["title"] == "approve 2026 budget"


def test_link_match_priority():
    # An exact item_id match wins even when an earlier agenda item matches
    # the action title.
    exact = link_agenda_to_minutes(
        [
            {"item_id": "a", "title": "Same Title"},
            {"item_id": "b", "title": "Other"},
        ],
        {"actions": [{"item_id": "b", "title": "Same Title"}]},
    )
    assert len(exact) == 1
    assert exact[0]["agenda_item_id"] == "b"
    assert exact[0]["match"] == "item_id"

    # Within one candidate, resolution number outranks title.
    resolution = link_agenda_to_minutes(
        [
            {
                "item_id": "a",
                "title": "Same Title",
                "resolution_number": "R-1",
            }
        ],
        {"actions": [{"resolution_number": "R-1", "title": "Same Title"}]},
    )
    assert resolution[0]["match"] == "resolution_number"

    # Cross-reference outranks resolution number for the same candidate.
    cross = link_agenda_to_minutes(
        [{"item_id": "R-2", "resolution_number": "R-1"}],
        {"actions": [{"item_id": "R-1", "resolution_number": "R-2"}]},
    )
    assert cross[0]["match"] == "cross_reference"


def test_unmatched_records_and_result_accessors():
    links = link_agenda_to_minutes(
        [
            {"item_id": "a", "title": "A"},
            {"item_id": "b", "title": "B"},
        ],
        {
            "actions": [
                {"item_id": "a", "outcome": "adopted"},
                {"item_id": "z", "outcome": "tabled"},
            ]
        },
    )

    assert len(links) == 1
    assert [item["item_id"] for item in links.unmatched_agenda_items] == ["b"]
    assert [action["item_id"] for action in links.unmatched_actions] == ["z"]
    assert links.unmatched_agenda_item_ids == ["b"]
    assert links.unmatched_action_ids == ["z"]
    assert links.counts == {
        "links": 1,
        "unmatched_agenda_items": 1,
        "unmatched_actions": 1,
    }

    assert links["links"] is links
    assert links["unmatched_agenda_items"] == links.unmatched_agenda_items
    assert links["unmatched_actions"] == links.unmatched_actions
    assert links["unmatched_agenda_item_ids"] == ["b"]
    assert links["unmatched_action_ids"] == ["z"]
    assert links["counts"] == links.counts

    payload = links.to_dict()
    assert set(payload) == {
        "links",
        "unmatched_agenda_items",
        "unmatched_actions",
    }
    assert payload["links"][0]["agenda_item_id"] == "a"
    assert payload["unmatched_agenda_items"][0]["item_id"] == "b"
    assert payload["unmatched_actions"][0]["item_id"] == "z"


def test_link_against_agenda_diff_added_entries():
    before = {"fetch_status": "complete", "items": []}
    after = {
        "fetch_status": "complete",
        "items": [
            {"item_id": "2026-001", "title": "Alpha"},
            {"item_id": "2026-002", "title": "Beta"},
        ],
    }
    diff = diff_agendas(before, after)
    assert isinstance(diff, AgendaDiffResult)
    assert [item.item_id for item in diff.added] == ["2026-001", "2026-002"]

    links = link_agenda_to_minutes(
        diff,
        {
            "actions": [
                {"item_id": "2026-001", "outcome": "adopted"},
                {"title": "beta", "outcome": "adopted"},
            ]
        },
    )
    assert [link["match"] for link in links] == ["item_id", "title"]
    assert [link["agenda_item_id"] for link in links] == [
        "2026-001",
        "2026-002",
    ]


def test_link_against_agenda_diff_modified_uses_after_item():
    before = {
        "fetch_status": "complete",
        "items": [{"item_id": "m", "title": "Old Title", "status": "proposed"}],
    }
    after = {
        "fetch_status": "complete",
        "items": [
            {"item_id": "m", "title": "New Title", "status": "approved"}
        ],
    }
    diff = diff_agendas(before, after)
    assert len(diff.modified) == 1

    links = link_agenda_to_minutes(
        diff, {"actions": [{"title": "new title"}]}
    )
    assert len(links) == 1
    assert links[0]["match"] == "title"
    assert links[0]["agenda_item"]["title"] == "New Title"
    assert links[0]["agenda_item"]["status"] == "approved"


def test_link_against_snapshot_mapping_and_plain_list():
    snapshot = {"items": [{"item_id": "s1", "title": "Snapshot Item"}]}
    from_snapshot = link_agenda_to_minutes(
        snapshot, {"actions": [{"item_id": "s1"}]}
    )
    assert len(from_snapshot) == 1
    assert from_snapshot[0]["match"] == "item_id"

    plain = [{"item_id": "l1", "title": "List Item"}]
    from_list = link_agenda_to_minutes(
        plain, {"actions": [{"item_id": "l1"}]}
    )
    assert len(from_list) == 1
    assert from_list[0]["agenda_item_id"] == "l1"


def test_reversed_argument_order_auto_detection():
    minutes = {
        "meeting_date": "03/10/2026",
        "actions": [
            {"item_id": "7.1", "outcome": "adopted"},
            {"title": "table the variance request", "outcome": "tabled"},
        ],
    }
    agenda = _agenda_items()

    normal = link_agenda_to_minutes(agenda, minutes)
    reversed_order = link_agenda_to_minutes(minutes, agenda)

    assert reversed_order.to_dict() == normal.to_dict()
    assert [link["match"] for link in reversed_order] == [
        "item_id",
        "title",
    ]


def test_determinism_no_mutation_and_json_round_trip():
    record = _meeting_record()
    agenda = _agenda_items()
    record_copy = copy.deepcopy(record)
    agenda_copy = copy.deepcopy(agenda)

    normalized_first = normalize_minutes_record(record)
    links_first = link_agenda_to_minutes(agenda, record)

    assert record == record_copy
    assert agenda == agenda_copy

    normalized_second = normalize_minutes_record(record)
    links_second = link_agenda_to_minutes(agenda, record)

    assert json.dumps(normalized_first, sort_keys=True) == json.dumps(
        normalized_second, sort_keys=True
    )
    assert json.dumps(links_first, sort_keys=True) == json.dumps(
        links_second, sort_keys=True
    )

    assert json.loads(json.dumps(normalized_first)) == normalized_first
    assert json.loads(json.dumps(links_first)) == list(links_first)


@pytest.mark.parametrize("value", [None, 42, [1, 2, 3]])
def test_normalize_rejects_non_mappings(value):
    with pytest.raises(TypeError):
        normalize_minutes_record(value)


def test_malformed_action_entry_raises():
    with pytest.raises(ValueError):
        normalize_minutes_record({"actions": [42]})


def test_bad_meeting_date_raises():
    with pytest.raises(ValueError):
        normalize_minutes_record(
            {"meeting_date": "not-a-date", "actions": []}
        )


def test_link_missing_arguments_raise():
    with pytest.raises(TypeError):
        link_agenda_to_minutes()
    with pytest.raises(TypeError):
        link_agenda_to_minutes({"items": []})
    with pytest.raises(TypeError):
        link_agenda_to_minutes(minutes_record={"actions": []})