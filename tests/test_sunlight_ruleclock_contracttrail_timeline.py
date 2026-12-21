import copy

import pytest

from subnet_contracts.sunlight.federal_ruleclock import normalize_federal_rule
from subnet_contracts.sunlight.ruleclock_contracttrail_timeline import (
    CONTRACTTRAIL_JURISDICTION_ID,
    RULECLOCK_JURISDICTION_ID,
    award_to_matter,
    build_follow_subscription,
    build_sunlight_timeline,
    rule_to_matter,
)
from subnet_contracts.sunlight.subscription_matcher import match_subscriptions
from subnet_contracts.sunlight.usaspending_fetcher import normalize_award


def _fr_rule(**overrides):
    payload = {
        "document_number": "2026-01234",
        "title": "Coastal Dredging Standards for South Carolina Harbors",
        "type": "Proposed Rule",
        "agencies": [{"name": "Army Corps of Engineers"}],
        "publication_date": "2026-06-01",
        "comments_close_on": "2026-07-31",
        "docket_ids": ["COE-2026-0007"],
        "abstract": "Applies to SC-01.",
    }
    payload.update(overrides)
    return normalize_federal_rule(payload)


def _regs_rule(**attributes):
    attrs = {
        "title": "Federal Building HVAC Efficiency",
        "documentType": "Proposed Rule",
        "agencyId": "GSA",
        "docketId": "GSA-2026-0002",
        "postedDate": "2026-01-10T05:00:00Z",
        "commentEndDate": "2026-03-09T03:59:59Z",
    }
    attrs.update(attributes)
    return normalize_federal_rule({"data": {"id": "GSA-2026-0002-0001", "attributes": attrs}})


def _award(**overrides):
    row = {
        "Award ID": "W912HN26C0001",
        "generated_internal_id": "CONT_AWD_W912HN26C0001_9700",
        "Recipient Name": "Harbor Works LLC",
        "Award Amount": 1250000.5,
        "Awarding Agency": "Department of Defense",
        "Awarding Sub Agency": "Department of the Army",
        "Start Date": "2026-04-01",
        "End Date": "2027-03-31",
        "Description": "Harbor maintenance dredging",
    }
    row.update(overrides)
    return normalize_award(row, "sc-county-beaufort")


def test_rule_matter_from_federal_register():
    matter = rule_to_matter(_fr_rule())
    assert matter == {
        "matter_id": "ruleclock:federal_register:2026-01234",
        "program": "ruleclock",
        "jurisdiction_id": RULECLOCK_JURISDICTION_ID,
        "tier": "federal",
        "title": "Coastal Dredging Standards for South Carolina Harbors",
        "source_url": "https://www.federalregister.gov/d/2026-01234",
        "agencies": ["Army Corps of Engineers"],
        "places": ["district:SC-01", "state:SC"],
        "topics": ["COE-2026-0007"],
        "facts": {
            "source": "federal_register",
            "document_id": "2026-01234",
            "document_type": "Proposed Rule",
            "docket_ids": ["COE-2026-0007"],
            "publication_date": "2026-06-01",
            "comment_close_utc": "2026-08-01T03:59:59Z",
        },
        "calendar_entry_ids": [
            "ruleclock:federal_register:2026-01234:rule_published",
            "ruleclock:federal_register:2026-01234:comment_deadline",
        ],
    }


def test_rule_matter_from_regulations_gov_uses_document_url():
    matter = rule_to_matter(_regs_rule())
    assert matter["matter_id"] == "ruleclock:regulations_gov:GSA-2026-0002-0001"
    assert matter["source_url"] == "https://www.regulations.gov/document/GSA-2026-0002-0001"
    assert matter["topics"] == ["GSA-2026-0002"]


def test_rule_without_docket_is_followed_by_document_id():
    matter = rule_to_matter(_fr_rule(docket_ids=None))
    assert matter["topics"] == ["2026-01234"]
    assert matter["facts"]["docket_ids"] == []


def test_comment_deadline_calendar_date_is_eastern_close_date():
    calendar = build_sunlight_timeline(rules=[_fr_rule()])["calendar"]
    deadline = calendar[-1]
    assert deadline == {
        "entry_id": "ruleclock:federal_register:2026-01234:comment_deadline",
        "matter_id": "ruleclock:federal_register:2026-01234",
        "jurisdiction_id": RULECLOCK_JURISDICTION_ID,
        "tier": "federal",
        "kind": "comment_deadline",
        "date": "2026-07-31",
        "due_at": "2026-08-01T03:59:59Z",
        "title": "Coastal Dredging Standards for South Carolina Harbors",
        "topics": ["COE-2026-0007"],
    }


