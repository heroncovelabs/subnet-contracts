import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.multitier_rollup import build_multitier_briefing

REF = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)

LOCAL_IDS = [
    "ny-village-tuxedo-park",
    "ny-town-tuxedo",
    "ny-town-east-hampton-montauk",
    "ny-county-suffolk",
    "ny-nyc-cb7-upper-west-side",
    "ny-nyc-city-council",
    "sc-town-bluffton",
    "wy-town-jackson",
    "wy-county-teton",
]
STATE_IDS = ["state-ny", "state-sc", "state-fl", "state-wy"]
FEDERAL_IDS = ["cd-ny-18", "cd-ny-01", "cd-ny-12", "cd-sc-01", "cd-wy-al"]


def _deadline(record_id="N-1", close="2026-12-20T17:00:00-05:00", **overrides):
    base = {
        "record_id": record_id,
        "title": "Draft Comprehensive Plan Update",
        "comment_deadline": close,
        "comment_url": "https://example.gov/comments",
    }
    base.update(overrides)
    return base


def _reports():
    return [
        {
            "jurisdiction_id": "cd-ny-01",
            "diff_counts": {"roll_call": 2},
            "comment_deadlines": [_deadline("FR-2026-1", "2026-12-19T04:59:59Z")],
        },
        {
            "jurisdiction_id": "ny-town-tuxedo",
            "diff_counts": {"Agenda": 3, "budget": 1},
            "comment_deadlines": [
                _deadline("TX-7", "2026-12-21T12:00:00Z"),
                _deadline("TX-1", "2026-12-17T12:00:00Z"),
            ],
        },
        {
            "jurisdiction_id": "state-fl",
            "diff_counts": {"agenda": 4},
            "comment_deadlines": [_deadline("FL-9", "2026-12-19T04:59:59Z", comment_url=None)],
        },
    ]


def test_rollup_counts_by_tier_and_total():
    briefing = build_multitier_briefing(_reports(), REF)["briefing"]
    assert briefing["methodology_version"] == "sunlight.multitier-rollup.v1"
    assert briefing["briefing_date"] == "2026-12-18"
    assert briefing["reference_utc"] == "2026-12-18T12:00:00Z"
    assert briefing["totals"] == {
        "jurisdictions": 18,
        "jurisdictions_reporting": 3,
        "diff_counts": {"agenda": 7, "budget": 1, "roll_call": 2},
        "diff_count": 10,
        "open_comment_deadlines": 3,
        "closed_comment_deadlines": 1,
    }
    local, state, federal = briefing["tiers"]
    assert [t["label"] for t in briefing["tiers"]] == ["Local/County", "State", "Federal"]
    assert (local["diff_count"], local["open_comment_deadlines"]) == (4, 1)
    assert local["diff_counts"] == {"agenda": 3, "budget": 1}
    assert (state["diff_count"], state["open_comment_deadlines"]) == (4, 1)
    assert (federal["diff_count"], federal["open_comment_deadlines"]) == (2, 1)
    assert [t["jurisdictions_reporting"] for t in briefing["tiers"]] == [1, 1, 1]


def test_every_covered_jurisdiction_listed_in_roster_order():
    briefing = build_multitier_briefing([], REF)["briefing"]
    ids = [[row["jurisdiction_id"] for row in tier["jurisdictions"]] for tier in briefing["tiers"]]
    assert ids == [LOCAL_IDS, STATE_IDS, FEDERAL_IDS]
    assert [row["state"] for row in briefing["tiers"][1]["jurisdictions"]] == [
        "NY",
        "SC",
        "FL",
        "WY",
    ]
    for tier in briefing["tiers"]:
        for row in tier["jurisdictions"]:
            assert row["reported"] is False
            assert row["diff_counts"] == {}
            assert row["diff_count"] == 0
            assert row["open_comment_deadlines"] == 0


def test_jurisdiction_row_shape():
    briefing = build_multitier_briefing(_reports(), REF)["briefing"]
    row = briefing["tiers"][0]["jurisdictions"][1]
    assert row == {
        "jurisdiction_id": "ny-town-tuxedo",
        "name": "Town of Tuxedo",
        "kind": "town",
        "state": "NY",
        "reported": True,
        "diff_counts": {"agenda": 3, "budget": 1},
        "diff_count": 4,
        "open_comment_deadlines": 1,
    }


