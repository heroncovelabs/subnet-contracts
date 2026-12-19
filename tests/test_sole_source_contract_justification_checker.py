"""Deterministic tests for the sole-source contract justification checker.

All fixtures are synthetic public-record justifications.  No test depends on
the wall clock, network access, or any third-party package beyond pytest.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import date
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.sole_source_contract_justification_checker import (
    CHECK_STATUS_COMPLETE,
    CHECK_STATUS_INCOMPLETE,
    ELEMENT_COST_ANALYSIS,
    ELEMENT_EMERGENCY_BASIS,
    ELEMENT_NOTICE_POSTED,
    ELEMENT_UNIQUE_VENDOR_CAPACITY,
    REQUIRED_ELEMENTS,
    JustificationElement,
    SoleSourceRecord,
    check_sole_source_justification,
)

NOTICE_URL = "https://clerk.example.gov/notices/2026-041.pdf"
CAPACITY_URL = "https://clerk.example.gov/justifications/2026-041-capacity.pdf"
SIGNED = "2026-06-15"


def _elements(**overrides):
    """A complete, present set of the four statutory elements as mappings."""
    items = {
        ELEMENT_UNIQUE_VENDOR_CAPACITY: {
            "element": ELEMENT_UNIQUE_VENDOR_CAPACITY,
            "present": True,
            "basis": "sole manufacturer of the replacement pump",
            "evidence_ref": CAPACITY_URL,
            "present_date": "2026-06-01",
        },
        ELEMENT_EMERGENCY_BASIS: {
            "element": ELEMENT_EMERGENCY_BASIS,
            "present": True,
            "basis": "water main broke; replacement needed within 24 hours",
            "evidence_ref": "https://clerk.example.gov/justifications/2026-041-emergency.pdf",
        },
        ELEMENT_COST_ANALYSIS: {
            "element": ELEMENT_COST_ANALYSIS,
            "present": True,
            "basis": "price compared with last year's award and catalog list",
        },
        ELEMENT_NOTICE_POSTED: {
            "element": ELEMENT_NOTICE_POSTED,
            "present": True,
            "evidence_ref": NOTICE_URL,
            "present_date": "2026-06-05",
        },
    }
    items.update(overrides)
    return [items[name] for name in REQUIRED_ELEMENTS]


def _record(**overrides):
    fields = {
        "contract_id": "C-2026-041",
        "vendor": "Hudson Valley Pump Works LLC",
        "elements": _elements(),
        "amount": "125,000.00",
        "signed_date": SIGNED,
        "solicitation_id": "SS-2026-041",
        "jurisdiction": "Town of Example",
    }
    fields.update(overrides)
    return fields


def _complete():
    return SoleSourceRecord(**_record())


# --- module constants and exports ----------------------------------------


def test_required_elements_are_locked_in_order():
    assert REQUIRED_ELEMENTS == (
        "unique_vendor_capacity",
        "emergency_basis",
        "cost_analysis",
        "notice_posted",
    )
    assert ELEMENT_UNIQUE_VENDOR_CAPACITY == "unique_vendor_capacity"
    assert ELEMENT_EMERGENCY_BASIS == "emergency_basis"
    assert ELEMENT_COST_ANALYSIS == "cost_analysis"
    assert ELEMENT_NOTICE_POSTED == "notice_posted"
    assert CHECK_STATUS_COMPLETE == "complete"
    assert CHECK_STATUS_INCOMPLETE == "incomplete"


# --- happy path -----------------------------------------------------------


def test_complete_record_is_compliant():
    result = check_sole_source_justification(_complete())
    assert result["contract_id"] == "C-2026-041"
    assert result["vendor"] == "Hudson Valley Pump Works LLC"
    assert result["amount"] == Decimal("125000.00")
    assert result["signed_date"] == SIGNED
    assert result["solicitation_id"] == "SS-2026-041"
    assert result["jurisdiction"] == "Town of Example"
    assert result["status"] == "complete"
    assert result["compliant"] is True
    assert result["missing_elements"] == []
    assert result["required_elements"] == list(REQUIRED_ELEMENTS)
    assert result["summary"] == (
        "Sole-source justification for C-2026-041 from Hudson Valley Pump Works LLC "
        "records all 4 required elements."
    )


def test_complete_record_element_rows():
    rows = check_sole_source_justification(_complete())["elements"]
    assert [row["element"] for row in rows] == list(REQUIRED_ELEMENTS)
    assert all(row["present"] is True for row in rows)
    assert all(row["reasons"] == [] for row in rows)
    by_name = {row["element"]: row for row in rows}
    assert by_name[ELEMENT_UNIQUE_VENDOR_CAPACITY] == {
        "element": "unique_vendor_capacity",
        "present": True,
        "basis": "sole manufacturer of the replacement pump",
        "evidence_ref": CAPACITY_URL,
        "present_date": "2026-06-01",
        "reasons": [],
    }
    assert by_name[ELEMENT_EMERGENCY_BASIS]["evidence_ref"] == (
        "https://clerk.example.gov/justifications/2026-041-emergency.pdf"
    )
    assert by_name[ELEMENT_EMERGENCY_BASIS]["present_date"] is None
    assert by_name[ELEMENT_COST_ANALYSIS]["evidence_ref"] is None
    assert by_name[ELEMENT_NOTICE_POSTED]["evidence_ref"] == NOTICE_URL


def test_mapping_and_record_inputs_give_the_same_result():
    assert check_sole_source_justification(_record()) == check_sole_source_justification(_complete())


def test_result_is_json_compatible():
    result = check_sole_source_justification(_record(amount=None))
    assert result["amount"] is None
    encoded = json.dumps(result, sort_keys=True)
    assert json.loads(encoded) == result


def test_direct_element_instances_accepted():
    elements = [JustificationElement.from_mapping(item) for item in _elements()]
    record = SoleSourceRecord("C-1", "Vendor", elements=elements)
    result = check_sole_source_justification(record)
    assert result["compliant"] is True
    assert result["missing_elements"] == []


def test_element_order_does_not_affect_result():
    forward = _record()
    backward = _record(elements=list(reversed(_elements())))
    assert check_sole_source_justification(forward) == check_sole_source_justification(backward)
    shuffled = _record(elements=[_elements()[2], _elements()[0], _elements()[3], _elements()[1]])
    assert check_sole_source_justification(shuffled) == check_sole_source_justification(forward)


def test_elements_stored_in_required_order():
    record = SoleSourceRecord("C-1", "Vendor", elements=list(reversed(_elements())))
    assert [element.element for element in record.elements] == list(REQUIRED_ELEMENTS)
    assert [row["element"] for row in check_sole_source_justification(record)["elements"]] == list(
        REQUIRED_ELEMENTS
    )


def test_optional_record_fields_may_be_omitted():
    record = SoleSourceRecord("C-1", "Vendor")
    assert record.amount is None
    assert record.signed_date is None
    assert record.solicitation_id is None
    assert record.jurisdiction is None
    assert record.elements == ()
    result = check_sole_source_justification(record)
    assert result["status"] == "incomplete"
    assert result["missing_elements"] == list(REQUIRED_ELEMENTS)


def test_none_elements_means_no_elements_recorded():
    record = SoleSourceRecord("C-1", "Vendor", elements=None)
    assert record.elements == ()
    assert check_sole_source_justification(record)["missing_elements"] == list(REQUIRED_ELEMENTS)


def test_accepted_types_for_record_fields():
    record = SoleSourceRecord(
        contract_id="  C-1  ",
        vendor="  Vendor   Name  ",
        amount=500,
        signed_date="2026-06-15",
        solicitation_id=" S-1 ",
        jurisdiction=" County ",
    )
    assert record.contract_id == "C-1"
    assert record.vendor == "Vendor Name"
    assert record.amount == Decimal("500")
    assert record.signed_date == "2026-06-15"
    assert record.solicitation_id == "S-1"
    assert record.jurisdiction == "County"


@pytest.mark.parametrize(
    "amount, expected",
    [
        ("125000", Decimal("125000")),
        ("$1,250,000.00", Decimal("1250000.00")),
        (0, Decimal("0")),
        (Decimal("99.95"), Decimal("99.95")),
    ],
)
def test_amount_parsing(amount, expected):
    record = SoleSourceRecord("C-1", "Vendor", amount=amount)
    assert record.amount == expected


@pytest.mark.parametrize("amount", [" (5,000.00) ", "(5000)"])
def test_accounting_negative_amount_is_rejected_as_negative(amount):
    with pytest.raises(ValueError, match="amount"):
        SoleSourceRecord("C-1", "Vendor", amount=amount)


# --- missing elements ----------------------------------------------------


def test_missing_elements_reported_in_required_order():
    record = _record(
        elements=[
            _elements()[3],  # notice_posted present
            _elements()[1],  # emergency_basis present
        ]
    )
    result = check_sole_source_justification(record)
    assert result["status"] == "incomplete"
    assert result["compliant"] is False
    assert result["missing_elements"] == [ELEMENT_UNIQUE_VENDOR_CAPACITY, ELEMENT_COST_ANALYSIS]
    rows = {row["element"]: row for row in result["elements"]}
    assert rows[ELEMENT_UNIQUE_VENDOR_CAPACITY]["present"] is False
    assert rows[ELEMENT_UNIQUE_VENDOR_CAPACITY]["reasons"] == ["not recorded"]
    assert rows[ELEMENT_UNIQUE_VENDOR_CAPACITY]["basis"] is None
    assert rows[ELEMENT_COST_ANALYSIS]["reasons"] == ["not recorded"]
    assert rows[ELEMENT_EMERGENCY_BASIS]["present"] is True
    assert rows[ELEMENT_NOTICE_POSTED]["present"] is True
    assert result["summary"] == (
        "Sole-source justification for C-2026-041 from Hudson Valley Pump Works LLC "
        "is missing 2 of 4 required elements: unique_vendor_capacity, cost_analysis."
    )


@pytest.mark.parametrize("name", REQUIRED_ELEMENTS)
def test_each_element_individually_missing(name):
    elements = [item for item in _elements() if item["element"] != name]
    result = check_sole_source_justification(_record(elements=elements))
    assert result["missing_elements"] == [name]
    assert result["status"] == "incomplete"
    assert result["compliant"] is False


def test_empty_elements_reports_all_missing():
    result = check_sole_source_justification(_record(elements=[]))
    assert result["missing_elements"] == list(REQUIRED_ELEMENTS)
    assert result["summary"].startswith(
        "Sole-source justification for C-2026-041 from Hudson Valley Pump Works LLC is missing 4 of 4"
    )


def test_single_missing_summary_uses_singular():
    elements = [item for item in _elements() if item["element"] != ELEMENT_NOTICE_POSTED]
    result = check_sole_source_justification(_record(elements=elements))
    assert result["summary"] == (
        "Sole-source justification for C-2026-041 from Hudson Valley Pump Works LLC "
        "is missing 1 of 4 required elements: notice_posted."
    )


# --- elements that do not count -----------------------------------------


def test_element_marked_not_present_is_missing():
    elements = _elements()
    elements[0] = dict(elements[0], present=False)
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][0]
    assert result["missing_elements"] == [ELEMENT_UNIQUE_VENDOR_CAPACITY]
    assert row["present"] is False
    assert row["reasons"] == ["marked not present"]
    # The recorded text is still restated.
    assert row["basis"] == "sole manufacturer of the replacement pump"
    assert row["evidence_ref"] == CAPACITY_URL


def test_element_present_defaults_to_false():
    element = JustificationElement(element="cost_analysis", basis="compared with catalog list")
    assert element.present is False
    result = check_sole_source_justification(
        _record(elements=[element.to_dict()])
    )
    row = next(r for r in result["elements"] if r["element"] == ELEMENT_COST_ANALYSIS)
    assert row["present"] is False
    assert row["reasons"] == ["marked not present"]


def test_blank_basis_does_not_count_as_present():
    elements = _elements()
    elements[1] = dict(elements[1], basis="   \t\n ")
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][1]
    assert result["missing_elements"] == [ELEMENT_EMERGENCY_BASIS]
    assert row["present"] is False
    assert row["reasons"] == ["emergency_basis basis is required"]
    # A blank value is stored as None on the element while the recorded
    # "present" flag is restated from the input element unchanged.
    record = SoleSourceRecord(**_record(elements=elements))
    assert record.element(ELEMENT_EMERGENCY_BASIS).basis is None
    assert record.element(ELEMENT_EMERGENCY_BASIS).present is True


def test_blank_basis_on_not_present_element_reports_both_reasons():
    elements = _elements()
    elements[1] = dict(elements[1], present=False, basis="  ")
    result = check_sole_source_justification(_record(elements=elements))
    assert result["elements"][1]["reasons"] == [
        "marked not present",
        "emergency_basis basis is required",
    ]


def test_blank_evidence_ref_does_not_count_as_present():
    elements = _elements()
    elements[3] = dict(elements[3], evidence_ref="   ")
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][3]
    assert result["missing_elements"] == [ELEMENT_NOTICE_POSTED]
    assert row["present"] is False
    assert row["reasons"] == ["notice_posted evidence_ref is required"]
    record = SoleSourceRecord(**_record(elements=elements))
    assert record.element(ELEMENT_NOTICE_POSTED).evidence_ref is None


def test_capacity_requires_both_basis_and_evidence():
    elements = _elements()
    elements[0] = {"element": ELEMENT_UNIQUE_VENDOR_CAPACITY, "present": True, "basis": "sole maker"}
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][0]
    assert row["present"] is False
    assert row["reasons"] == ["unique_vendor_capacity evidence_ref is required"]

    elements[0] = {
        "element": ELEMENT_UNIQUE_VENDOR_CAPACITY,
        "present": True,
        "evidence_ref": CAPACITY_URL,
    }
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][0]
    assert row["present"] is False
    assert row["reasons"] == ["unique_vendor_capacity basis is required"]


@pytest.mark.parametrize(
    "name, required_text",
    [
        (ELEMENT_EMERGENCY_BASIS, "basis"),
        (ELEMENT_COST_ANALYSIS, "basis"),
        (ELEMENT_NOTICE_POSTED, "evidence_ref"),
    ],
)
def test_required_text_per_element(name, required_text):
    elements = _elements()
    index = [item["element"] for item in elements].index(name)
    elements[index] = {k: v for k, v in elements[index].items() if k != required_text}
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][index]
    assert row["present"] is False
    assert result["missing_elements"] == [name]
    assert row["reasons"] == [f"{name} {required_text} is required"]


@pytest.mark.parametrize(
    "name, optional_text, value, required",
    [
        (
            ELEMENT_EMERGENCY_BASIS,
            "evidence_ref",
            "https://clerk.example.gov/emergency.pdf",
            {"basis": "water main broke"},
        ),
        (
            ELEMENT_COST_ANALYSIS,
            "evidence_ref",
            "https://clerk.example.gov/cost.pdf",
            {"basis": "price compared with catalog list"},
        ),
        (
            ELEMENT_NOTICE_POSTED,
            "basis",
            "posted 2026-06-01",
            {"evidence_ref": NOTICE_URL},
        ),
    ],
)
def test_optional_text_not_required(name, optional_text, value, required):
    elements = _elements()
    index = [item["element"] for item in elements].index(name)
    elements[index] = {"element": name, "present": True, **required}
    result = check_sole_source_justification(_record(elements=elements))
    assert result["compliant"] is True
    assert result["elements"][index][optional_text] is None

    elements[index] = {"element": name, "present": True, optional_text: value, **required}
    result = check_sole_source_justification(_record(elements=elements))
    assert result["compliant"] is True
    assert result["elements"][index][optional_text] == value


def test_extra_optional_text_is_restated_without_changing_presence():
    elements = _elements()
    elements[1] = dict(elements[1], evidence_ref="https://clerk.example.gov/emergency.pdf")
    elements[2] = dict(elements[2], evidence_ref="https://clerk.example.gov/cost.pdf")
    elements[3] = dict(elements[3], basis="posted on the town bulletin board")
    result = check_sole_source_justification(_record(elements=elements))
    assert result["compliant"] is True
    assert result["elements"][1]["evidence_ref"] == "https://clerk.example.gov/emergency.pdf"
    assert result["elements"][2]["evidence_ref"] == "https://clerk.example.gov/cost.pdf"
    assert result["elements"][3]["basis"] == "posted on the town bulletin board"


def test_present_date_after_signed_date_does_not_count():
    elements = _elements()
    elements[3] = dict(elements[3], present_date="2026-06-16")
    result = check_sole_source_justification(_record(elements=elements))
    row = result["elements"][3]
    assert row["present"] is False
    assert row["reasons"] == [
        "notice_posted present_date 2026-06-16 is after signed_date 2026-06-15"
    ]
    assert result["missing_elements"] == [ELEMENT_NOTICE_POSTED]


def test_present_date_on_signed_date_counts():
    elements = _elements()
    elements[0] = dict(elements[0], present_date=SIGNED)
    result = check_sole_source_justification(_record(elements=elements))
    assert result["compliant"] is True


def test_present_date_without_signed_date_is_not_compared():
    elements = _elements()
    elements[0] = dict(elements[0], present_date="2030-01-01")
    result = check_sole_source_justification(_record(elements=elements, signed_date=None))
    assert result["compliant"] is True
    assert result["signed_date"] is None


def test_multiple_reasons_reported_together():
    elements = _elements()
    elements[0] = {
        "element": ELEMENT_UNIQUE_VENDOR_CAPACITY,
        "present": False,
        "present_date": "2026-07-01",
    }
    result = check_sole_source_justification(_record(elements=elements))
    assert result["elements"][0]["reasons"] == [
        "marked not present",
        "unique_vendor_capacity basis is required",
        "unique_vendor_capacity evidence_ref is required",
        "unique_vendor_capacity present_date 2026-07-01 is after signed_date 2026-06-15",
    ]


# --- element normalization -----------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "unique_vendor_capacity",
        "UNIQUE VENDOR CAPACITY",
        "unique-vendor-capacity",
        "  Unique  Vendor\tCapacity  ",
    ],
)
def test_element_names_are_normalized(raw):
    element = JustificationElement(element=raw, present=True, basis="sole source", evidence_ref=CAPACITY_URL)
    assert element.element == ELEMENT_UNIQUE_VENDOR_CAPACITY


def test_element_text_is_whitespace_collapsed():
    element = JustificationElement(
        element="cost_analysis",
        present=True,
        basis="  compared   with\nlast   year's award ",
        evidence_ref="  https://clerk.example.gov/cost.pdf  ",
        present_date=" 2026-06-01 ",
    )
    assert element.basis == "compared with last year's award"
    assert element.evidence_ref == "https://clerk.example.gov/cost.pdf"
    assert element.present_date == "2026-06-01"


def test_element_to_dict_round_trips():
    element = JustificationElement.from_mapping(_elements()[0])
    assert JustificationElement.from_mapping(element.to_dict()) == element
    assert element.to_dict() == {
        "element": ELEMENT_UNIQUE_VENDOR_CAPACITY,
        "present": True,
        "basis": "sole manufacturer of the replacement pump",
        "evidence_ref": CAPACITY_URL,
        "present_date": "2026-06-01",
    }
    assert JustificationElement.from_mapping({"element": "cost_analysis"}).present is False


def test_record_to_dict_is_json_compatible():
    record = _complete()
    data = record.to_dict()
    assert data["amount"] == "125000.00"
    assert data["signed_date"] == SIGNED
    assert [item["element"] for item in data["elements"]] == list(REQUIRED_ELEMENTS)
    encoded = json.dumps(data, sort_keys=True)
    assert json.loads(encoded) == data


def test_record_element_lookup_helper():
    record = _complete()
    assert record.element(ELEMENT_NOTICE_POSTED) == JustificationElement.from_mapping(_elements()[3])
    assert record.element("notice-posted") is record.element(ELEMENT_NOTICE_POSTED)
    partial = SoleSourceRecord("C-1", "Vendor", elements=[_elements()[1]])
    assert partial.element(ELEMENT_COST_ANALYSIS) is None


def test_record_and_elements_are_frozen():
    record = _complete()
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.vendor = "Other"
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.elements[0].present = False


# --- determinism and input safety ----------------------------------------


def test_input_is_not_mutated_and_output_is_deterministic():
    raw = _record()
    snapshot = copy.deepcopy(raw)
    first = check_sole_source_justification(raw)
    second = check_sole_source_justification(raw)
    assert raw == snapshot
    assert first == second


def test_elements_iterable_is_consumed_once():
    result = check_sole_source_justification(_record(elements=(item for item in _elements())))
    assert result["compliant"] is True


def test_mapping_record_ignores_unknown_keys():
    raw = _record(extra_field="ignored")
    assert check_sole_source_justification(raw)["compliant"] is True


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize("record", [None, [], "C-1", 42])
def test_rejects_non_record_input(record):
    with pytest.raises(TypeError, match="record"):
        check_sole_source_justification(record)


@pytest.mark.parametrize("key", ["contract_id", "vendor"])
def test_rejects_mapping_missing_required_key(key):
    raw = _record()
    del raw[key]
    with pytest.raises(ValueError, match=key):
        check_sole_source_justification(raw)


@pytest.mark.parametrize(
    "overrides",
    [
        {"contract_id": "  "},
        {"vendor": ""},
        {"contract_id": None},
        {"vendor": 7},
    ],
)
def test_rejects_blank_or_non_string_identifiers(overrides):
    with pytest.raises((TypeError, ValueError)):
        SoleSourceRecord(**_record(**overrides))


@pytest.mark.parametrize(
    "amount",
    [None, "", "abc", "-1", -1, "NaN", "Infinity"],
)
def test_rejects_invalid_amount_values(amount):
    if amount is None:
        assert SoleSourceRecord(**_record(amount=amount)).amount is None
    else:
        with pytest.raises(ValueError, match="amount"):
            SoleSourceRecord(**_record(amount=amount))


@pytest.mark.parametrize("amount", [1000.5, True, [], {}, object()])
def test_rejects_unsupported_amount_types(amount):
    with pytest.raises(TypeError, match="amount"):
        SoleSourceRecord(**_record(amount=amount))


@pytest.mark.parametrize("value", ["2026-6-1", "20260601", "2026-02-30", "", "June 1, 2026"])
def test_rejects_invalid_signed_date(value):
    with pytest.raises(ValueError, match="signed_date"):
        SoleSourceRecord(**_record(signed_date=value))


def test_rejects_non_string_signed_date():
    with pytest.raises(TypeError, match="signed_date"):
        SoleSourceRecord(**_record(signed_date=20260601))


@pytest.mark.parametrize("value", ["emergency", "", "vendor_capacity", "is_sole_source", "unique vendor"])
def test_rejects_unknown_element_names(value):
    with pytest.raises(ValueError, match="element"):
        JustificationElement(element=value, present=True, basis="x")


def test_rejects_non_string_element_name():
    with pytest.raises(TypeError, match="element"):
        JustificationElement(element=None)


def test_rejects_non_bool_present():
    with pytest.raises(TypeError, match="present"):
        JustificationElement(element="cost_analysis", present="yes")


@pytest.mark.parametrize("value", [1, ["basis"], {"text": "x"}])
def test_rejects_non_string_element_text(value):
    with pytest.raises(TypeError, match="basis"):
        JustificationElement(element="cost_analysis", present=True, basis=value)
    with pytest.raises(TypeError, match="evidence_ref"):
        JustificationElement(element="notice_posted", present=True, evidence_ref=value)


@pytest.mark.parametrize(
    "url",
    [
        "http://clerk.example.gov/notices/2026-041.pdf",
        "ftp://clerk.example.gov/notices/2026-041.pdf",
        "javascript:alert(1)",
        "clerk.example.gov/notices/2026-041.pdf",
        "https:///notices/2026-041.pdf",
    ],
)
def test_rejects_non_https_evidence_ref(url):
    with pytest.raises(ValueError, match="evidence_ref"):
        JustificationElement(element="notice_posted", present=True, evidence_ref=url)


@pytest.mark.parametrize("value", ["2026-6-1", "20260601", "2026-02-30", "not a date"])
def test_rejects_invalid_present_date(value):
    with pytest.raises(ValueError, match="present_date"):
        JustificationElement(element="notice_posted", present=True, present_date=value)


def test_present_date_accepts_date_instance():
    element = JustificationElement(element="notice_posted", present=True, present_date=date(2026, 6, 5))
    assert element.present_date == "2026-06-05"


def test_signed_date_accepts_date_instance():
    record = SoleSourceRecord("C-1", "Vendor", signed_date=date(2026, 6, 15))
    assert record.signed_date == "2026-06-15"


@pytest.mark.parametrize("elements", ["x", b"x", {"element": "cost_analysis"}, 5, object()])
def test_rejects_non_sequence_elements(elements):
    with pytest.raises(TypeError, match="elements"):
        SoleSourceRecord("C-1", "Vendor", elements=elements)


def test_rejects_non_element_items():
    with pytest.raises(TypeError, match=r"elements\[1\]"):
        SoleSourceRecord(
            "C-1", "Vendor", elements=[JustificationElement("cost_analysis"), ("emergency_basis",)]
        )


@pytest.mark.parametrize("item", [{}, {"present": True}, {"element": None}, {"element": 3}])
def test_rejects_malformed_element_mappings(item):
    with pytest.raises((TypeError, ValueError), match="element"):
        SoleSourceRecord("C-1", "Vendor", elements=[item])


def test_from_mapping_reports_missing_element_key():
    with pytest.raises(ValueError, match="is missing 'element'"):
        JustificationElement.from_mapping({"present": True}, label="elements[2]")


def test_rejects_duplicate_elements_even_after_normalization():
    elements = [
        {"element": "cost_analysis", "present": True, "basis": "one"},
        {"element": "Cost Analysis", "present": True, "basis": "two"},
    ]
    with pytest.raises(ValueError, match="duplicate"):
        SoleSourceRecord("C-1", "Vendor", elements=elements)
    with pytest.raises(ValueError, match="duplicate"):
        SoleSourceRecord(
            "C-1",
            "Vendor",
            elements=[JustificationElement("notice_posted"), JustificationElement("notice-posted")],
        )


def test_rejects_duplicate_elements_in_mapping_record():
    raw = _record(
        elements=[
            {"element": "emergency_basis", "present": True, "basis": "a"},
            {"element": "emergency_basis", "present": True, "basis": "b"},
        ]
    )
    with pytest.raises(ValueError, match="duplicate"):
        check_sole_source_justification(raw)


@pytest.mark.parametrize("url", ["", "   "])
def test_blank_evidence_ref_mapping_is_treated_as_absent(url):
    elements = _elements()
    elements[3] = dict(elements[3], evidence_ref=url)
    result = check_sole_source_justification(_record(elements=elements))
    assert result["missing_elements"] == [ELEMENT_NOTICE_POSTED]
    assert result["elements"][3]["evidence_ref"] is None


def test_element_errors_are_raised_from_mapping_items():
    raw = _record(
        elements=[
            JustificationElement("cost_analysis"),
            {"element": "notice_posted", "present": True, "evidence_ref": "http://example.gov/x"},
        ]
    )
    with pytest.raises(ValueError, match="evidence_ref"):
        check_sole_source_justification(raw)
