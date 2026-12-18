"""Deterministic tests for the Sunlight bill amendment tracker.

Fixtures are synthetic public bill prints; no individuals are named or scored.
"""
import dataclasses
import json

import pytest

from subnet_contracts.sunlight.amendment_tracker import (
    PREAMBLE_ID,
    AmendmentHistory,
    BillVersion,
    diff_bill_versions,
)

BASE_URL = "https://legislature.example.gov/bills/2026/S100"

ORIGINAL = "\n".join(
    [
        "AN ACT relating to public library hours.",
        "Section 1. Short title.",
        "This act may be cited as the Library Hours Act.",
        "Section 2. Hours of operation.",
        "Each branch shall open at least 40 hours per week.",
        "Section 3. Effective date.",
        "This act takes effect July 1, 2026.",
    ]
)
PRINT_A = "\n".join(
    [
        "AN ACT relating to public library hours.",
        "Section 1. Short title.",
        "This act may be cited as the Library Hours Act.",
        "Section 2. Hours of operation.",
        "Each branch shall open at least 48 hours per week.",
        "Hours shall be posted at each entrance.",
        "Section 3. Effective date.",
        "This act takes effect July 1, 2026.",
    ]
)
PRINT_B = "\n".join(
    [
        "AN ACT relating to public library hours.",
        "Section 1. Short title.",
        "This act may be cited as the Library Hours Act.",
        "Section 2. Hours of operation and notice.",
        "Each branch shall open at least 48 hours per week.",
        "Hours shall be posted at each entrance.",
        "Section 2-a. Reporting.",
        "Each branch shall publish annual hours data.",
    ]
)


def _versions():
    return [
        {"label": "Original", "url": f"{BASE_URL}/original", "text": ORIGINAL},
        {"label": "Print A", "url": f"{BASE_URL}/print-a", "text": PRINT_A},
        {"label": "Print B", "url": f"{BASE_URL}/print-b", "text": PRINT_B},
    ]


def _sections(diff):
    return {change.section_id: change for change in diff.section_changes}


def test_three_print_history_shape_and_urls_preserved():
    history = diff_bill_versions(_versions(), bill_id="S100")
    assert isinstance(history, AmendmentHistory)
    assert history.bill_id == "S100"
    assert [v.label for v in history.versions] == ["Original", "Print A", "Print B"]
    first, second = history.diffs
    assert (first.from_label, first.to_label) == ("Original", "Print A")
    assert (second.from_label, second.to_label) == ("Print A", "Print B")
    assert first.from_url == f"{BASE_URL}/original"
    assert first.to_url == f"{BASE_URL}/print-a"
    assert second.to_url == f"{BASE_URL}/print-b"
    assert history.cumulative.from_label == "Original"
    assert history.cumulative.to_label == "Print B"


def test_line_level_changes_original_to_print_a():
    diff = diff_bill_versions(_versions()[:2]).diffs[0]
    assert diff.lines_added == 2
    assert diff.lines_removed == 1
    (change,) = diff.line_changes
    assert change.op == "replace"
    assert change.before_span == (4, 5)
    assert change.after_span == (4, 6)
    assert change.before_lines == (
        "Each branch shall open at least 40 hours per week.",
    )
    assert change.after_lines == (
        "Each branch shall open at least 48 hours per week.",
        "Hours shall be posted at each entrance.",
    )


def test_section_changes_original_to_print_a():
    diff = diff_bill_versions(_versions()[:2]).diffs[0]
    assert list(_sections(diff)) == ["2"]
    section = _sections(diff)["2"]
    assert section.status == "modified"
    assert section.header_before == "Section 2. Hours of operation."
    assert section.header_after == "Section 2. Hours of operation."
    assert (section.lines_added, section.lines_removed) == (2, 1)


def test_section_added_removed_and_header_change_print_a_to_print_b():
    diff = diff_bill_versions(_versions()).diffs[1]
    sections = _sections(diff)
    assert list(sections) == ["2", "3", "2-a"]
    assert sections["2"].status == "modified"
    assert sections["2"].header_before == "Section 2. Hours of operation."
    assert sections["2"].header_after == "Section 2. Hours of operation and notice."
    assert (sections["2"].lines_added, sections["2"].lines_removed) == (1, 1)
    assert sections["3"].status == "removed"
    assert sections["3"].header_before == "Section 3. Effective date."
    assert sections["3"].header_after is None
    assert (sections["3"].lines_added, sections["3"].lines_removed) == (0, 2)
    assert sections["2-a"].status == "added"
    assert sections["2-a"].header_before is None
    assert sections["2-a"].header_after == "Section 2-a. Reporting."
    assert (sections["2-a"].lines_added, sections["2-a"].lines_removed) == (2, 0)


def test_cumulative_diff_compares_first_and_last_prints():
    cumulative = diff_bill_versions(_versions()).cumulative
    sections = _sections(cumulative)
    assert sections["2"].status == "modified"
    assert sections["3"].status == "removed"
    assert sections["2-a"].status == "added"
    assert "1" not in sections


