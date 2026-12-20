import copy

import pytest

from subnet_contracts.sunlight.sole_source_justification_auditor import (
    ELEMENT_ALIASES,
    ELEMENT_APPROVAL_AUTHORITY,
    ELEMENT_CONFLICT_OF_INTEREST,
    ELEMENT_COST_ANALYSIS,
    ELEMENT_EXCLUSIVITY_EVIDENCE,
    ELEMENT_JUSTIFICATION_RATIONALE,
    ELEMENT_KEYWORDS,
    ELEMENT_MARKET_RESEARCH,
    ELEMENT_SOLE_SOURCE_BASIS,
    ELEMENTS,
    FINDING_CODES,
    FINDING_DUPLICATE_JUSTIFICATION_ID,
    FINDING_INVALID_JUSTIFICATION_ID,
    FINDING_MISSING_ELEMENT,
    REQUIRED_ELEMENTS,
    JustificationFinding,
    auditSoleSourceJustifications,
    audit_sole_source_justifications,
    findings_to_dicts,
)


def _justification(justification_id="J-1", **extra):
    """Return a justification that documents every required element."""
    base = {
        "justification_id": justification_id,
        "justification_rationale": "Replacement ambulance is needed after the old one was destroyed.",
        "sole_source_basis": "sole_source",
        "exclusivity_evidence": "the vendor is the only provider of this proprietary equipment",
        "market_research": "survey of three alternative vendors",
        "cost_analysis": "independent cost estimate supports the price",
        "conflict_of_interest": "reviewed; none identified",
        "approval_authority": "approved by the Chief Procurement Officer on 2026-03-01",
    }
    base.update(extra)
    return base


def _missing(findings):
    return [(f.justification_id, f.element) for f in findings if f.code == FINDING_MISSING_ELEMENT]


def _codes(findings):
    return [f.code for f in findings]


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


def test_fully_documented_justification_produces_no_findings():
    assert audit_sole_source_justifications([_justification("J-1")]) == []


def test_empty_batch_produces_no_findings():
    assert audit_sole_source_justifications([]) == []


def test_generator_of_justifications_is_accepted():
    batch = [_justification("J-1"), _justification("J-2")]
    assert audit_sole_source_justifications(item for item in batch) == []


def test_every_element_can_be_documented_with_free_form_text():
    justification = {
        "justification_id": "J-TEXT",
        "body": (
            "Statement of need: a new ladder truck is required for the fire department. "
            "The purchase is a sole source award because the manufacturer is the unique "
            "provider of the proprietary chassis. Market research was performed and the "
            "cost analysis shows a reasonable price. The conflict of interest review found "
            "none and the purchase was approved by the town manager."
        ),
    }
    assert audit_sole_source_justifications([justification]) == []


@pytest.mark.parametrize("element", REQUIRED_ELEMENTS)
def test_each_element_alone_is_reported_when_the_only_gap(element):
    justification = _justification("J-1")
    del justification[element]
    findings = audit_sole_source_justifications([justification])
    assert [f.element for f in findings] == [element]
    [finding] = findings
    assert finding.code == FINDING_MISSING_ELEMENT
    assert finding.field == element
    assert finding.justification_id == "J-1"
    assert finding.flagged is True
    assert finding.message == f"justification is missing required element: {element}"


@pytest.mark.parametrize("element", REQUIRED_ELEMENTS)
def test_each_element_name_written_as_a_key_documents_the_element(element):
    justification = {
        "justification_id": "J-1",
        element.replace("_", " "): "documented",
    }
    findings = audit_sole_source_justifications([justification])
    missing = {f.element for f in findings}
    documented = [e for e in REQUIRED_ELEMENTS if e not in missing]
    assert documented == [element]
    assert len(findings) == len(REQUIRED_ELEMENTS) - 1


def test_requirements_are_stated_in_canonical_order():
    assert REQUIRED_ELEMENTS == (
        "justification_rationale",
        "sole_source_basis",
        "exclusivity_evidence",
        "market_research",
        "cost_analysis",
        "conflict_of_interest",
        "approval_authority",
    )
    assert ELEMENTS is REQUIRED_ELEMENTS
    assert set(ELEMENT_ALIASES) == set(REQUIRED_ELEMENTS)
    assert set(ELEMENT_KEYWORDS) == set(REQUIRED_ELEMENTS)
    assert set(FINDING_CODES) == {
        FINDING_MISSING_ELEMENT,
        FINDING_INVALID_JUSTIFICATION_ID,
        FINDING_DUPLICATE_JUSTIFICATION_ID,
    }


