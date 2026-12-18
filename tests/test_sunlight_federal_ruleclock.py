import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.federal_ruleclock import (
    compute_comment_countdown,
    diff_federal_rules,
    normalize_federal_rule,
)


def _fr(**overrides):
    base = {
        "document_number": "2026-24512",
        "title": "Water Quality Standards for Texas and New York Coastal Waters",
        "type": "Proposed Rule",
        "agencies": [
            {"name": "Environmental Protection Agency", "slug": "environmental-protection-agency"},
        ],
        "publication_date": "2026-11-02",
        "comments_close_on": "2026-12-31",
        "docket_ids": ["EPA-HQ-OW-2026-0101"],
        "abstract": "The proposal would apply to waters adjacent to TX-07 and NY-AL.",
    }
    base.update(overrides)
    return base


def _rg(**attribute_overrides):
    attributes = {
        "title": "Rural Broadband Grants in West Virginia",
        "documentType": "Proposed Rule",
        "agencyId": "USDA",
        "docketId": "USDA-2026-0042",
        "postedDate": "2026-11-15T05:00:00Z",
        "commentEndDate": "2027-01-15T04:59:59Z",
        "summary": "Eligible areas include WV-2.",
    }
    attributes.update(attribute_overrides)
    return {"data": {"id": "USDA-2026-0042-0001", "type": "documents", "attributes": attributes}}


REF = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def test_normalize_federal_register_payload():
    record = normalize_federal_rule(_fr())
    assert record == {
        "source": "federal_register",
        "document_id": "2026-24512",
        "title": "Water Quality Standards for Texas and New York Coastal Waters",
        "document_type": "Proposed Rule",
        "agencies": ["Environmental Protection Agency"],
        "docket_ids": ["EPA-HQ-OW-2026-0101"],
        "publication_date": "2026-11-02",
        "comment_close_utc": "2027-01-01T04:59:59Z",
        "pilot_tags": ["district:NY-AL", "district:TX-07", "state:NY", "state:TX"],
    }
    json.dumps(record)


def test_normalize_regulations_gov_payload():
    record = normalize_federal_rule(_rg())
    assert record == {
        "source": "regulations_gov",
        "document_id": "USDA-2026-0042-0001",
        "title": "Rural Broadband Grants in West Virginia",
        "document_type": "Proposed Rule",
        "agencies": ["USDA"],
        "docket_ids": ["USDA-2026-0042"],
        "publication_date": "2026-11-15",
        "comment_close_utc": "2027-01-15T04:59:59Z",
        "pilot_tags": ["district:WV-02", "state:WV"],
    }


def test_normalize_is_independent_of_list_order():
    a = normalize_federal_rule(_fr(agencies=["B Agency", "A Agency"], docket_ids=["D-2", "D-1"]))
    b = normalize_federal_rule(_fr(agencies=["A Agency", "B Agency", "A Agency"], docket_ids=["D-1", "D-2"]))
    assert a == b
    assert a["agencies"] == ["A Agency", "B Agency"]


def test_normalize_does_not_mutate_input():
    payload = _fr()
    snapshot = json.loads(json.dumps(payload))
    normalize_federal_rule(payload)
    assert payload == snapshot


def test_eastern_daylight_close_converts_with_four_hour_offset():
    record = normalize_federal_rule(_fr(comments_close_on="2026-07-15"))
    assert record["comment_close_utc"] == "2026-07-16T03:59:59Z"


@pytest.mark.parametrize(
    "close_on, expected",
    [
        ("2026-03-07", "2026-03-08T04:59:59Z"),  # day before DST starts
        ("2026-03-08", "2026-03-09T03:59:59Z"),  # DST start day, evening is EDT
        ("2026-10-31", "2026-11-01T03:59:59Z"),  # day before DST ends
        ("2026-11-01", "2026-11-02T04:59:59Z"),  # DST end day, evening is EST
    ],
)
def test_dst_transition_boundaries(close_on, expected):
    assert normalize_federal_rule(_fr(comments_close_on=close_on))["comment_close_utc"] == expected


