import copy
import hashlib
import json

import pytest

from subnet_contracts.sunlight.attachment_tracker import CHANGE_KINDS, diff_attachments

BASE = "https://records.example.gov/agenda/2026-03-04"
STAFF_REPORT = f"{BASE}/item-4-staff-report.pdf"
EXHIBIT_A = f"{BASE}/item-4-exhibit-a.pdf"
EXHIBIT_B = f"{BASE}/item-4-exhibit-b.pdf"
BUDGET = f"{BASE}/item-7-budget-amendment.pdf"


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


V1 = digest(b"staff report v1")
V2 = digest(b"staff report v2")
EXHIBIT = digest(b"exhibit a")
BUDGET_V1 = digest(b"budget amendment v1")


def att(url, sha256, **extra):
    return {"url": url, "sha256": sha256, **extra}


def test_identical_snapshots_report_no_changes():
    snapshot = [att(STAFF_REPORT, V1), att(EXHIBIT_A, EXHIBIT)]
    result = diff_attachments(snapshot, snapshot)
    assert result["counts"] == {
        "added": 0, "replaced": 0, "removed": 0, "broken": 0, "unchanged": 2,
    }
    assert all(result[kind] == [] for kind in CHANGE_KINDS)


def test_detects_newly_added_exhibit():
    before = [att(STAFF_REPORT, V1)]
    after = [att(STAFF_REPORT, V1), att(EXHIBIT_B, EXHIBIT, title="Exhibit B")]
    result = diff_attachments(before, after)
    assert result["added"] == [{"url": EXHIBIT_B, "title": "Exhibit B", "sha256": EXHIBIT}]
    assert result["counts"]["added"] == 1
    assert result["unchanged"] == 1


def test_detects_silently_replaced_pdf():
    before = [att(STAFF_REPORT, V1, title="Staff report")]
    after = [att(STAFF_REPORT, V2, title="Staff report")]
    result = diff_attachments(before, after)
    assert result["replaced"] == [{
        "url": STAFF_REPORT,
        "title": "Staff report",
        "sha256_before": V1,
        "sha256_after": V2,
    }]
    assert result["unchanged"] == 0


def test_detects_removed_link():
    before = [att(STAFF_REPORT, V1), att(BUDGET, BUDGET_V1, title="Budget amendment")]
    after = [att(STAFF_REPORT, V1)]
    result = diff_attachments(before, after)
    assert result["removed"] == [
        {"url": BUDGET, "title": "Budget amendment", "sha256": BUDGET_V1}
    ]


def test_detects_broken_fetch_of_previously_working_link():
    before = [att(STAFF_REPORT, V1)]
    after = [att(STAFF_REPORT, None, error="HTTP 404")]
    result = diff_attachments(before, after)
    assert result["broken"] == [
        {"url": STAFF_REPORT, "title": None, "error": "HTTP 404", "last_sha256": V1}
    ]
    assert result["replaced"] == []
    assert result["unchanged"] == 0


def test_broken_fetch_without_error_uses_default_message():
    result = diff_attachments([att(STAFF_REPORT, V1)], [{"url": STAFF_REPORT}])
    assert result["broken"][0]["error"] == "fetch failed"


def test_new_broken_link_is_both_added_and_broken():
    result = diff_attachments([], [att(EXHIBIT_A, None, error="timeout")])
    assert result["added"] == [{"url": EXHIBIT_A, "title": None, "sha256": None}]
    assert result["broken"] == [
        {"url": EXHIBIT_A, "title": None, "error": "timeout", "last_sha256": None}
    ]


def test_recovered_fetch_is_not_reported_as_replaced():
    before = [att(STAFF_REPORT, None, error="HTTP 503")]
    after = [att(STAFF_REPORT, V2)]
    result = diff_attachments(before, after)
    assert all(result[kind] == [] for kind in CHANGE_KINDS)
    assert result["unchanged"] == 1


def test_removed_broken_link_is_reported_as_removed():
    result = diff_attachments([att(STAFF_REPORT, None)], [])
    assert result["removed"] == [{"url": STAFF_REPORT, "title": None, "sha256": None}]
    assert result["broken"] == []


