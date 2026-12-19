"""Deterministic tests for Sunlight per-matter roll-call vote ledgers."""
import copy
import json

import pytest

from subnet_contracts.sunlight.vote_rollcall_ledger import (
    VOTE_CATEGORIES,
    build_vote_ledger,
    ledger_digest,
)

MINUTES_URL = "https://records.example.gov/minutes/2026-03-10"
VIDEO_URL = "https://records.example.gov/video/2026-03-10"
COMMITTEE_URL = "https://records.example.gov/committee/2026-02-24"


def _rollcalls():
    return [
        {
            "rollcall_id": "rc-2",
            "date": "2026-03-10",
            "body": "  Town   Council ",
            "question": "On final adoption",
            "result": "Adopted",
            "counts": {"aye": 5, "nay": 1, "abstain": 0, "absent": 1},
            "sources": [
                {"url": VIDEO_URL},
                {"url": MINUTES_URL, "label": "Approved minutes"},
            ],
        },
        {
            "rollcall_id": "rc-1",
            "date": "2026-02-24",
            "body": "Finance Committee",
            "votes": [
                {"name": "Member A", "vote": "Yes"},
                {"name": "Member B", "vote": "No"},
                "aye",
                "Present",
                "Not Voting",
            ],
            "sources": [COMMITTEE_URL],
        },
    ]


def test_happy_path_ledger_shape_and_order():
    ledger = build_vote_ledger(" R-2026-001 ", _rollcalls())

    assert ledger["matter_id"] == "R-2026-001"
    assert ledger["rollcall_count"] == 2
    assert [rc["rollcall_id"] for rc in ledger["rollcalls"]] == ["rc-1", "rc-2"]

    committee, council = ledger["rollcalls"]
    assert committee == {
        "rollcall_id": "rc-1",
        "date": "2026-02-24",
        "body": "Finance Committee",
        "question": None,
        "result": None,
        "counts": {"aye": 2, "nay": 1, "abstain": 1, "absent": 1},
        "total": 5,
        "sources": [{"url": COMMITTEE_URL, "label": None}],
    }
    assert council["body"] == "Town Council"
    assert council["counts"] == {"aye": 5, "nay": 1, "abstain": 0, "absent": 1}
    assert council["total"] == 7
    assert council["sources"] == [
        {"url": MINUTES_URL, "label": "Approved minutes"},
        {"url": VIDEO_URL, "label": None},
    ]

    assert ledger["totals"] == {"aye": 7, "nay": 2, "abstain": 1, "absent": 2}
    assert ledger["sources"] == [COMMITTEE_URL, MINUTES_URL, VIDEO_URL]
    assert ledger["ledger_digest"] == ledger_digest(ledger)


def test_ledger_is_json_compatible_and_excludes_voter_names():
    text = json.dumps(build_vote_ledger("R-2026-001", _rollcalls()), sort_keys=True)
    assert "Member A" not in text
    assert "Member B" not in text
    assert json.loads(text)["rollcall_count"] == 2


def test_input_order_does_not_change_ledger_or_digest():
    forward = build_vote_ledger("R-2026-001", _rollcalls())
    backward = build_vote_ledger("R-2026-001", list(reversed(_rollcalls())))
    assert forward == backward
    assert len(forward["ledger_digest"]) == 64


def test_input_is_not_mutated():
    rollcalls = _rollcalls()
    snapshot = copy.deepcopy(rollcalls)
    build_vote_ledger("R-2026-001", rollcalls)
    assert rollcalls == snapshot


def test_digest_changes_when_counts_change():
    original = build_vote_ledger("R-2026-001", _rollcalls())
    changed_input = _rollcalls()
    changed_input[0]["counts"]["nay"] = 2
    changed = build_vote_ledger("R-2026-001", changed_input)
    assert changed["ledger_digest"] != original["ledger_digest"]


def test_empty_ledger():
    ledger = build_vote_ledger("ORD-7", [])
    assert ledger["rollcalls"] == []
    assert ledger["rollcall_count"] == 0
    assert ledger["totals"] == dict.fromkeys(VOTE_CATEGORIES, 0)
    assert ledger["sources"] == []
    assert ledger["ledger_digest"] == ledger_digest(ledger)