@pytest.mark.parametrize(
    "close_utc, expected_date",
    [
        ("2026-03-09T03:59:59Z", "2026-03-08"),  # first EDT day: UTC-4
        ("2026-03-09T04:00:00Z", "2026-03-09"),
        ("2026-03-08T06:59:59Z", "2026-03-08"),  # just before DST starts: UTC-5
        ("2026-03-08T04:59:59Z", "2026-03-07"),
        ("2026-11-01T05:59:59Z", "2026-11-01"),  # just before DST ends: UTC-4
        ("2026-11-01T06:00:00Z", "2026-11-01"),  # first EST moment: UTC-5
        ("2026-12-01T04:59:59Z", "2026-11-30"),
    ],
)
def test_comment_deadline_dates_follow_daylight_saving(close_utc, expected_date):
    calendar = build_sunlight_timeline(rules=[_regs_rule(commentEndDate=close_utc)])["calendar"]
    [deadline] = [entry for entry in calendar if entry["kind"] == "comment_deadline"]
    assert deadline["date"] == expected_date
    assert deadline["due_at"] == close_utc


def test_rule_without_dates_has_no_calendar_entries():
    rule = _fr_rule(publication_date=None, comments_close_on=None)
    timeline = build_sunlight_timeline(rules=[rule])
    assert timeline["calendar"] == []
    assert timeline["matters"][0]["calendar_entry_ids"] == []


def test_award_matter_from_contracttrail():
    matter = award_to_matter(_award())
    assert matter == {
        "matter_id": "contracttrail:CONT_AWD_W912HN26C0001_9700",
        "program": "contracttrail",
        "jurisdiction_id": CONTRACTTRAIL_JURISDICTION_ID,
        "tier": "federal",
        "title": "Harbor maintenance dredging",
        "source_url": "https://www.usaspending.gov/award/CONT_AWD_W912HN26C0001_9700",
        "agencies": ["Department of Defense", "Department of the Army"],
        "places": ["county:sc-county-beaufort", "state:SC"],
        "topics": ["W912HN26C0001"],
        "facts": {
            "award_id": "W912HN26C0001",
            "internal_id": "CONT_AWD_W912HN26C0001_9700",
            "recipient": "Harbor Works LLC",
            "amount": "1250000.50",
            "start_date": "2026-04-01",
            "end_date": "2027-03-31",
        },
        "calendar_entry_ids": [
            "contracttrail:CONT_AWD_W912HN26C0001_9700:award_start",
            "contracttrail:CONT_AWD_W912HN26C0001_9700:award_end",
        ],
    }


def test_award_with_sparse_fields_gets_fallback_title_and_no_dates():
    award = _award(
        **{
            "Description": None,
            "Awarding Sub Agency": None,
            "Start Date": None,
            "End Date": None,
            "Award Amount": None,
        }
    )
    timeline = build_sunlight_timeline(awards=[award])
    [matter] = timeline["matters"]
    assert matter["title"] == "Federal award W912HN26C0001"
    assert matter["agencies"] == ["Department of Defense"]
    assert matter["facts"]["amount"] is None
    assert timeline["calendar"] == []


def test_award_calendar_entries_have_no_due_instant():
    calendar = build_sunlight_timeline(awards=[_award()])["calendar"]
    assert [(entry["kind"], entry["date"], entry["due_at"]) for entry in calendar] == [
        ("award_start", "2026-04-01", None),
        ("award_end", "2027-03-31", None),
    ]


def test_timeline_merges_and_sorts_both_programs():
    rules = [_fr_rule(), _regs_rule()]
    awards = [_award()]
    timeline = build_sunlight_timeline(rules=rules, awards=awards)
    assert [matter["matter_id"] for matter in timeline["matters"]] == [
        "contracttrail:CONT_AWD_W912HN26C0001_9700",
        "ruleclock:federal_register:2026-01234",
        "ruleclock:regulations_gov:GSA-2026-0002-0001",
    ]
    assert [(entry["date"], entry["kind"]) for entry in timeline["calendar"]] == [
        ("2026-01-10", "rule_published"),
        ("2026-03-08", "comment_deadline"),
        ("2026-04-01", "award_start"),
        ("2026-06-01", "rule_published"),
        ("2026-07-31", "comment_deadline"),
        ("2027-03-31", "award_end"),
    ]
    entry_ids = {entry["entry_id"] for entry in timeline["calendar"]}
    assert entry_ids == {
        entry_id for matter in timeline["matters"] for entry_id in matter["calendar_entry_ids"]
    }


