"""Deterministic tests for the Sunlight state bill amendment diff.

Fixtures are synthetic public bill prints; sponsor names are placeholders.
"""
import dataclasses
import json

import pytest

from subnet_contracts.sunlight.state_bill_amendment_diff import (
    BillDiff,
    BillPrint,
    diff_bill_prints,
    render_bill_diff_html,
    render_bill_diff_md,
)

NY_URL = "https://legislation.example.gov/ny/2026/S1234"

NY_PRINT_A = BillPrint(
    state="ny",
    bill_id="S1234",
    print_label="Print A",
    url=f"{NY_URL}/a",
    paragraphs=(
        "Section 1. This act shall be known as the Library Hours Act.",
        "Section 2. Each branch shall open at least 40 hours per week.",
        "Section 3. This act takes effect July 1, 2026.",
    ),
    sponsors=("Senator Alpha", "Senator Beta"),
    committees=("Libraries",),
)

NY_PRINT_B = BillPrint(
    state="NY",
    bill_id="S1234",
    print_label="Print B",
    url=f"{NY_URL}/b",
    paragraphs=(
        "Section 1. This act shall be known as the Library Hours Act.",
        "Section 2. Each branch shall open at least 48 hours per week.",
        "Section 3. This act takes effect July 1, 2026.",
    ),
    sponsors=("Senator Alpha", "Senator Gamma"),
    committees=("Libraries", "Finance"),
)


def _print(state, label, paragraphs=(), sponsors=(), committees=(), url=""):
    return BillPrint(
        state=state,
        bill_id="H100",
        print_label=label,
        paragraphs=paragraphs,
        sponsors=sponsors,
        committees=committees,
        url=url,
    )


# --- BillPrint ---------------------------------------------------------------


def test_bill_print_normalizes_fields():
    bill = BillPrint(
        state=" sc ",
        bill_id="  H 100 ",
        print_label=" Print  A ",
        paragraphs=("  Section 1.\n  Short   title. ", "", "   "),
        sponsors=("Rep. One", "Rep.  One", " "),
        committees=("Judiciary", "Judiciary", "Ways and Means"),
        url=" https://example.gov/h100 ",
    )
    assert bill.state == "SC"
    assert bill.bill_id == "H 100"
    assert bill.print_label == "Print A"
    assert bill.paragraphs == ("Section 1. Short title.",)
    assert bill.sponsors == ("Rep. One",)
    assert bill.committees == ("Judiciary", "Ways and Means")
    assert bill.url == "https://example.gov/h100"


def test_bill_print_accepts_lists_and_is_frozen():
    bill = _print("WY", "Print A", paragraphs=["P1"], sponsors=["S"], committees=["C"])
    assert bill.paragraphs == ("P1",)
    assert bill.sponsors == ("S",)
    assert bill.committees == ("C",)
    with pytest.raises(dataclasses.FrozenInstanceError):
        bill.state = "NY"


@pytest.mark.parametrize("state", ["", "N", "NEW", "N1", "--"])
def test_bill_print_rejects_bad_state(state):
    with pytest.raises(ValueError):
        _print(state, "Print A")


def test_bill_print_rejects_empty_bill_id_and_label():
    with pytest.raises(ValueError):
        BillPrint(state="FL", bill_id=" ", print_label="Print A")
    with pytest.raises(ValueError):
        BillPrint(state="FL", bill_id="H100", print_label="")


def test_bill_print_rejects_string_instead_of_sequence():
    with pytest.raises(TypeError):
        _print("FL", "Print A", paragraphs="Section 1. Text.")
    with pytest.raises(TypeError):
        _print("FL", "Print A", sponsors=["Rep. One", 7])


def test_bill_print_to_dict_is_json_compatible():
    data = NY_PRINT_A.to_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["state"] == "NY"
    assert data["sponsors"] == ["Senator Alpha", "Senator Beta"]


# --- diff_bill_prints --------------------------------------------------------


