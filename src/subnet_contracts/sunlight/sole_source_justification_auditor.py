"""Deterministic audit of sole-source procurement justifications (Sunlight).

The public entry point is :func:`audit_sole_source_justifications`, also
exported under its CamelCase name :func:`auditSoleSourceJustifications`.  A
sole-source procurement -- an award made without competitive bidding -- is
expected to be supported by a written justification that states each of the
rationale elements a reviewer looks for.  This module checks, for every
justification in a batch, which required elements are documented and reports a
stable, sorted list of :class:`JustificationFinding` values naming every
element that is absent.  A fully documented justification produces no finding.
Only the recorded text is examined; no judgement about the agency, the vendor
or any official is made.  Only Python standard library modules are used, and
the audit performs no network, clock or filesystem access.

Justifications
--------------
``justifications`` is an iterable of mappings (any iterable is accepted; a
mapping, string, bytes or bytearray object is rejected).  Each mapping
describes one sole-source justification:

* ``justification_id`` (required, non-empty string): stable identifier of the
  justification.  Surrounding whitespace is ignored and the identifier must be
  unique within the batch.  When it is absent or unusable, ``finding_id`` falls
  back to the justification's zero-based position in the batch so the findings
  can still be told apart and the justification is still audited;
* ``procurement_id`` / ``solicitation_id`` (optional): the procurement or
  solicitation the justification belongs to, copied into the finding and used
  as ``finding_id`` when no usable ``justification_id`` exists
  (``procurement_id`` wins);
* ``agency``, ``vendor`` (optional): the awarding agency and the proposed
  vendor, copied into the finding when present;
* any other non-``None`` value is a candidate element value (see below).

The keys in :data:`REFERENCE_FIELDS` (``justification_id``, ``procurement_id``,
``solicitation_id``, ``agency``, ``vendor``, ``awardee``, ``contractor``) are
descriptive references: they are never read as an element value, and their
text is never inspected for element keywords.  Any key that names an element
belongs to that element alone and is never read for the keywords of another
element.

Required elements
-----------------
The rationale elements are, in the order of :data:`REQUIRED_ELEMENTS`:

* ``"justification_rationale"`` -- why the procurement is needed at all;
* ``"sole_source_basis"`` -- the legal or factual basis authorizing an award
  without competition, for example ``"sole_source"``, ``"only_one_source"``
  or ``"unique_provider"``;
* ``"exclusivity_evidence"`` -- the facts that support the claim, for example
  ``"sole"``, ``"unique"``, ``"only"``, ``"exclusive"``, ``"proprietary"``,
  ``"patent"``, ``"no_other"`` or ``"market_research"``;
* ``"market_research"`` -- the market survey or vendor outreach performed;
* ``"cost_analysis"`` -- the cost or price reasonableness analysis;
* ``"conflict_of_interest"`` -- the conflict-of-interest review;
* ``"approval_authority"`` -- the approving official or authority and the
  recorded approval.

:data:`ELEMENT_ALIASES` lists the accepted names for each element (snake_case,
kebab-case, space- or CamelCase; compared case-insensitively after collapsing
whitespace, with underscores and hyphens read as spaces) and
:data:`ELEMENT_KEYWORDS` the keywords each element is recognized by when the
rationale is carried as free text.  A spelling is an *element key* when it is
listed in the element's aliases or is the element name written as words
(``"market research"``, ``"Justification Rationale"``).

An element is *documented* when a mapping has a non-``None`` top-level entry
under one of its element keys (the entry itself need not be true; a list,
tuple or set counts only when it holds at least one item; every other
non-``None`` value counts), or when some other string value -- free text or a
mapping of merged labels, for example a ``"rationale"`` or ``"body"`` key --
names one of its keywords as a whole word or whole phrase.  An absent,
``None``, ``""`` or whitespace-only element records nothing.

Element keys are read by name only, so a key that is present but empty
(``"market_research": ""``) does not document its own element.  A top-level
list or tuple whose items all name elements (for example ``"elements":
["rationale", "approval"]``) documents exactly the elements its items name;
its items are never read for keywords, and the list itself documents nothing
else.  Any other non-text value documents no element; a boolean in particular
is not a substitute for writing the element down.

Findings
--------
Each missing element of each justification becomes one
:class:`JustificationFinding` with ``code`` :data:`FINDING_MISSING_ELEMENT`,
``element`` set to the element name and ``message`` of the form
``"justification is missing required element: market_research"``.  ``field``
is the element name as well, ``justification_id`` is the identifier or
``None`` when none was usable, and ``finding_id`` falls back to
``procurement_id`` / ``solicitation_id`` and then to ``"#<index>"``.  A
``justification_id`` that is ``None`` or a blank string counts as absent; any
other non-string value also gets one ``invalid_justification_id`` finding
(``element`` and ``justification_id`` ``None``).  A
batch-level finding with ``code`` :data:`FINDING_DUPLICATE_JUSTIFICATION_ID`
(``justification_id``, ``finding_id`` and ``element`` all ``None``, and the
repeated identifier quoted in the message) is reported once for each
identifier carried by more than one mapping.

Findings are sorted by ``(justification_id or "", finding_id or "",
element or "", code, message)``.  They are frozen dataclasses; the ``flagged``
property is ``True`` for every finding that names a missing document, which
covers each unjustified element.  :func:`findings_to_dicts` renders findings
as plain, JSON-ready mappings.  The inputs are never mutated, and the same
batch always produces the same findings regardless of input order except
where the positional fallback names a justification without an identifier.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ELEMENT_ALIASES",
    "ELEMENT_APPROVAL_AUTHORITY",
    "ELEMENT_CONFLICT_OF_INTEREST",
    "ELEMENT_COST_ANALYSIS",
    "ELEMENT_EXCLUSIVITY_EVIDENCE",
    "ELEMENT_JUSTIFICATION_RATIONALE",
    "ELEMENT_KEYWORDS",
    "ELEMENT_MARKET_RESEARCH",
    "ELEMENT_SOLE_SOURCE_BASIS",
    "ELEMENTS",
    "FINDING_CODES",
    "FINDING_DUPLICATE_JUSTIFICATION_ID",
    "FINDING_INVALID_JUSTIFICATION_ID",
    "FINDING_MISSING_ELEMENT",
    "IDENTIFIER_FIELDS",
    "REFERENCE_FIELDS",
    "REQUIRED_ELEMENTS",
    "JustificationFinding",
    "auditSoleSourceJustifications",
    "audit_sole_source_justifications",
    "findings_to_dicts",
]

ELEMENT_JUSTIFICATION_RATIONALE = "justification_rationale"
ELEMENT_SOLE_SOURCE_BASIS = "sole_source_basis"
ELEMENT_EXCLUSIVITY_EVIDENCE = "exclusivity_evidence"
ELEMENT_MARKET_RESEARCH = "market_research"
ELEMENT_COST_ANALYSIS = "cost_analysis"
ELEMENT_CONFLICT_OF_INTEREST = "conflict_of_interest"
ELEMENT_APPROVAL_AUTHORITY = "approval_authority"

REQUIRED_ELEMENTS: tuple[str, ...] = (
    ELEMENT_JUSTIFICATION_RATIONALE,
    ELEMENT_SOLE_SOURCE_BASIS,
    ELEMENT_EXCLUSIVITY_EVIDENCE,
    ELEMENT_MARKET_RESEARCH,
    ELEMENT_COST_ANALYSIS,
    ELEMENT_CONFLICT_OF_INTEREST,
    ELEMENT_APPROVAL_AUTHORITY,
)
ELEMENTS = REQUIRED_ELEMENTS

FINDING_MISSING_ELEMENT = "missing_element"
FINDING_INVALID_JUSTIFICATION_ID = "invalid_justification_id"
FINDING_DUPLICATE_JUSTIFICATION_ID = "duplicate_justification_id"
FINDING_CODES = (
    FINDING_MISSING_ELEMENT,
    FINDING_INVALID_JUSTIFICATION_ID,
    FINDING_DUPLICATE_JUSTIFICATION_ID,
)

IDENTIFIER_FIELDS: tuple[str, ...] = ("procurement_id", "solicitation_id")
REFERENCE_FIELDS: tuple[str, ...] = (
    "justification_id",
    *IDENTIFIER_FIELDS,
    "agency",
    "vendor",
    "awardee",
    "contractor",
)

# Alternate spellings of each element name.  Matching splits CamelCase,
# collapses whitespace, ignores case and reads underscores and hyphens as
# spaces; the element names written as words ("market research") are element
# keys too.
ELEMENT_ALIASES: dict[str, tuple[str, ...]] = {
    ELEMENT_JUSTIFICATION_RATIONALE: (
        "justification",
        "justification_basis",
        "justification_need",
        "rationale",
        "rationale_statement",
        "rationale_summary",
        "need",
        "statement_of_need",
        "public_need",
        "procurement_need",
        "background",
    ),
    ELEMENT_SOLE_SOURCE_BASIS: (
        "basis",
        "basis_for_sole_source",
        "sole_source",
        "sole_source_determination",
        "sole_source_type",
        "single_source",
        "single_source_basis",
        "noncompetitive_basis",
        "statutory_authority",
        "legal_authority",
        "authority",
        "authorities",
        "sole_source_authority",
        "procurement_method",
    ),
    ELEMENT_EXCLUSIVITY_EVIDENCE: (
        "exclusivity",
        "sole_source_evidence",
        "unique_provider",
        "uniqueness",
        "uniqueness_evidence",
        "only_source",
        "only_one_source",
        "one_source",
        "no_other_source",
        "supporting_facts",
        "supporting_evidence",
    ),
    ELEMENT_MARKET_RESEARCH: (
        "market",
        "market_analysis",
        "market_survey",
        "market_study",
        "market_research_report",
        "vendor_outreach",
        "sources_sought",
        "sources_sought_notice",
    ),
    ELEMENT_COST_ANALYSIS: (
        "cost",
        "cost_estimate",
        "cost_reasonableness",
        "price_analysis",
        "price_reasonableness",
        "fair_and_reasonable_price",
        "price_justification",
        "pricing_analysis",
        "cost_justification",
    ),
    ELEMENT_CONFLICT_OF_INTEREST: (
        "conflict",
        "conflict_of_interest_review",
        "conflict_of_interest_disclosure",
        "conflicts",
        "coi",
        "coi_review",
        "coi_disclosure",
    ),
    ELEMENT_APPROVAL_AUTHORITY: (
        "approval",
        "approving_authority",
        "approving_official",
        "authorizing_official",
        "approval_record",
        "approval_recorded",
        "approval_date",
        "approved_by",
        "signatory",
        "approvals",
        "signatures",
    ),
}

# Keywords are whole words or whole phrases; they are recognized in free text
# after lower-casing, collapsing whitespace and reading underscores and
# hyphens as spaces.  A keyword list holds only words distinctive of its own
# element, so text such as "not a sole source" or "no approval" does not
# document the element it mentions: the audit records whether an element is
# documented, not whether the claim expressed is favourable.
ELEMENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    ELEMENT_JUSTIFICATION_RATIONALE: (
        "justification",
        "rationale",
        "need",
        "needed",
        "necessity",
        "statement of need",
        "public need",
        "purpose",
    ),
    ELEMENT_SOLE_SOURCE_BASIS: (
        "sole source basis",
        "sole source determination",
        "sole source",
        "single source",
        "noncompetitive",
        "only one source",
        "statutory authority",
        "legal authority",
    ),
    ELEMENT_EXCLUSIVITY_EVIDENCE: (
        "exclusivity evidence",
        "unique provider",
        "sole",
        "unique",
        "only",
        "exclusive",
        "exclusivity",
        "proprietary",
        "patent",
        "patented",
        "copyright",
        "copyrighted",
        "no other",
        "only one",
        "one of a kind",
        "compatibility",
    ),
    ELEMENT_MARKET_RESEARCH: (
        "market research",
        "market survey",
        "market analysis",
        "vendor outreach",
        "sources sought",
    ),
    ELEMENT_COST_ANALYSIS: (
        "cost reasonableness",
        "cost analysis",
        "cost estimate",
        "price reasonableness",
        "price analysis",
        "reasonable price",
        "fair and reasonable",
        "fair market value",
        "cost",
        "pricing",
        "price",
        "reasonableness",
    ),
    ELEMENT_CONFLICT_OF_INTEREST: (
        "conflict of interest review",
        "conflict of interest disclosure",
        "conflict of interest",
        "conflicts of interest",
        "no conflicts",
        "no conflict",
        "conflict",
        "coi",
        "disclosure",
    ),
    ELEMENT_APPROVAL_AUTHORITY: (
        "approval authority",
        "approving authority",
        "approval",
        "approved",
        "approve",
        "approver",
        "approving",
        "authorized",
        "signature",
        "signed",
        "signatory",
    ),
}

_NON_ALNUM_RUN = re.compile(r"[^a-z0-9]+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _collapse(value: str) -> str:
    """Collapse runs of whitespace and strip the ends."""
    return " ".join(value.split())


def _split_camel_case(value: str) -> str:
    """Split CamelCase into space separated words ("PriceAnalysis" -> "Price Analysis")."""
    return _CAMEL_BOUNDARY.sub(" ", value)


def _spelling_key(value: str) -> str:
    """Normalize a field name or spelling for element-key lookup.

    CamelCase is split into words, underscores and hyphens read as spaces,
    and case is ignored, so ``"priceAnalysis"``, ``"price_analysis"`` and
    ``"Price-Analysis"`` are the same key.
    """
    return _collapse(_split_camel_case(value)).lower().replace("_", " ").replace("-", " ")


def _keyword_key(value: str) -> str:
    """Normalize free text for keyword matching.

    Letters are lower-cased, underscores and hyphens become spaces, and every
    other run of punctuation or whitespace becomes a single space, so whole
    words are compared across punctuation ("market research; cost analysis")
    and phrases match however they are spaced.
    """
    return _NON_ALNUM_RUN.sub(" ", value.lower()).strip()


def _build_element_keys() -> dict[str, str]:
    keys: dict[str, str] = {}
    for element in REQUIRED_ELEMENTS:
        for spelling in (element, *ELEMENT_ALIASES[element]):
            normalized = _spelling_key(spelling)
            if not normalized or normalized in _RESERVED_KEYS:
                continue
            if normalized in keys and keys[normalized] != element:
                raise AssertionError(f"element key {spelling!r} is ambiguous")
            keys[normalized] = element
    return keys


def _build_keyword_patterns() -> dict[str, tuple[re.Pattern[str], ...]]:
    patterns: dict[str, tuple[re.Pattern[str], ...]] = {}
    for element in REQUIRED_ELEMENTS:
        compiled: list[re.Pattern[str]] = []
        seen: set[str] = set()
        for phrase in ELEMENT_KEYWORDS[element]:
            normalized = _keyword_key(phrase)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            body = r" +".join(re.escape(part) for part in normalized.split(" "))
            compiled.append(re.compile(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])"))
        patterns[element] = tuple(compiled)
    return patterns


_RESERVED_KEYS: frozenset[str] = frozenset(_spelling_key(field) for field in REFERENCE_FIELDS)
_ELEMENT_KEYS: dict[str, str] = _build_element_keys()
_KEYWORD_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = _build_keyword_patterns()


def _element_key(value: Any) -> str | None:
    """Return the element a mapping key or field name names, else ``None``."""
    if not isinstance(value, str):
        return None
    normalized = _spelling_key(value)
    if not normalized or normalized in _RESERVED_KEYS:
        return None
    return _ELEMENT_KEYS.get(normalized)


def _elements_in_text(text: str) -> set[str]:
    """Return every element whose keyword occurs in ``text`` as a whole word."""
    lowered = _keyword_key(text)
    if not lowered:
        return set()
    return {
        element
        for element, patterns in _KEYWORD_PATTERNS.items()
        if any(pattern.search(lowered) for pattern in patterns)
    }


def _element_names_in_sequence(value: Any) -> set[str] | None:
    """Return the elements named by a list/tuple of element names, or ``None``.

    ``None`` means the value is not a non-empty list or tuple whose items all
    name an element; such a value is read for keywords instead.
    """
    if not isinstance(value, (list, tuple)) or not value:
        return None
    named: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            return None
        element = _element_key(item)
        if element is None:
            return None
        named.add(element)
    return named


def _documents_something(value: Any) -> bool:
    """True for a value that fairly counts as writing an element down.

    ``None``, ``""``/whitespace and empty containers record nothing, and a
    boolean is not text and records nothing either.  A non-empty list, tuple
    or set counts when at least one item is itself a value that documents
    something.
    """
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (bytes, bytearray)):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_documents_something(item) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_documents_something(item) for item in value)
    return True


def _elements_in_value(value: Any, *, top_level: bool) -> set[str]:
    """Return the elements a non-reference value names when read for keywords."""
    if value is None or isinstance(value, bool):
        return set()
    if isinstance(value, str):
        if top_level:
            named = _element_names_in_sequence(value)
            if named is not None:
                return named
        return _elements_in_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _elements_in_text(value.decode("utf-8", "ignore"))
    if isinstance(value, Mapping):
        found: set[str] = set()
        for key, item in value.items():
            if isinstance(key, str):
                if _spelling_key(key) in _RESERVED_KEYS:
                    continue
                element = _element_key(key)
                if element is not None:
                    # A label key names its element when it carries a value;
                    # its text is never read for other elements' keywords.
                    if _documents_something(item):
                        found.add(element)
                    continue
            found |= _elements_in_value(item, top_level=False)
        return found
    if isinstance(value, (list, tuple, set, frozenset)):
        found = set()
        for item in value:
            found |= _elements_in_value(item, top_level=False)
        return found
    return set()


def _documented_elements(justification: Mapping[str, Any]) -> set[str]:
    """Return the elements a justification documents, in any valid form."""
    documented: set[str] = set()

    for key, value in justification.items():
        if not isinstance(key, str):
            continue
        element = _element_key(key)
        if element is None:
            continue
        named = _element_names_in_sequence(value)
        if named is not None:
            # A list of element names documents exactly what it names.
            documented |= named
        elif _documents_something(value):
            documented.add(element)

    for key, value in justification.items():
        if not isinstance(key, str):
            continue
        if _spelling_key(key) in _RESERVED_KEYS:
            continue
        if _element_key(key) is not None:
            # Element keys are read by name only: an empty or false value
            # must not fall through to keyword matching.
            continue
        named = _element_names_in_sequence(value)
        if named is not None:
            documented |= named
            continue
        documented |= _elements_in_value(value, top_level=True)

    return documented


def _clean_reference(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return _collapse(value) or None
    return str(value)


def _clean_justification_id(value: Any) -> str | None:
    if isinstance(value, str):
        return _collapse(value) or None
    return None


def _sort_key(finding: JustificationFinding) -> tuple[str, str, str, str, str]:
    return (
        finding.justification_id or "",
        finding.finding_id or "",
        finding.element or "",
        finding.code,
        finding.message,
    )


@dataclass(frozen=True)
class JustificationFinding:
    """One deterministic observation about a justification or the batch.

    ``element`` is the missing required element for a ``missing_element``
    finding and ``None`` for a batch-level finding.  ``justification_id`` is
    the identifier of the justification (``None`` when none was usable) and
    ``finding_id`` is a stable identifier that falls back to the procurement
    or solicitation identifier and then to the input position.
    """

    code: str
    message: str
    element: str | None = None
    justification_id: str | None = None
    finding_id: str | None = None
    procurement_id: str | None = None
    agency: str | None = None
    vendor: str | None = None

    @property
    def field(self) -> str:
        """The field the finding is about: the element, or the identifier."""
        return self.element or "justification_id"

    @property
    def flagged(self) -> bool:
        """True for a finding that names a missing required element."""
        return self.code == FINDING_MISSING_ELEMENT

    def to_dict(self) -> dict[str, Any]:
        """Render the finding as a plain, JSON-ready mapping."""
        return {
            "code": self.code,
            "message": self.message,
            "element": self.element,
            "field": self.field,
            "justification_id": self.justification_id,
            "finding_id": self.finding_id,
            "procurement_id": self.procurement_id,
            "agency": self.agency,
            "vendor": self.vendor,
            "flagged": self.flagged,
        }


def findings_to_dicts(findings: Iterable[JustificationFinding]) -> list[dict[str, Any]]:
    """Render ``findings`` as plain, JSON-ready mappings in the given order."""
    return [finding.to_dict() for finding in findings]


def _audit_justification(
    justification: Mapping[str, Any], index: int
) -> tuple[str | None, list[JustificationFinding]]:
    raw_id = justification.get("justification_id")
    justification_id = _clean_justification_id(raw_id)
    procurement_id = _clean_reference(justification.get("procurement_id"))
    if procurement_id is None:
        procurement_id = _clean_reference(justification.get("solicitation_id"))
    agency = _clean_reference(justification.get("agency"))
    vendor = _clean_reference(justification.get("vendor"))
    finding_id = justification_id or procurement_id or f"#{index}"

    findings: list[JustificationFinding] = []
    absent_or_blank = raw_id is None or (isinstance(raw_id, str) and not raw_id.strip())
    if justification_id is None and not absent_or_blank:
        findings.append(
            JustificationFinding(
                code=FINDING_INVALID_JUSTIFICATION_ID,
                message=(
                    f"justification_id must be a non-empty string, got {raw_id!r}; "
                    f"finding_id falls back to {finding_id!r}"
                ),
                justification_id=None,
                finding_id=finding_id,
                procurement_id=procurement_id,
                agency=agency,
                vendor=vendor,
            )
        )

    documented = _documented_elements(justification)
    for element in REQUIRED_ELEMENTS:
        if element in documented:
            continue
        findings.append(
            JustificationFinding(
                code=FINDING_MISSING_ELEMENT,
                message=f"justification is missing required element: {element}",
                element=element,
                justification_id=justification_id,
                finding_id=finding_id,
                procurement_id=procurement_id,
                agency=agency,
                vendor=vendor,
            )
        )
    return justification_id, findings


def audit_sole_source_justifications(
    justifications: Iterable[Mapping[str, Any]],
) -> list[JustificationFinding]:
    """Audit sole-source ``justifications`` for required rationale elements.

    Returns one missing-element finding per absent rationale element, sorted
    by ``(justification_id, finding_id, element, code, message)``, plus one
    ``invalid_justification_id`` finding per unusable identifier and one
    ``duplicate_justification_id`` finding per repeated identifier; an empty
    list means every justification documents every required element.  The
    inputs are never mutated.
    """
    if isinstance(justifications, (Mapping, str, bytes, bytearray)) or not isinstance(
        justifications, Iterable
    ):
        raise TypeError("justifications must be an iterable of mappings")

    findings: list[JustificationFinding] = []
    counts: dict[str, int] = {}
    procurement_by_id: dict[str, str | None] = {}
    for index, justification in enumerate(justifications):
        if not isinstance(justification, Mapping):
            raise TypeError(
                f"justification {index} must be a mapping, got {type(justification).__name__}"
            )
        justification_id, item_findings = _audit_justification(justification, index)
        findings.extend(item_findings)
        if justification_id is not None:
            counts[justification_id] = counts.get(justification_id, 0) + 1
            if justification_id not in procurement_by_id:
                procurement_id = _clean_reference(justification.get("procurement_id"))
                if procurement_id is None:
                    procurement_id = _clean_reference(justification.get("solicitation_id"))
                procurement_by_id[justification_id] = procurement_id

    for justification_id in sorted(counts):
        count = counts[justification_id]
        if count > 1:
            findings.append(
                JustificationFinding(
                    code=FINDING_DUPLICATE_JUSTIFICATION_ID,
                    message=(
                        f"justification_id {justification_id!r} appears {count} times; "
                        "identifiers must be unique"
                    ),
                    procurement_id=procurement_by_id.get(justification_id),
                )
            )

    findings.sort(key=_sort_key)
    return findings


#: CamelCase spelling used by the packet and by sibling Sunlight auditors;
#: it is the same function as :func:`audit_sole_source_justifications`.
auditSoleSourceJustifications = audit_sole_source_justifications
