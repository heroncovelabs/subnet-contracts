import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.comment_window_digest import build_closing_soon_digest

REF = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def _fr(**overrides):
    base = {
        "document_number": "2026-24512",
        "title": "Water Quality Standards for Coastal Waters",
        "type": "Proposed Rule",
        "agencies": [{"name": "Environmental Protection Agency"}],
        "docket_ids": ["EPA-HQ-OW-2026-0101"],
        "comments_close_on": "2026-12-19",
        "regulations_dot_gov_info": {"document_id": "EPA-HQ-OW-2026-0101-0001"},
    }
    base.update(overrides)
    return base


def _rg(document_id="USDA-2026-0042-0001", **attribute_overrides):
    attributes = {
        "title": "Rural Broadband Grants",
        "documentType": "Proposed Rule",
        "agencyId": "USDA",
        "docketId": "USDA-2026-0042",
        "commentEndDate": "2026-12-18T20:00:00Z",
    }
    attributes.update(attribute_overrides)
    return {"data": {"id": document_id, "type": "documents", "attributes": attributes}}


def _state(**overrides):
    base = {
        "jurisdiction": "ca",
        "notice_id": "Z2026-1205-03",
        "title": "Groundwater Monitoring Requirements",
        "agency": "State Water Resources Control Board",
        "comment_deadline": "2026-12-20T17:00:00-08:00",
        "comment_url": "https://www.waterboards.ca.gov/public_notices/comments/",
    }
    base.update(overrides)
    return base


def test_digest_sorted_by_hours_remaining_with_comment_urls():
    digest = build_closing_soon_digest([_state(), _fr(), _rg()], REF)
    assert [entry["document_id"] for entry in digest["entries"]] == [
        "USDA-2026-0042-0001",
        "2026-24512",
        "Z2026-1205-03",
    ]
    rg_entry, fr_entry, state_entry = digest["entries"]
    assert rg_entry == {
        "source": "regulations_gov",
        "jurisdiction": "US",
        "document_id": "USDA-2026-0042-0001",
        "title": "Rural Broadband Grants",
        "agencies": ["USDA"],
        "docket_ids": ["USDA-2026-0042"],
        "comment_url": "https://www.regulations.gov/commenton/USDA-2026-0042-0001",
        "comment_close_utc": "2026-12-18T20:00:00Z",
        "seconds_remaining": 8 * 3600,
        "hours_remaining": 8.0,
    }
    # 11:59:59 PM Eastern Standard Time on the close date.
    assert fr_entry["comment_close_utc"] == "2026-12-20T04:59:59Z"
    assert fr_entry["seconds_remaining"] == 41 * 3600 - 1
    assert fr_entry["hours_remaining"] == 41.0
    assert fr_entry["agencies"] == ["Environmental Protection Agency"]
    assert fr_entry["comment_url"] == (
        "https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001"
    )
    assert state_entry["source"] == "state_rulemaking"
    assert state_entry["jurisdiction"] == "CA"
    assert state_entry["comment_close_utc"] == "2026-12-21T01:00:00Z"
    assert state_entry["hours_remaining"] == 61.0
    assert state_entry["comment_url"] == _state()["comment_url"]


def test_digest_summary_fields_and_json_compatible():
    digest = build_closing_soon_digest([_state(), _fr(), _rg()], "2026-12-18T12:00:00Z")
    assert digest["digest_date"] == "2026-12-18"
    assert digest["reference_utc"] == "2026-12-18T12:00:00Z"
    assert digest["window_hours"] == 72
    assert digest["entry_count"] == 3
    assert digest["by_source"] == {
        "federal_register": 1,
        "regulations_gov": 1,
        "state_rulemaking": 1,
    }
    assert digest["missing_comment_url"] == 0
    assert digest["excluded"] == {"closed": 0, "beyond_window": 0, "no_deadline": 0}
    assert json.loads(json.dumps(digest)) == digest


def test_excluded_closed_beyond_window_and_missing_deadline():
    records = [
        _rg("A-1", commentEndDate="2026-12-18T11:59:59Z"),
        _fr(document_number="2026-30000", comments_close_on="2027-01-15"),
        _fr(document_number="2026-30001", comments_close_on=None),
        _rg("A-2", commentEndDate=None),
        _rg(),
    ]
    digest = build_closing_soon_digest(records, REF)
    assert [entry["document_id"] for entry in digest["entries"]] == ["USDA-2026-0042-0001"]
    assert digest["excluded"] == {"closed": 1, "beyond_window": 1, "no_deadline": 2}