def test_diff_happy_path_ny():
    diff = diff_bill_prints(NY_PRINT_A, NY_PRINT_B)
    assert isinstance(diff, BillDiff)
    assert (diff.state, diff.bill_id) == ("NY", "S1234")
    assert (diff.old_label, diff.new_label) == ("Print A", "Print B")
    assert (diff.old_url, diff.new_url) == (f"{NY_URL}/a", f"{NY_URL}/b")
    assert diff.added_paragraphs == (
        "Section 2. Each branch shall open at least 48 hours per week.",
    )
    assert diff.removed_paragraphs == (
        "Section 2. Each branch shall open at least 40 hours per week.",
    )
    assert diff.sponsors_added == ("Senator Gamma",)
    assert diff.sponsors_removed == ("Senator Beta",)
    assert diff.committees_added == ("Finance",)
    assert diff.committees_removed == ()
    assert diff.unchanged is False


def test_diff_identical_prints_is_unchanged():
    twin = dataclasses.replace(NY_PRINT_A, print_label="Print B")
    diff = diff_bill_prints(NY_PRINT_A, twin)
    assert diff.unchanged is True
    assert diff.added_paragraphs == diff.removed_paragraphs == ()


def test_diff_ignores_whitespace_only_changes():
    old = _print("FL", "Print A", paragraphs=("Section 1. Text here.",))
    new = _print("FL", "Print B", paragraphs=("Section 1.\n   Text   here.",))
    assert diff_bill_prints(old, new).unchanged is True


def test_diff_reordered_paragraphs_are_not_reported():
    old = _print("SC", "Print A", paragraphs=("P1", "P2", "P3"))
    new = _print("SC", "Print B", paragraphs=("P3", "P1", "P2"))
    assert diff_bill_prints(old, new).unchanged is True


def test_diff_counts_duplicate_paragraphs():
    old = _print("SC", "Print A", paragraphs=("P1", "P2"))
    new = _print("SC", "Print B", paragraphs=("P1", "P2", "P1"))
    diff = diff_bill_prints(old, new)
    assert diff.added_paragraphs == ("P1",)
    assert diff.removed_paragraphs == ()
    reverse = diff_bill_prints(
        dataclasses.replace(new, print_label="Print C"), old
    )
    assert reverse.removed_paragraphs == ("P1",)


def test_diff_preserves_input_order():
    old = _print("WY", "Print A", paragraphs=("Keep",))
    new = _print("WY", "Print B", paragraphs=("Z new", "Keep", "A new", "M new"))
    diff = diff_bill_prints(old, new)
    assert diff.added_paragraphs == ("Z new", "A new", "M new")


def test_diff_empty_to_full_and_full_to_empty():
    empty = _print("WY", "Introduced")
    full = _print(
        "WY",
        "Engrossed",
        paragraphs=("Section 1. Text.",),
        sponsors=("Rep. One",),
        committees=("Agriculture",),
    )
    forward = diff_bill_prints(empty, full)
    assert forward.added_paragraphs == ("Section 1. Text.",)
    assert forward.sponsors_added == ("Rep. One",)
    assert forward.committees_added == ("Agriculture",)
    assert forward.removed_paragraphs == forward.sponsors_removed == ()
    backward = diff_bill_prints(full, empty)
    assert backward.removed_paragraphs == ("Section 1. Text.",)
    assert backward.sponsors_removed == ("Rep. One",)
    assert backward.committees_removed == ("Agriculture",)


def test_diff_committee_rereferral():
    old = _print("FL", "Print A", committees=("Judiciary",))
    new = _print("FL", "Print B", committees=("Appropriations",))
    diff = diff_bill_prints(old, new)
    assert diff.committees_added == ("Appropriations",)
    assert diff.committees_removed == ("Judiciary",)
    assert diff.added_paragraphs == diff.sponsors_added == ()


def test_diff_rejects_different_bills():
    other_bill = dataclasses.replace(NY_PRINT_B, bill_id="S9999")
    with pytest.raises(ValueError, match="different bills"):
        diff_bill_prints(NY_PRINT_A, other_bill)
    other_state = dataclasses.replace(NY_PRINT_B, state="FL")
    with pytest.raises(ValueError, match="different bills"):
        diff_bill_prints(NY_PRINT_A, other_state)


