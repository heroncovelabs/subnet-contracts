import dataclasses

import pytest

from subnet_contracts.sunlight.accessibility_audit import (
    ADVANCE_NOTICE_TARGET_HOURS,
    DIMENSIONS,
    METHODOLOGY_VERSION,
    AccessibilityAudit,
    Citation,
    ComparisonEntry,
    compare_jurisdictions,
    score_record_accessibility,
)


def _record(record_id="r1", **overrides):
    base = {
        "record_id": record_id,
        "evidence_url": f"https://records.example.gov/{record_id}",
        "observed_at": "2026-03-01T00:00:00Z",
        "format": "csv",
        "notice_published_at": "2026-03-01T00:00:00Z",
        "event_at": "2026-03-05T00:00:00Z",
        "url_checks": [200, 200, 200],
        "archive_status": "permanent",
        "attachments_referenced": 2,
        "attachments_available": 2,
    }
    base.update(overrides)
    return base


def _weak_record(record_id="r2"):
    return _record(
        record_id,
        format="scanned_pdf",
        notice_published_at="2026-03-06T00:00:00Z",
        url_checks=[404, 500],
        archive_status="none",
        attachments_available=0,
    )


def test_fully_accessible_record_scores_100_on_every_dimension():
    audit = score_record_accessibility("us-ca-sf", [_record()])

    assert isinstance(audit, AccessibilityAudit)
    assert audit.jurisdiction_id == "us-ca-sf"
    assert audit.methodology_version == METHODOLOGY_VERSION
    assert [d.name for d in audit.dimensions] == list(DIMENSIONS)
    assert all(d.score == 100.0 and d.status == "measured" for d in audit.dimensions)
    assert audit.overall_score == 100.0
    assert (audit.records_considered, audit.records_excluded) == (1, 0)


def test_inaccessible_record_scores_zero():
    audit = score_record_accessibility("us-ca-sf", [_weak_record()])

    assert all(d.score == 0.0 for d in audit.dimensions)
    assert audit.overall_score == 0.0


def test_dimension_scores_average_records():
    audit = score_record_accessibility("j", [_record("a"), _weak_record("b")])

    assert all(d.score == 50.0 and d.records_measured == 2 for d in audit.dimensions)
    assert audit.overall_score == 50.0


def test_partial_credit_per_dimension():
    record = _record(
        format="pdf",
        notice_published_at="2026-03-04T00:00:00Z",
        event_at="2026-03-05T12:00:00Z",
        url_checks=[200, 301, 200, 404],
        archive_status="time_limited",
        attachments_referenced=3,
        attachments_available=1,
    )
    audit = score_record_accessibility("j", [record])

    assert audit.dimension("machine_readability").score == 50.0
    assert audit.dimension("advance_notice_lead_time").score == 50.0
    assert audit.dimension("url_stability").score == 50.0
    assert audit.dimension("archive_permanence").score == 50.0
    assert audit.dimension("attachment_completeness").score == 33.33
    assert audit.overall_score == 46.67


def test_lead_time_is_capped_at_target_and_floored_at_zero():
    early = _record("early", notice_published_at="2026-01-01T00:00:00Z")
    on_target = _record(
        "target",
        notice_published_at="2026-03-02T00:00:00Z",
        event_at="2026-03-05T00:00:00Z",
    )
    late = _record("late", notice_published_at="2026-03-10T00:00:00Z")
    assert ADVANCE_NOTICE_TARGET_HOURS == 72

    for record, expected in ((early, 100.0), (on_target, 100.0), (late, 0.0)):
        audit = score_record_accessibility("j", [record])
        assert audit.dimension("advance_notice_lead_time").score == expected


def test_citations_reference_each_measured_record():
    audit = score_record_accessibility("j", [_weak_record("b"), _record("a")])
    citations = audit.dimension("url_stability").citations

    assert citations == (
        Citation("a", "https://records.example.gov/a", "2026-03-01T00:00:00+00:00", "2xx_checks=3/3"),
        Citation("b", "https://records.example.gov/b", "2026-03-01T00:00:00+00:00", "2xx_checks=0/2"),
    )
    assert audit.dimension("machine_readability").citations[1].detail == "format=scanned_pdf"
    assert audit.dimension("advance_notice_lead_time").citations[0].detail == "lead_hours=96"
    assert audit.dimension("archive_permanence").citations[0].detail == "archive_status=permanent"
    assert audit.dimension("attachment_completeness").citations[1].detail == (
        "attachments_available=0/2"
    )


def test_evidence_url_is_sanitized():
    record = _record(evidence_url="HTTPS://user:pw@records.example.gov:8443/r?token=x#frag")
    audit = score_record_accessibility("j", [record])

    assert audit.dimension("archive_permanence").citations[0].evidence_url == (
        "https://records.example.gov:8443/r"
    )


@pytest.mark.parametrize("url", [None, "", "ftp://records.example.gov/r", "not a url", 42])
def test_records_without_valid_evidence_url_are_excluded(url):
    audit = score_record_accessibility("j", [_record("a"), _weak_record("b") | {"evidence_url": url}])

    assert (audit.records_considered, audit.records_excluded) == (1, 1)
    assert audit.overall_score == 100.0