# ---------------------------------------------------------------------------
# Missing-element findings
# ---------------------------------------------------------------------------


def test_justification_with_no_elements_reports_every_element_sorted():
    findings = audit_sole_source_justifications([{"justification_id": "J-1"}])
    assert _missing(findings) == [("J-1", element) for element in sorted(REQUIRED_ELEMENTS)]
    assert all(f.code == FINDING_MISSING_ELEMENT for f in findings)
    assert all(f.finding_id == "J-1" for f in findings)
    assert [f.element for f in findings] == sorted(REQUIRED_ELEMENTS)


def test_key_present_but_empty_does_not_document_the_element():
    justification = {
        "justification_id": "J-1",
        "justification_rationale": "",
        "sole_source_basis": "   ",
        "exclusivity_evidence": None,
        "market_research": [],
        "cost_analysis": {},
        "conflict_of_interest": "\n\t",
        "approval_authority": "  ",
    }
    findings = audit_sole_source_justifications([justification])
    assert [f.element for f in findings] == sorted(REQUIRED_ELEMENTS)


def test_false_boolean_does_not_substitute_for_written_evidence():
    justification = {
        "justification_id": "J-1",
        "justification_rationale": False,
        "sole_source_basis": "",
        "exclusivity_evidence": (),
        "market_research": (),
        "cost_analysis": {"": None},
        "conflict_of_interest": [None, "", []],
        "approval_authority": "approval recorded",
    }
    findings = audit_sole_source_justifications([justification])
    assert [f.element for f in findings] == sorted(REQUIRED_ELEMENTS[:-1])


def test_zero_counts_as_a_recorded_value_but_false_does_not():
    justification = _justification("J-1", cost_analysis=0)
    assert audit_sole_source_justifications([justification]) == []


def test_bytes_values_are_read_as_text_and_blank_bytes_record_nothing():
    written = _justification("J-1", cost_analysis=b"cost analysis performed")
    assert audit_sole_source_justifications([written]) == []

    blank = _justification("J-1", cost_analysis=b"  \n ")
    findings = audit_sole_source_justifications([blank])
    assert [f.element for f in findings] == [ELEMENT_COST_ANALYSIS]


def test_non_text_values_like_a_plain_integer_record_a_key_value():
    justification = _justification("J-1", approval_authority=20260301)
    assert audit_sole_source_justifications([justification]) == []


def test_any_truthy_or_textual_value_documents_an_element_key():
    justification = _justification(
        "J-1",
        cost_analysis=0,
        conflict_of_interest="reviewed; no conflict",
        approval_authority={"approver": "Director", "date": "2026-03-01"},
    )
    assert audit_sole_source_justifications([justification]) == []


def test_listed_elements_document_exactly_the_elements_listed():
    justification = {
        "justification_id": "J-1",
        "elements": ["rationale", "approval"],
    }
    findings = audit_sole_source_justifications([justification])
    assert [f.element for f in findings] == sorted(
        element
        for element in REQUIRED_ELEMENTS
        if element not in {ELEMENT_JUSTIFICATION_RATIONALE, ELEMENT_APPROVAL_AUTHORITY}
    )


def test_listed_elements_do_not_leak_keywords_into_other_elements():
    justification = {
        "justification_id": "J-1",
        "elements": ["market_research"],
        "notes": None,
    }
    findings = audit_sole_source_justifications([justification])
    assert ELEMENT_MARKET_RESEARCH not in [f.element for f in findings]
    assert len(findings) == len(REQUIRED_ELEMENTS) - 1


def test_text_without_keywords_documents_nothing():
    justification = {"justification_id": "J-1", "misc": "something else entirely"}
    findings = audit_sole_source_justifications([justification])
    assert len(findings) == len(REQUIRED_ELEMENTS)

    # "only" is an exclusivity keyword, so this neutral-keyed text documents
    # that element and no other.
    justification = {"justification_id": "J-2", "notes": "only words"}
    findings = audit_sole_source_justifications([justification])
    missing = {f.element for f in findings}
    assert missing == set(REQUIRED_ELEMENTS) - {ELEMENT_EXCLUSIVITY_EVIDENCE}


