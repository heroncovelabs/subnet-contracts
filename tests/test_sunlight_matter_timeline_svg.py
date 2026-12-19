import dataclasses
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.matter_timeline_svg import (
    MATTER_STAGES,
    MatterMilestone,
    render_matter_timeline_svg,
)

SVG_NS = "{http://www.w3.org/2000/svg}"
CLERK = "https://clerk.example.gov/matters/2026-014"


def _milestones():
    # Deliberately out of order: rendering must sort chronologically.
    return [
        MatterMilestone("roll_call_vote", "2026-05-12", detail="Ayes 5, Nays 2"),
        MatterMilestone(
            "introduced",
            "2026-03-02",
            detail="Ordinance 2026-014 filed by Council Member Ruiz",
            document_title="Introduced text",
            document_url=f"{CLERK}/introduced.pdf",
        ),
        MatterMilestone("enacted", "2026-05-20", document_title="Signed ordinance", document_url=f"{CLERK}/signed.pdf"),
        MatterMilestone("committee_referral", "2026-03-02", detail="Referred to Finance Committee"),
        MatterMilestone(
            "public_hearing",
            "2026-04-07",
            document_title="Hearing minutes",
            document_url=f"{CLERK}/hearing-minutes.pdf",
        ),
        MatterMilestone("amended", "2026-04-21", detail="Section 3 fee schedule revised"),
    ]


def _parse(svg):
    return ET.fromstring(svg)


def _groups(root):
    return root.findall(f"{SVG_NS}g")


def test_renders_full_lifecycle_in_chronological_order():
    svg = render_matter_timeline_svg("Ordinance 2026-014", _milestones())
    root = _parse(svg)
    assert root.tag == f"{SVG_NS}svg"
    groups = _groups(root)
    assert [g.get("data-stage") for g in groups] == [
        "introduced",
        "committee_referral",
        "public_hearing",
        "amended",
        "roll_call_vote",
        "enacted",
    ]
    assert [g.get("data-date") for g in groups] == [
        "2026-03-02",
        "2026-03-02",
        "2026-04-07",
        "2026-04-21",
        "2026-05-12",
        "2026-05-20",
    ]
    stage_labels = [g.find(f"{SVG_NS}text[@class='stage']").text for g in groups]
    assert stage_labels == [
        "Introduced",
        "Committee referral",
        "Public hearing",
        "Amended",
        "Roll-call vote",
        "Enacted",
    ]
    dates = [g.find(f"{SVG_NS}text[@class='date']").text for g in groups]
    assert dates[0] == "2026-03-02" and dates[-1] == "2026-05-20"


def test_title_desc_and_dimensions():
    root = _parse(render_matter_timeline_svg("  Ordinance\n2026-014 ", _milestones()))
    assert root.find(f"{SVG_NS}title").text == "Ordinance 2026-014"
    assert root.find(f"{SVG_NS}desc").text == "6 milestones, 2026-03-02 to 2026-05-20"
    assert root.find(f"{SVG_NS}text[@class='heading']").text == "Ordinance 2026-014"
    height = int(root.get("height"))
    assert root.get("viewBox") == f"0 0 {root.get('width')} {height}"
    assert height > 6 * 60


def test_document_markers_and_details():
    groups = _groups(_parse(render_matter_timeline_svg("Matter", _milestones())))
    by_stage = {g.get("data-stage"): g for g in groups}

    introduced = by_stage["introduced"]
    link = introduced.find(f"{SVG_NS}a")
    assert link.get("href") == f"{CLERK}/introduced.pdf"
    assert link.find(f"{SVG_NS}rect[@class='doc-marker']") is not None
    assert link.find(f"{SVG_NS}text[@class='doc-title']").text == "Introduced text"
    assert introduced.find(f"{SVG_NS}text[@class='detail']").text == (
        "Ordinance 2026-014 filed by Council Member Ruiz"
    )

    hearing = by_stage["public_hearing"]
    assert hearing.find(f"{SVG_NS}text[@class='detail']") is None
    assert hearing.find(f"{SVG_NS}a").get("href") == f"{CLERK}/hearing-minutes.pdf"

    vote = by_stage["roll_call_vote"]
    assert vote.find(f"{SVG_NS}a") is None
    assert vote.find(f"{SVG_NS}text[@class='detail']").text == "Ayes 5, Nays 2"


def test_terminal_marker_class():
    groups = _groups(_parse(render_matter_timeline_svg("Matter", _milestones())))
    classes = [g.find(f"{SVG_NS}circle").get("class") for g in groups]
    assert classes[:-1] == ["marker step"] * 5
    assert classes[-1] == "marker terminal"


def test_tabled_matter():
    milestones = [
        MatterMilestone("introduced", "2026-01-05"),
        MatterMilestone("committee_referral", "2026-01-12"),
        MatterMilestone("tabled", "2026-02-02", detail="Tabled indefinitely"),
    ]
    groups = _groups(_parse(render_matter_timeline_svg("Resolution 7", milestones)))
    assert [g.get("data-stage") for g in groups] == ["introduced", "committee_referral", "tabled"]
    assert groups[-1].find(f"{SVG_NS}text[@class='stage']").text == "Tabled"


def test_single_milestone_and_partial_history():
    svg = render_matter_timeline_svg("Matter", [MatterMilestone("public_hearing", "2026-06-01")])
    root = _parse(svg)
    assert len(_groups(root)) == 1
    assert root.find(f"{SVG_NS}desc").text == "1 milestone, 2026-06-01 to 2026-06-01"
    line = root.find(f"{SVG_NS}line")
    assert line.get("y1") == line.get("y2")


