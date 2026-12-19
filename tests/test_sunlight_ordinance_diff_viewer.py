import json

import pytest

from subnet_contracts.sunlight.ordinance_diff_viewer import (
    OrdinanceVersion,
    diff_ordinance_versions,
    render_ordinance_diff_html,
)

LAW = "Local Law 7 of 2026"


def _version(sections, label="Introduced", stamp="2026-03-01T09:00:00-05:00", ordinance_id=LAW):
    return OrdinanceVersion(ordinance_id, label, stamp, sections)


def _pair(old_sections, new_sections):
    return diff_ordinance_versions(
        _version(old_sections),
        _version(new_sections, label="Amended", stamp="2026-04-15T14:30:00Z"),
    )


def _by_section(diff):
    return {entry["section"]: entry for entry in diff["sections"]}


# --- OrdinanceVersion -------------------------------------------------------


def test_version_normalizes_mapping_and_preserves_order():
    version = _version({" § 1 ": "Title.", "§ 2": "Body."})
    assert version.sections == (("§ 1", "Title."), ("§ 2", "Body."))
    assert version.draft_timestamp == "2026-03-01T09:00:00-05:00"


def test_version_accepts_sequence_of_pairs():
    version = _version([["1", "a"], ("2", "b")])
    assert version.sections == (("1", "a"), ("2", "b"))


def test_version_is_frozen():
    version = _version({"1": "a"})
    with pytest.raises(AttributeError):
        version.ordinance_id = "other"


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"ordinance_id": " "}, ValueError),
        ({"ordinance_id": 7}, TypeError),
        ({"label": ""}, ValueError),
        ({"stamp": "March 1, 2026"}, ValueError),
        ({"stamp": None}, TypeError),
        ({"sections": "1. text"}, TypeError),
        ({"sections": [("1",)]}, TypeError),
        ({"sections": [("1", None)]}, TypeError),
        ({"sections": [(" ", "text")]}, ValueError),
        ({"sections": [("1", "a"), (" 1", "b")]}, ValueError),
    ],
)
def test_version_rejects_invalid_input(kwargs, error):
    args = {"sections": {"1": "a"}, **kwargs}
    sections = args.pop("sections")
    with pytest.raises(error):
        _version(sections, **args)


def test_version_accepts_naive_and_date_only_timestamps():
    assert _version({}, stamp="2026-03-01").draft_timestamp == "2026-03-01"
    assert _version({}, stamp="2026-03-01T09:00:00").draft_timestamp == "2026-03-01T09:00:00"


# --- diff_ordinance_versions ------------------------------------------------


def test_diff_reports_versions_and_statuses():
    diff = _pair(
        {"1": "Short title.", "2": "Fee is $50.", "3": "Repealer."},
        {"1": "Short title.", "2": "Fee is $75.", "4": "Effective date."},
    )
    assert diff["ordinance_id"] == LAW
    assert diff["old"] == {"version_label": "Introduced", "draft_timestamp": "2026-03-01T09:00:00-05:00"}
    assert diff["new"] == {"version_label": "Amended", "draft_timestamp": "2026-04-15T14:30:00Z"}
    assert [(s["section"], s["status"]) for s in diff["sections"]] == [
        ("1", "unchanged"),
        ("2", "modified"),
        ("3", "removed"),
        ("4", "added"),
    ]


def test_unified_diff_carries_section_numbers_and_timestamps():
    diff = _pair({"§ 2": "Fee is $50.\nPayable yearly."}, {"§ 2": "Fee is $75.\nPayable yearly."})
    assert _by_section(diff)["§ 2"]["unified_diff"] == [
        f"--- {LAW} :: § 2 (Introduced)\t2026-03-01T09:00:00-05:00",
        f"+++ {LAW} :: § 2 (Amended)\t2026-04-15T14:30:00Z",
        "@@ -1,2 +1,2 @@",
        "-Fee is $50.",
        "+Fee is $75.",
        " Payable yearly.",
    ]


def test_unchanged_section_has_empty_unified_diff_and_equal_rows():
    entry = _by_section(_pair({"1": "a\nb"}, {"1": "a\nb"}))["1"]
    assert entry["unified_diff"] == []
    assert [row["tag"] for row in entry["rows"]] == ["equal", "equal"]
    assert entry["old_text"] == entry["new_text"] == "a\nb"


def test_added_and_removed_sections_have_one_sided_rows():
    sections = _by_section(_pair({"old": "gone"}, {"new": "fresh"}))
    assert sections["old"]["new_text"] is None
    assert sections["old"]["rows"] == [
        {"tag": "delete", "old_line_no": 1, "old_line": "gone", "new_line_no": None, "new_line": None}
    ]
    assert sections["new"]["old_text"] is None
    assert sections["new"]["rows"] == [
        {"tag": "insert", "old_line_no": None, "old_line": None, "new_line_no": 1, "new_line": "fresh"}
    ]
    assert sections["new"]["unified_diff"][2:] == ["@@ -0,0 +1 @@", "+fresh"]