def test_timeline_is_independent_of_input_order_and_does_not_mutate_inputs():
    rules = [_fr_rule(), _regs_rule()]
    awards = [_award(), _award(**{"generated_internal_id": "CONT_AWD_B", "Award ID": "B"})]
    snapshot = copy.deepcopy((rules, awards))
    forward = build_sunlight_timeline(rules=rules, awards=awards)
    backward = build_sunlight_timeline(rules=rules[::-1], awards=awards[::-1])
    assert forward == backward
    assert (rules, awards) == snapshot


def test_empty_timeline():
    assert build_sunlight_timeline() == {"calendar": [], "matters": []}


def test_duplicate_matter_is_rejected():
    with pytest.raises(ValueError, match="duplicate matter"):
        build_sunlight_timeline(awards=[_award(), _award()])


@pytest.mark.parametrize(
    "change, message",
    [
        ({"source": "agency_site"}, "rule.source"),
        ({"document_id": " "}, "rule.document_id"),
        ({"title": None}, "rule.title"),
        ({"docket_ids": "COE-2026-0007"}, "rule.docket_ids"),
        ({"publication_date": "June 1"}, "rule.publication_date"),
        ({"comment_close_utc": "2026-08-01T03:59:59"}, "UTC offset"),
        ({"comment_close_utc": "soon"}, "rule.comment_close_utc"),
    ],
)
def test_invalid_rule_records_are_rejected(change, message):
    rule = {**_fr_rule(), **change}
    with pytest.raises(ValueError, match=message):
        rule_to_matter(rule)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"award_id": ""}, "award.award_id"),
        ({"internal_id": None}, "award.internal_id"),
        ({"start_date": "2027-01-01", "end_date": "2026-01-01"}, "must not precede"),
        ({"end_date": "2026-02-30"}, "award.end_date"),
    ],
)
def test_invalid_award_records_are_rejected(change, message):
    award = {**_award(), **change}
    with pytest.raises(ValueError, match=message):
        award_to_matter(award)


@pytest.mark.parametrize("record", [None, "rule", ["not", "a", "mapping"]])
def test_non_mapping_records_are_rejected(record):
    with pytest.raises(ValueError, match="must be an object"):
        rule_to_matter(record)
    with pytest.raises(ValueError, match="must be an object"):
        award_to_matter(record)


def test_follow_subscription_shape():
    matter = rule_to_matter(_fr_rule())
    assert build_follow_subscription(matter, "sub-1", deadline_window_hours=24) == {
        "subscription_id": "sub-1",
        "matter_id": "ruleclock:federal_register:2026-01234",
        "jurisdiction_ids": [RULECLOCK_JURISDICTION_ID],
        "tiers": ["federal"],
        "keywords": ["COE-2026-0007"],
        "deadline_window_hours": 24,
    }


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"subscription_id": " "}, "subscription_id"),
        ({"deadline_window_hours": -1}, "deadline_window_hours"),
        ({"deadline_window_hours": True}, "deadline_window_hours"),
        ({"deadline_window_hours": float("nan")}, "deadline_window_hours"),
    ],
)
def test_follow_subscription_rejects_bad_arguments(kwargs, message):
    arguments = {"subscription_id": "sub-1", **kwargs}
    with pytest.raises(ValueError, match=message):
        build_follow_subscription(award_to_matter(_award()), **arguments)


def test_follow_subscription_rejects_matter_without_topics():
    matter = {**award_to_matter(_award()), "topics": []}
    with pytest.raises(ValueError, match="matter.topics"):
        build_follow_subscription(matter, "sub-1")
    with pytest.raises(ValueError, match="matter: must be an object"):
        build_follow_subscription(None, "sub-1")


def test_follow_subscription_matches_only_its_docket_deadline():
    timeline = build_sunlight_timeline(rules=[_fr_rule(), _regs_rule()], awards=[_award()])
    matters = {matter["matter_id"]: matter for matter in timeline["matters"]}
    follow = build_follow_subscription(
        matters["ruleclock:federal_register:2026-01234"], "follow-dredging"
    )
    deadlines = [
        {**entry, "deadline_id": entry["entry_id"]}
        for entry in timeline["calendar"]
        if entry["due_at"] is not None
    ]
    result = match_subscriptions([], deadlines, [follow], now_utc="2026-07-30T12:00:00Z")
    assert [alert["source_id"] for alert in result["deliver"]] == [
        "ruleclock:federal_register:2026-01234:comment_deadline"
    ]
    assert result["deliver"][0]["jurisdiction_id"] == RULECLOCK_JURISDICTION_ID
    assert result["deferred"] == []