def test_open_deadlines_sorted_by_close_then_roster_order():
    entries = build_multitier_briefing(_reports(), REF)["briefing"]["open_comment_deadlines"]
    assert [(e["jurisdiction_id"], e["record_id"]) for e in entries] == [
        ("state-fl", "FL-9"),
        ("cd-ny-01", "FR-2026-1"),
        ("ny-town-tuxedo", "TX-7"),
    ]
    assert entries[0] == {
        "tier": "state",
        "jurisdiction_id": "state-fl",
        "record_id": "FL-9",
        "title": "Draft Comprehensive Plan Update",
        "comment_close_utc": "2026-12-19T04:59:59Z",
        "seconds_remaining": 61_199,
        "comment_url": None,
    }
    assert entries[2]["seconds_remaining"] == 3 * 86_400


def test_deadline_exactly_at_reference_is_open_and_one_second_before_is_closed():
    reports = [
        {
            "jurisdiction_id": "state-wy",
            "comment_deadlines": [
                _deadline("WY-1", REF),
                _deadline("WY-2", REF - timedelta(seconds=1)),
            ],
        }
    ]
    briefing = build_multitier_briefing(reports, REF)["briefing"]
    assert [e["record_id"] for e in briefing["open_comment_deadlines"]] == ["WY-1"]
    assert briefing["open_comment_deadlines"][0]["seconds_remaining"] == 0
    assert briefing["totals"]["closed_comment_deadlines"] == 1


def test_offsets_normalized_to_utc():
    reports = [
        {
            "jurisdiction_id": "sc-town-bluffton",
            "comment_deadlines": [_deadline("B-1", "2026-12-18T17:00:00-05:00")],
        }
    ]
    entry = build_multitier_briefing(reports, "2026-12-18T07:00:00-05:00")["briefing"][
        "open_comment_deadlines"
    ][0]
    assert entry["comment_close_utc"] == "2026-12-18T22:00:00Z"
    assert entry["seconds_remaining"] == 10 * 3_600


def test_identical_repeated_deadline_collapses():
    reports = [
        {"jurisdiction_id": "cd-sc-01", "comment_deadlines": [_deadline(), _deadline()]}
    ]
    assert build_multitier_briefing(reports, REF)["briefing"]["totals"]["open_comment_deadlines"] == 1


def test_output_is_deterministic_regardless_of_input_order():
    first = build_multitier_briefing(_reports(), REF)
    second = build_multitier_briefing(list(reversed(_reports())), REF)
    assert first["json"] == second["json"]
    assert first["markdown"] == second["markdown"]
    assert json.loads(first["json"]) == first["briefing"]
    assert first["json"] == json.dumps(first["briefing"], sort_keys=True, separators=(",", ":"))


def test_only_public_record_fields_are_copied():
    reports = [
        {
            "jurisdiction_id": "cd-wy-al",
            "diff_counts": {"roll_call": 1},
            "member": "MEMBER-NAME-PLACEHOLDER",
            "party": "PARTY-PLACEHOLDER",
            "comment_deadlines": [
                _deadline(sponsor="SPONSOR-NAME-PLACEHOLDER", commentary="COMMENTARY-PLACEHOLDER")
            ],
        }
    ]
    text = build_multitier_briefing(reports, REF)
    for forbidden in (
        "MEMBER-NAME-PLACEHOLDER",
        "SPONSOR-NAME-PLACEHOLDER",
        "PARTY-PLACEHOLDER",
        "COMMENTARY-PLACEHOLDER",
    ):
        assert forbidden not in text["json"]
        assert forbidden not in text["markdown"]


def test_markdown_digest_escapes_untrusted_text():
    reports = [
        {
            "jurisdiction_id": "ny-county-suffolk",
            "diff_counts": {"zoning": 2},
            "comment_deadlines": [
                _deadline(
                    "S|1",
                    title="Rezoning *Lot* | <script>alert(1)</script> [link](x) #1\nnext",
                )
            ],
        }
    ]
    markdown = build_multitier_briefing(reports, REF)["markdown"]
    assert "<script>" not in markdown
    assert (
        "Rezoning \\*Lot\\* \\| \\<script\\>alert(1)\\</script\\> \\[link\\](x) \\#1 next"
        in markdown
    )
    assert "| S\\|1 |" in markdown
    assert "| Local/County | Suffolk County | yes | 2 | 1 |" in markdown
    table_rows = [line for line in markdown.splitlines() if line.startswith("| ")]
    for line in table_rows:
        assert len(re.findall(r"(?<!\\)\|", line)) in (5, 6, 7)