def test_diff_rejects_same_label():
    with pytest.raises(ValueError, match="Print A"):
        diff_bill_prints(NY_PRINT_A, NY_PRINT_A)


def test_diff_rejects_non_bill_print():
    with pytest.raises(TypeError):
        diff_bill_prints(NY_PRINT_A.to_dict(), NY_PRINT_B)


def test_diff_is_deterministic_and_json_compatible():
    first = diff_bill_prints(NY_PRINT_A, NY_PRINT_B).to_dict()
    second = diff_bill_prints(NY_PRINT_A, NY_PRINT_B).to_dict()
    assert first == second
    assert json.loads(json.dumps(first)) == first
    assert first["unchanged"] is False
    assert first["committees_added"] == ["Finance"]


# --- render_bill_diff_md -----------------------------------------------------


def test_render_md_happy_path():
    md = render_bill_diff_md(diff_bill_prints(NY_PRINT_A, NY_PRINT_B))
    assert md == "\n".join(
        [
            "# NY S1234: Print A → Print B",
            "",
            f"- Old print: <{NY_URL}/a>",
            f"- New print: <{NY_URL}/b>",
            "",
            "## Paragraphs added (1)",
            "",
            "- Section 2. Each branch shall open at least 48 hours per week.",
            "",
            "## Paragraphs removed (1)",
            "",
            "- Section 2. Each branch shall open at least 40 hours per week.",
            "",
            "## Sponsors added (1)",
            "",
            "- Senator Gamma",
            "",
            "## Sponsors removed (1)",
            "",
            "- Senator Beta",
            "",
            "## Committee referrals added (1)",
            "",
            "- Finance",
            "",
            "## Committee referrals removed (0)",
            "",
            "None.",
            "",
        ]
    )


def test_render_md_unchanged_without_urls():
    old = _print("SC", "Print A", paragraphs=("P1",))
    new = _print("SC", "Print B", paragraphs=("P1",))
    md = render_bill_diff_md(diff_bill_prints(old, new))
    assert md == "# SC H100: Print A → Print B\n\nNo changes between these prints.\n"


def test_render_md_escapes_markdown():
    old = _print("FL", "Print A")
    new = _print("FL", "Print B", paragraphs=("Fee is *$5* | see [link](x) <b>",))
    md = render_bill_diff_md(diff_bill_prints(old, new))
    assert r"- Fee is \*$5\* \| see \[link\](x) \<b\>" in md
    assert "<b>" not in md


def test_render_md_is_strictly_factual():
    md = render_bill_diff_md(diff_bill_prints(NY_PRINT_A, NY_PRINT_B)).lower()
    for word in ("good", "bad", "weaken", "strengthen", "controversial"):
        assert word not in md


# --- render_bill_diff_html ---------------------------------------------------


def test_render_html_happy_path():
    out = render_bill_diff_html(diff_bill_prints(NY_PRINT_A, NY_PRINT_B))
    assert out.startswith('<section class="bill-diff">\n<h1>NY S1234: Print A → Print B</h1>')
    assert out.endswith("</section>\n")
    assert f'<a href="{NY_URL}/a">{NY_URL}/a</a>' in out
    assert "<h2>Sponsors added (1)</h2>\n<ul>\n<li>Senator Gamma</li>\n</ul>" in out
    assert "<h2>Committee referrals removed (0)</h2>\n<p>None.</p>" in out


def test_render_html_escapes_content():
    old = _print("WY", "Print A", url='https://example.gov/"x"')
    new = _print("WY", "Print B", paragraphs=("<script>alert(1)</script> & more",))
    out = render_bill_diff_html(diff_bill_prints(old, new))
    assert "<script>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in out
    assert 'href="https://example.gov/&quot;x&quot;"' in out


def test_render_html_unchanged():
    old = _print("SC", "Print A")
    new = _print("SC", "Print B")
    out = render_bill_diff_html(diff_bill_prints(old, new))
    assert "<p>No changes between these prints.</p>" in out
    assert "<ul>" not in out