def test_replace_with_unequal_lengths_pads_shorter_side():
    entry = _by_section(_pair({"1": "keep\nx"}, {"1": "keep\ny\nz"}))["1"]
    assert entry["rows"] == [
        {"tag": "equal", "old_line_no": 1, "old_line": "keep", "new_line_no": 1, "new_line": "keep"},
        {"tag": "replace", "old_line_no": 2, "old_line": "x", "new_line_no": 2, "new_line": "y"},
        {"tag": "replace", "old_line_no": None, "old_line": None, "new_line_no": 3, "new_line": "z"},
    ]


def test_removed_sections_follow_their_old_predecessor():
    diff = _pair(
        [("0", "pre"), ("1", "a"), ("2", "b"), ("3", "c"), ("4", "d")],
        [("4", "d"), ("1", "a"), ("5", "e")],
    )
    assert [s["section"] for s in diff["sections"]] == ["0", "4", "1", "2", "3", "5"]


def test_whitespace_and_line_ending_changes():
    sections = _by_section(_pair({"1": "a\r\nb", "2": "x"}, {"1": "a\nb", "2": "x "}))
    # Line endings alone are not a textual change, but the raw text is kept.
    assert sections["1"]["status"] == "modified"
    assert sections["1"]["unified_diff"] == []
    assert [row["tag"] for row in sections["2"]["rows"]] == ["replace"]


def test_empty_versions_and_empty_section_text():
    assert _pair({}, {})["sections"] == []
    entry = _by_section(_pair({"1": ""}, {}))["1"]
    assert entry["status"] == "removed"
    assert entry["rows"] == [] and entry["unified_diff"] == []


def test_diff_is_deterministic_and_json_compatible():
    old = {"1": "a\nb\nc", "2": "x"}
    new = {"2": "y", "1": "a\nc", "3": "z"}
    first = _pair(old, new)
    assert first == _pair(dict(old), dict(new))
    assert json.loads(json.dumps(first)) == first


def test_diff_rejects_mismatched_or_invalid_versions():
    with pytest.raises(ValueError, match="ordinance_id mismatch"):
        diff_ordinance_versions(_version({}), _version({}, ordinance_id="Local Law 8 of 2026"))
    with pytest.raises(TypeError):
        diff_ordinance_versions({"sections": {}}, _version({}))


# --- render_ordinance_diff_html ---------------------------------------------


def test_render_html_side_by_side_with_timestamps():
    page = render_ordinance_diff_html(_pair({"§ 1": "Fee is $50."}, {"§ 1": "Fee is $75."}))
    assert page.startswith('<div class="ordinance-diff">\n')
    assert page.endswith("</div>\n")
    assert f"<h2>{LAW}</h2>" in page
    assert '<time datetime="2026-03-01T09:00:00-05:00">2026-03-01T09:00:00-05:00</time>' in page
    assert '<time datetime="2026-04-15T14:30:00Z">2026-04-15T14:30:00Z</time>' in page
    assert '<table class="ordinance-section modified" data-section="§ 1">' in page
    assert "<caption>Section § 1 (modified)</caption>" in page
    assert (
        '<tr class="replace"><td class="old line-no">1</td><td class="old text">Fee is $50.</td>'
        '<td class="new line-no">1</td><td class="new text">Fee is $75.</td></tr>'
    ) in page


def test_render_html_escapes_all_values():
    diff = diff_ordinance_versions(
        OrdinanceVersion('<b>"Law"</b>', "<Intro>", "2026-03-01", {'1"><x>': "<script>alert(1)</script> & co"}),
        OrdinanceVersion('<b>"Law"</b>', "Amended & Restated", "2026-03-02", {'1"><x>': "safe"}),
    )
    page = render_ordinance_diff_html(diff)
    assert "<script>" not in page and "<b>" not in page and "<x>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in page
    assert 'data-section="1&quot;&gt;&lt;x&gt;"' in page
    assert "&lt;Intro&gt;" in page and "Amended &amp; Restated" in page


def test_render_html_one_sided_rows_use_empty_cells():
    page = render_ordinance_diff_html(_pair({}, {"2": "new"}))
    assert (
        '<tr class="insert"><td class="old empty"></td><td class="old empty"></td>'
        '<td class="new line-no">1</td><td class="new text">new</td></tr>'
    ) in page


def test_render_html_is_deterministic():
    diff = _pair({"1": "a", "2": "b"}, {"1": "a!", "3": "c"})
    assert render_ordinance_diff_html(diff) == render_ordinance_diff_html(diff)