def test_window_bounds_are_inclusive():
    at_reference = _rg("B-1", commentEndDate="2026-12-18T12:00:00Z")
    at_horizon = _rg("B-2", commentEndDate="2026-12-19T12:00:00Z")
    past_horizon = _rg("B-3", commentEndDate="2026-12-19T12:00:01Z")
    digest = build_closing_soon_digest(
        [past_horizon, at_horizon, at_reference], REF, window_hours=24
    )
    assert [entry["document_id"] for entry in digest["entries"]] == ["B-1", "B-2"]
    assert digest["entries"][0]["hours_remaining"] == 0.0
    assert digest["entries"][1]["hours_remaining"] == 24.0
    assert digest["excluded"]["beyond_window"] == 1


def test_ties_break_by_source_then_document_id():
    close = "2026-12-19T00:00:00Z"
    records = [
        _state(notice_id="N-2", comment_deadline=close),
        _rg("R-2", commentEndDate=close),
        _state(notice_id="N-1", comment_deadline=close),
        _rg("R-1", commentEndDate=close),
    ]
    digest = build_closing_soon_digest(records, REF)
    assert [(e["source"], e["document_id"]) for e in digest["entries"]] == [
        ("regulations_gov", "R-1"),
        ("regulations_gov", "R-2"),
        ("state_rulemaking", "N-1"),
        ("state_rulemaking", "N-2"),
    ]


def test_output_independent_of_input_order():
    records = [_state(), _fr(), _rg(), _rg("C-1", commentEndDate="2026-12-19T09:30:00Z")]
    assert build_closing_soon_digest(records, REF) == build_closing_soon_digest(
        list(reversed(records)), REF
    )


def test_federal_register_close_uses_daylight_time_in_summer():
    reference = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)
    digest = build_closing_soon_digest([_fr(comments_close_on="2026-07-02")], reference)
    entry = digest["entries"][0]
    assert entry["comment_close_utc"] == "2026-07-03T03:59:59Z"
    assert entry["hours_remaining"] == 40.0


def test_federal_register_comment_url_precedence_and_absence():
    explicit = _fr(comment_url="https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0002")
    digest = build_closing_soon_digest([explicit], REF)
    assert digest["entries"][0]["comment_url"].endswith("EPA-HQ-OW-2026-0101-0002")

    without = _fr(regulations_dot_gov_info=None)
    digest = build_closing_soon_digest([without], REF)
    assert digest["entries"][0]["comment_url"] is None
    assert digest["missing_comment_url"] == 1


def test_state_notice_without_url_is_listed_and_counted():
    digest = build_closing_soon_digest([_state(comment_url=None)], REF)
    assert digest["entries"][0]["comment_url"] is None
    assert digest["missing_comment_url"] == 1


def test_identical_duplicates_collapse_and_conflicts_raise():
    digest = build_closing_soon_digest([_rg(), _rg()], REF)
    assert digest["entry_count"] == 1
    with pytest.raises(ValueError, match="conflicting records"):
        build_closing_soon_digest([_rg(), _rg(title="Revised Title")], REF)


def test_same_id_in_different_sources_kept_separately():
    records = [_rg("X-1"), _state(notice_id="X-1")]
    digest = build_closing_soon_digest(records, REF)
    assert digest["entry_count"] == 2


def test_reference_microseconds_truncated():
    reference = REF + timedelta(microseconds=999_999)
    digest = build_closing_soon_digest([_rg()], reference)
    assert digest["reference_utc"] == "2026-12-18T12:00:00Z"
    assert digest["entries"][0]["seconds_remaining"] == 8 * 3600


def test_empty_records_yield_empty_digest():
    digest = build_closing_soon_digest([], REF)
    assert digest["entries"] == []
    assert digest["entry_count"] == 0
    assert digest["missing_comment_url"] == 0


@pytest.mark.parametrize(
    "records, message",
    [
        ([{"unknown": 1}], "not a Federal Register"),
        (["text"], "must be an object"),
        ([_state(jurisdiction="ZZ")], "unknown state code"),
        ([_state(comment_url="http://example.gov/comments")], "https://"),
        ([_state(comment_deadline="2026-12-20T17:00:00")], "UTC offset"),
        ([_state(comment_deadline="next week")], "ISO 8601 timestamp"),
        ([_fr(comments_close_on="Dec 19")], "ISO 8601 date"),
        ([_fr(title="  ")], "title"),
        ([{"data": "bad"}], "data: must be an object"),
        ([{"data": {"id": "X"}}], "data.attributes"),
        ("not-a-list", "iterable of record objects"),
    ],
)
def test_invalid_records_raise(records, message):
    with pytest.raises(ValueError, match=message):
        build_closing_soon_digest(records, REF)


@pytest.mark.parametrize("window_hours", [0, -1, 1.5, True])
def test_invalid_window_hours_raise(window_hours):
    with pytest.raises(ValueError, match="window_hours"):
        build_closing_soon_digest([], REF, window_hours=window_hours)


def test_naive_reference_rejected():
    with pytest.raises(ValueError, match="reference_utc"):
        build_closing_soon_digest([], datetime(2026, 12, 18, 12, 0))
