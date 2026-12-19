import re
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.federal_ruleclock import normalize_federal_rule
from subnet_contracts.sunlight.federal_ruleclock_portal_page import (
    DEFAULT_TITLE,
    render_federal_ruleclock_page,
)

REFERENCE = "2026-12-01T12:00:00Z"


def _fr(**overrides):
    base = {
        "document_number": "2026-24512",
        "title": "Water Quality Standards for Coastal Waters",
        "type": "Proposed Rule",
        "agencies": [{"name": "Environmental Protection Agency"}],
        "publication_date": "2026-11-02",
        "comments_close_on": "2026-12-31",
        "docket_ids": ["EPA-HQ-OW-2026-0101"],
        "abstract": "This abstract must never appear on the page.",
    }
    base.update(overrides)
    return normalize_federal_rule(base)


def _rg(document_id="USDA-2026-0042-0001", **attribute_overrides):
    attributes = {
        "title": "Rural Broadband Grants",
        "documentType": "Proposed Rule",
        "agencyId": "USDA",
        "docketId": "USDA-2026-0042",
        "postedDate": "2026-11-15T05:00:00Z",
        "commentEndDate": "2026-12-10T04:59:59Z",
        "summary": "This summary must never appear on the page.",
    }
    attributes.update(attribute_overrides)
    return normalize_federal_rule({"data": {"id": document_id, "attributes": attributes}})


def _rows(page):
    body = page.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return re.findall(r"<tr>.*?</tr>", body)


def _days(row):
    return int(re.search(r'<td class="num">(\d+)</td>', row).group(1))


def test_standalone_document_structure():
    page = render_federal_ruleclock_page([_fr()], REFERENCE)
    assert page.startswith("<!DOCTYPE html>\n<html lang=\"en\">")
    assert page.endswith("</html>\n")
    assert f"<title>{DEFAULT_TITLE}</title>" in page
    assert f"<h1>{DEFAULT_TITLE}</h1>" in page
    assert '<meta charset="utf-8">' in page
    assert "<script" not in page
    assert 'src="' not in page
    assert "<link" not in page
    assert page.count("<table>") == 1
    assert '<time datetime="2026-12-01T12:00:00Z">' in page


def test_sorted_by_remaining_days_soonest_first():
    rules = [
        _fr(),  # closes 2026-12-31 Eastern
        _rg(),  # closes 2026-12-10
        _fr(document_number="2026-30000", comments_close_on="2026-12-05", docket_ids=["DOT-2026-1"]),
    ]
    page = render_federal_ruleclock_page(rules, REFERENCE)
    rows = _rows(page)
    assert len(rows) == 3
    assert [_days(row) for row in rows] == [4, 8, 30]
    assert "DOT-2026-1" in rows[0]
    assert "USDA-2026-0042" in rows[1]
    assert "EPA-HQ-OW-2026-0101" in rows[2]


def test_days_left_counts_whole_days_and_close_time_is_utc():
    page = render_federal_ruleclock_page([_fr(comments_close_on="2026-12-02")], REFERENCE)
    (row,) = _rows(page)
    # 2026-12-02 23:59:59 EST is 2026-12-03T04:59:59Z: 1 day 16h59m59s away.
    assert _days(row) == 1
    assert '<time datetime="2026-12-03T04:59:59Z">2026-12-03T04:59:59Z</time>' in row


def test_regulations_gov_links():
    rules = [
        _rg(),
        _fr(),
        _fr(document_number="2026-11111", docket_ids=None, comments_close_on="2026-12-20"),
    ]
    page = render_federal_ruleclock_page(rules, REFERENCE)
    links = re.findall(r'<a href="([^"]+)"', page)
    assert links == [
        "https://www.regulations.gov/document/USDA-2026-0042-0001",
        "https://www.regulations.gov/search?filter=2026-11111",
        "https://www.regulations.gov/docket/EPA-HQ-OW-2026-0101",
    ]
    assert all(link.startswith("https://www.regulations.gov/") for link in links)


def test_excludes_closed_non_proposed_and_undated_rules():
    rules = [
        _fr(document_number="closed", comments_close_on="2026-11-30"),
        _fr(document_number="final", type="Rule"),
        _fr(document_number="notice", type="Notice"),
        _fr(document_number="untyped", type=None),
        _fr(document_number="undated", comments_close_on=None),
        _rg(document_id="EPA-OPEN-0001", documentType="proposed rule"),
    ]
    page = render_federal_ruleclock_page(rules, REFERENCE)
    rows = _rows(page)
    assert len(rows) == 1
    assert "EPA-OPEN-0001" in rows[0]


