"""Deterministic tests for the municipal bond disclosure checker."""
from __future__ import annotations

import copy
import dataclasses
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.municipal_bond_disclosure_checker import (
    DEADLINE_DAYS,
    EVENT_TYPES,
    FINDING_CODES,
    FINDING_INVALID_FIELD,
    FINDING_MISSING_FIELD,
    FINDING_OVERDUE_FILING,
    OVERDUE_SEVERITY,
    SEVERITIES,
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    DisclosureFinding,
    MunicipalBondDisclosure,
    checkMunicipalBondDisclosure,
    deadline_for,
)

CUSIP = "037833100"
CIK = "0000320193"
URL = "https://emma.msrb.org/issue/123/filing.pdf"


def _record(**overrides):
    record = {
        "bond_id": "NY-SUFFOLK-2026A",
        "issuer": "Suffolk County, NY",
        "cik": CIK,
        "cusip": CUSIP,
        "event_type": "annual_financial",
        "event_date": "2026-01-01",
    }
    record.update(overrides)
    return record


def _filed(**overrides):
    record = _record(filed_at="2026-02-01", filing_url=URL)
    record.update(overrides)
    return record


def _one(findings, code, field):
    matches = [f for f in findings if f.code == code and f.field == field]
    assert len(matches) == 1, findings
    return matches[0]


def _by_field(findings):
    return {(f.code, f.field) for f in findings}


# ---------------------------------------------------------------------------
# Module constants and dataclasses
# ---------------------------------------------------------------------------


def test_event_type_constants_cover_all_deadlines():
    assert set(EVENT_TYPES) == set(DEADLINE_DAYS) == set(OVERDUE_SEVERITY)
    assert all(isinstance(v, int) and v > 0 for v in DEADLINE_DAYS.values())
    assert set(OVERDUE_SEVERITY.values()) <= set(SEVERITIES)
    assert SEVERITIES == ("error", "warning")
    assert FINDING_CODES == ("missing_field", "invalid_field", "overdue_filing")
    assert FINDING_MISSING_FIELD == "missing_field"
    assert FINDING_INVALID_FIELD == "invalid_field"
    assert FINDING_OVERDUE_FILING == "overdue_filing"
    assert SEVERITY_ERROR == "error"
    assert SEVERITY_WARNING == "warning"


def test_disclosure_finding_is_frozen_and_hashable():
    finding = DisclosureFinding("invalid_field", "error", "issuer", "issuer is required")
    assert finding.bond_id is None
    assert finding.event_type is None
    assert finding.due_date is None
    assert hash(finding) == hash(copy.copy(finding))
    with pytest.raises(dataclasses.FrozenInstanceError):
        finding.code = "missing_field"  # type: ignore[misc]


def test_disclosure_finding_positional_and_dataclass_fields():
    finding = DisclosureFinding(
        "overdue_filing", "error", "filed_at", "late", "B-1", "audit", "2026-04-01"
    )
    assert dataclasses.asdict(finding) == {
        "code": "overdue_filing",
        "severity": "error",
        "field": "filed_at",
        "message": "late",
        "bond_id": "B-1",
        "event_type": "audit",
        "due_date": "2026-04-01",
    }


def test_disclosure_dataclass_normalizes_fields():
    record = MunicipalBondDisclosure(
        "  NY-1  ",
        "Town of \n  Bluffton ",
        "0000012345",
        "037833100",
        "audit",
        "2026-03-01",
        "2026-03-10",
        " " + URL + " ",
    )
    assert record.bond_id == "NY-1"
    assert record.issuer == "Town of Bluffton"
    assert record.cik == "12345"
    assert record.event_date == date(2026, 3, 1)
    assert record.filed_at == date(2026, 3, 10)
    assert record.filing_url == URL
    assert record.deadline == date(2026, 5, 30)
    assert record.is_filed() is True


def test_disclosure_dataclass_lowercase_cusip_is_uppercased():
    record = MunicipalBondDisclosure("B", "I", "7", "17275r102", "audit", "2026-03-01")
    assert record.cusip == "17275R102"


def test_disclosure_dataclass_accepts_date_objects_and_datetime_midnight():
    record = MunicipalBondDisclosure(
        "B",
        "I",
        123,
        CUSIP,
        "material_event",
        date(2026, 3, 1),
        datetime(2026, 3, 2),
        URL,
    )
    assert record.cik == "123"
    assert record.event_date == date(2026, 3, 1)
    assert record.filed_at == date(2026, 3, 2)
    assert record.is_filed() is True


