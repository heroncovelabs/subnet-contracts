import copy
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.public_meeting_notice_lead_time_auditor import (
    FINDING_DUPLICATE_NOTICE_ID,
    FINDING_INSUFFICIENT_LEAD_TIME,
    FINDING_INVALID_FIELD,
    FINDING_MISSING_FIELD,
    FINDING_PUBLISHED_AFTER_MEETING,
    NoticeLeadTimeFinding,
    auditPublicMeetingNoticeLeadTime,
)

POLICY = {"minimum_days": 7}


def _notice(notice_id="N-1", published_on="2026-03-01", meeting_date="2026-03-10", **extra):
    return {
        "notice_id": notice_id,
        "published_on": published_on,
        "meeting_date": meeting_date,
        **extra,
    }


def test_compliant_notices_produce_no_findings():
    notices = [
        _notice("N-1", "2026-03-01", "2026-03-10"),
        _notice("N-2", date(2026, 4, 1), date(2026, 4, 30)),
    ]
    assert auditPublicMeetingNoticeLeadTime(notices, POLICY) == []


def test_empty_batch_produces_no_findings():
    assert auditPublicMeetingNoticeLeadTime([], POLICY) == []


def test_lead_time_exactly_at_minimum_complies():
    notices = [_notice(published_on="2026-03-03", meeting_date="2026-03-10")]
    assert auditPublicMeetingNoticeLeadTime(notices, POLICY) == []


def test_one_day_short_is_insufficient():
    notices = [_notice(published_on="2026-03-04", meeting_date="2026-03-10")]
    [finding] = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert finding == NoticeLeadTimeFinding(
        code=FINDING_INSUFFICIENT_LEAD_TIME,
        field="published_on",
        message=(
            "notice published on 2026-03-04 gave 6 day(s) before the meeting on "
            "2026-03-10; 7 day(s) required"
        ),
        notice_id="N-1",
        lead_days=6,
        required_days=7,
    )


def test_same_day_publication_is_insufficient_with_zero_lead():
    notices = [_notice(published_on="2026-03-10", meeting_date="2026-03-10")]
    [finding] = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert finding.code == FINDING_INSUFFICIENT_LEAD_TIME
    assert finding.lead_days == 0


def test_same_day_publication_complies_with_zero_minimum():
    notices = [_notice(published_on="2026-03-10", meeting_date="2026-03-10")]
    assert auditPublicMeetingNoticeLeadTime(notices, {"minimum_days": 0}) == []


def test_publication_after_meeting_is_flagged():
    notices = [_notice(published_on="2026-03-12", meeting_date="2026-03-10")]
    [finding] = auditPublicMeetingNoticeLeadTime(notices, {"minimum_days": 0})
    assert finding.code == FINDING_PUBLISHED_AFTER_MEETING
    assert finding.lead_days == -2
    assert finding.required_days == 0
    assert "2 day(s) after the meeting on 2026-03-10" in finding.message


def test_lead_time_spans_month_and_leap_day():
    notices = [_notice(published_on="2028-02-25", meeting_date="2028-03-02")]
    [finding] = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert finding.lead_days == 6


def test_meeting_type_override_applies():
    policy = {"minimum_days": 7, "meeting_type_minimums": {"special": 2}}
    notices = [
        _notice("N-1", "2026-03-07", "2026-03-10", meeting_type="special"),
        _notice("N-2", "2026-03-07", "2026-03-10", meeting_type="regular"),
        _notice("N-3", "2026-03-09", "2026-03-10", meeting_type=" special "),
    ]
    findings = auditPublicMeetingNoticeLeadTime(notices, policy)
    assert [(f.notice_id, f.lead_days, f.required_days) for f in findings] == [
        ("N-2", 3, 7),
        ("N-3", 1, 2),
    ]


def test_missing_fields_are_reported():
    notices = [{"notice_id": "N-1", "published_on": " "}]
    findings = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert [(f.code, f.field) for f in findings] == [
        (FINDING_MISSING_FIELD, "meeting_date"),
        (FINDING_MISSING_FIELD, "published_on"),
    ]
    assert all(f.notice_id == "N-1" for f in findings)


