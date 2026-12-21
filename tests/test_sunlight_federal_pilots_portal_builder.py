import pytest

from subnet_contracts.sunlight.federal_pilots_portal_builder import (
    FEDERAL_PORTAL_IDS,
    build_federal_pilots_portal,
)


def test_ids_are_the_seven_locked_federal_entries():
    assert FEDERAL_PORTAL_IDS == (
        "cd-ny-18", "cd-ny-01", "cd-ny-12", "cd-sc-01", "cd-wy-al",
        "fed-ruleclock", "fed-contracttrail",
    )


def test_empty_portal_has_all_sections_in_order():
    page = build_federal_pilots_portal()
    positions = [page.index(f'<section id="{i}">') for i in FEDERAL_PORTAL_IDS]
    assert positions == sorted(positions)
    assert page.count("No records yet.") == 7
    assert "RuleClock" in page and "ContractTrail" in page
    assert "<script" not in page


def test_records_rendered_and_escaped():
    page = build_federal_pilots_portal(
        {"cd-ny-18": [{"title": "<b>x</b>", "url": "https://example.gov/a?b=1&c=2", "date": "2026-01-01", "detail": "d"}]}
    )
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert "<b>x</b>" not in page
    assert 'href="https://example.gov/a?b=1&amp;c=2"' in page
    assert page.count("No records yet.") == 6


def test_deterministic():
    data = {"fed-ruleclock": [{"title": "Rule"}]}
    assert build_federal_pilots_portal(data) == build_federal_pilots_portal(data)


def test_title_normalised_and_validated():
    assert "<h1>A B</h1>" in build_federal_pilots_portal(title="  A \n B ")
    with pytest.raises(ValueError):
        build_federal_pilots_portal(title="  ")


@pytest.mark.parametrize(
    "records",
    [
        {"cd-xx-99": []},
        {"cd-ny-18": "oops"},
        {"cd-ny-18": [5]},
        {"cd-ny-18": [{"title": ""}]},
        {"cd-ny-18": [{"title": "t", "url": "javascript:alert(1)"}]},
        [],
    ],
)
def test_invalid_records_rejected(records):
    with pytest.raises(ValueError):
        build_federal_pilots_portal(records)
