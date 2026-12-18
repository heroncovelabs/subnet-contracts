import copy
import json

import pytest

from subnet_contracts.sunlight.redaction_verifier import find_pii, sanitize_civic_export

# Card-shaped values are assembled from parts so no full number sits in source.
LUHN_CARD = "4111" + " 1111" * 3
NON_LUHN_CARD = "4111" + " 1111" * 2 + " 1112"


def _export():
    return {
        "docket_id": "EPA-HQ-OW-2026-0101",
        "agency_contact": {"email": "comments@epa.gov", "phone": "(202) 555-0100"},
        "comments": [
            {
                "comment_id": "EPA-HQ-OW-2026-0101-0042",
                "received": "2026-12-01",
                "body": "Reach me at commenter@example.com or 312-555-0147. SSN 123-45-6789.",
                "page_count": 3,
                "attachments": None,
            },
            {
                "comment_id": "EPA-HQ-OW-2026-0101-0043",
                "received": "2026-12-02",
                "body": "Support the proposed limits for Docket No. EPA-HQ-OW-2026-0101.",
                "page_count": 1,
                "attachments": None,
            },
        ],
    }


def _sanitize(export, **kwargs):
    kwargs.setdefault("agency_contacts", ["(202) 555-0100"])
    return sanitize_civic_export(export, **kwargs)


def _kinds(text, **kwargs):
    return [finding["kind"] for finding in find_pii(text, **kwargs)]


def test_redacts_pii_in_comment_body():
    result = _sanitize(_export())
    body = result["export"]["comments"][0]["body"]
    assert body == "Reach me at [REDACTED:EMAIL] or [REDACTED:PHONE]. SSN [REDACTED:SSN]."
    assert result["redaction_count"] == 3
    assert result["redactions_by_kind"] == {"card": 0, "email": 1, "phone": 1, "ssn": 1}
    assert result["redacted_paths"] == ["$.comments[0].body"]


def test_preserves_dockets_agency_contacts_and_other_values():
    export = _export()
    result = _sanitize(export)["export"]
    assert result["docket_id"] == "EPA-HQ-OW-2026-0101"
    assert result["agency_contact"] == {"email": "comments@epa.gov", "phone": "(202) 555-0100"}
    assert result["comments"][1] == export["comments"][1]
    assert result["comments"][0]["comment_id"] == "EPA-HQ-OW-2026-0101-0042"
    assert result["comments"][0]["page_count"] == 3
    assert result["comments"][0]["attachments"] is None


def test_does_not_mutate_input_and_is_deterministic():
    export = _export()
    original = copy.deepcopy(export)
    first = _sanitize(export)
    second = _sanitize(export)
    assert export == original
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_sanitized_export_has_no_residual_pii():
    result = _sanitize(_export())

    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)

    for text in strings(result["export"]):
        assert find_pii(text, agency_contacts=["(202) 555-0100"]) == []


def test_clean_export_reports_zero_redactions():
    export = {"docket_id": "FDA-2026-N-1234", "title": "Food Labeling", "count": 12}
    result = sanitize_civic_export(export)
    assert result == {
        "export": export,
        "redaction_count": 0,
        "redactions_by_kind": {"card": 0, "email": 0, "phone": 0, "ssn": 0},
        "redacted_paths": [],
    }


@pytest.mark.parametrize(
    "text",
    [
        "SSN: 123-45-6789",
        "ssn 123 45 6789",
        "SSN#123456789",
        "Social Security No. 123456789",
        "social security number: 123456789",
    ],
)
def test_ssn_formats(text):
    assert _kinds(text) == ["ssn"]


@pytest.mark.parametrize(
    "text",
    [
        "000-12-3456",
        "666-12-3456",
        "912-34-5678",
        "123-00-4567",
        "123-45-0000",
        "123-45 6789",
        "1234-56-7890",
        "123456789",
        "zip 20460-0001",
    ],
)
def test_ssn_lookalikes_are_kept(text):
    assert find_pii(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "(312) 555-0147",
        "(312)555-0147",
        "312-555-0147",
        "312.555.0147",
        "312 555 0147",
        "+1 312 555 0147",
        "1-312-555-0147",
    ],
)
def test_phone_formats(text):
    assert _kinds(text) == ["phone"]