def test_count_aliases_are_summed_and_missing_categories_are_zero():
    ledger = build_vote_ledger(
        "ORD-7",
        [
            {
                "rollcall_id": "rc-1",
                "date": "2026-01-05",
                "counts": {"Yeas": 3, "Nays": 2, "excused": 1, "not_voting": 1},
                "sources": [MINUTES_URL],
            }
        ],
    )
    assert ledger["rollcalls"][0]["counts"] == {"aye": 3, "nay": 2, "abstain": 0, "absent": 2}
    assert ledger["rollcalls"][0]["total"] == 7


def test_same_date_rollcalls_ordered_by_id():
    rollcalls = [
        {"rollcall_id": rid, "date": "2026-01-05", "counts": {}, "sources": [MINUTES_URL]}
        for rid in ("rc-b", "rc-a", "rc-c")
    ]
    ledger = build_vote_ledger("ORD-7", rollcalls)
    assert [rc["rollcall_id"] for rc in ledger["rollcalls"]] == ["rc-a", "rc-b", "rc-c"]
    assert ledger["sources"] == [MINUTES_URL]


def test_duplicate_source_urls_keep_first_label():
    rollcall = {
        "rollcall_id": "rc-1",
        "date": "2026-01-05",
        "counts": {"aye": 1},
        "sources": [MINUTES_URL, {"url": MINUTES_URL, "label": "Minutes"}, MINUTES_URL],
    }
    ledger = build_vote_ledger("ORD-7", [rollcall])
    assert ledger["rollcalls"][0]["sources"] == [{"url": MINUTES_URL, "label": "Minutes"}]


def test_duplicate_rollcall_id_rejected():
    rollcalls = _rollcalls()
    rollcalls[1]["rollcall_id"] = "rc-2"
    with pytest.raises(ValueError, match="duplicate rollcall_id"):
        build_vote_ledger("R-2026-001", rollcalls)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda rc: rc.pop("rollcall_id"), "rollcall_id"),
        (lambda rc: rc.update(date="03/10/2026"), "ISO date"),
        (lambda rc: rc.update(date=None), "ISO date"),
        (lambda rc: rc.update(sources=[]), "official citations"),
        (lambda rc: rc.pop("sources"), "official citations"),
        (lambda rc: rc.update(sources=["ftp://records.example.gov/x"]), "http"),
        (lambda rc: rc.update(sources=[{"label": "Minutes"}]), "url"),
        (lambda rc: rc.update(counts={"aye": -1}), "non-negative"),
        (lambda rc: rc.update(counts={"aye": True}), "non-negative"),
        (lambda rc: rc.update(counts={"maybe": 1}), "unknown vote"),
        (lambda rc: rc.update(counts=[5, 1]), "must be an object"),
        (lambda rc: rc.update(votes=["aye"]), "exactly one"),
        (lambda rc: rc.pop("counts"), "exactly one"),
        (lambda rc: rc.update(body=""), "body"),
    ],
)
def test_invalid_rollcall_rejected(mutate, message):
    rollcalls = _rollcalls()
    mutate(rollcalls[0])
    with pytest.raises(ValueError, match=message):
        build_vote_ledger("R-2026-001", rollcalls)


@pytest.mark.parametrize("votes", ["aye", ["aye", 1], [{"vote": "maybe"}]])
def test_invalid_votes_rejected(votes):
    rollcalls = _rollcalls()
    rollcalls[1]["votes"] = votes
    with pytest.raises(ValueError):
        build_vote_ledger("R-2026-001", rollcalls)


@pytest.mark.parametrize("matter_id", [None, "", "   ", 42])
def test_invalid_matter_id_rejected(matter_id):
    with pytest.raises(ValueError, match="matter_id"):
        build_vote_ledger(matter_id, [])


@pytest.mark.parametrize("rollcalls", [None, "rc-1", {"rollcall_id": "rc-1"}])
def test_invalid_rollcall_container_rejected(rollcalls):
    with pytest.raises(ValueError, match="rollcalls"):
        build_vote_ledger("R-2026-001", rollcalls)


def test_non_mapping_rollcall_rejected():
    with pytest.raises(ValueError, match=r"rollcalls\[0\] must be an object"):
        build_vote_ledger("R-2026-001", ["rc-1"])