def test_deadline_at_reference_instant_is_still_open():
    rule = _rg(commentEndDate=REFERENCE)
    (row,) = _rows(render_federal_ruleclock_page([rule], REFERENCE))
    assert _days(row) == 0
    later = datetime(2026, 12, 1, 12, 0, 1, tzinfo=timezone.utc)
    assert "No open proposed rules." in render_federal_ruleclock_page([rule], later)


def test_empty_input_renders_placeholder_row():
    page = render_federal_ruleclock_page([], REFERENCE)
    assert _rows(page) == ['<tr><td colspan="6">No open proposed rules.</td></tr>']


def test_zero_commentary_only_factual_fields():
    page = render_federal_ruleclock_page([_fr(), _rg()], REFERENCE)
    assert "must never appear" not in page
    headers = re.findall(r'<th scope="col">([^<]+)</th>', page)
    assert headers == [
        "Days left",
        "Comments close (UTC)",
        "Title",
        "Agency",
        "Docket",
        "Regulations.gov",
    ]


def test_escapes_html_in_text_and_urls():
    rule = _rg(
        document_id='X"<b>',
        title="<script>alert(1)</script> & more",
        agencyId="A&B",
    )
    page = render_federal_ruleclock_page([rule], REFERENCE, title="<i>Clock</i>")
    assert "<script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in page
    assert "A&amp;B" in page
    assert "<title>&lt;i&gt;Clock&lt;/i&gt;</title>" in page
    assert 'href="https://www.regulations.gov/document/X%22%3Cb%3E"' in page


def test_multiple_agencies_and_dockets_are_joined():
    rule = _fr(
        agencies=[{"name": "Department of Energy"}, {"name": "Department of the Interior"}],
        docket_ids=["DOI-2026-2", "DOE-2026-1"],
    )
    (row,) = _rows(render_federal_ruleclock_page([rule], REFERENCE))
    assert "<td>Department of Energy; Department of the Interior</td>" in row
    assert "<td>DOE-2026-1; DOI-2026-2</td>" in row
    assert "https://www.regulations.gov/docket/DOE-2026-1" in row


def test_ties_break_by_source_then_document_id():
    close = "2026-12-20T05:00:00Z"
    rules = [_rg(document_id="B-1", commentEndDate=close), _rg(document_id="A-1", commentEndDate=close)]
    rows = _rows(render_federal_ruleclock_page(rules, REFERENCE))
    assert "A-1" in rows[0] and "B-1" in rows[1]


def test_output_is_deterministic_and_order_independent():
    rules = [_fr(), _rg(), _fr(document_number="2026-9", comments_close_on="2026-12-15")]
    first = render_federal_ruleclock_page(rules, REFERENCE)
    assert render_federal_ruleclock_page(list(reversed(rules)), REFERENCE) == first
    assert render_federal_ruleclock_page(iter(rules), REFERENCE) == first


def test_reference_accepts_aware_datetime_and_offsets():
    as_text = render_federal_ruleclock_page([_fr()], REFERENCE)
    eastern = timezone(timedelta(hours=-5))
    as_datetime = render_federal_ruleclock_page(
        [_fr()], datetime(2026, 12, 1, 7, 0, 0, 500, tzinfo=eastern)
    )
    as_offset = render_federal_ruleclock_page([_fr()], "2026-12-01T07:00:00-05:00")
    assert as_text == as_datetime == as_offset


@pytest.mark.parametrize("reference", ["2026-12-01T12:00:00", "not a date", 12345, None])
def test_invalid_reference_rejected(reference):
    with pytest.raises(ValueError, match="reference_utc"):
        render_federal_ruleclock_page([_fr()], reference)


@pytest.mark.parametrize("title", ["", "   ", None])
def test_invalid_title_rejected(title):
    with pytest.raises(ValueError, match="title"):
        render_federal_ruleclock_page([_fr()], REFERENCE, title=title)


@pytest.mark.parametrize("rules", ["rules", b"rules", {"document_id": "x"}])
def test_non_iterable_rules_rejected(rules):
    with pytest.raises(ValueError, match="rules"):
        render_federal_ruleclock_page(rules, REFERENCE)


def test_non_mapping_rule_rejected():
    with pytest.raises(ValueError, match=r"rules\[1\]"):
        render_federal_ruleclock_page([_fr(), "nope"], REFERENCE)


def test_duplicate_rule_rejected():
    with pytest.raises(ValueError, match="duplicate rule federal_register:2026-24512"):
        render_federal_ruleclock_page([_fr(), _fr()], REFERENCE)


def test_same_id_from_different_sources_is_not_duplicate():
    rules = [_fr(document_number="SAME-1"), _rg(document_id="SAME-1")]
    assert len(_rows(render_federal_ruleclock_page(rules, REFERENCE))) == 2