def test_reference_fields_are_never_read_as_elements_or_keywords():
    justification = {
        "justification_id": "J-1",
        "procurement_id": "sole source approval rationale market research cost analysis",
        "solicitation_id": "unique provider conflict of interest",
        "agency": "Approval Authority Office",
        "vendor": "Sole Source Supplier LLC",
        "awardee": "Exclusive Products Inc",
        "contractor": "Patent Holder Co",
    }
    findings = audit_sole_source_justifications([justification])
    assert [f.element for f in findings] == sorted(REQUIRED_ELEMENTS)


def test_element_name_field_does_not_leak_into_other_elements():
    # "sole_source_evidence" names the exclusivity element; its empty value
    # must not fall through to keyword matching and document the basis too.
    justification = {
        "justification_id": "J-1",
        "sole_source_evidence": "",
    }
    missing = [f.element for f in audit_sole_source_justifications([justification])]
    assert ELEMENT_SOLE_SOURCE_BASIS in missing
    assert ELEMENT_EXCLUSIVITY_EVIDENCE in missing
    assert len(missing) == len(REQUIRED_ELEMENTS)


def test_keywords_are_matched_as_whole_words_only():
    justification = {
        "justification_id": "J-1",
        "notes": "unreasonable costs are not considered; the city approved.",
    }
    findings = audit_sole_source_justifications([justification])
    missing = {f.element for f in findings}
    # "unreasonable" contains "reasonable" and "costs" contains "cost", but
    # neither is the whole keyword; "approved" does stand alone.
    assert ELEMENT_COST_ANALYSIS in missing
    assert ELEMENT_APPROVAL_AUTHORITY not in missing
    assert ELEMENT_JUSTIFICATION_RATIONALE in missing


def test_keyword_matching_ignores_case_and_surrounding_punctuation():
    justification = {
        "justification_id": "J-1",
        "narrative": "MARKET RESEARCH; Cost Analysis. CONFLICT OF INTEREST (APPROVAL) - rationale",
    }
    findings = audit_sole_source_justifications([justification])
    assert [f.element for f in findings] == [
        ELEMENT_EXCLUSIVITY_EVIDENCE,
        ELEMENT_SOLE_SOURCE_BASIS,
    ]


def test_keyword_matching_collapses_whitespace_inside_phrases():
    justification = {
        "justification_id": "J-1",
        "narrative": "market\n   research  report and   conflict\t of interest",
    }
    findings = audit_sole_source_justifications([justification])
    missing = [f.element for f in findings]
    assert ELEMENT_MARKET_RESEARCH not in missing
    assert ELEMENT_CONFLICT_OF_INTEREST not in missing


def test_underscore_spelled_keywords_in_text_are_recognized():
    justification = {
        "justification_id": "J-1",
        "notes": "market_research; conflict_of_interest; cost_analysis",
    }
    findings = audit_sole_source_justifications([justification])
    missing = [f.element for f in findings]
    assert ELEMENT_MARKET_RESEARCH not in missing
    assert ELEMENT_CONFLICT_OF_INTEREST not in missing
    assert ELEMENT_COST_ANALYSIS not in missing


def test_nested_mapping_of_element_labels_documents_the_elements():
    justification = {
        "justification_id": "J-1",
        "attestations": {
            "market_research": "completed",
            "cost_analysis": "completed",
            "conflict_of_interest": "",
        },
    }
    findings = audit_sole_source_justifications([justification])
    missing = [f.element for f in findings]
    assert ELEMENT_MARKET_RESEARCH not in missing
    assert ELEMENT_COST_ANALYSIS not in missing
    # An empty label records nothing.
    assert ELEMENT_CONFLICT_OF_INTEREST in missing


def test_nested_mapping_label_values_name_elements():
    justification = {
        "justification_id": "J-1",
        "body": {"section": "market_research", "status": "done"},
    }
    findings = audit_sole_source_justifications([justification])
    assert ELEMENT_MARKET_RESEARCH not in [f.element for f in findings]


def test_aliases_and_camel_case_names_document_elements():
    justification = {
        "justification_id": "J-1",
        "Rationale": "x",
        "SoleSource": "y",
        "UNIQUENESS": "z",
        "Market Research": "done",
        "PriceAnalysis": "done",
        "COI": "reviewed",
        "ApprovedBy": "Director",
    }
    assert audit_sole_source_justifications([justification]) == []


