"""Extract structured agenda items from plain-text Planning Board packets.

Sunlight on Government module for the agenda packets municipal Planning
Boards publish ahead of a meeting.  Each numbered agenda item is reduced to a
:class:`PacketItem` holding the application/case number, the parcel's
section-block-lot (SBL) tax map identifier, the applicant and applicant type,
the SEQR classification, the public hearing date and any attached document
links.  Only the Python standard library is used and parsing is fully
deterministic (no "today" lookups, no network access).

Recognized input
----------------
::

    TOWN OF RIVERTON PLANNING BOARD
    Meeting of March 4, 2027

    1. Smith Minor Subdivision
       Application No. PB-2027-003
       SBL: 45.18-2-33
       Applicant: Smith Family Trust
       SEQR: Type II action
       Public Hearing: March 4, 2027
       Attachments: https://town.example/pb/smith-plat.pdf, narrative.pdf

* Items start at lines such as ``1.``, ``2)``, ``3a.`` or ``Item 4:``; the
  rest of that line is the item title.  Text before the first item is the
  packet header, whose first date is taken as the meeting date.  A packet
  without numbered items yields no items.
* Dates: ``March 4, 2027``, ``Mar. 4th 2027``, ``3/4/2027`` (month first)
  and ``2027-03-04``.  Impossible dates are ignored.

Extraction confidence
---------------------
``PacketItem.confidence`` maps each extracted field to how it was found:

* ``"official_id"``: the value is printed under its own label, for example
  ``Application No. PB-2027-003``, ``SBL: 45.18-2-33``, ``Section 12 Block 3
  Lot 4``, ``Applicant Type: Business``, ``SEQR: Type II`` or ``Public
  Hearing: March 4, 2027``.
* ``"inferred_match"``: the value was derived from unlabeled text and must
  not be presented as an official record: a bare case-number-shaped token
  (``PB-2027-003``), a bare SBL with a decimal section (``45.18-2-33``), an
  applicant type guessed from the applicant's name, ``Type I action`` with
  no SEQR label, or the meeting date for an item that only mentions a
  public hearing.

Fields that were not found are ``None`` and absent from ``confidence``.
Document links are absolute ``http(s)`` URLs plus bare file names with a
document extension, which are resolved against ``source_url``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional
from urllib.parse import urljoin

__all__ = [
    "APPLICANT_TYPES",
    "LINK_BASES",
    "SEQR_CLASSIFICATIONS",
    "PacketItem",
    "parse_planning_packet_text",
]

LINK_BASES = ("official_id", "inferred_match")
APPLICANT_TYPES = ("municipal", "nonprofit", "trust", "business", "individual")
SEQR_CLASSIFICATIONS = ("type_i", "type_ii", "unlisted")

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_NAME = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_DATE = (
    rf"(?:\b(?P<month>{_MONTH_NAME})\b\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year>\d{{4}})\b"
    r"|(?<![\w/-])(?P<num_month>\d{1,2})/(?P<num_day>\d{1,2})/(?P<num_year>\d{4})(?![\w/-])"
    r"|(?<![\w/-])(?P<iso_year>\d{4})-(?P<iso_month>\d{2})-(?P<iso_day>\d{2})(?![\w/-]))"
)
_DATE_RE = re.compile(_DATE, re.IGNORECASE)
_HEARING_DATE_RE = re.compile(
    rf"\b(?:public\s+hearing|hearing\s+date)\b[^.;]{{0,60}}?{_DATE}", re.IGNORECASE
)
_HEARING_MENTION_RE = re.compile(r"\bpublic\s+hearing\b", re.IGNORECASE)

_ITEM_RE = re.compile(
    r"^\s*(?:item\s+(?P<labeled>\d{1,3}[a-z]?)\s*[.:)-]|(?P<bare>\d{1,3}[a-z]?)[.)])"
    r"\s+(?P<title>\S.*)$",
    re.IGNORECASE,
)

_ID = r"(?=[A-Z0-9./-]*\d)[A-Z0-9](?:[A-Z0-9./-]*[A-Z0-9])?"
_CASE_LABEL_RE = re.compile(
    r"\b(?:application|case|file|project|planning\s+board|pb)\s*"
    rf"(?:no\b\.?|number\b|id\b|#)\s*[:#]?\s*(?P<id>{_ID})",
    re.IGNORECASE,
)
_CASE_BARE_RE = re.compile(r"\b[A-Z]{2,5}[-#]?\d{2,4}-\d{1,4}[A-Z]?\b")

_SBL = r"\d{1,4}(?:\.\d{0,4})?-\d{1,4}-\d{1,4}(?:\.\d{1,4})?"
_SBL_LABEL_RE = re.compile(
    r"\b(?:s[./-]?\s?b[./-]?\s?l\.?|section[-\s]block[-\s]lot|tax\s+(?:map|parcel))"
    rf"(?:\s+(?:no\b\.?|number\b|id\b)|\s*#)?\s*[:#]?\s*(?P<sbl>{_SBL})(?![\d.-])",
    re.IGNORECASE,
)
_SBL_PROSE_RE = re.compile(
    r"\bsection\s+(?P<section>\d{1,4}(?:\.\d{1,4})?),?\s+block\s+(?P<block>\d{1,4}),?"
    r"\s+lot\s+(?P<lot>\d{1,4}(?:\.\d{1,4})?)\b",
    re.IGNORECASE,
)
_SBL_BARE_RE = re.compile(r"(?<![\w.-])\d{1,4}\.\d{0,4}-\d{1,4}-\d{1,4}(?:\.\d{1,4})?(?![\w.-])")

_APPLICANT_RE = re.compile(
    r"^(?:owner\s*/\s*)?applicant(?:\s*/\s*owner)?\s*:\s*(?P<name>.+)$", re.IGNORECASE
)
_APPLICANT_TYPE_RE = re.compile(r"^applicant\s+type\s*:\s*(?P<value>.+)$", re.IGNORECASE)
_APPLICANT_TYPE_CUES = (
    ("municipal", re.compile(
        r"\b(?:municipal|government|(?:town|city|village|county|state)\s+of"
        r"|(?:school|fire|water|sewer)\s+district|authority)\b",
        re.IGNORECASE,
    )),
    ("nonprofit", re.compile(
        r"\b(?:non-?profit|not[-\s]for[-\s]profit|church|synagogue|temple|mosque"
        r"|congregation|foundation|association|society)\b",
        re.IGNORECASE,
    )),
    ("trust", re.compile(r"\b(?:trusts?|trustees?|estate\s+of)\b", re.IGNORECASE)),
    ("business", re.compile(
        r"\b(?:business|commercial|corporate|l\.?l\.?c|inc|incorporated|corp"
        r"|corporation|company|co|l\.?l?\.?p|ltd|pllc)\b",
        re.IGNORECASE,
    )),
    ("individual", re.compile(r"\b(?:individual|private|homeowners?|resident)\b", re.IGNORECASE)),
)

_SEQR_CLASS = r"(?:type\s+(?P<level>ii|i|2|1)|(?P<unlisted>unlisted))\b"
_SEQR_LABEL_RE = re.compile(
    r"\b(?:seqra?|environmental\s+(?:review|classification|status))\b"
    rf"[^.;]{{0,40}}?{_SEQR_CLASS}",
    re.IGNORECASE,
)
_SEQR_ACTION_RE = re.compile(rf"\b{_SEQR_CLASS}\s+action\b", re.IGNORECASE)

_URL_RE = re.compile(r"https?://[^\s<>\"',;]+", re.IGNORECASE)
_FILE_RE = re.compile(
    r"(?<![\w./-])[\w][\w./-]*\.(?:pdf|docx?|xlsx?|dwg|jpe?g|png|tiff?)(?![\w/-])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PacketItem:
    """One agenda item extracted from a Planning Board packet."""

    item_number: str
    title: str
    source_url: str
    case_number: Optional[str] = None
    sbl: Optional[str] = None
    applicant: Optional[str] = None
    applicant_type: Optional[str] = None
    seqr_classification: Optional[str] = None
    hearing_date: Optional[date] = None
    document_links: tuple[str, ...] = ()
    confidence: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "item_number": self.item_number,
            "title": self.title,
            "source_url": self.source_url,
            "case_number": self.case_number,
            "sbl": self.sbl,
            "applicant": self.applicant,
            "applicant_type": self.applicant_type,
            "seqr_classification": self.seqr_classification,
            "hearing_date": self.hearing_date.isoformat() if self.hearing_date else None,
            "document_links": list(self.document_links),
            "confidence": dict(self.confidence),
        }


def _to_date(match: re.Match) -> Optional[date]:
    if match.group("month"):
        parts = (match.group("year"), _MONTHS[match.group("month")[:3].lower()], match.group("day"))
    elif match.group("num_month"):
        parts = (match.group("num_year"), match.group("num_month"), match.group("num_day"))
    else:
        parts = (match.group("iso_year"), match.group("iso_month"), match.group("iso_day"))
    try:
        return date(*(int(part) for part in parts))
    except ValueError:
        return None


def _first_date(text: str) -> Optional[date]:
    for match in _DATE_RE.finditer(text):
        found = _to_date(match)
        if found is not None:
            return found
    return None


def _classify_applicant(text: str) -> Optional[str]:
    for kind, cue in _APPLICANT_TYPE_CUES:
        if cue.search(text):
            return kind
    return None


def _split_items(text: str) -> tuple[str, list[tuple[str, str, list[str]]]]:
    """Return the packet header and ``(number, title, body lines)`` per item."""
    header: list[str] = []
    items: list[tuple[str, str, list[str]]] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        match = _ITEM_RE.match(line)
        if match:
            number = (match.group("labeled") or match.group("bare")).lower()
            items.append((number, match.group("title"), []))
        elif items:
            items[-1][2].append(line)
        else:
            header.append(line)
    return "\n".join(header), items


def _extract_case_number(flat: str, confidence: dict[str, str]) -> Optional[str]:
    match = _CASE_LABEL_RE.search(flat)
    if match:
        confidence["case_number"] = "official_id"
        return match.group("id").upper()
    match = _CASE_BARE_RE.search(flat)
    if match:
        confidence["case_number"] = "inferred_match"
        return match.group(0).replace("#", "-")
    return None


def _extract_sbl(flat: str, confidence: dict[str, str]) -> Optional[str]:
    match = _SBL_LABEL_RE.search(flat)
    if match:
        confidence["sbl"] = "official_id"
        return match.group("sbl")
    match = _SBL_PROSE_RE.search(flat)
    if match:
        confidence["sbl"] = "official_id"
        return "-".join(match.group("section", "block", "lot"))
    match = _SBL_BARE_RE.search(flat)
    if match:
        confidence["sbl"] = "inferred_match"
        return match.group(0)
    return None


def _extract_applicant(
    lines: list[str], confidence: dict[str, str]
) -> tuple[Optional[str], Optional[str]]:
    applicant = applicant_type = None
    for line in lines:
        type_match = _APPLICANT_TYPE_RE.match(line)
        if type_match and applicant_type is None:
            value = type_match.group("value").strip().rstrip(".")
            applicant_type = _classify_applicant(value) or value.lower()
            confidence["applicant_type"] = "official_id"
            continue
        name_match = _APPLICANT_RE.match(line)
        if name_match and applicant is None:
            applicant = name_match.group("name").strip().rstrip(".") or None
    if applicant is not None and applicant_type is None:
        applicant_type = _classify_applicant(applicant) or "individual"
        confidence["applicant_type"] = "inferred_match"
    return applicant, applicant_type


def _extract_seqr(flat: str, confidence: dict[str, str]) -> Optional[str]:
    match = _SEQR_LABEL_RE.search(flat)
    basis = "official_id"
    if match is None:
        match = _SEQR_ACTION_RE.search(flat)
        basis = "inferred_match"
    if match is None:
        return None
    confidence["seqr_classification"] = basis
    if match.group("unlisted"):
        return "unlisted"
    return "type_ii" if match.group("level").lower() in ("ii", "2") else "type_i"


def _extract_hearing_date(
    flat: str, meeting_date: Optional[date], confidence: dict[str, str]
) -> Optional[date]:
    for match in _HEARING_DATE_RE.finditer(flat):
        found = _to_date(match)
        if found is not None:
            confidence["hearing_date"] = "official_id"
            return found
    if meeting_date is not None and _HEARING_MENTION_RE.search(flat):
        confidence["hearing_date"] = "inferred_match"
        return meeting_date
    return None


def _extract_links(flat: str, source_url: str) -> tuple[str, ...]:
    links: list[str] = []
    for match in _URL_RE.finditer(flat):
        links.append(match.group(0).rstrip(".:)"))
    for match in _FILE_RE.finditer(_URL_RE.sub(" ", flat)):
        links.append(urljoin(source_url, match.group(0)))
    return tuple(dict.fromkeys(links))


def parse_planning_packet_text(text: str, *, source_url: str) -> list[PacketItem]:
    """Parse a plain-text Planning Board agenda packet into :class:`PacketItem` records.

    ``source_url`` is where the packet was published; it is recorded on each
    item and used to resolve relative attachment names.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not isinstance(source_url, str) or not source_url.strip():
        raise ValueError("source_url must be a non-empty string")
    source_url = source_url.strip()
    header, raw_items = _split_items(text)
    meeting_date = _first_date(header)
    items = []
    for number, title, lines in raw_items:
        flat = " ".join([title, *lines])
        confidence: dict[str, str] = {}
        applicant, applicant_type = _extract_applicant(lines, confidence)
        items.append(
            PacketItem(
                item_number=number,
                title=title,
                source_url=source_url,
                case_number=_extract_case_number(flat, confidence),
                sbl=_extract_sbl(flat, confidence),
                applicant=applicant,
                applicant_type=applicant_type,
                seqr_classification=_extract_seqr(flat, confidence),
                hearing_date=_extract_hearing_date(flat, meeting_date, confidence),
                document_links=_extract_links(flat, source_url),
                confidence=confidence,
            )
        )
    return items