def test_disclosure_dataclass_rejects_datetime_with_time():
    with pytest.raises(ValueError, match="time component"):
        MunicipalBondDisclosure(
            "B", "I", "1", CUSIP, "audit", datetime(2026, 3, 1, 12, 0)
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"bond_id": "   "},
        {"issuer": ""},
        {"issuer": None},
        {"cik": "abc"},
        {"cik": "00000000000"},
        {"cusip": "12345"},
        {"cusip": "12345678A"},
        {"cusip": "037833101"},
        {"event_type": "other"},
        {"event_date": "2026-02-30"},
        {"event_date": "01/02/2026"},
        {"event_type": "default_notice", "filed_at": "2025-12-31"},
        {"filed_at": "2026-02-01"},
        {"filed_at": "2026-02-01", "filing_url": "ftp://example.gov/a.pdf"},
        {"filed_at": "2026-02-01", "filing_url": "https://example.gov/a.pdf#page=2"},
        {"filed_at": "2026-02-01", "filing_url": "https://user:pw@example.gov/a.pdf"},
    ],
)
def test_disclosure_dataclass_rejects_bad_values(overrides):
    fields = _record(**overrides)
    with pytest.raises(ValueError):
        MunicipalBondDisclosure(**fields)


def test_deadline_for_arithmetic_and_day_after_start():
    assert deadline_for("default_notice", "2026-03-01") == date(2026, 3, 2)
    assert deadline_for("material_event", date(2026, 3, 1)) == date(2026, 3, 11)
    assert deadline_for("annual_financial", "2026-01-01") == date(2026, 12, 2)
    # 2024 is a leap year: an event on 2024-02-28 has 335 days until 2025-01-28.
    assert deadline_for("annual_financial", "2024-02-28") == date(2025, 1, 28)
    assert deadline_for("annual_financial", "2023-02-28") == date(2024, 1, 29)


def test_deadline_for_rejects_unknown_type_and_bad_date():
    with pytest.raises(ValueError, match="event_type"):
        deadline_for("nope", "2026-01-01")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        deadline_for("audit", "2026-1-1")


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


def test_clean_record_has_no_findings():
    assert checkMunicipalBondDisclosure([_record()], "2026-12-02") == []
    assert checkMunicipalBondDisclosure([_filed()], "2026-12-03") == []


def test_empty_and_missing_inputs():
    assert checkMunicipalBondDisclosure([], "2026-12-02") == []
    with pytest.raises(TypeError):
        checkMunicipalBondDisclosure(_record(), "2026-12-02")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        checkMunicipalBondDisclosure("not-a-list", "2026-12-02")  # type: ignore[arg-type]


def test_as_of_accepts_date_and_datetime_midnight():
    record = _record(event_type="default_notice", event_date="2026-03-01")
    assert checkMunicipalBondDisclosure([record], date(2026, 3, 2)) == []
    assert checkMunicipalBondDisclosure([record], datetime(2026, 3, 2)) == []


@pytest.mark.parametrize(
    "bad_as_of",
    [
        "2026-3-2",
        "not-a-date",
        "2026-02-30",
        "",
        None,
        20260302,
        datetime(2026, 3, 1, 9, 0),
    ],
)
def test_as_of_rejects_datetime_and_bad_strings(bad_as_of):
    with pytest.raises(ValueError):
        checkMunicipalBondDisclosure([], bad_as_of)


def test_dataclass_instances_are_accepted():
    instance = MunicipalBondDisclosure(
        "B-1", "Town of X", "123", CUSIP, "rating_change", "2026-03-01"
    )
    findings = checkMunicipalBondDisclosure([instance], "2026-03-20")
    assert _by_field(findings) == {("overdue_filing", "filed_at")}
    assert findings[0].bond_id == "B-1"


def test_records_are_not_mutated():
    records = [_record(), _filed(bond_id="B-2")]
    snapshot = copy.deepcopy(records)
    checkMunicipalBondDisclosure(records, "2026-12-31")
    assert records == snapshot


# ---------------------------------------------------------------------------
# Deadline boundary behaviour
# ---------------------------------------------------------------------------