def test_mixed_case_kebab_and_extra_whitespace_keys_are_normalized():
    justification = {
        "justification_id": "J-1",
        "  statement-of-need  ": "x",
        "sole source": "y",
        "Exclusivity-Evidence": "z",
        "market   survey": "done",
        "cost_reasonableness": "done",
        "Conflict Of Interest": "reviewed",
        "approval date": "2026-03-01",
    }
    assert audit_sole_source_justifications([justification]) == []


def test_body_text_mentioning_other_elements_documents_them():
    justification = {
        "justification_id": "J-1",
        "body": (
            "Statement of need; only one source exists; market survey done; "
            "price analysis; conflict of interest disclosure; approval recorded."
        ),
    }
    assert audit_sole_source_justifications([justification]) == []


def test_text_under_an_element_key_is_not_read_for_other_elements():
    justification = {
        "justification_id": "J-1",
        "rationale": "market survey; cost analysis; conflict of interest; approval",
    }
    findings = audit_sole_source_justifications([justification])
    missing = {f.element for f in findings}
    assert ELEMENT_JUSTIFICATION_RATIONALE not in missing
    assert missing == set(REQUIRED_ELEMENTS) - {ELEMENT_JUSTIFICATION_RATIONALE}


def test_negative_phrasing_is_recorded_as_documented_text():
    # The audit records whether an element is documented, not whether the
    # claim is favourable.
    justification = {
        "justification_id": "J-1",
        "body": "Not a sole source; no approval; no conflict of interest.",
    }
    findings = audit_sole_source_justifications([justification])
    missing = [f.element for f in findings]
    assert ELEMENT_APPROVAL_AUTHORITY not in missing
    assert ELEMENT_CONFLICT_OF_INTEREST not in missing
    assert ELEMENT_JUSTIFICATION_RATIONALE in missing


def test_extra_fields_that_are_neither_elements_nor_keywords_are_ignored():
    justification = _justification("J-1", reference_number="RFP-2026-07", amount=250000)
    assert audit_sole_source_justifications([justification]) == []


def test_non_string_keys_are_ignored():
    justification = _justification("J-1")
    justification[7] = "rationale"
    justification[None] = "market research"
    assert audit_sole_source_justifications([justification]) == []


# ---------------------------------------------------------------------------
# Identifiers and batch-level findings
# ---------------------------------------------------------------------------


def test_missing_justification_id_still_audits_and_uses_position_fallback():
    justification = _justification("J-1")
    del justification["justification_id"]
    del justification["market_research"]
    findings = audit_sole_source_justifications([justification])
    [finding] = findings
    assert finding.code == FINDING_MISSING_ELEMENT
    assert finding.justification_id is None
    assert finding.finding_id == "#0"
    assert finding.element == ELEMENT_MARKET_RESEARCH


def test_position_fallback_reflects_batch_order():
    first = {"market_research": "done"}
    second = {"cost_analysis": "done"}
    findings = audit_sole_source_justifications([first, second])
    fallback_ids = sorted({f.finding_id for f in findings})
    assert fallback_ids == ["#0", "#1"]
    # The first item documents market_research, so its findings never name
    # that element; the second item does not, so "#1" is named.
    first_missing = {f.element for f in findings if f.finding_id == "#0"}
    second_missing = {f.element for f in findings if f.finding_id == "#1"}
    assert ELEMENT_MARKET_RESEARCH not in first_missing
    assert ELEMENT_MARKET_RESEARCH in second_missing
    assert ELEMENT_COST_ANALYSIS in first_missing
    assert ELEMENT_COST_ANALYSIS not in second_missing


def test_procurement_id_is_used_as_fallback_finding_id():
    justification = _justification("J-1", procurement_id="PROC-9")
    del justification["justification_id"]
    del justification["cost_analysis"]
    findings = audit_sole_source_justifications([justification])
    [finding] = findings
    assert finding.justification_id is None
    assert finding.finding_id == "PROC-9"
    assert finding.procurement_id == "PROC-9"


def test_solicitation_id_is_used_when_procurement_id_is_absent():
    justification = _justification("J-1", solicitation_id="SOL-3")
    del justification["justification_id"]
    del justification["cost_analysis"]
    findings = audit_sole_source_justifications([justification])
    [finding] = findings
    assert finding.finding_id == "SOL-3"
    assert finding.procurement_id == "SOL-3"