def test_markdown_digest_layout():
    markdown = build_multitier_briefing(_reports(), REF)["markdown"]
    assert markdown.startswith("# Sunlight Multi-Tier Briefing 2026-12-18\n")
    assert markdown.endswith("\n")
    assert "- Civic diffs: 10" in markdown
    assert "- Open comment deadlines: 3" in markdown
    assert "- Closed comment deadlines excluded: 1" in markdown
    assert "- Jurisdictions reporting: 3 of 18" in markdown
    assert "| Local/County | 1 of 9 | 4 | 1 |" in markdown
    assert "| State | 1 of 4 | 4 | 1 |" in markdown
    assert "| Federal | 1 of 5 | 2 | 1 |" in markdown
    assert "| Federal | Congressional District WY-AL (At-Large) | no | 0 | 0 |" in markdown
    assert (
        "| 2026-12-19T04:59:59Z | State | state-fl | FL-9 | Draft Comprehensive Plan Update"
        " | none |" in markdown
    )


def test_empty_briefing_markdown_notes_no_open_deadlines():
    result = build_multitier_briefing([], REF)
    assert result["briefing"]["open_comment_deadlines"] == []
    assert result["briefing"]["totals"]["diff_count"] == 0
    assert result["markdown"].endswith("## Open comment deadlines\n\nNo open comment deadlines.\n")


@pytest.mark.parametrize(
    "reports, message",
    [
        ([{"jurisdiction_id": "ca-city-example"}], "unknown jurisdiction_id"),
        ([{"jurisdiction_id": "fed-ruleclock"}], "unknown jurisdiction_id"),
        ([{"jurisdiction_id": "state-ny"}, {"jurisdiction_id": "state-ny"}], "duplicate"),
        ([{"jurisdiction_id": ""}], "non-empty string"),
        (["state-ny"], "must be an object"),
        ([{"jurisdiction_id": "state-ny", "diff_counts": {"agenda": -1}}], "non-negative"),
        ([{"jurisdiction_id": "state-ny", "diff_counts": {"agenda": True}}], "integer"),
        ([{"jurisdiction_id": "state-ny", "diff_counts": {"agenda": 1.5}}], "integer"),
        ([{"jurisdiction_id": "state-ny", "diff_counts": [1]}], "must be an object"),
        (
            [{"jurisdiction_id": "state-ny", "diff_counts": {"Agenda": 1, "agenda": 2}}],
            "duplicate category",
        ),
        (
            [{"jurisdiction_id": "state-ny", "comment_deadlines": _deadline()}],
            "list of objects",
        ),
        (
            [{"jurisdiction_id": "state-ny", "comment_deadlines": [_deadline(close="2026-12-20")]}],
            "UTC offset",
        ),
        (
            [{"jurisdiction_id": "state-ny", "comment_deadlines": [_deadline(close="soon")]}],
            "ISO 8601",
        ),
        (
            [
                {
                    "jurisdiction_id": "state-ny",
                    "comment_deadlines": [_deadline(comment_url="http://example.gov")],
                }
            ],
            "https://",
        ),
        (
            [
                {
                    "jurisdiction_id": "state-ny",
                    "comment_deadlines": [_deadline(), _deadline(title="Other")],
                }
            ],
            "conflicting",
        ),
    ],
)
def test_invalid_reports_raise(reports, message):
    with pytest.raises(ValueError, match=message):
        build_multitier_briefing(reports, REF)


@pytest.mark.parametrize("reports", ["state-ny", {"jurisdiction_id": "state-ny"}, None])
def test_reports_must_be_iterable_of_objects(reports):
    with pytest.raises(ValueError, match="reports"):
        build_multitier_briefing(reports, REF)


@pytest.mark.parametrize("reference", ["2026-12-18T12:00:00", datetime(2026, 12, 18), "noon"])
def test_reference_must_be_offset_aware(reference):
    with pytest.raises(ValueError, match="reference_utc"):
        build_multitier_briefing([], reference)