def test_unfiled_record_not_overdue_on_due_date_but_overdue_day_after():
    record = _record(event_type="default_notice", event_date="2026-03-01")
    assert checkMunicipalBondDisclosure([record], "2026-03-02") == []
    findings = checkMunicipalBondDisclosure([record], "2026-03-03")
    finding = findings[0]
    assert finding.code == FINDING_OVERDUE_FILING
    assert finding.field == "filed_at"
    assert finding.severity == SEVERITY_ERROR
    assert finding.event_type == "default_notice"
    assert finding.due_date == "2026-03-02"
    assert finding.bond_id == "NY-SUFFOLK-2026A"
    assert "2026-03-02" in finding.message
    assert "2026-03-03" in finding.message
    assert "has not been filed" in finding.message


def test_filed_on_due_date_is_on_time_and_filed_late_is_overdue():
    on_time = _filed(event_type="default_notice", event_date="2026-03-01", filed_at="2026-03-02")
    assert checkMunicipalBondDisclosure([on_time], "2026-04-01") == []
    late = _filed(event_type="default_notice", event_date="2026-03-01", filed_at="2026-03-03")
    findings = checkMunicipalBondDisclosure([late], "2026-04-01")
    assert _by_field(findings) == {("overdue_filing", "filed_at")}
    assert "was filed on 2026-03-03" in findings[0].message
    assert findings[0].due_date == "2026-03-02"


def test_filed_after_due_but_before_as_of_is_overdue():
    late = _filed(event_type="material_event", event_date="2026-03-01", filed_at="2026-03-20")
    findings = checkMunicipalBondDisclosure([late], "2026-03-25")
    assert _by_field(findings) == {("overdue_filing", "filed_at")}
    assert findings[0].severity == SEVERITY_ERROR


def test_filed_after_as_of_but_within_deadline_is_not_overdue():
    record = _filed(event_type="default_notice", event_date="2026-03-01", filed_at="2026-03-02")
    assert checkMunicipalBondDisclosure([record], "2026-03-01") == []


@pytest.mark.parametrize(
    "event_type, expected_severity",
    [
        ("annual_financial", SEVERITY_ERROR),
        ("quarterly_report", SEVERITY_WARNING),
        ("budget", SEVERITY_WARNING),
        ("audit", SEVERITY_WARNING),
        ("material_event", SEVERITY_ERROR),
        ("rating_change", SEVERITY_ERROR),
        ("default_notice", SEVERITY_ERROR),
    ],
)
def test_each_event_type_deadline_and_severity(event_type, expected_severity):
    record = _record(event_type=event_type, event_date="2026-01-01")
    due = deadline_for(event_type, "2026-01-01")
    before = date.fromordinal(due.toordinal() - 1)
    assert checkMunicipalBondDisclosure([record], due) == []
    findings = checkMunicipalBondDisclosure([record], date.fromordinal(due.toordinal() + 1))
    assert len(findings) == 1
    finding = findings[0]
    assert finding.code == FINDING_OVERDUE_FILING
    assert finding.severity == expected_severity
    assert finding.event_type == event_type
    assert finding.due_date == due.isoformat()
    assert checkMunicipalBondDisclosure([record], before) == []


def test_leap_day_event_date():
    record = _record(event_type="quarterly_report", event_date="2024-02-29")
    assert checkMunicipalBondDisclosure([record], "2024-04-14") == []
    findings = checkMunicipalBondDisclosure([record], "2024-04-15")
    assert findings[0].due_date == "2024-04-14"


def test_overdue_and_missing_fields_are_both_reported():
    record = _record(event_type="default_notice", event_date="2026-03-01", cik="")
    findings = checkMunicipalBondDisclosure([record], "2026-03-10")
    assert _by_field(findings) == {
        ("missing_field", "cik"),
        ("overdue_filing", "filed_at"),
    }


def test_filed_at_before_event_date_reported_once_without_deadline_cascade():
    record = _filed(event_type="material_event", event_date="2026-03-10", filed_at="2026-03-01")
    findings = checkMunicipalBondDisclosure([record], "2026-12-31")
    assert _by_field(findings) == {("invalid_field", "filed_at")}


