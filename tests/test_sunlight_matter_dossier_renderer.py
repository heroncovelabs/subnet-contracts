"""Deterministic tests for the Sunlight civic matter dossier renderer.

Fixtures are synthetic public records; member names are placeholders.
"""
import copy
import json
from datetime import date

import pytest

from subnet_contracts.sunlight.matter_dossier_renderer import (
    SCHEMA_VERSION,
    build_matter_dossier,
    dossier_slug,
    render_matter_dossier,
    render_matter_dossier_html,
    render_matter_dossier_json,
)

MATTER = {
    "matter_id": "ORD 2026-14",
    "title": "Library   Hours Ordinance",
    "jurisdiction": "Example City",
    "proposal": "Extend branch library hours to 48 per week.",
    "responsible_body": "City Council",
    "status": "Adopted",
    "next_action": {"action": "Effective date", "date": "2026-07-01", "body": "City Council"},
    "history": [
        {"date": "2026-03-10", "action": "Second reading", "body": "City Council"},
        {"date": "2026-02-01", "action": "Introduced", "body": "City Council"},
        {"date": "2026-02-01", "action": "Referred to committee"},
    ],
    "amendments": [
        {
            "amendment_id": "A2",
            "date": "2026-03-10",
            "description": "Post hours at entrances.",
            "status": "Adopted",
        },
        {
            "amendment_id": "A1",
            "date": "2026-02-20",
            "description": "Raise minimum to 48 hours.",
            "sponsor": "Member Alpha",
            "status": "Adopted",
        },
    ],
    "votes": [
        {
            "date": "2026-03-10",
            "body": "City Council",
            "motion": "Adopt as amended",
            "result": "Passed",
            "roll_call": [
                {"member": "Member Gamma", "vote": "No"},
                {"member": "Member Alpha", "vote": "yes"},
                {"member": "Member Beta", "vote": "YES"},
            ],
        },
        {
            "date": "2026-02-20",
            "body": "Library Committee",
            "motion": "Recommend approval",
            "result": "Passed",
            "tally": {"yes": 3, "no": 0, "abstain": 1},
        },
    ],
    "documents": [
        {"title": "Adopted text", "url": "https://city.example.gov/ord-2026-14.pdf", "date": "2026-03-10", "kind": "Ordinance"},
        {"title": "Staff report", "url": "https://city.example.gov/staff-report.pdf"},
    ],
    "disposition": {"date": "2026-03-10", "outcome": "Adopted", "summary": "Adopted 2-1 as amended."},
    "internal_notes": "do not publish",
}


def _matter(**changes):
    matter = copy.deepcopy(MATTER)
    matter.update(changes)
    return matter


def test_build_normalises_core_fields():
    dossier = build_matter_dossier(MATTER)
    assert dossier["schema"] == SCHEMA_VERSION
    assert dossier["matter_id"] == "ORD 2026-14"
    assert dossier["slug"] == "ord-2026-14"
    assert dossier["title"] == "Library Hours Ordinance"
    assert dossier["responsible_body"] == "City Council"
    assert dossier["status"] == "Adopted"
    assert dossier["is_final"] is True
    assert dossier["next_action"] == {"action": "Effective date", "date": "2026-07-01", "body": "City Council"}


def test_unknown_fields_are_dropped():
    dossier = build_matter_dossier(MATTER)
    assert "internal_notes" not in dossier
    assert "do not publish" not in render_matter_dossier(MATTER)["json"]
    assert "do not publish" not in render_matter_dossier(MATTER)["html"]


def test_history_is_chronological_and_stable_for_same_day():
    actions = [event["action"] for event in build_matter_dossier(MATTER)["history"]]
    assert actions == ["Introduced", "Referred to committee", "Second reading"]


def test_amendments_votes_documents_sorted_by_date():
    dossier = build_matter_dossier(MATTER)
    assert [item["amendment_id"] for item in dossier["amendments"]] == ["A1", "A2"]
    assert [vote["body"] for vote in dossier["votes"]] == ["Library Committee", "City Council"]
    # Undated documents sort after dated ones.
    assert [doc["title"] for doc in dossier["documents"]] == ["Adopted text", "Staff report"]
    assert dossier["documents"][1]["date"] is None


