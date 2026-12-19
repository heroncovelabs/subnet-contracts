"""Deterministic tests for the Sunlight follow rule engine."""

import copy
import itertools
from datetime import date

import pytest

from subnet_contracts.sunlight.follow_rule_engine import (
    RULE_KINDS,
    dedup_key,
    evaluate_follow_rules,
)


def rule(rule_id, kind, value, resident_id="res-1"):
    return {"rule_id": rule_id, "resident_id": resident_id, "kind": kind, "value": value}


def record(matter_id="M-100", **extra):
    base = {
        "matter_id": matter_id,
        "change": "added",
        "record_date": "2026-05-20",
        "title": "Rezoning of Harbor Street parcels",
        "summary": "Planning Board hearing on short-term rental limits.",
        "body": "Planning Board",
        "places": ["Ward 3", "Harbor Street"],
        "topics": ["Housing", "Zoning"],
    }
    base.update(extra)
    return base


def matched(events):
    return [(e["resident_id"], e["matter_id"], e["matched_rule_ids"]) for e in events]


@pytest.mark.parametrize(
    "kind, value",
    [
        ("place", "ward 3"),
        ("body", "PLANNING   board"),
        ("topic", "housing"),
        ("keyword", "short-term rental"),
        ("matter", "M-100"),
    ],
)
def test_each_rule_kind_matches(kind, value):
    events = evaluate_follow_rules([rule("r1", kind, value)], [record()])
    assert len(events) == 1
    event = events[0]
    assert event == {
        "dedup_key": dedup_key("res-1", "M-100", "added", "2026-05-20"),
        "resident_id": "res-1",
        "matter_id": "M-100",
        "change": "added",
        "record_date": "2026-05-20",
        "title": "Rezoning of Harbor Street parcels",
        "matched_rule_ids": ["r1"],
        "matched_kinds": [kind],
    }


@pytest.mark.parametrize(
    "kind, value",
    [
        ("place", "Ward 4"),
        ("body", "City Council"),
        ("topic", "Transit"),
        ("keyword", "budget"),
        ("matter", "M-101"),
    ],
)
def test_each_rule_kind_ignores_non_matching_record(kind, value):
    assert evaluate_follow_rules([rule("r1", kind, value)], [record()]) == []


def test_rule_kinds_constant():
    assert RULE_KINDS == {"place", "body", "topic", "keyword", "matter"}


def test_keyword_matches_whole_words_only():
    rules = [rule("r1", "keyword", "zon"), rule("r2", "keyword", "harbor street", "res-2")]
    events = evaluate_follow_rules(rules, [record()])
    assert matched(events) == [("res-2", "M-100", ["r2"])]


def test_keyword_matches_summary_and_spans_whitespace():
    rec = record(title="Agenda", summary="Discussion of tree\n  canopy policy.")
    events = evaluate_follow_rules([rule("r1", "keyword", "Tree Canopy")], [rec])
    assert matched(events) == [("res-1", "M-100", ["r1"])]


def test_keyword_regex_characters_are_literal():
    rec = record(title="Fund (A) transfer", summary="")
    assert evaluate_follow_rules([rule("r1", "keyword", "(A)")], [rec]) != []
    assert evaluate_follow_rules([rule("r1", "keyword", "A.")], [rec]) == []


def test_place_and_topic_are_exact_not_substring():
    rules = [rule("r1", "place", "Ward"), rule("r2", "topic", "Housing Policy")]
    assert evaluate_follow_rules(rules, [record()]) == []


def test_matter_rule_is_case_insensitive():
    events = evaluate_follow_rules([rule("r1", "matter", "m-100")], [record()])
    assert len(events) == 1


def test_one_event_per_resident_change_with_all_matching_rules():
    rules = [
        rule("r-topic", "topic", "Zoning"),
        rule("r-place", "place", "Harbor Street"),
        rule("r-matter", "matter", "M-100"),
        rule("r-miss", "body", "School Board"),
    ]
    events = evaluate_follow_rules(rules, [record()])
    assert len(events) == 1
    assert events[0]["matched_rule_ids"] == ["r-matter", "r-place", "r-topic"]
    assert events[0]["matched_kinds"] == ["matter", "place", "topic"]


def test_different_residents_get_separate_events():
    rules = [rule("a", "topic", "Zoning", "res-b"), rule("b", "topic", "Zoning", "res-a")]
    events = evaluate_follow_rules(rules, [record()])
    assert [e["resident_id"] for e in events] == ["res-a", "res-b"]
    assert events[0]["dedup_key"] != events[1]["dedup_key"]


def test_distinct_changes_and_days_are_separate_events():
    records = [
        record(change="modified", record_date="2026-05-21"),
        record(change="added"),
        record(change="modified"),
    ]
    events = evaluate_follow_rules([rule("r1", "matter", "M-100")], records)
    assert [(e["record_date"], e["change"]) for e in events] == [
        ("2026-05-20", "added"),
        ("2026-05-20", "modified"),
        ("2026-05-21", "modified"),
    ]
    assert len({e["dedup_key"] for e in events}) == 3


