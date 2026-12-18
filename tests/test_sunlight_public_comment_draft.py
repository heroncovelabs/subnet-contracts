import json
import re

import pytest

from subnet_contracts.sunlight.foil_clock import _JURISDICTIONS as FOIL_CLOCK_JURISDICTIONS
from subnet_contracts.sunlight.public_comment_draft import (
    build_records_request_template,
)

JURISDICTIONS = {
    "NY_FOIL": {
        "law": "New York Freedom of Information Law",
        "citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "access": "N.Y. Pub. Off. Law s. 87(2)",
        "response": "N.Y. Pub. Off. Law s. 89(3)(a)",
    },
    "SC_FOIA": {
        "law": "South Carolina Freedom of Information Act",
        "citation": "S.C. Code s. 30-4-30(C)",
        "access": "S.C. Code s. 30-4-30(A)",
        "response": "S.C. Code s. 30-4-30(C)",
    },
    "FL_SUNSHINE": {
        "law": "Florida Public Records Law (Sunshine Law)",
        "citation": "Fla. Stat. s. 119.07(1)(c)",
        "access": "Fla. Stat. s. 119.07(1)(a)",
        "response": "Fla. Stat. s. 119.07(1)(c)",
    },
    "WY_PRA": {
        "law": "Wyoming Public Records Act",
        "citation": "Wyo. Stat. s. 16-4-202(d)",
        "access": "Wyo. Stat. s. 16-4-202(a)",
        "response": "Wyo. Stat. s. 16-4-202(d)",
    },
    "FEDERAL_FOIA": {
        "law": "Freedom of Information Act",
        "citation": "5 U.S.C. s. 552(a)(6)",
        "access": "5 U.S.C. s. 552(a)(3)(A)",
        "response": "5 U.S.C. s. 552(a)(6)(A)(i)",
    },
}


def _blank(jurisdiction="NY_FOIL"):
    return build_records_request_template(jurisdiction)


@pytest.mark.parametrize("code", sorted(JURISDICTIONS))
def test_law_and_citations_match_foil_clock_and_access_provisions(code):
    expected = JURISDICTIONS[code]
    result = _blank(code)

    assert result["jurisdiction"] == code
    assert result["law"] == expected["law"]
    assert result["citation"] == expected["citation"]
    assert result["access_citation"] == expected["access"]
    assert result["response_citation"] == expected["response"]
    assert result["statutory_citations"] == {
        "access": expected["access"],
        "response": expected["response"],
    }

    # The existing foil_clock law/citation strings remain compatible.
    assert result["law"] == FOIL_CLOCK_JURISDICTIONS[code]["law"]
    assert result["citation"] == FOIL_CLOCK_JURISDICTIONS[code]["citation"]

    # Both provisions are cited in the structured fields and the letter text.
    assert expected["access"] in result["body"]
    assert expected["response"] in result["body"]
    assert result["body"] == result["request_text"]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("NY_FOIL", "NY_FOIL"),
        ("  ny_foil  ", "NY_FOIL"),
        ("\tSc_FoIa\n", "SC_FOIA"),
        [" fl_sunshine ", "FL_SUNSHINE"],
        ["wy_pra", "WY_PRA"],
        ["Federal_Foia", "FEDERAL_FOIA"],
    ],
)
def test_jurisdiction_whitespace_and_case_normalization(raw, expected):
    assert _blank(raw)["jurisdiction"] == expected


@pytest.mark.parametrize(
    "value",
    [None, 7, 3.5, True, b"NY_FOIL", "", "   ", "NY", "N.Y.", "UNKNOWN", [], {}],
)
def test_invalid_jurisdictions_raise_value_error_with_prefix(value):
    with pytest.raises(ValueError) as excinfo:
        _blank(value)
    assert str(excinfo.value).startswith("jurisdiction:")


