"""Deterministic tests for multi-epoch GovernanceDiff roll-ups."""
import copy
import json

import pytest

from subnet_contracts.diff_summary import (
    SEVERITIES,
    group_changes_by_severity,
    summarize_governance_timeline,
)
from subnet_contracts.governance_diff import SourceSnapshot, diff_snapshots


def snapshot(items, retrieved_at):
    return SourceSnapshot(
        source_url="https://records.example.gov/agenda",
        retrieved_at=retrieved_at,
        record_id="agenda-1",
        body_sha256="a" * 64,
        items=items,
    )


def timeline():
    states = [
        {"subnet": {"tempo": 360}, "hp:rho": {"value": 10}},
        {"subnet": {"tempo": 361}, "hp:rho": {"value": 10}, "hp:kappa": {"value": 1}},
        {"subnet": {"tempo": 362}, "hp:kappa": {"value": 2}},
    ]
    times = ["2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z", "2026-03-03T00:00:00Z"]
    return [
        diff_snapshots(snapshot(states[i], times[i]), snapshot(states[i + 1], times[i + 1]))
        for i in range(len(states) - 1)
    ]


def change(kind, record_id="r", field="value"):
    return {
        "kind": kind, "record_id": record_id, "field": field,
        "before": None, "after": None,
        "source_url": "https://records.example.gov", "observed_at": "now",
    }


def test_summary_counts_and_hotspots():
    summary = summarize_governance_timeline(timeline())
    assert summary["epochs"] == 2
    assert summary["incomplete_epochs"] == 0
    assert summary["total_changes"] == 5
    assert summary["changed_records"] == 3
    assert summary["counts_by_kind"] == {
        "added": 1, "attachment_changed": 0, "modified": 3, "removed": 1,
    }
    assert summary["counts_by_severity"] == {"high": 1, "medium": 3, "low": 1}
    assert summary["hotspots"] == [
        {"record_id": "hp:kappa", "changes": 2, "epochs": 2,
         "counts_by_severity": {"high": 0, "medium": 1, "low": 1}},
        {"record_id": "subnet", "changes": 2, "epochs": 2,
         "counts_by_severity": {"high": 0, "medium": 2, "low": 0}},
        {"record_id": "hp:rho", "changes": 1, "epochs": 1,
         "counts_by_severity": {"high": 1, "medium": 0, "low": 0}},
    ]
    assert [e["observed_at"] for e in summary["timeline"]] == [
        "2026-03-02T00:00:00Z", "2026-03-03T00:00:00Z",
    ]
    assert [e["changes"] for e in summary["timeline"]] == [2, 3]
    assert json.loads(json.dumps(summary)) == summary


def test_summary_is_deterministic_and_does_not_mutate_input():
    diffs = timeline()
    original = copy.deepcopy(diffs)
    first = summarize_governance_timeline(diffs)
    assert summarize_governance_timeline(diffs) == first
    assert summarize_governance_timeline(tuple(diffs)) == first
    group_changes_by_severity(diffs)
    assert diffs == original


def test_markdown_executive_summary():
    markdown = summarize_governance_timeline(timeline())["markdown"]
    assert markdown.startswith("# Governance timeline summary\n")
    assert "- Epochs: 2 (0 with incomplete fetches)" in markdown
    assert "- Total changes: 5" in markdown
    assert "- Severity: high 1, medium 3, low 1" in markdown
    assert "| hp:kappa | 2 | 2 | 0 | 1 | 1 |" in markdown
    assert "| 1 | 2026-03-03T00:00:00Z | 3 | 1 | 2 | 0 |" in markdown
    assert markdown.index("## Churn hotspots") < markdown.index("## Timeline")
    assert markdown.endswith("\n")


def test_markdown_escapes_untrusted_record_ids():
    diffs = [{"changes": [change("added", record_id="a|b\n<script>*x*")]}]
    markdown = summarize_governance_timeline(diffs)["markdown"]
    assert "| a\\|b \\<script\\>\\*x\\* | 1 | 1 | 0 | 0 | 1 |" in markdown
    assert "<script>" not in markdown
    assert "| 0 | unknown | 1 | 0 | 0 | 1 |" in markdown