def test_repeated_amendments_and_hearings_allowed():
    milestones = [
        MatterMilestone("introduced", "2026-01-05"),
        MatterMilestone("amended", "2026-02-01", detail="First amendment"),
        MatterMilestone("public_hearing", "2026-02-10"),
        MatterMilestone("amended", "2026-03-01", detail="Second amendment"),
        MatterMilestone("public_hearing", "2026-03-10"),
    ]
    groups = _groups(_parse(render_matter_timeline_svg("Matter", milestones)))
    details = [d.text for g in groups if (d := g.find(f"{SVG_NS}text[@class='detail']")) is not None]
    assert details == ["First amendment", "Second amendment"]


def test_escapes_markup_in_all_strings():
    hostile = '<script>alert("x")</script> & \'quotes\''
    milestones = [
        MatterMilestone(
            "introduced",
            "2026-01-05",
            detail=hostile,
            document_title=hostile,
            document_url='https://clerk.example.gov/doc?a=1&b="2"<x>',
        )
    ]
    svg = render_matter_timeline_svg(hostile, milestones)
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg
    root = _parse(svg)
    assert root.find(f"{SVG_NS}title").text == hostile
    group = _groups(root)[0]
    assert group.find(f"{SVG_NS}text[@class='detail']").text == hostile
    link = group.find(f"{SVG_NS}a")
    assert link.get("href") == 'https://clerk.example.gov/doc?a=1&b="2"<x>'
    assert link.find(f"{SVG_NS}text[@class='doc-title']").text == hostile


def test_output_is_deterministic_and_order_independent():
    first = render_matter_timeline_svg("Matter", _milestones())
    second = render_matter_timeline_svg("Matter", list(reversed(_milestones())))
    assert first == second
    assert first.endswith("</svg>\n")


def test_accepts_generator_input():
    svg = render_matter_timeline_svg("Matter", (m for m in _milestones()))
    assert len(_groups(_parse(svg))) == 6


def test_milestone_normalizes_and_is_frozen():
    milestone = MatterMilestone("amended", "2026-04-21", detail="  Section 3\n revised ")
    assert milestone.detail == "Section 3 revised"
    with pytest.raises(dataclasses.FrozenInstanceError):
        milestone.stage = "enacted"


def test_stage_labels_cover_lifecycle():
    assert list(MATTER_STAGES) == [
        "introduced",
        "committee_referral",
        "public_hearing",
        "amended",
        "roll_call_vote",
        "enacted",
        "tabled",
    ]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"stage": "vetoed", "date_iso": "2026-01-01"}, "stage"),
        ({"stage": "introduced", "date_iso": "2026-1-1"}, "date_iso"),
        ({"stage": "introduced", "date_iso": "2026-02-30"}, "date_iso"),
        ({"stage": "introduced", "date_iso": "20260101"}, "date_iso"),
        ({"stage": "introduced", "date_iso": None}, "date_iso"),
        ({"stage": "introduced", "date_iso": "2026-01-01", "detail": "   "}, "detail"),
        ({"stage": "introduced", "date_iso": "2026-01-01", "detail": "bad\x00byte"}, "detail"),
        ({"stage": "introduced", "date_iso": "2026-01-01", "document_title": "Text"}, "together"),
        ({"stage": "introduced", "date_iso": "2026-01-01", "document_url": CLERK}, "together"),
        (
            {
                "stage": "introduced",
                "date_iso": "2026-01-01",
                "document_title": "Text",
                "document_url": "http://clerk.example.gov/a.pdf",
            },
            "https",
        ),
        (
            {
                "stage": "introduced",
                "date_iso": "2026-01-01",
                "document_title": "Text",
                "document_url": "javascript:alert(1)",
            },
            "https",
        ),
    ],
)
def test_milestone_validation(kwargs, message):
    with pytest.raises(ValueError, match=message):
        MatterMilestone(**kwargs)


def test_rejects_empty_title_and_empty_milestones():
    with pytest.raises(ValueError, match="title"):
        render_matter_timeline_svg("  ", _milestones())
    with pytest.raises(ValueError, match="at least one"):
        render_matter_timeline_svg("Matter", [])


def test_rejects_non_milestone_items():
    with pytest.raises(TypeError, match=r"milestones\[1\]"):
        render_matter_timeline_svg("Matter", [MatterMilestone("introduced", "2026-01-01"), {"stage": "amended"}])


def test_rejects_inconsistent_sequences():
    intro = MatterMilestone("introduced", "2026-01-05")
    with pytest.raises(ValueError, match="introduced once"):
        render_matter_timeline_svg("Matter", [intro, MatterMilestone("introduced", "2026-01-06")])
    with pytest.raises(ValueError, match="precede introduction"):
        render_matter_timeline_svg("Matter", [intro, MatterMilestone("committee_referral", "2026-01-04")])
    with pytest.raises(ValueError, match="at most one"):
        render_matter_timeline_svg(
            "Matter", [intro, MatterMilestone("enacted", "2026-02-01"), MatterMilestone("tabled", "2026-03-01")]
        )
    with pytest.raises(ValueError, match="follow enacted"):
        render_matter_timeline_svg(
            "Matter", [intro, MatterMilestone("enacted", "2026-02-01"), MatterMilestone("amended", "2026-03-01")]
        )