@pytest.mark.parametrize("code", sorted(JURISDICTIONS))
def test_omitted_optional_values_are_none_and_body_has_placeholders(code):
    result = _blank(code)
    assert result["agency_name"] is None
    assert result["agency_docket_number"] is None
    assert result["records_description"] is None
    assert "To: Records Access Office, [agency or public body]" in result["body"]
    assert (
        "Agency docket/reference number: "
        "[insert agency docket or reference number, if any]"
    ) in result["body"]
    assert "Records requested:\n[describe the records sought" in result["body"]


def test_supplied_values_are_trimmed_preserved_and_included_in_body():
    result = build_records_request_template(
        "  ny_foil  ",
        agency_name="  Department of Records  ",
        records_description="  All invoices and purchase orders for FY 2026.  ",
        agency_docket_number="  DOCKET-2026/0417-A  ",
    )
    assert result["agency_name"] == "Department of Records"
    assert result["records_description"] == "All invoices and purchase orders for FY 2026."
    assert result["agency_docket_number"] == "DOCKET-2026/0417-A"

    body = result["body"]
    assert "To: Records Access Office, Department of Records" in body
    assert "Records requested:\nAll invoices and purchase orders for FY 2026." in body
    assert "Agency docket/reference number: DOCKET-2026/0417-A" in body
    assert "Docket DOCKET-2026/0417-A" in result["subject"]
    assert "New York Freedom of Information Law" in result["subject"]


def test_docket_identifier_punctuation_and_case_are_not_rewritten():
    docket = "aB-007/XyZ (lead) #12"
    result = build_records_request_template(
        "SC_FOIA", agency_docket_number=f"  {docket}\t"
    )
    assert result["agency_docket_number"] == docket
    assert f"Agency docket/reference number: {docket}" in result["body"]


def test_public_body_and_docket_number_aliases():
    canonical = build_records_request_template(
        "WY_PRA",
        agency_name="State Archives",
        agency_docket_number="PRA-7",
    )
    aliased = build_records_request_template(
        "WY_PRA",
        public_body="State Archives",
        docket_number="PRA-7",
    )
    assert aliased == canonical


def test_supplying_field_and_alias_together_is_rejected():
    with pytest.raises(ValueError) as excinfo:
        build_records_request_template(
            "WY_PRA", agency_name="State Archives", public_body="Other Body"
        )
    assert str(excinfo.value).startswith("agency_name:")

    with pytest.raises(ValueError) as excinfo:
        build_records_request_template(
            "WY_PRA", agency_docket_number="1", docket_number="2"
        )
    assert str(excinfo.value).startswith("agency_docket_number:")


_INVALID_TEXT_VALUES = [
    "",
    "   ",
    5,
    3.5,
    True,
    b"text",
    ["text"],
    {"text": 1},
    "bad\x00text",
    "bell\x07",
]


@pytest.mark.parametrize(
    "field",
    ["agency_name", "records_description", "agency_docket_number"],
)
@pytest.mark.parametrize("value", _INVALID_TEXT_VALUES)
def test_invalid_optional_text_values_are_rejected(field, value):
    with pytest.raises(ValueError) as excinfo:
        build_records_request_template("NY_FOIL", **{field: value})
    assert str(excinfo.value).startswith(field + ":")


@pytest.mark.parametrize("field", ["agency_name", "agency_docket_number"])
@pytest.mark.parametrize(
    "value", ["line1\nline2", "tab\tinside", "carriage\rreturn"]
)
def test_single_line_fields_reject_embedded_line_breaks_and_tabs(field, value):
    with pytest.raises(ValueError) as excinfo:
        build_records_request_template("NY_FOIL", **{field: value})
    assert str(excinfo.value).startswith(field + ":")


def test_records_description_preserves_multiline_text_and_tabs():
    description = "1. Adopted budgets\n2. Contracts\n\t- include amendments"
    result = build_records_request_template(
        "NY_FOIL", records_description=description
    )
    assert result["records_description"] == description
    assert f"Records requested:\n{description}" in result["body"]


def test_records_description_normalizes_crlf_and_cr_to_lf():
    result = build_records_request_template(
        "SC_FOIA",
        records_description="  First line\r\nSecond line\rThird line\nFourth line  ",
    )
    assert result["records_description"] == (
        "First line\nSecond line\nThird line\nFourth line"
    )
    assert "\r" not in result["body"]