@pytest.mark.parametrize(
    "text",
    ["3125550147", "112-555-0147", "312-155-0147", "Federal Register doc 2026-24512"],
)
def test_phone_lookalikes_are_kept(text):
    assert find_pii(text) == []


def test_email_and_positions():
    text = "Email first.last+civic@mail.example.org today."
    assert find_pii(text) == [{"kind": "email", "start": 6, "end": 39}]


def test_official_email_domains_and_subdomains_are_kept():
    assert find_pii("Write to rules@epa.gov or desk@ops.army.mil") == []
    assert _kinds("Write to resident@govmail.com") == ["email"]


def test_custom_official_email_domains():
    text = "Clerk: clerk@town.example.us; resident: someone@example.com"
    assert _kinds(text, official_email_domains=["town.example.us"]) == ["email"]
    assert _kinds(text, official_email_domains=[]) == ["email", "email"]


def test_agency_contact_allowlist_is_case_and_format_insensitive():
    contacts = ["Clerk@Town.Example.us", "1 (845) 555-0199"]
    text = "clerk@town.example.us, 845.555.0199, +1 845 555 0199, 845-555-0198"
    findings = find_pii(text, agency_contacts=contacts, official_email_domains=[])
    assert [text[f["start"]:f["end"]] for f in findings] == ["845-555-0198"]


def test_digits_inside_allowed_email_are_not_redacted_as_phone():
    text = "Use desk.202-555-0100@agency.gov"
    assert find_pii(text) == []


def test_card_numbers_require_luhn():
    assert _kinds(f"Card {LUHN_CARD} on file") == ["card"]
    assert _kinds(LUHN_CARD.replace(" ", "-")) == ["card"]
    assert _kinds(LUHN_CARD.replace(" ", "")) == ["card"]
    assert find_pii(f"Ref {NON_LUHN_CARD}") == []


@pytest.mark.parametrize(
    "docket",
    [
        "EPA-HQ-OW-2026-0101",
        "EPA-HQ-OW-2026-0101-0001",
        "FDA-2026-N-1234",
        "CMS-2026-0042",
    ],
)
def test_regulations_gov_ids_are_kept(docket):
    assert find_pii(f"See {docket} for details") == []


def test_labeled_docket_numbers_are_kept_even_if_ssn_shaped():
    assert find_pii("Docket No. 123-45-6789") == []
    assert find_pii("case number: 312-555-0147") == []
    assert _kinds("Docket No. 2026-17; call 312-555-0147") == ["phone"]


def test_explicit_official_dockets_are_kept():
    text = "PSC 123-45-6789 and 456-78-9012"
    assert _kinds(text, official_dockets=["PSC 123-45-6789"]) == ["ssn"]
    assert _kinds(text) == ["ssn", "ssn"]


def test_multiple_findings_are_ordered_and_replaced_in_place():
    export = ["a@example.com 312-555-0147 a@example.com", ("x", 123456789)]
    result = sanitize_civic_export(export)
    assert result["export"] == [
        "[REDACTED:EMAIL] [REDACTED:PHONE] [REDACTED:EMAIL]",
        ["x", 123456789],
    ]
    assert result["redactions_by_kind"]["email"] == 2
    assert result["redacted_paths"] == ["$[0]"]


def test_top_level_string_and_scalars():
    assert sanitize_civic_export("ssn 123-45-6789")["export"] == "ssn [REDACTED:SSN]"
    assert sanitize_civic_export(42)["export"] == 42
    assert sanitize_civic_export(None)["redaction_count"] == 0


def test_redacted_paths_are_sorted():
    export = {"b": "x@example.com", "a": ["ok", "312-555-0147"]}
    assert sanitize_civic_export(export)["redacted_paths"] == ["$.a[1]", "$.b"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"agency_contacts": "comments@epa.gov"},
        {"agency_contacts": [""]},
        {"official_dockets": [None]},
        {"official_email_domains": 5},
    ],
)
def test_invalid_options_raise(kwargs):
    with pytest.raises(ValueError):
        sanitize_civic_export({}, **kwargs)


def test_find_pii_rejects_non_string():
    with pytest.raises(ValueError):
        find_pii(b"123-45-6789")