# ---------------------------------------------------------------------------
# Required-field and identifier validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["bond_id", "issuer", "cik", "cusip", "event_type", "event_date"])
def test_missing_required_field(field):
    record = _record()
    del record[field]
    findings = checkMunicipalBondDisclosure([record], "2026-03-01")
    assert _by_field(findings) == {("missing_field", field)}
    assert findings[0].severity == SEVERITY_ERROR
    assert field in findings[0].message
    if field != "bond_id":
        assert findings[0].bond_id == "NY-SUFFOLK-2026A"
    assert findings[0].event_type is None
    assert findings[0].due_date is None


def test_every_required_field_unusable_in_one_record():
    findings = checkMunicipalBondDisclosure(
        [{"bond_id": "   ", "issuer": " ", "cik": "", "cusip": " ", "event_type": "", "event_date": "  "}],
        "2026-03-01",
    )
    assert _by_field(findings) == {
        ("missing_field", "bond_id"),
        ("missing_field", "issuer"),
        ("missing_field", "cik"),
        ("missing_field", "cusip"),
        ("missing_field", "event_type"),
        ("missing_field", "event_date"),
    }
    assert all(f.bond_id is None for f in findings)


def test_bad_field_types_are_invalid_not_fatal():
    findings = checkMunicipalBondDisclosure(
        [_record(issuer=42, cik=True, cusip=12345678, event_type=["audit"], event_date=20260101)],
        "2026-03-01",
    )
    assert _by_field(findings) == {
        ("invalid_field", "issuer"),
        ("invalid_field", "cik"),
        ("invalid_field", "cusip"),
        ("invalid_field", "event_type"),
        ("invalid_field", "event_date"),
    }


@pytest.mark.parametrize(
    "raw, normalized",
    [
        ("0000320193", "320193"),
        (320193, "320193"),
        (" 0000320193 ", "320193"),
        ("0", "0"),
        (10**10 - 1, "9999999999"),
    ],
)
def test_cik_normalization_accepts(raw, normalized):
    record = _filed(cik=raw)
    assert checkMunicipalBondDisclosure([record], "2026-03-01") == []
    assert MunicipalBondDisclosure(**record).cik == normalized


@pytest.mark.parametrize(
    "raw, expected_code",
    [
        ("", "missing_field"),
        ("   ", "missing_field"),
        (None, "missing_field"),
        ("12a4", "invalid_field"),
        ("12345 678", "invalid_field"),
        ("12345678901", "invalid_field"),
        ("١٢٣", "invalid_field"),
        (-1, "invalid_field"),
        (1.5, "invalid_field"),
        (True, "invalid_field"),
    ],
)
def test_cik_rejections(raw, expected_code):
    findings = checkMunicipalBondDisclosure([_record(cik=raw)], "2026-03-01")
    assert _by_field(findings) == {(expected_code, "cik")}


@pytest.mark.parametrize("raw", ["037833100", "594918104", "023135106", "17275R102", "46625H100", "91282CHP9"])
def test_cusip_accepts_valid_nine_character_identifiers(raw):
    record = _record(cusip=raw)
    assert checkMunicipalBondDisclosure([record], "2026-03-01") == []


def test_cusip_accepts_eight_and_six_character_prefixes():
    record = _filed(cusip="03783310")
    assert checkMunicipalBondDisclosure([record], "2026-03-01") == []
    assert checkMunicipalBondDisclosure([_filed(cusip="037833")], "2026-03-01") == []


@pytest.mark.parametrize(
    "raw, expected_code",
    [
        ("", "missing_field"),
        ("  ", "missing_field"),
        (None, "missing_field"),
        ("12345", "invalid_field"),
        ("1234567890", "invalid_field"),
        ("037833101", "invalid_field"),
        ("12345678A", "invalid_field"),
        ("B37833100", "invalid_field"),
        ("037 83100", "invalid_field"),
        (12345678, "invalid_field"),
    ],
)
def test_cusip_rejections(raw, expected_code):
    findings = checkMunicipalBondDisclosure([_record(cusip=raw)], "2026-03-01")
    assert _by_field(findings) == {(expected_code, "cusip")}


def test_unknown_event_type_is_reported():
    findings = checkMunicipalBondDisclosure([_record(event_type="Annual Financial")], "2026-03-01")
    assert _by_field(findings) == {("invalid_field", "event_type")}
    assert "annual_financial" in findings[0].message


def test_blank_string_filed_at_treated_as_unfiled():
    record = _record(event_type="default_notice", event_date="2026-03-01", filed_at="  ")
    assert checkMunicipalBondDisclosure([record], "2026-03-10")[0].code == FINDING_OVERDUE_FILING