def test_roll_call_computes_tally_and_sorts_members():
    vote = build_matter_dossier(MATTER)["votes"][1]
    assert vote["tally"] == {"yes": 2, "no": 1, "abstain": 0, "absent": 0}
    assert vote["roll_call"] == [
        {"member": "Member Alpha", "vote": "yes"},
        {"member": "Member Beta", "vote": "yes"},
        {"member": "Member Gamma", "vote": "no"},
    ]


def test_explicit_tally_fills_missing_choices():
    vote = build_matter_dossier(MATTER)["votes"][0]
    assert vote["tally"] == {"yes": 3, "no": 0, "abstain": 1, "absent": 0}
    assert vote["roll_call"] == []


def test_tally_matching_roll_call_is_accepted():
    votes = copy.deepcopy(MATTER["votes"])
    votes[0]["tally"] = {"yes": 2, "no": 1}
    dossier = build_matter_dossier(_matter(votes=votes))
    assert dossier["votes"][1]["tally"]["yes"] == 2


def test_minimal_pending_matter():
    matter = {
        "matter_id": "R-7",
        "title": "Park resolution",
        "proposal": "Rename the riverside park.",
        "responsible_body": "Parks Board",
        "status": "In committee",
    }
    dossier = build_matter_dossier(matter)
    assert dossier["is_final"] is False
    assert dossier["disposition"] is None
    assert dossier["next_action"] is None
    assert dossier["jurisdiction"] is None
    for key in ("history", "amendments", "votes", "documents"):
        assert dossier[key] == []
    page = render_matter_dossier_html(dossier)
    assert "No history recorded." in page
    assert "No amendments recorded." in page
    assert "No recorded votes." in page
    assert "No source documents recorded." in page
    assert "this matter is pending" in page
    assert "None scheduled" in page
    assert "Jurisdiction" not in page


def test_date_objects_are_accepted():
    history = [{"date": date(2026, 1, 5), "action": "Filed"}]
    dossier = build_matter_dossier(_matter(history=history))
    assert dossier["history"] == [{"date": "2026-01-05", "action": "Filed", "body": None}]


def test_next_action_without_date():
    dossier = build_matter_dossier(_matter(next_action={"action": "Awaiting mayor"}))
    assert dossier["next_action"] == {"action": "Awaiting mayor", "date": None, "body": None}
    assert "Awaiting mayor" in render_matter_dossier_html(dossier)