def test_missing_or_malformed_values_are_unknown_not_zero():
    record = {
        "record_id": "r1",
        "evidence_url": "https://records.example.gov/r1",
        "format": "punchcard",
        "notice_published_at": "yesterday",
        "event_at": "2026-03-05T00:00:00Z",
        "url_checks": [200, True],
        "archive_status": "forever",
        "attachments_referenced": 2,
        "attachments_available": 3,
    }
    audit = score_record_accessibility("j", [record])

    for result in audit.dimensions:
        assert (result.score, result.status, result.records_measured) == (None, "unknown", 0)
        assert result.citations == ()
    assert audit.overall_score is None


@pytest.mark.parametrize("checks", [[], "200", [99], [600], None])
def test_malformed_url_checks_are_unknown(checks):
    audit = score_record_accessibility("j", [_record(url_checks=checks)])

    assert audit.dimension("url_stability").status == "unknown"


def test_records_without_attachments_are_not_applicable():
    record = _record(attachments_referenced=0, attachments_available=0)
    audit = score_record_accessibility("j", [record])

    assert audit.dimension("attachment_completeness").status == "unknown"
    assert audit.overall_score == 100.0


def test_overall_score_averages_only_measured_dimensions():
    record = _weak_record("a") | {"format": None, "archive_status": None}
    audit = score_record_accessibility("j", [record, _record("b", format=None, archive_status=None)])

    assert audit.dimension("machine_readability").score is None
    assert audit.overall_score == 50.0


def test_format_matching_is_case_insensitive():
    audit = score_record_accessibility("j", [_record(format=" JSON ")])

    assert audit.dimension("machine_readability").score == 100.0


def test_empty_records_produce_unknown_audit():
    audit = score_record_accessibility("  j  ", [])

    assert audit.jurisdiction_id == "j"
    assert audit.overall_score is None
    assert audit.records_considered == 0


def test_result_is_independent_of_input_order():
    records = [_record("a"), _weak_record("b"), _record("c", format="html")]

    assert score_record_accessibility("j", records) == score_record_accessibility(
        "j", list(reversed(records))
    )


def test_audit_is_immutable():
    audit = score_record_accessibility("j", [_record()])

    with pytest.raises(dataclasses.FrozenInstanceError):
        audit.overall_score = 0.0
    with pytest.raises(KeyError):
        audit.dimension("popularity")


@pytest.mark.parametrize("jurisdiction_id", ["", "   ", None, 7])
def test_invalid_jurisdiction_id_rejected(jurisdiction_id):
    with pytest.raises(ValueError):
        score_record_accessibility(jurisdiction_id, [])


@pytest.mark.parametrize("records", [None, "abc", b"abc", {"record_id": "r1"}])
def test_records_must_be_iterable_of_mappings(records):
    with pytest.raises(TypeError):
        score_record_accessibility("j", records)


def test_non_mapping_record_rejected():
    with pytest.raises(TypeError):
        score_record_accessibility("j", [_record(), ["r2"]])


@pytest.mark.parametrize("record_id", [None, "", "  ", 3])
def test_record_id_required(record_id):
    with pytest.raises(ValueError):
        score_record_accessibility("j", [_record(record_id=record_id)])


def test_duplicate_record_ids_rejected():
    with pytest.raises(ValueError):
        score_record_accessibility("j", [_record("a"), _record(" a ")])


def test_compare_jurisdictions_ranks_by_overall_score():
    entries = compare_jurisdictions({
        "low": [_weak_record("x")],
        "mid": [_record("x"), _weak_record("y")],
        "high": [_record("x")],
    })

    assert all(isinstance(entry, ComparisonEntry) for entry in entries)
    assert [(e.rank, e.jurisdiction_id, e.overall_score) for e in entries] == [
        (1, "high", 100.0),
        (2, "mid", 50.0),
        (3, "low", 0.0),
    ]
    assert entries[1].dimension_scores == tuple((name, 50.0) for name in DIMENSIONS)


def test_compare_jurisdictions_ties_and_unscored():
    entries = compare_jurisdictions({
        "b": [_record("x")],
        "empty": [],
        "a": [_record("y")],
        "c": [_weak_record("z")],
    })

    assert [(e.rank, e.jurisdiction_id) for e in entries] == [
        (1, "a"),
        (1, "b"),
        (3, "c"),
        (0, "empty"),
    ]
    assert entries[-1].overall_score is None


def test_compare_jurisdictions_is_order_independent():
    data = {"a": [_record("x")], "b": [_weak_record("x")], "c": []}
    reordered = dict(reversed(list(data.items())))

    assert compare_jurisdictions(data) == compare_jurisdictions(reordered)


def test_compare_jurisdictions_empty_and_invalid_input():
    assert compare_jurisdictions({}) == ()
    with pytest.raises(TypeError):
        compare_jurisdictions([("a", [])])
    with pytest.raises(ValueError):
        compare_jurisdictions({"a": [], " a": []})
