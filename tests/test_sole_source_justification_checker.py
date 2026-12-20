from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.sole_source_justification_checker import (
    RECOGNIZED_BASES,
    JustificationFinding,
    checkSoleSourceJustifications,
)


def _award(**overrides):
    award = {
        "id": "SS-1",
        "vendor": "Acme Pumps",
        "award_date": "2024-03-15",
        "justification": "Only vendor certified to service the existing pump station.",
        "basis": "single_manufacturer",
        "market_research": "Surveyed three distributors; none authorized.",
        "requested_by": "J. Doe",
        "approved_by": "Procurement Director",
        "approval_date": "2024-03-01",
    }
    award.update(overrides)
    return award


def _codes(findings):
    return [finding.code for finding in findings]


def test_complete_award_has_no_findings():
    assert checkSoleSourceJustifications([_award()]) == []


def test_empty_input_returns_no_findings():
    assert checkSoleSourceJustifications([]) == []


def test_accepts_generator_and_date_objects():
    awards = (
        a
        for a in [
            _award(award_date=date(2024, 3, 15), approval_date=datetime(2024, 3, 15, 9, 30)),
        ]
    )
    assert checkSoleSourceJustifications(awards) == []


@pytest.mark.parametrize("basis", sorted(RECOGNIZED_BASES))
def test_every_recognized_basis_passes(basis):
    assert checkSoleSourceJustifications([_award(basis=basis)]) == []


@pytest.mark.parametrize("basis", ["Single Manufacturer", "single-manufacturer", "  FOLLOW ON "])
def test_basis_is_normalized(basis):
    assert checkSoleSourceJustifications([_award(basis=basis)]) == []


def test_missing_justification_reported_for_absent_none_and_blank():
    for value in (None, "", "   \n"):
        findings = checkSoleSourceJustifications([_award(justification=value)])
        assert _codes(findings) == ["MISSING_JUSTIFICATION"]
    award = _award()
    del award["justification"]
    assert _codes(checkSoleSourceJustifications([award])) == ["MISSING_JUSTIFICATION"]


def test_missing_basis():
    assert _codes(checkSoleSourceJustifications([_award(basis=None)])) == ["MISSING_BASIS"]


def test_unrecognized_basis():
    findings = checkSoleSourceJustifications([_award(basis="convenience")])
    assert findings == [
        JustificationFinding(
            award_id="SS-1",
            vendor="Acme Pumps",
            code="UNRECOGNIZED_BASIS",
            message="basis 'convenience' is not recognized",
        )
    ]


def test_missing_market_research():
    findings = checkSoleSourceJustifications([_award(market_research=" ")])
    assert _codes(findings) == ["MISSING_MARKET_RESEARCH"]


def test_emergency_basis_waives_market_research():
    award = _award(basis="Emergency", market_research=None)
    assert checkSoleSourceJustifications([award]) == []


def test_missing_approval_skips_approval_date_rules():
    award = _award(approved_by=None, approval_date=None)
    assert _codes(checkSoleSourceJustifications([award])) == ["MISSING_APPROVAL"]


def test_missing_approval_date():
    award = _award(approval_date=None)
    assert _codes(checkSoleSourceJustifications([award])) == ["MISSING_APPROVAL_DATE"]


def test_self_approval_is_case_and_whitespace_insensitive():
    award = _award(requested_by="J.  Doe", approved_by=" j. doe ")
    findings = checkSoleSourceJustifications([award])
    assert _codes(findings) == ["SELF_APPROVED"]
    assert findings[0].message == "approved by the requester 'j. doe'"


def test_no_requester_does_not_flag_self_approval():
    assert checkSoleSourceJustifications([_award(requested_by=None)]) == []


def test_approval_on_award_date_is_allowed():
    award = _award(approval_date="2024-03-15")
    assert checkSoleSourceJustifications([award]) == []


def test_approval_after_award():
    award = _award(approval_date="2024-03-20")
    findings = checkSoleSourceJustifications([award])
    assert _codes(findings) == ["APPROVAL_AFTER_AWARD"]
    assert findings[0].message == "approved 2024-03-20, 5 day(s) after award"


def test_bare_record_reports_every_missing_element_sorted():
    award = {"id": 7, "vendor": "  Beta   Corp ", "award_date": "2024-01-01"}
    findings = checkSoleSourceJustifications([award])
    assert _codes(findings) == [
        "MISSING_APPROVAL",
        "MISSING_BASIS",
        "MISSING_JUSTIFICATION",
        "MISSING_MARKET_RESEARCH",
    ]
    assert {(f.award_id, f.vendor) for f in findings} == {("7", "Beta Corp")}


def test_findings_sorted_by_award_id_and_independent_of_input_order():
    awards = [
        _award(id="SS-3", basis=None),
        _award(id="SS-1"),
        _award(id="SS-2", justification=None, approval_date="2024-04-01"),
    ]
    expected = [
        ("SS-2", "APPROVAL_AFTER_AWARD"),
        ("SS-2", "MISSING_JUSTIFICATION"),
        ("SS-3", "MISSING_BASIS"),
    ]
    forward = checkSoleSourceJustifications(awards)
    assert [(f.award_id, f.code) for f in forward] == expected
    assert checkSoleSourceJustifications(list(reversed(awards))) == forward


def test_input_is_not_mutated():
    award = _award(basis=None)
    snapshot = dict(award)
    checkSoleSourceJustifications([award])
    assert award == snapshot


def test_finding_is_frozen():
    finding = checkSoleSourceJustifications([_award(basis=None)])[0]
    with pytest.raises(AttributeError):
        finding.code = "OTHER"


@pytest.mark.parametrize("awards", [None, "SS-1", {"id": "SS-1"}, 5])
def test_rejects_non_iterable_awards(awards):
    with pytest.raises(TypeError):
        checkSoleSourceJustifications(awards)


def test_rejects_non_mapping_award():
    with pytest.raises(TypeError, match=r"awards\[0\] must be a mapping"):
        checkSoleSourceJustifications([["SS-1"]])


@pytest.mark.parametrize("award_id", [None, True, 1.5])
def test_rejects_bad_id_type(award_id):
    with pytest.raises(TypeError, match="id must be a string or int"):
        checkSoleSourceJustifications([_award(id=award_id)])


def test_rejects_blank_id():
    with pytest.raises(ValueError, match="id must not be empty"):
        checkSoleSourceJustifications([_award(id="  ")])


def test_rejects_duplicate_ids():
    with pytest.raises(ValueError, match="duplicate award id: 'SS-1'"):
        checkSoleSourceJustifications([_award(), _award(id=" SS-1 ")])


def test_rejects_blank_vendor():
    with pytest.raises(ValueError, match="vendor must be a non-empty string"):
        checkSoleSourceJustifications([_award(vendor=" ")])


def test_rejects_missing_award_date():
    with pytest.raises(ValueError, match="must include 'award_date'"):
        checkSoleSourceJustifications([_award(award_date=None)])


def test_rejects_unparsable_dates():
    with pytest.raises(ValueError, match="award_date must be an ISO date"):
        checkSoleSourceJustifications([_award(award_date="03/15/2024")])
    with pytest.raises(TypeError, match="approval_date must be a date or ISO string"):
        checkSoleSourceJustifications([_award(approval_date=20240301)])


def test_rejects_non_string_text_field():
    with pytest.raises(TypeError, match=r"awards\[0\]\.basis must be a string"):
        checkSoleSourceJustifications([_award(basis=["emergency"])])