def test_json_is_canonical_and_roundtrips():
    output = render_matter_dossier(MATTER)
    assert output["json"].endswith("\n")
    parsed = json.loads(output["json"])
    assert parsed == build_matter_dossier(MATTER)
    assert output["json"] == json.dumps(parsed, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert output["slug"] == "ord-2026-14"


def test_rendering_is_deterministic():
    assert render_matter_dossier(MATTER) == render_matter_dossier(copy.deepcopy(MATTER))


def test_input_is_not_mutated():
    matter = copy.deepcopy(MATTER)
    render_matter_dossier(matter)
    assert matter == MATTER


def test_html_contains_every_section():
    page = render_matter_dossier(MATTER)["html"]
    assert page.startswith("<!DOCTYPE html>\n")
    assert "<title>ORD 2026-14: Library Hours Ordinance</title>" in page
    for section in ("proposal", "history", "amendments", "votes", "documents", "disposition"):
        assert f'<section id="{section}">' in page
    assert "Extend branch library hours to 48 per week." in page
    assert "<dd>City Council</dd>" in page
    assert "<dd>Adopted</dd>" in page
    assert '<time datetime="2026-07-01">2026-07-01</time>' in page
    assert "Raise minimum to 48 hours." in page
    assert "Yes 2, No 1, Abstain 0, Absent 0" in page
    assert "<td>Member Gamma</td><td>No</td>" in page
    assert '<a href="https://city.example.gov/ord-2026-14.pdf" rel="noopener">Adopted text</a> (Ordinance, 2026-03-10)' in page
    assert "Adopted 2-1 as amended." in page
    assert "Compiled solely from public records." in page


def test_html_is_self_contained():
    page = render_matter_dossier(MATTER)["html"]
    assert "<script" not in page
    assert "<link" not in page
    assert "Content-Security-Policy" in page


def test_html_escapes_values():
    dossier = build_matter_dossier(
        _matter(title="<script>alert(1)</script>", proposal='Fees & "charges"')
    )
    page = render_matter_dossier_html(dossier)
    assert "<script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "Fees &amp; &quot;charges&quot;" in page


@pytest.mark.parametrize(
    "matter_id, slug",
    [("ORD 2026-14", "ord-2026-14"), ("  Bill #12/A ", "bill-12-a"), ("ÄB-1", "b-1")],
)
def test_dossier_slug(matter_id, slug):
    assert dossier_slug(matter_id) == slug


def test_dossier_slug_rejects_symbol_only_ids():
    with pytest.raises(ValueError, match="matter_id"):
        dossier_slug("###")


@pytest.mark.parametrize("field", ["matter_id", "title", "proposal", "responsible_body", "status"])
def test_required_fields(field):
    matter = _matter()
    del matter[field]
    with pytest.raises(ValueError, match=field):
        build_matter_dossier(matter)
    with pytest.raises(ValueError, match=field):
        build_matter_dossier(_matter(**{field: "   "}))


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"history": [{"date": "2026-13-01", "action": "Filed"}]}, r"history\[0\]\.date"),
        ({"history": [{"date": "2026-01-01"}]}, r"history\[0\]\.action"),
        ({"history": "Filed"}, "history: must be a list"),
        ({"history": ["Filed"]}, r"history\[0\]: must be an object"),
        ({"next_action": "soon"}, "next_action: must be an object"),
        ({"disposition": {"outcome": "Adopted"}}, r"disposition\.date"),
        ({"documents": [{"title": "Text", "url": "javascript:alert(1)"}]}, r"documents\[0\]\.url"),
        ({"documents": [{"title": "Text", "url": "https://"}]}, r"documents\[0\]\.url"),
        (
            {"documents": [{"title": "A", "url": "https://x.example/a"}, {"title": "B", "url": "https://x.example/a"}]},
            "duplicate document",
        ),
        (
            {"amendments": [
                {"amendment_id": "A1", "date": "2026-01-01", "description": "x"},
                {"amendment_id": "A1", "date": "2026-01-02", "description": "y"},
            ]},
            "duplicate amendment A1",
        ),
        ({"jurisdiction": ""}, "jurisdiction"),
    ],
)
def test_malformed_records_raise(changes, message):
    with pytest.raises(ValueError, match=message):
        build_matter_dossier(_matter(**changes))


def _vote(**changes):
    vote = {"date": "2026-01-01", "body": "Council", "motion": "Adopt", "result": "Passed"}
    vote.update(changes)
    return vote


@pytest.mark.parametrize(
    "vote, message",
    [
        (_vote(), "needs a tally or a roll_call"),
        (_vote(tally={"yes": -1}), r"tally\.yes"),
        (_vote(tally={"yes": True}), r"tally\.yes"),
        (_vote(tally={"yes": 1, "maybe": 2}), "unknown choice maybe"),
        (_vote(roll_call=[{"member": "M1", "vote": "present"}]), r"roll_call\[0\]\.vote"),
        (_vote(roll_call=[{"member": "M1", "vote": "yes"}, {"member": "M1", "vote": "no"}]), "duplicate member M1"),
        (_vote(roll_call=[{"member": "M1", "vote": "yes"}], tally={"yes": 2}), "does not match roll_call"),
        (_vote(motion=None, tally={"yes": 1}), r"votes\[0\]\.motion"),
    ],
)
def test_malformed_votes_raise(vote, message):
    with pytest.raises(ValueError, match=message):
        build_matter_dossier(_matter(votes=[vote]))


def test_non_mapping_matter_raises():
    with pytest.raises(ValueError, match="matter: must be an object"):
        build_matter_dossier(["not", "a", "matter"])