@pytest.mark.parametrize("filed_at", ["2026-02-30", "01/02/2026", "2026-02-01T10:00:00", 20260201])
def test_bad_filed_at_is_reported_once(filed_at):
    findings = checkMunicipalBondDisclosure([_filed(filed_at=filed_at)], "2026-03-01")
    assert _by_field(findings) == {("invalid_field", "filed_at")}


def test_filed_without_url_reports_missing_url():
    findings = checkMunicipalBondDisclosure([_filed(filing_url=None)], "2026-03-01")
    assert _by_field(findings) == {("invalid_field", "filing_url")}
    assert "required" in findings[0].message


@pytest.mark.parametrize(
    "url",
    [
        " ",
        "ftp://example.gov/a.pdf",
        "https://example.gov/a.pdf#page=2",
        "https://user:pw@example.gov/a.pdf",
        "https://example.gov/a b.pdf",
        "/relative/path.pdf",
        123,
    ],
)
def test_bad_filing_url_is_reported(url):
    findings = checkMunicipalBondDisclosure([_filed(filing_url=url)], "2026-03-01")
    assert _by_field(findings) == {("invalid_field", "filing_url")}


def test_unfiled_record_may_omit_url_or_carry_valid_url():
    assert checkMunicipalBondDisclosure([_record()], "2026-03-01") == []
    assert checkMunicipalBondDisclosure([_record(filing_url=URL)], "2026-03-01") == []


def test_whitespace_in_bond_id_is_normalized_for_duplicate_detection():
    first = _record(bond_id="  NY-1 ")
    second = _record(bond_id="NY-1")
    findings = checkMunicipalBondDisclosure([first, second], "2026-03-01")
    assert _by_field(findings) == {("invalid_field", "bond_id")}
    assert findings[0].bond_id is None


def test_duplicate_bond_ids_finding_counts_occurrences():
    records = [_record(), _record(), _record()]
    findings = checkMunicipalBondDisclosure(records, "2026-12-31")
    duplicates = [f for f in findings if f.code == FINDING_INVALID_FIELD and f.field == "bond_id"]
    assert len(duplicates) == 1
    assert "3 times" in duplicates[0].message
    assert duplicates[0].bond_id is None


def test_multiple_records_sorted_deterministically():
    records = [
        _record(bond_id="B-2", event_type="default_notice", event_date="2026-03-01"),
        _record(bond_id="A-1", event_type="quarterly_report", event_date="2026-03-01", issuer=""),
        _record(bond_id="B-2", event_type="default_notice", event_date="2026-03-01"),
    ]
    findings = checkMunicipalBondDisclosure(records, "2026-06-01")
    assert [(f.bond_id, f.code, f.field) for f in findings] == [
        (None, "invalid_field", "bond_id"),
        ("A-1", "missing_field", "issuer"),
        ("A-1", "overdue_filing", "filed_at"),
        ("B-2", "overdue_filing", "filed_at"),
        ("B-2", "overdue_filing", "filed_at"),
    ]
    assert findings[1].severity == SEVERITY_ERROR
    assert findings[2].severity == SEVERITY_WARNING


def test_output_is_deterministic_regardless_of_input_order():
    records = [
        _record(bond_id="C-3", event_type="budget", event_date="2026-01-01"),
        _record(bond_id="A-1", cusip="bad"),
        _record(bond_id="B-2", issuer=""),
    ]
    forward = checkMunicipalBondDisclosure(records, "2026-09-01")
    backward = checkMunicipalBondDisclosure(list(reversed(records)), "2026-09-01")
    assert forward == backward


def test_findings_are_sorted_by_bond_id_then_code_then_field():
    findings = checkMunicipalBondDisclosure(
        [_record(bond_id="Z-9", issuer=""), _record(bond_id="M-5", issuer="")], "2026-03-01"
    )
    assert [(f.bond_id, f.field) for f in findings] == [
        ("M-5", "issuer"),
        ("Z-9", "issuer"),
    ]
    nameless = _record(issuer="")
    nameless.pop("bond_id")
    unnamed = checkMunicipalBondDisclosure([nameless], "2026-03-01")
    assert [(f.code, f.field) for f in unnamed] == [
        ("missing_field", "bond_id"),
        ("missing_field", "issuer"),
    ]
    assert {f.bond_id for f in unnamed} == {None}
