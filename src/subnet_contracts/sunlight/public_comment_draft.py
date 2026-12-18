"""Deterministic public-records request templates for supported jurisdictions.

:func:`build_records_request_template` builds a neutral, reusable records
request addressed to a records access office.  The ``law`` and ``citation``
fields match the citation strings used by
:mod:`subnet_contracts.sunlight.foil_clock`; ``access_citation`` and
``response_citation`` identify the public-access and agency-response
provisions of the same statute.

The function is deterministic and uses only the Python standard library.  No
clock, network access, or randomness is consulted, and every call returns
fresh JSON-compatible data.  Caller-supplied agency names, record
descriptions, and docket identifiers are treated as objective request text:
they are trimmed and preserved, never embellished with personal names,
requester identity fields, or commentary.
"""

from __future__ import annotations

import unicodedata
from typing import Any

__all__ = ["build_records_request_template"]

_MAX_AGENCY_NAME_CHARS = 200
_MAX_DOCKET_CHARS = 200
_MAX_RECORDS_DESCRIPTION_CHARS = 10_000

_AGENCY_PLACEHOLDER = "[agency or public body]"
_DOCKET_PLACEHOLDER = "[insert agency docket or reference number, if any]"
_RECORDS_PLACEHOLDER = (
    "[describe the records sought with enough detail for the records access "
    "office to identify them]"
)

# ``law`` and ``citation`` intentionally match foil_clock's jurisdiction table.
_JURISDICTIONS: dict[str, dict[str, str]] = {
    "NY_FOIL": {
        "law": "New York Freedom of Information Law",
        "citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "access_citation": "N.Y. Pub. Off. Law s. 87(2)",
        "response_citation": "N.Y. Pub. Off. Law s. 89(3)(a)",
        "access_summary": (
            "members of the public may inspect and copy agency records, "
            "subject to the exemptions provided by law"
        ),
        "response_summary": (
            "the agency must provide the record, deny the request in writing, "
            "or acknowledge receipt and state an approximate response date "
            "within five business days of receipt"
        ),
    },
    "SC_FOIA": {
        "law": "South Carolina Freedom of Information Act",
        "citation": "S.C. Code s. 30-4-30(C)",
        "access_citation": "S.C. Code s. 30-4-30(A)",
        "response_citation": "S.C. Code s. 30-4-30(C)",
        "access_summary": (
            "any person may inspect or copy public records of a public body, "
            "subject to the exemptions provided by law"
        ),
        "response_summary": (
            "the public body must notify the requester of its determination "
            "and the reasons for it within ten business days of receipt, or "
            "within twenty business days for records more than twenty-four "
            "months old"
        ),
    },
    "FL_SUNSHINE": {
        "law": "Florida Public Records Law (Sunshine Law)",
        "citation": "Fla. Stat. s. 119.07(1)(c)",
        "access_citation": "Fla. Stat. s. 119.07(1)(a)",
        "response_citation": "Fla. Stat. s. 119.07(1)(c)",
        "access_summary": (
            "every person has the right to inspect and copy public records, "
            "subject to the exemptions provided by law"
        ),
        "response_summary": (
            "the custodian must acknowledge receipt promptly and respond in "
            "good faith; the statute sets no fixed statutory day deadline for "
            "production of the requested records"
        ),
    },
    "WY_PRA": {
        "law": "Wyoming Public Records Act",
        "citation": "Wyo. Stat. s. 16-4-202(d)",
        "access_citation": "Wyo. Stat. s. 16-4-202(a)",
        "response_citation": "Wyo. Stat. s. 16-4-202(d)",
        "access_summary": (
            "any person has the right to inspect and copy public records, "
            "subject to the restrictions provided by law"
        ),
        "response_summary": (
            "the custodian must acknowledge the request within seven business "
            "days and respond to the request within thirty calendar days of "
            "receipt"
        ),
    },
    "FEDERAL_FOIA": {
        "law": "Freedom of Information Act",
        "citation": "5 U.S.C. s. 552(a)(6)",
        "access_citation": "5 U.S.C. s. 552(a)(3)(A)",
        "response_citation": "5 U.S.C. s. 552(a)(6)(A)(i)",
        "access_summary": (
            "agency records that are reasonably described in a request must be "
            "made promptly available, subject to the exemptions provided by law"
        ),
        "response_summary": (
            "the agency must determine within twenty working days of receipt "
            "whether to comply with the request and must notify the requester "
            "of that determination and the reasons for it, subject to any "
            "extension permitted by the statute"
        ),
    },
}


def _jurisdiction(value: Any) -> tuple[str, dict[str, str]]:
    if not isinstance(value, str):
        raise ValueError(
            f"jurisdiction: must be a string, got {type(value).__name__}"
        )
    key = value.strip().upper()
    if not key:
        raise ValueError("jurisdiction: must not be blank")
    if key not in _JURISDICTIONS:
        supported = ", ".join(sorted(_JURISDICTIONS))
        raise ValueError(
            f"jurisdiction: unknown jurisdiction {value!r}; "
            f"expected one of: {supported}"
        )
    return key, _JURISDICTIONS[key]