def test_empty_timeline_and_empty_epochs():
    empty = summarize_governance_timeline([])
    assert empty["epochs"] == 0
    assert empty["total_changes"] == 0
    assert empty["hotspots"] == []
    assert empty["timeline"] == []
    assert empty["counts_by_severity"] == {"high": 0, "medium": 0, "low": 0}
    assert "No governance changes observed." in empty["markdown"]
    assert "## Churn hotspots" not in empty["markdown"]

    quiet = summarize_governance_timeline([{"changes": []}, {"changes": []}])
    assert quiet["epochs"] == 2
    assert [e["changes"] for e in quiet["timeline"]] == [0, 0]
    assert group_changes_by_severity([]) == {"high": [], "medium": [], "low": []}


def test_incomplete_fetch_epochs_are_reported():
    diffs = [{"incomplete_fetch": True, "changes": [change("modified")]}, {"changes": []}]
    summary = summarize_governance_timeline(diffs)
    assert summary["incomplete_epochs"] == 1
    assert [e["incomplete_fetch"] for e in summary["timeline"]] == [True, False]
    assert "(1 with incomplete fetches)" in summary["markdown"]
    assert "| 0 | unknown (incomplete) | 1 | 0 | 1 | 0 |" in summary["markdown"]


def test_hotspot_ranking_and_limit():
    diffs = [
        {"changes": [change("added", "b"), change("added", "a"), change("added", "c")]},
        {"changes": [change("modified", "c"), change("modified", "c", "other")]},
    ]
    summary = summarize_governance_timeline(diffs, hotspot_limit=2)
    assert [(s["record_id"], s["changes"], s["epochs"]) for s in summary["hotspots"]] == [
        ("c", 3, 2), ("a", 1, 1),
    ]
    assert summarize_governance_timeline(diffs, hotspot_limit=0)["hotspots"] == []


@pytest.mark.parametrize("limit, error", [(-1, ValueError), (True, TypeError), ("5", TypeError)])
def test_rejects_invalid_hotspot_limit(limit, error):
    with pytest.raises(error):
        summarize_governance_timeline([], hotspot_limit=limit)


def test_group_changes_by_severity():
    groups = group_changes_by_severity(timeline())
    assert tuple(groups) == SEVERITIES
    assert [(c["epoch"], c["record_id"], c["kind"]) for c in groups["high"]] == [
        (1, "hp:rho", "removed"),
    ]
    assert [(c["epoch"], c["record_id"], c["kind"]) for c in groups["medium"]] == [
        (0, "subnet", "modified"),
        (1, "hp:kappa", "modified"),
        (1, "subnet", "modified"),
    ]
    assert [(c["epoch"], c["record_id"], c["kind"]) for c in groups["low"]] == [
        (0, "hp:kappa", "added"),
    ]
    assert (groups["medium"][1]["before"], groups["medium"][1]["after"]) == (1, 2)


def test_group_orders_within_epoch_and_maps_attachment_changes():
    diffs = [{"changes": [
        change("attachment_changed", "z", "attachments"),
        change("modified", "a", "title"),
        change("modified", "a", "body"),
    ]}]
    medium = group_changes_by_severity(diffs)["medium"]
    assert [(c["record_id"], c["field"]) for c in medium] == [
        ("a", "body"), ("a", "title"), ("z", "attachments"),
    ]


@pytest.mark.parametrize(
    "diffs, error",
    [
        ("not a list", TypeError),
        (None, TypeError),
        ({"changes": []}, TypeError),
        ([42], ValueError),
        ([{}], ValueError),
        ([{"changes": "x"}], ValueError),
        ([{"changes": [42]}], ValueError),
        ([{"changes": [change("renamed")]}], ValueError),
        ([{"changes": [{**change("added"), "record_id": 1}]}], ValueError),
        ([{"changes": [{**change("added"), "field": None}]}], ValueError),
    ],
)
def test_rejects_malformed_diffs(diffs, error):
    with pytest.raises(error):
        summarize_governance_timeline(diffs)
    with pytest.raises(error):
        group_changes_by_severity(diffs)