def test_missing_optional_fields_become_none_or_empty():
    payload = _fr()
    for key in ("type", "agencies", "publication_date", "comments_close_on", "docket_ids", "abstract"):
        del payload[key]
    record = normalize_federal_rule(payload)
    assert record["document_type"] is None
    assert record["agencies"] == []
    assert record["docket_ids"] == []
    assert record["publication_date"] is None
    assert record["comment_close_utc"] is None
    assert record["pilot_tags"] == ["state:NY", "state:TX"]


@pytest.mark.parametrize(
    "payload, message",
    [
        ([], "payload"),
        (_fr(document_number=""), "document_number"),
        (_fr(title=None), "title"),
        (_fr(comments_close_on="12/31/2026"), "comments_close_on"),
        (_fr(publication_date="soon"), "publication_date"),
        (_fr(agencies=[{"slug": "x"}]), "agencies"),
        (_rg(commentEndDate="2027-01-15T04:59:59"), "commentEndDate"),
        (_rg(commentEndDate="not a time"), "commentEndDate"),
        ({"data": []}, "data"),
        ({"data": {"id": "X-1"}}, "data.attributes"),
    ],
)
def test_normalize_rejects_invalid_payloads(payload, message):
    with pytest.raises(ValueError, match=message):
        normalize_federal_rule(payload)


def test_state_matching_prefers_longest_names_and_word_boundaries():
    record = normalize_federal_rule(
        _fr(title="Projects in Arkansas, West Virginia and Washington, D.C.", abstract=None)
    )
    assert record["pilot_tags"] == ["state:AR", "state:DC", "state:WV"]


def test_district_codes_require_known_states():
    record = normalize_federal_rule(_fr(title="Notice", abstract="See ZZ-01, CA-5 and CA-AL."))
    assert record["pilot_tags"] == ["district:CA-05", "district:CA-AL"]


def test_pilot_jurisdictions_filter_tags():
    record = normalize_federal_rule(_fr(), pilot_jurisdictions=["tx"])
    assert record["pilot_tags"] == ["district:TX-07", "state:TX"]
    record = normalize_federal_rule(_fr(), pilot_jurisdictions=["NY-AL"])
    assert record["pilot_tags"] == ["district:NY-AL"]
    record = normalize_federal_rule(_fr(), pilot_jurisdictions=[])
    assert record["pilot_tags"] == []


@pytest.mark.parametrize("pilots", ["TX", ["XX"], ["TX-123"], [""]])
def test_pilot_jurisdictions_are_validated(pilots):
    with pytest.raises(ValueError, match="pilot_jurisdictions"):
        normalize_federal_rule(_fr(), pilot_jurisdictions=pilots)


def test_countdown_open():
    result = compute_comment_countdown(normalize_federal_rule(_fr()), REF)
    assert result == {
        "document_id": "2026-24512",
        "reference_utc": "2026-12-18T12:00:00Z",
        "comment_close_utc": "2027-01-01T04:59:59Z",
        "status": "open",
        "seconds_remaining": 13 * 86_400 + 16 * 3_600 + 59 * 60 + 59,
        "countdown": {"days": 13, "hours": 16, "minutes": 59, "seconds": 59},
    }


def test_countdown_closing_soon_and_boundaries():
    rule = normalize_federal_rule(_fr())
    close = datetime(2027, 1, 1, 4, 59, 59, tzinfo=timezone.utc)
    week_before = close - timedelta(days=7)
    assert compute_comment_countdown(rule, week_before - timedelta(seconds=1))["status"] == "open"
    assert compute_comment_countdown(rule, week_before)["status"] == "closing_soon"
    at_close = compute_comment_countdown(rule, close)
    assert at_close["status"] == "closing_soon"
    assert at_close["seconds_remaining"] == 0