def test_procurement_id_wins_over_solicitation_id():
    justification = _justification("J-1", procurement_id="PROC-9", solicitation_id="SOL-3")
    del justification["justification_id"]
    del justification["cost_analysis"]
    findings = audit_sole_source_justifications([justification])
    assert findings[0].finding_id == "PROC-9"


def test_context_fields_are_copied_into_findings():
    justification = _justification(
        "J-1", procurement_id="PROC-9", agency=" Town of Example ", vendor="  Acme Ambulances "
    )
    del justification["approval_authority"]
    [finding] = audit_sole_source_justifications([justification])
    assert finding.procurement_id == "PROC-9"
    assert finding.agency == "Town of Example"
    assert finding.vendor == "Acme Ambulances"


def test_justification_id_is_stripped_and_collapsed():
    justification = _justification("  J-1  ")
    del justification["cost_analysis"]
    [finding] = audit_sole_source_justifications([justification])
    assert finding.justification_id == "J-1"
    assert finding.finding_id == "J-1"


@pytest.mark.parametrize("value", [42, 3.5, ["J-1"], True, b"J-1"])
def test_invalid_justification_id_is_reported_and_audited(value):
    justification = _justification("J-1")
    justification["justification_id"] = value
    findings = audit_sole_source_justifications([justification])
    assert _codes(findings) == [FINDING_INVALID_JUSTIFICATION_ID]
    [finding] = findings
    assert finding.justification_id is None
    assert finding.finding_id == "#0"
    assert finding.element is None
    assert finding.field == "justification_id"
    assert finding.flagged is False
    assert "must be a non-empty string" in finding.message


def test_whitespace_only_justification_id_is_missing_not_invalid():
    justification = _justification("   ")
    findings = audit_sole_source_justifications([justification])
    assert FINDING_INVALID_JUSTIFICATION_ID not in _codes(findings)
    assert all(f.justification_id is None for f in findings)
    assert all(f.finding_id == "#0" for f in findings)


def test_duplicate_justification_ids_are_reported_once():
    batch = [_justification("J-1"), _justification(" J-1 "), _justification("J-1"), _justification("J-2")]
    findings = audit_sole_source_justifications(batch)
    assert findings == [
        JustificationFinding(
            code=FINDING_DUPLICATE_JUSTIFICATION_ID,
            message="justification_id 'J-1' appears 3 times; identifiers must be unique",
        )
    ]


def test_duplicate_finding_carries_procurement_id_when_available():
    batch = [
        _justification("J-1", procurement_id="PROC-1"),
        _justification("J-1", procurement_id="PROC-2"),
    ]
    [finding] = audit_sole_source_justifications(batch)
    assert finding.code == FINDING_DUPLICATE_JUSTIFICATION_ID
    assert finding.procurement_id == "PROC-1"
    assert finding.justification_id is None
    assert finding.element is None
    assert finding.flagged is False


def test_duplicate_finding_coexists_with_missing_element_findings():
    first = _justification("J-1")
    second = _justification("J-1")
    del second["market_research"]
    findings = audit_sole_source_justifications([first, second])
    # The batch-level duplicate finding has no justification_id, so it sorts
    # before the per-justification missing-element finding.
    assert _codes(findings) == [FINDING_DUPLICATE_JUSTIFICATION_ID, FINDING_MISSING_ELEMENT]
    assert findings[0].justification_id is None
    assert findings[1].element == ELEMENT_MARKET_RESEARCH
    assert findings[1].justification_id == "J-1"
    assert findings[1].flagged is True


def test_unusable_ids_are_not_counted_as_duplicates():
    batch = [
        {**_justification("J-1"), "justification_id": None},
        {**_justification("J-1"), "justification_id": 7},
    ]
    findings = audit_sole_source_justifications(batch)
    assert FINDING_DUPLICATE_JUSTIFICATION_ID not in _codes(findings)
    assert _codes(findings).count(FINDING_INVALID_JUSTIFICATION_ID) == 1


def test_duplicate_identifiers_are_reported_in_sorted_order():
    batch = [_justification("B"), _justification("A"), _justification("B"), _justification("A")]
    findings = audit_sole_source_justifications(batch)
    assert [f.message.split("'")[1] for f in findings] == ["A", "B"]


# ---------------------------------------------------------------------------
# Determinism, sorting and immutability
# ---------------------------------------------------------------------------