@pytest.mark.parametrize(
    "value", ["bad\x00text", "bell\x07", "escape\x1b[31m", "c1\u0085control"]
)
def test_records_description_rejects_other_control_characters(value):
    with pytest.raises(ValueError) as excinfo:
        build_records_request_template(
            "NY_FOIL", records_description=value
        )
    assert str(excinfo.value).startswith("records_description:")


@pytest.mark.parametrize(
    "field, value",
    [
        ("agency_name", "x" * 201),
        ("agency_docket_number", "x" * 201),
        ("records_description", "x" * 10_001),
    ],
)
def test_pathological_text_sizes_are_bounded(field, value):
    with pytest.raises(ValueError) as excinfo:
        build_records_request_template("FEDERAL_FOIA", **{field: value})
    assert str(excinfo.value).startswith(field + ":")


@pytest.mark.parametrize("code", sorted(JURISDICTIONS))
def test_body_is_neutral_office_addressed_and_has_required_sections(code):
    body = _blank(code)["body"]
    lowered = body.lower()

    assert body.startswith("To: Records Access Office,")
    assert "Records requested:" in body
    assert "electronic format" in lowered
    assert "Fees:" in body
    assert "advance notice" in lowered
    assert "applicable" in lowered
    assert "permitted by law" in lowered
    assert "Statutory basis and response:" in body
    assert "Severability:" in body

    # Structural checks only: no individual salutation, requester-name field,
    # personal-title salutation, or signature field.  This is not a
    # personal-name detector and uses no name/partisan examples.
    for forbidden in (
        "dear ",
        "sincerely",
        "yours truly",
        "your name",
        "requester name",
        "requester:",
        "[name]",
        "name:",
        "mr.",
        "mrs.",
        "ms.",
        "attn:",
        "signature",
        "signed:",
    ):
        assert forbidden not in lowered


def test_body_uses_only_neutral_supplied_sentinels():
    result = build_records_request_template(
        "NY_FOIL",
        agency_name="AGENCY-SENTINEL",
        records_description="RECORDS-SENTINEL line one\nRECORDS-SENTINEL line two",
        agency_docket_number="DOCKET-SENTINEL",
    )
    body = result["body"]

    assert body.count("AGENCY-SENTINEL") == 1
    assert body.count("DOCKET-SENTINEL") == 1
    assert body.count("RECORDS-SENTINEL") == 2
    assert "[agency or public body]" not in body
    assert "[insert agency docket or reference number, if any]" not in body
    assert "[describe the records sought" not in body


def test_florida_body_does_not_claim_fixed_statutory_day_deadline():
    result = _blank("FL_SUNSHINE")
    body = result["body"]
    lowered = body.lower()

    assert "promptly" in lowered
    assert "good faith" in lowered
    assert "no fixed statutory day deadline" in lowered
    assert not re.search(
        r"\bwithin\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"twenty|thirty)\s+(?:business\s+|working\s+|calendar\s+)?days?\b",
        lowered,
    )
    assert "no fixed statutory day deadline" in result["response_provision"]


def test_output_is_json_compatible_and_repeated_calls_are_deterministic():
    kwargs = {
        "agency_name": "Records Office",
        "records_description": "Meeting minutes and attachments for March 2026.",
        "agency_docket_number": "REF-2026-03",
    }
    first = build_records_request_template("FEDERAL_FOIA", **kwargs)
    second = build_records_request_template("FEDERAL_FOIA", **kwargs)

    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert json.loads(json.dumps(first)) == first


def test_each_call_returns_fresh_objects():
    first = _blank("SC_FOIA")
    second = _blank("SC_FOIA")

    assert first is not second
    assert first["statutory_citations"] is not second["statutory_citations"]
    assert first["statutory_citations"] == second["statutory_citations"]

    first["statutory_citations"]["access"] = "tampered"
    first["body"] = "tampered"
    assert second["statutory_citations"]["access"] == "S.C. Code s. 30-4-30(A)"
    assert second["body"] != "tampered"
    assert _blank("SC_FOIA") == second