def test_missing_notice_id_still_audits_dates():
    notices = [_notice(notice_id=None, published_on="2026-03-09")]
    findings = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert [(f.code, f.field, f.notice_id) for f in findings] == [
        (FINDING_INSUFFICIENT_LEAD_TIME, "published_on", None),
        (FINDING_MISSING_FIELD, "notice_id", None),
    ]


@pytest.mark.parametrize(
    "field, value",
    [
        ("published_on", "2026-02-30"),
        ("published_on", "03/01/2026"),
        ("meeting_date", datetime(2026, 3, 10, 18, 0)),
        ("meeting_date", 20260310),
        ("notice_id", 42),
        ("meeting_type", 3),
    ],
)
def test_invalid_fields_are_reported(field, value):
    notices = [_notice(**{field: value})]
    findings = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert [(f.code, f.field) for f in findings] == [(FINDING_INVALID_FIELD, field)]


def test_duplicate_notice_ids_are_reported_once():
    notices = [_notice("N-1"), _notice(" N-1 "), _notice("N-1"), _notice("N-2")]
    findings = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    assert findings == [
        NoticeLeadTimeFinding(
            code=FINDING_DUPLICATE_NOTICE_ID,
            field="notice_id",
            message="notice_id 'N-1' appears 3 times; identifiers must be unique",
        )
    ]


def test_findings_are_sorted_and_deterministic():
    notices = [
        _notice("B", "2026-03-09", "2026-03-10"),
        _notice("A", "2026-03-11", "2026-03-10"),
        _notice("C", "2026-03-01", "2026-03-10"),
    ]
    first = auditPublicMeetingNoticeLeadTime(notices, POLICY)
    second = auditPublicMeetingNoticeLeadTime(list(reversed(notices)), POLICY)
    assert first == second
    assert [(f.notice_id, f.code) for f in first] == [
        ("A", FINDING_PUBLISHED_AFTER_MEETING),
        ("B", FINDING_INSUFFICIENT_LEAD_TIME),
    ]


def test_inputs_are_not_mutated():
    notices = [_notice(published_on="2026-03-09", meeting_type="special")]
    policy = {"minimum_days": 7, "meeting_type_minimums": {"special": 3}}
    notices_before, policy_before = copy.deepcopy(notices), copy.deepcopy(policy)
    auditPublicMeetingNoticeLeadTime(notices, policy)
    assert notices == notices_before
    assert policy == policy_before


def test_accepts_generator_of_notices():
    notices = (_notice(f"N-{i}") for i in range(3))
    assert auditPublicMeetingNoticeLeadTime(notices, POLICY) == []


def test_finding_is_frozen():
    finding = NoticeLeadTimeFinding(code="x", field="y", message="z")
    with pytest.raises(AttributeError):
        finding.code = "other"


@pytest.mark.parametrize(
    "policy, error",
    [
        (None, TypeError),
        ({}, ValueError),
        ({"minimum_days": -1}, ValueError),
        ({"minimum_days": 1.5}, TypeError),
        ({"minimum_days": True}, TypeError),
        ({"minimum_days": "7"}, TypeError),
        ({"minimum_days": 7, "meeting_type_minimums": [("special", 2)]}, TypeError),
        ({"minimum_days": 7, "meeting_type_minimums": {"special": -2}}, ValueError),
        ({"minimum_days": 7, "meeting_type_minimums": {" ": 2}}, ValueError),
    ],
)
def test_invalid_policy_raises(policy, error):
    with pytest.raises(error):
        auditPublicMeetingNoticeLeadTime([_notice()], policy)


@pytest.mark.parametrize("notices", ["N-1", b"N-1", {"notice_id": "N-1"}])
def test_non_iterable_notices_raise(notices):
    with pytest.raises(TypeError):
        auditPublicMeetingNoticeLeadTime(notices, POLICY)


def test_non_mapping_notice_raises():
    with pytest.raises(TypeError, match="notice 1 must be a mapping"):
        auditPublicMeetingNoticeLeadTime([_notice(), ["N-2"]], POLICY)