def test_unified_diff_uses_version_labels():
    diff = diff_bill_versions(_versions()[:2]).diffs[0]
    assert diff.unified_diff[0] == "--- Original"
    assert diff.unified_diff[1] == "+++ Print A"
    assert "-Each branch shall open at least 40 hours per week." in diff.unified_diff
    assert "+Hours shall be posted at each entrance." in diff.unified_diff


def test_identical_prints_report_no_changes():
    versions = _versions()
    versions[1]["text"] = ORIGINAL
    diff = diff_bill_versions(versions[:2]).diffs[0]
    assert diff.unchanged
    assert diff.line_changes == ()
    assert diff.section_changes == ()
    assert diff.unified_diff == ()
    assert (diff.lines_added, diff.lines_removed) == (0, 0)


def test_single_version_has_no_diffs_and_two_have_no_cumulative():
    history = diff_bill_versions(_versions()[:1])
    assert history.diffs == ()
    assert history.cumulative is None
    assert diff_bill_versions(_versions()[:2]).cumulative is None


def test_preamble_and_empty_text():
    versions = [
        {"label": "Original", "url": f"{BASE_URL}/original", "text": ""},
        {"label": "Print A", "url": f"{BASE_URL}/print-a",
         "text": "Findings of the legislature.\nSection 1. Purpose."},
    ]
    sections = _sections(diff_bill_versions(versions).diffs[0])
    assert list(sections) == [PREAMBLE_ID, "1"]
    assert sections[PREAMBLE_ID].status == "added"
    assert sections[PREAMBLE_ID].header_after is None
    assert sections["1"].header_after == "Section 1. Purpose."


def test_header_variants_and_repeated_numbers():
    text_a = "SEC. 4. Definitions.\n§ 5 Scope.\nSection 5 Scope repeated."
    text_b = "SEC. 4. Definitions.\n§ 5 Scope.\nSection 5 Scope revised."
    versions = [
        BillVersion("Original", f"{BASE_URL}/original", text_a),
        BillVersion("Print A", f"{BASE_URL}/print-a", text_b),
    ]
    sections = _sections(diff_bill_versions(versions).diffs[0])
    assert list(sections) == ["5 (2)"]
    assert sections["5 (2)"].header_before == "Section 5 Scope repeated."
    assert sections["5 (2)"].header_after == "Section 5 Scope revised."


def test_exact_header_whitespace_is_preserved():
    versions = [
        BillVersion("Original", f"{BASE_URL}/original", "  Section 7.  Title  "),
        BillVersion("Print A", f"{BASE_URL}/print-a", "  Section 7.  Title"),
    ]
    (section,) = diff_bill_versions(versions).diffs[0].section_changes
    assert section.header_before == "  Section 7.  Title  "
    assert section.header_after == "  Section 7.  Title"


def test_crlf_and_lf_line_endings_compare_equal():
    versions = _versions()[:2]
    versions[1]["text"] = ORIGINAL.replace("\n", "\r\n")
    assert diff_bill_versions(versions).diffs[0].unchanged


def test_output_is_deterministic_and_json_compatible():
    first = diff_bill_versions(_versions(), bill_id="S100").to_dict()
    second = diff_bill_versions(_versions(), bill_id="S100").to_dict()
    assert first == second
    encoded = json.dumps(first, sort_keys=True)
    assert json.loads(encoded) == first
    assert first["versions"][2] == {"label": "Print B", "url": f"{BASE_URL}/print-b"}


def test_results_are_frozen():
    history = diff_bill_versions(_versions())
    with pytest.raises(dataclasses.FrozenInstanceError):
        history.diffs[0].lines_added = 99


def test_inputs_are_not_mutated():
    versions = _versions()
    snapshot = json.dumps(versions, sort_keys=True)
    diff_bill_versions(versions)
    assert json.dumps(versions, sort_keys=True) == snapshot


def test_accepts_generator_input():
    history = diff_bill_versions(version for version in _versions())
    assert len(history.diffs) == 2


@pytest.mark.parametrize(
    "versions, error",
    [
        ([], ValueError),
        ("Original", TypeError),
        ({"label": "Original"}, TypeError),
        ([42], TypeError),
        ([{"label": "Original", "url": f"{BASE_URL}/original"}], ValueError),
        ([{"label": "  ", "url": f"{BASE_URL}/original", "text": ""}], ValueError),
        ([{"label": "Original", "url": "/bills/S100", "text": ""}], ValueError),
        ([{"label": "Original", "url": "ftp://example.gov/a", "text": ""}], ValueError),
        ([{"label": "Original", "url": f"{BASE_URL}/original", "text": b""}], TypeError),
        ([{"label": 1, "url": f"{BASE_URL}/original", "text": ""}], TypeError),
    ],
)
def test_invalid_inputs_are_rejected(versions, error):
    with pytest.raises(error):
        diff_bill_versions(versions)


def test_duplicate_labels_are_rejected():
    versions = _versions()
    versions[2]["label"] = "Print A"
    with pytest.raises(ValueError, match="duplicate labels"):
        diff_bill_versions(versions)


def test_non_string_bill_id_is_rejected():
    with pytest.raises(TypeError):
        diff_bill_versions(_versions(), bill_id=100)