def test_already_sent_keys_are_suppressed():
    rules = [rule("r1", "topic", "Zoning")]
    records = [record("M-1"), record("M-2")]
    first = evaluate_follow_rules(rules, records)
    assert len(first) == 2
    rerun = evaluate_follow_rules(rules, records, already_sent=[first[0]["dedup_key"]])
    assert [e["matter_id"] for e in rerun] == ["M-2"]
    sent_all = {e["dedup_key"] for e in first}
    assert evaluate_follow_rules(rules, records, already_sent=sent_all) == []


def test_identical_duplicates_collapse():
    rules = [rule("r1", "topic", "Zoning")] * 2
    events = evaluate_follow_rules(rules, [record(), record()])
    assert len(events) == 1


def test_conflicting_duplicate_rule_rejected():
    rules = [rule("r1", "topic", "Zoning"), rule("r1", "topic", "Housing")]
    with pytest.raises(ValueError, match="conflicting"):
        evaluate_follow_rules(rules, [record()])


def test_conflicting_duplicate_record_rejected():
    with pytest.raises(ValueError, match="conflicting"):
        evaluate_follow_rules([rule("r1", "matter", "M-100")], [record(), record(title="Other")])


def test_output_independent_of_input_order():
    rules = [
        rule("r1", "topic", "Zoning", "res-2"),
        rule("r2", "keyword", "rental", "res-1"),
        rule("r3", "matter", "M-7", "res-1"),
    ]
    records = [record("M-7"), record("M-3", record_date="2026-05-19"), record("M-9", topics=[])]
    expected = evaluate_follow_rules(rules, records)
    for rule_order in itertools.permutations(rules):
        for record_order in itertools.permutations(records):
            assert evaluate_follow_rules(list(rule_order), list(record_order)) == expected
    assert [(e["resident_id"], e["record_date"], e["matter_id"]) for e in expected] == [
        ("res-1", "2026-05-19", "M-3"),
        ("res-1", "2026-05-20", "M-7"),
        ("res-1", "2026-05-20", "M-9"),
        ("res-2", "2026-05-19", "M-3"),
        ("res-2", "2026-05-20", "M-7"),
    ]


def test_inputs_are_not_mutated():
    rules = [rule("r1", "topic", "Zoning")]
    records = [record()]
    snapshot = copy.deepcopy((rules, records))
    evaluate_follow_rules(rules, records)
    assert (rules, records) == snapshot


def test_optional_record_fields_may_be_missing():
    rec = {"matter_id": "M-1", "change": "Removed", "record_date": date(2026, 5, 20)}
    rules = [rule("r1", "topic", "Zoning"), rule("r2", "keyword", "x"), rule("r3", "matter", "M-1")]
    events = evaluate_follow_rules(rules, [rec])
    assert len(events) == 1
    assert events[0]["change"] == "removed"
    assert events[0]["record_date"] == "2026-05-20"
    assert events[0]["title"] == ""
    assert events[0]["matched_rule_ids"] == ["r3"]


def test_empty_inputs_yield_no_events():
    assert evaluate_follow_rules([], [record()]) == []
    assert evaluate_follow_rules([rule("r1", "topic", "Zoning")], []) == []


def test_dedup_key_is_stable_sha256():
    key = dedup_key("res-1", "M-100", "added", "2026-05-20")
    assert key == dedup_key("res-1", "M-100", "added", "2026-05-20")
    assert len(key) == 64 and int(key, 16) >= 0
    assert key != dedup_key("res-1", "M-100", "added", "2026-05-21")


@pytest.mark.parametrize(
    "bad_rule, message",
    [
        ("not a rule", "rule"),
        (rule("r1", "agency", "x"), "kind"),
        (rule("", "topic", "x"), "rule_id"),
        (rule("r1", "topic", "x", resident_id=None), "resident_id"),
        (rule("r1", "topic", "   "), "value"),
    ],
)
def test_invalid_rules_rejected(bad_rule, message):
    with pytest.raises(ValueError, match=message):
        evaluate_follow_rules([bad_rule], [record()])


@pytest.mark.parametrize(
    "bad_record, message",
    [
        (["M-1"], "record"),
        (record(matter_id=""), "matter_id"),
        (record(change=None), "change"),
        (record(record_date="05/20/2026"), "record_date"),
        (record(title=5), "title"),
        (record(places="Ward 3"), "places"),
        (record(topics=["Housing", ""]), "topics"),
    ],
)
def test_invalid_records_rejected(bad_record, message):
    with pytest.raises(ValueError, match=message):
        evaluate_follow_rules([rule("r1", "topic", "Zoning")], [bad_record])


@pytest.mark.parametrize("bad", ["rules", {"rule_id": "r1"}, None])
def test_non_iterable_collections_rejected(bad):
    with pytest.raises(ValueError, match="rules"):
        evaluate_follow_rules(bad, [record()])
    with pytest.raises(ValueError, match="records"):
        evaluate_follow_rules([], bad)


def test_already_sent_string_rejected():
    with pytest.raises(ValueError, match="already_sent"):
        evaluate_follow_rules([], [], already_sent="abc")