def _text(
    value: Any,
    label: str,
    *,
    max_chars: int,
    multiline: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    if any(
        unicodedata.category(char) == "Cc"
        and not (multiline and char in ("\n", "\t"))
        for char in text
    ):
        raise ValueError(f"{label}: must not contain control characters")
    if len(text) > max_chars:
        raise ValueError(f"{label}: must be at most {max_chars} characters")
    return text


def _optional_text(
    value: Any,
    label: str,
    *,
    max_chars: int,
    multiline: bool = False,
) -> str | None:
    if value is None:
        return None
    return _text(value, label, max_chars=max_chars, multiline=multiline)


def _alias(
    primary: str | None,
    alias: str | None,
    label: str,
    alias_label: str,
) -> str | None:
    if primary is not None and alias is not None:
        raise ValueError(
            f"{label}: supply only one of {label} or {alias_label}"
        )
    return primary if primary is not None else alias


def _subject(law: str, agency: str | None, docket: str | None) -> str:
    subject = f"Public records request under the {law}"
    if agency is not None:
        subject = f"Public records request to {agency} under the {law}"
    if docket is not None:
        subject = f"{subject} (Docket {docket})"
    return subject


def _body(
    spec: dict[str, str],
    agency: str | None,
    docket: str | None,
    records_description: str | None,
) -> str:
    agency_line = agency if agency is not None else _AGENCY_PLACEHOLDER
    docket_line = docket if docket is not None else _DOCKET_PLACEHOLDER
    records = (
        records_description
        if records_description is not None
        else _RECORDS_PLACEHOLDER
    )
    paragraphs = [
        f"To: Records Access Office, {agency_line}\n"
        f"Re: Public records request under the {spec['law']}\n"
        f"Agency docket/reference number: {docket_line}",
        f"Records requested:\n{records}",
        "Preferred format:\n"
        "Please provide the requested records in electronic format, such as PDF "
        "or the native file format, by email or through an online records "
        "portal where available.",
        "Fees:\n"
        "Please provide advance notice of any applicable search, review, "
        "copying, or delivery fees permitted by law and an itemized estimate "
        "before costs are incurred, so that the scope of the request or the "
        "fees may be reviewed.",
        "Statutory basis and response:\n"
        f"This request is made under {spec['access_citation']}, which provides "
        f"that {spec['access_summary']}. Under {spec['response_citation']}, "
        f"{spec['response_summary']}.",
        "Severability:\n"
        "If any portion of the requested records is exempt from disclosure, "
        "please release all reasonably segregable nonexempt material and "
        "provide a written explanation of the legal basis for each redaction "
        "or withholding. The remainder of the request should proceed without "
        "delay.",
        "Thank you for your assistance with this request.",
    ]
    return "\n\n".join(paragraphs)


def build_records_request_template(
    jurisdiction: str,
    *,
    agency_name: str | None = None,
    records_description: str | None = None,
    agency_docket_number: str | None = None,
    public_body: str | None = None,
    docket_number: str | None = None,
) -> dict[str, Any]:
    """Build a neutral records-request template for ``jurisdiction``.

    ``jurisdiction`` is matched case-insensitively after surrounding
    whitespace is removed and must be one of ``NY_FOIL``, ``SC_FOIA``,
    ``FL_SUNSHINE``, ``WY_PRA`` or ``FEDERAL_FOIA``.

    Optional keyword text fields are trimmed and must be non-empty strings
    without disallowed control characters.  ``records_description`` accepts
    ordinary multiline text and tabs, with CRLF/CR normalized to LF;
    ``agency_name`` and ``agency_docket_number`` remain single-line.
    ``agency_name`` (``public_body`` is an alias),
    ``records_description`` and ``agency_docket_number`` (``docket_number``
    is an alias) are preserved exactly apart from that trimming and newline
    normalization.  Omitted values remain ``None`` and the body carries explicit
    fill-in placeholders.  Supplying both a field and its alias raises
    :class:`ValueError`.

    The returned dict is JSON-compatible and contains the exact ``law`` and
    ``citation`` labels used by :mod:`foil_clock`, plus ``access_citation``,
    ``response_citation``, ``agency_docket_number``, ``records_description``,
    ``subject``, ``body`` and ``request_text`` (``body`` and ``request_text``
    are identical).  ``FL_SUNSHINE`` text states that Florida law sets no
    fixed statutory day deadline.
    """
    key, spec = _jurisdiction(jurisdiction)
    agency = _alias(agency_name, public_body, "agency_name", "public_body")
    docket = _alias(
        agency_docket_number,
        docket_number,
        "agency_docket_number",
        "docket_number",
    )
    agency = _optional_text(
        agency, "agency_name", max_chars=_MAX_AGENCY_NAME_CHARS
    )
    docket = _optional_text(
        docket, "agency_docket_number", max_chars=_MAX_DOCKET_CHARS
    )
    description = _optional_text(
        records_description,
        "records_description",
        max_chars=_MAX_RECORDS_DESCRIPTION_CHARS,
        multiline=True,
    )

    body = _body(spec, agency, docket, description)
    return {
        "jurisdiction": key,
        "law": spec["law"],
        "citation": spec["citation"],
        "access_citation": spec["access_citation"],
        "response_citation": spec["response_citation"],
        "statutory_citations": {
            "access": spec["access_citation"],
            "response": spec["response_citation"],
        },
        "access_provision": spec["access_summary"],
        "response_provision": spec["response_summary"],
        "agency_name": agency,
        "agency_docket_number": docket,
        "records_description": description,
        "subject": _subject(spec["law"], agency, docket),
        "body": body,
        "request_text": body,
    }