def test_countdown_closed_reports_negative_remaining():
    rule = normalize_federal_rule(_fr())
    result = compute_comment_countdown(rule, "2027-01-01T05:00:00Z")
    assert result["status"] == "closed"
    assert result["seconds_remaining"] == -1
    assert result["countdown"] == {"days": 0, "hours": 0, "minutes": 0, "seconds": 0}


def test_countdown_accepts_offset_strings_and_custom_threshold():
    rule = normalize_federal_rule(_rg())
    result = compute_comment_countdown(
        rule, "2027-01-14T18:59:59.750-05:00", closing_soon_seconds=86_400
    )
    assert result["reference_utc"] == "2027-01-14T23:59:59Z"
    assert result["seconds_remaining"] == 5 * 3_600
    assert result["status"] == "closing_soon"
    assert compute_comment_countdown(rule, REF, closing_soon_seconds=0)["status"] == "open"


def test_countdown_is_deterministic():
    rule = normalize_federal_rule(_fr())
    assert compute_comment_countdown(rule, REF) == compute_comment_countdown(rule, REF)


@pytest.mark.parametrize(
    "reference, threshold, message",
    [
        (datetime(2026, 12, 18, 12, 0), 60, "reference_utc"),
        ("2026-12-18T12:00:00", 60, "reference_utc"),
        ("yesterday", 60, "reference_utc"),
        (REF, -1, "closing_soon_seconds"),
        (REF, True, "closing_soon_seconds"),
        (REF, 1.5, "closing_soon_seconds"),
    ],
)
def test_countdown_rejects_invalid_arguments(reference, threshold, message):
    rule = normalize_federal_rule(_fr())
    with pytest.raises(ValueError, match=message):
        compute_comment_countdown(rule, reference, closing_soon_seconds=threshold)


def test_countdown_requires_deadline():
    rule = normalize_federal_rule(_fr(comments_close_on=None))
    with pytest.raises(ValueError, match="no comment deadline"):
        compute_comment_countdown(rule, REF)


def test_diff_identical_revisions():
    result = diff_federal_rules(_fr(), _fr())
    assert result == {
        "source": "federal_register",
        "document_id": "2026-24512",
        "changed": False,
        "changes": [],
        "deadline_shift_seconds": 0,
    }


def test_diff_reports_changes_in_fixed_order_and_deadline_shift():
    after = _fr(
        comments_close_on="2027-01-30",
        docket_ids=["EPA-HQ-OW-2026-0101", "EPA-HQ-OW-2026-0102"],
        title="Water Quality Standards for Texas Coastal Waters",
    )
    result = diff_federal_rules(_fr(), after)
    assert result["changed"] is True
    assert [change["field"] for change in result["changes"]] == [
        "title",
        "docket_ids",
        "comment_close_utc",
        "pilot_tags",
    ]
    assert result["changes"][2] == {
        "field": "comment_close_utc",
        "before": "2027-01-01T04:59:59Z",
        "after": "2027-01-31T04:59:59Z",
    }
    assert result["deadline_shift_seconds"] == 30 * 86_400


def test_diff_deadline_added_has_no_shift():
    result = diff_federal_rules(_rg(commentEndDate=None), _rg())
    assert result["changes"] == [
        {"field": "comment_close_utc", "before": None, "after": "2027-01-15T04:59:59Z"}
    ]
    assert result["deadline_shift_seconds"] is None


def test_diff_respects_pilot_filter():
    after = _fr(title="Water Quality Standards for Texas Coastal Waters")
    result = diff_federal_rules(_fr(), after, pilot_jurisdictions=["TX"])
    assert [change["field"] for change in result["changes"]] == ["title"]


def test_diff_rejects_different_documents():
    with pytest.raises(ValueError, match="different documents"):
        diff_federal_rules(_fr(), _fr(document_number="2026-99999"))
    with pytest.raises(ValueError, match="different documents"):
        diff_federal_rules(_fr(), _rg())