def test_findings_are_sorted_by_identifier_then_element():
    batch = [
        _justification("B", cost_analysis=""),
        _justification("A", cost_analysis=""),
        _justification("C", cost_analysis="", market_research=""),
    ]
    findings = audit_sole_source_justifications(batch)
    assert _missing(findings) == [
        ("A", ELEMENT_COST_ANALYSIS),
        ("B", ELEMENT_COST_ANALYSIS),
        ("C", ELEMENT_COST_ANALYSIS),
        ("C", ELEMENT_MARKET_RESEARCH),
    ]


def test_result_is_independent_of_input_order():
    batch = [
        _justification("B", market_research=""),
        _justification("A", cost_analysis=""),
        _justification("C"),
    ]
    forward = audit_sole_source_justifications(batch)
    backward = audit_sole_source_justifications(list(reversed(batch)))
    assert forward == backward
    assert _missing(forward) == [
        ("A", ELEMENT_COST_ANALYSIS),
        ("B", ELEMENT_MARKET_RESEARCH),
    ]


def test_repeated_calls_return_equal_results():
    batch = [_justification("J-2"), _justification("J-1", market_research="")]
    first = audit_sole_source_justifications(batch)
    second = audit_sole_source_justifications(batch)
    assert first == second


def test_inputs_are_not_mutated():
    batch = [
        _justification("J-1", market_research=""),
        {"justification_id": "J-2", "elements": ["rationale"]},
    ]
    before = copy.deepcopy(batch)
    audit_sole_source_justifications(batch)
    assert batch == before


def test_finding_is_frozen():
    finding = JustificationFinding(code="x", message="y")
    with pytest.raises(AttributeError):
        finding.code = "other"


def test_finding_defaults_and_field_property():
    element_finding = JustificationFinding(
        code=FINDING_MISSING_ELEMENT, message="m", element=ELEMENT_COST_ANALYSIS
    )
    assert element_finding.justification_id is None
    assert element_finding.field == ELEMENT_COST_ANALYSIS
    assert element_finding.flagged is True

    batch_finding = JustificationFinding(code=FINDING_DUPLICATE_JUSTIFICATION_ID, message="m")
    assert batch_finding.field == "justification_id"
    assert batch_finding.flagged is False


def test_findings_to_dicts_renders_plain_mappings():
    [finding] = audit_sole_source_justifications(
        [_justification("J-1", procurement_id="PROC-1", agency="Town", vendor="Acme", cost_analysis="")]
    )
    rendered = findings_to_dicts([finding])
    assert rendered == [finding.to_dict()]
    assert rendered[0] == {
        "code": FINDING_MISSING_ELEMENT,
        "message": "justification is missing required element: cost_analysis",
        "element": ELEMENT_COST_ANALYSIS,
        "field": ELEMENT_COST_ANALYSIS,
        "justification_id": "J-1",
        "finding_id": "J-1",
        "procurement_id": "PROC-1",
        "agency": "Town",
        "vendor": "Acme",
        "flagged": True,
    }
    assert findings_to_dicts([]) == []


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "justifications",
    [
        "J-1",
        b"J-1",
        bytearray(b"J-1"),
        {"justification_id": "J-1", "justification_rationale": "x"},
        42,
        None,
    ],
)
def test_non_iterable_or_mapping_batch_raises_type_error(justifications):
    with pytest.raises(TypeError):
        audit_sole_source_justifications(justifications)


@pytest.mark.parametrize("item", [["J-2"], "J-2", 3, None])
def test_non_mapping_item_raises_type_error(item):
    with pytest.raises(TypeError, match="justification 1 must be a mapping"):
        audit_sole_source_justifications([_justification("J-1"), item])


def test_error_reports_first_bad_index():
    with pytest.raises(TypeError, match="justification 2 must be a mapping, got int"):
        audit_sole_source_justifications([_justification("J-1"), _justification("J-2"), 5])


def test_camel_case_entry_point_is_the_same_function():
    assert auditSoleSourceJustifications is audit_sole_source_justifications
    mixed = [_justification("J-2"), _justification("J-1", market_research="")]
    assert auditSoleSourceJustifications(mixed) == audit_sole_source_justifications(mixed)
    assert [f.element for f in auditSoleSourceJustifications(mixed)] == [ELEMENT_MARKET_RESEARCH]