def test_mixed_changes_are_sorted_by_url_and_counted():
    before = [att(STAFF_REPORT, V1), att(BUDGET, BUDGET_V1), att(EXHIBIT_A, EXHIBIT)]
    after = [
        att(EXHIBIT_B, EXHIBIT),
        att(STAFF_REPORT, V2),
        att(EXHIBIT_A, None),
        att(f"{BASE}/item-1-minutes.pdf", digest(b"minutes")),
    ]
    result = diff_attachments(before, after)
    assert [entry["url"] for entry in result["added"]] == [
        f"{BASE}/item-1-minutes.pdf", EXHIBIT_B,
    ]
    assert [entry["url"] for entry in result["replaced"]] == [STAFF_REPORT]
    assert [entry["url"] for entry in result["removed"]] == [BUDGET]
    assert [entry["url"] for entry in result["broken"]] == [EXHIBIT_A]
    assert result["counts"] == {
        "added": 2, "replaced": 1, "removed": 1, "broken": 1, "unchanged": 0,
    }


def test_output_is_deterministic_regardless_of_input_order():
    before = [att(STAFF_REPORT, V1), att(BUDGET, BUDGET_V1)]
    after = [att(EXHIBIT_B, EXHIBIT), att(STAFF_REPORT, V2), att(EXHIBIT_A, None)]
    first = diff_attachments(before, after)
    second = diff_attachments(list(reversed(before)), list(reversed(after)))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_accepts_snapshot_objects_with_attachments_key():
    before = {"retrieved_at": "2026-03-01T00:00:00Z", "attachments": [att(STAFF_REPORT, V1)]}
    after = {"retrieved_at": "2026-03-02T00:00:00Z", "attachments": [att(STAFF_REPORT, V2)]}
    assert diff_attachments(before, after)["counts"]["replaced"] == 1


def test_digest_case_and_url_whitespace_are_normalized():
    before = [att(STAFF_REPORT, V1.upper())]
    after = [att(f"  {STAFF_REPORT}\n", V1)]
    result = diff_attachments(before, after)
    assert result["unchanged"] == 1
    assert result["replaced"] == []


def test_duplicate_links_with_same_digest_are_collapsed():
    before = [att(EXHIBIT_A, EXHIBIT), att(EXHIBIT_A, EXHIBIT, title="Exhibit A")]
    result = diff_attachments(before, [])
    assert result["removed"] == [{"url": EXHIBIT_A, "title": "Exhibit A", "sha256": EXHIBIT}]


def test_duplicate_links_with_conflicting_digests_are_rejected():
    with pytest.raises(ValueError, match="conflicting sha256"):
        diff_attachments([att(EXHIBIT_A, V1), att(EXHIBIT_A, V2)], [])


def test_title_falls_back_to_earlier_snapshot():
    before = [att(STAFF_REPORT, V1, title="Staff report")]
    after = [att(STAFF_REPORT, V2)]
    assert diff_attachments(before, after)["replaced"][0]["title"] == "Staff report"


def test_inputs_are_not_mutated():
    before = [att(STAFF_REPORT, V1.upper(), title="Staff report")]
    after = [att(f" {STAFF_REPORT} ", None)]
    snapshot_before, snapshot_after = copy.deepcopy(before), copy.deepcopy(after)
    diff_attachments(before, after)
    assert before == snapshot_before
    assert after == snapshot_after


def test_empty_snapshots():
    result = diff_attachments([], [])
    assert result["counts"] == dict.fromkeys(("added", "replaced", "removed", "broken", "unchanged"), 0)


@pytest.mark.parametrize("snapshot", ["not a list", b"bytes", 42, None, {"attachments": "x"}])
def test_rejects_non_sequence_snapshots(snapshot):
    with pytest.raises(TypeError):
        diff_attachments(snapshot, [])


@pytest.mark.parametrize(
    "entry, message",
    [
        ("https://records.example.gov/a.pdf", "must be an object"),
        ({"sha256": V1}, "url"),
        ({"url": "   ", "sha256": V1}, "url"),
        ({"url": STAFF_REPORT, "sha256": "abc123"}, "sha256"),
        ({"url": STAFF_REPORT, "sha256": "z" * 64}, "sha256"),
        ({"url": STAFF_REPORT, "sha256": 123}, "sha256"),
        ({"url": STAFF_REPORT, "sha256": V1, "title": 5}, "title"),
        ({"url": STAFF_REPORT, "sha256": None, "error": 404}, "error"),
        ({"url": STAFF_REPORT, "sha256": V1, "error": "HTTP 500"}, "cannot have a sha256"),
    ],
)
def test_rejects_invalid_attachments(entry, message):
    with pytest.raises(ValueError, match=message):
        diff_attachments([], [entry])


def test_error_label_names_the_offending_snapshot_and_position():
    with pytest.raises(ValueError, match=r"before\[1\]\.url"):
        diff_attachments([att(STAFF_REPORT, V1), {"sha256": V1}], [])
