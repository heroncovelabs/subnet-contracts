"""Sunlight on Government adapter for Wyoming Legislature public records.

``normalize_wy_bill`` turns a Wyoming Legislature bill payload, together with
its optional interim-committee and fiscal-note payloads, into one canonical
state-legislation record.  The record is deliberately limited to objective
public-record fields: bill identity, session, official title/summary/status,
official Wyoming Legislature URLs, the sponsoring interim committee and the
fiscal note.  Sponsor names, legislator names, party affiliation, contact
details and free-text commentary are never copied into the canonical record.

Bill identity is stable across source formatting.  ``HB 1``, ``H.B. 0001`` and
``House Bill 1`` all normalize to ``HB0001`` and the stable bill ID
``WY-2025-HB0001`` for the 2025 session.  Official URLs are canonical
``wyoleg.gov`` URLs; non-official URLs are never used as official URLs.

``diff_wy_bills`` normalizes two payloads for the same bill and returns
:func:`subnet_contracts.governance_diff.diff_snapshots` evidence.  The stable
bill ID is the diff record ID, so formatting changes in the source payload do
not create spurious changes.

Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

from ..governance_diff import SourceSnapshot, diff_snapshots

__all__ = ["normalize_wy_bill", "diff_wy_bills"]

RECORD_TYPE = "state_legislation"
JURISDICTION_ID = "wy"
JURISDICTION_KIND = "legislature"
STATE_CODE = "WY"
STATE_NAME = "Wyoming"
METHODOLOGY_VERSION = "sunlight.wy-state-legislation.v1"
OFFICIAL_HOST = "wyoleg.gov"
BASE_URL = "https://wyoleg.gov"
BILL_URL_TEMPLATE = BASE_URL + "/Legislation/{session}/{bill_number}"
COMMITTEE_URL_TEMPLATE = BASE_URL + "/Committees/Interim/{session}/{committee_id}"
FISCAL_NOTE_URL_TEMPLATE = (
    BASE_URL + "/Legislation/{session}/{bill_number}/FiscalNote"
)
DEFAULT_OBSERVED_AT = "1970-01-01T00:00:00Z"

_SESSION_KEYS = (
    "session",
    "session_year",
    "sessionYear",
    "Session",
    "SessionYear",
    "legislative_session",
    "legislativeSession",
    "session_name",
    "sessionName",
    "session_id",
    "sessionId",
    "year",
    "Year",
)
_BILL_NUMBER_KEYS = (
    "bill_number",
    "billNumber",
    "BillNumber",
    "bill_no",
    "BillNo",
    "bill",
    "Bill",
    "number",
    "Number",
    "identifier",
    "Identifier",
    "bill_id",
    "billId",
    "BillId",
    "BillID",
    "legislation_number",
    "LegislationNumber",
    "measure_number",
    "measureNumber",
)
_TITLE_KEYS = (
    "title",
    "Title",
    "catch_title",
    "catchTitle",
    "CatchTitle",
    "bill_title",
    "billTitle",
    "BillTitle",
    "short_title",
    "shortTitle",
    "ShortTitle",
)
_SUMMARY_KEYS = (
    "summary",
    "Summary",
    "bill_summary",
    "billSummary",
    "BillSummary",
    "digest",
    "Digest",
    "abstract",
    "Abstract",
    "description",
    "Description",
)
_STATUS_KEYS = (
    "status",
    "Status",
    "bill_status",
    "billStatus",
    "BillStatus",
    "legislative_status",
    "legislativeStatus",
    "LegislativeStatus",
    "current_status",
    "currentStatus",
    "CurrentStatus",
    "last_action",
    "lastAction",
    "LastAction",
    "status_description",
    "statusDescription",
)
_COMMITTEE_KEYS = (
    "interim_committee",
    "interimCommittee",
    "InterimCommittee",
    "interim_committee_payload",
    "committee",
    "Committee",
    "committee_payload",
    "committeePayload",
    "committee_assignment",
    "committeeAssignment",
    "assigned_committee",
    "assignedCommittee",
    "sponsor_committee",
    "sponsorCommittee",
)
_COMMITTEE_ID_KEYS = (
    "committee_id",
    "committeeId",
    "CommitteeId",
    "CommitteeID",
    "committee_code",
    "committeeCode",
    "CommitteeCode",
    "code",
    "Code",
    "id",
    "ID",
    "abbreviation",
    "Abbreviation",
)
_COMMITTEE_NAME_KEYS = (
    "name",
    "Name",
    "committee_name",
    "committeeName",
    "CommitteeName",
    "title",
    "Title",
    "committee_title",
    "committeeTitle",
    "description",
    "Description",
)
_COMMITTEE_URL_KEYS = (
    "official_url",
    "officialUrl",
    "committee_url",
    "committeeUrl",
    "CommitteeUrl",
    "url",
    "Url",
    "URL",
    "link",
    "href",
)
_FISCAL_NOTE_KEYS = (
    "fiscal_note",
    "fiscalNote",
    "FiscalNote",
    "fiscal_note_payload",
    "fiscal_payload",
    "fiscalPayload",
    "fiscal_note_data",
    "fiscalNoteData",
    "fiscal",
    "Fiscal",
)
_SPONSOR_KEYS = (
    "sponsorships",
    "sponsors",
    "Sponsors",
    "sponsor",
    "Sponsor",
    "bill_sponsors",
    "billSponsors",
)
_FISCAL_URL_KEYS = (
    "official_url",
    "officialUrl",
    "fiscal_note_url",
    "fiscalNoteUrl",
    "FiscalNoteUrl",
    "FiscalNoteURL",
    "document_url",
    "documentUrl",
    "url",
    "Url",
    "URL",
    "link",
    "href",
)
_FISCAL_SUMMARY_KEYS = (
    "summary",
    "Summary",
    "fiscal_summary",
    "fiscalSummary",
    "FiscalSummary",
    "fiscal_impact_summary",
    "fiscalImpactSummary",
    "description",
    "Description",
    "note",
    "Note",
    "text",
    "Text",
)
_FISCAL_IMPACT_KEYS = (
    "fiscal_impact",
    "fiscalImpact",
    "FiscalImpact",
    "amount",
    "Amount",
    "impact",
    "Impact",
    "cost",
    "Cost",
    "appropriation",
    "Appropriation",
    "estimate",
    "Estimate",
)
_FISCAL_DATE_KEYS = (
    "date",
    "Date",
    "fiscal_note_date",
    "fiscalNoteDate",
    "FiscalNoteDate",
    "published_at",
    "publishedAt",
    "issued_at",
    "issuedAt",
    "issued_date",
    "issuedDate",
)
_TIMESTAMP_KEYS = (
    "updated_at",
    "updatedAt",
    "UpdatedAt",
    "last_updated",
    "lastUpdated",
    "LastUpdated",
    "modified",
    "Modified",
    "retrieved_at",
    "retrievedAt",
    "observed_at",
    "observedAt",
)
_URL_KEYS = (
    "official_url",
    "officialUrl",
    "OfficialUrl",
    "bill_url",
    "billUrl",
    "BillUrl",
    "BillURL",
    "source_url",
    "sourceUrl",
    "url",
    "Url",
    "URL",
    "link",
    "Link",
    "href",
)
_CHAMBER_KEYS = (
    "chamber",
    "Chamber",
    "house",
    "House",
    "body",
    "Body",
    "originating_chamber",
    "originatingChamber",
    "origin",
    "Origin",
)
_CLASSIFICATION_KEYS = (
    "classification",
    "Classification",
    "bill_type",
    "billType",
    "BillType",
    "measure_type",
    "measureType",
    "type",
    "Type",
)
_WRAPPER_KEYS = ("payload", "data", "record", "result")
_BILL_WRAPPER_KEYS = ("bill", "bill_payload", "bill_data", "legislation")
_MISSING = object()

_PREFIX_INFO = {
    "HB": ("house", "bill"),
    "SF": ("senate", "bill"),
    "HJ": ("house", "joint_resolution"),
    "SJ": ("senate", "joint_resolution"),
    "HCR": ("house", "concurrent_resolution"),
    "SCR": ("senate", "concurrent_resolution"),
    "HR": ("house", "resolution"),
    "SR": ("senate", "resolution"),
}
_FULL_PREFIXES = (
    ("houseconcurrentresolution", "HCR"),
    ("senateconcurrentresolution", "SCR"),
    ("housejointresolution", "HJ"),
    ("senatejointresolution", "SJ"),
    ("houseresolution", "HR"),
    ("senateresolution", "SR"),
    ("housebill", "HB"),
    ("senatefile", "SF"),
    ("senatebill", "SF"),
)
_PREFIX_ALIASES = {
    "HB": "HB",
    "HF": "HB",
    "SF": "SF",
    "SB": "SF",
    "HJ": "HJ",
    "HJR": "HJ",
    "SJ": "SJ",
    "SJR": "SJ",
    "HCR": "HCR",
    "SCR": "SCR",
    "HR": "HR",
    "SR": "SR",
}


def _clean_text(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _lookup(contexts: tuple[Mapping, ...], keys: tuple[str, ...]) -> Any:
    for context in contexts:
        if not isinstance(context, Mapping):
            continue
        for key in keys:
            if key in context:
                value = context[key]
                if value is not None:
                    return value
    return _MISSING


def _first_context(contexts: tuple[Mapping, ...], keys: tuple[str, ...]) -> Any:
    value = _lookup(contexts, keys)
    return None if value is _MISSING else value


def _normalize_session(value: Any, label: str = "session") -> str:
    if isinstance(value, bool):
        raise ValueError(f"{label}: must be a legislative session year")
    if isinstance(value, int):
        year = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label}: must be a legislative session year")
        match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", text)
        if match is None:
            raise ValueError(f"{label}: must contain a four-digit session year")
        year = int(match.group(1))
    elif isinstance(value, Mapping):
        nested = _first_context(
            (value,), ("year", "session_year", "sessionYear", "session", "id", "name")
        )
        if nested is None:
            raise ValueError(f"{label}: must contain a session year")
        return _normalize_session(nested, label)
    else:
        raise ValueError(f"{label}: must be a legislative session year")
    if year < 1900 or year > 2099:
        raise ValueError(f"{label}: session year is out of range")
    return f"{year:04d}"


def _chamber_hint(contexts: tuple[Mapping, ...]) -> Optional[str]:
    value = _first_context(contexts, _CHAMBER_KEYS)
    if isinstance(value, Mapping):
        value = _first_context(
            (value,), ("name", "Name", "id", "ID", "classification", "type")
        )
    text = _clean_text(value)
    if text is None:
        organization = _first_context(
            contexts, ("from_organization", "fromOrganization", "organization")
        )
        if isinstance(organization, Mapping):
            text = _clean_text(
                _first_context((organization,), ("name", "Name", "classification", "type"))
            )
        elif isinstance(organization, str):
            text = _clean_text(organization)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in {"h", "house", "lower", "assembly", "house of representatives"}:
        return "house"
    if lowered in {"s", "senate", "upper", "senate chamber"}:
        return "senate"
    if "house" in lowered or "representative" in lowered:
        return "house"
    if "senate" in lowered:
        return "senate"
    return None


def _normalize_bill_number(value: Any, chamber: Optional[str]) -> tuple[str, str, str]:
    """Return ``(bill_number, chamber, classification)`` for a bill identifier."""
    if isinstance(value, bool) or value is None:
        raise ValueError("bill_number: must be a bill identifier")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError("bill_number: must be a bill identifier")
    text = " ".join(value.split())
    if not text:
        raise ValueError("bill_number: must be a non-empty bill identifier")

    number = None
    bare = re.fullmatch(r"(\d+[A-Za-z]?)", text)
    if bare is not None:
        if chamber is None:
            raise ValueError("bill_number: a chamber is required for a bare number")
        prefix = "HB" if chamber == "house" else "SF"
        number = bare.group(1)
    else:
        letters_only = re.sub(r"[^a-z]", "", text.lower())
        prefix = None
        for name, candidate in _FULL_PREFIXES:
            if letters_only.startswith(name):
                prefix = candidate
                break
        if prefix is not None:
            match = re.search(r"(\d+[A-Za-z]?)\s*$", text)
            if match is None:
                raise ValueError(f"bill_number: missing bill number in {text!r}")
            number = match.group(1)
        else:
            compact = text.replace(".", "")
            match = re.fullmatch(
                r"\s*([A-Za-z]{1,5})[\s\-]*(\d+[A-Za-z]?)\s*", compact
            )
            if match is None:
                candidates = list(
                    re.finditer(r"([A-Za-z]{1,5})[\s\-]*(\d+[A-Za-z]?)", compact)
                )
                if not candidates:
                    raise ValueError(
                        f"bill_number: unrecognized bill identifier {text!r}"
                    )
                match = candidates[-1]
            prefix = _PREFIX_ALIASES.get(match.group(1).upper())
            if prefix is None:
                raise ValueError(f"bill_number: unsupported bill prefix in {text!r}")
            number = match.group(2)

    digits = re.fullmatch(r"(\d+)([A-Za-z]?)", number)
    if digits is None:
        raise ValueError(f"bill_number: missing bill number in {text!r}")
    numeric = digits.group(1).zfill(4)
    suffix = digits.group(2).upper()
    bill_number = f"{prefix}{numeric}{suffix}"
    derived_chamber, classification = _PREFIX_INFO[prefix]
    return bill_number, derived_chamber, classification


def _normalize_url(value: Any) -> Optional[str]:
    """Return a canonical official wyoleg.gov URL, or None for other hosts."""
    text = _clean_text(value)
    if text is None:
        return None
    if text.startswith("//"):
        text = "https:" + text
    elif text.startswith("/"):
        text = BASE_URL + text
    elif not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        if text.lower().startswith((OFFICIAL_HOST + "/", "www." + OFFICIAL_HOST + "/")):
            text = "https://" + text
        else:
            return None
    try:
        parts = urlsplit(text)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or host is None:
        return None
    if host.lower() not in (OFFICIAL_HOST, "www." + OFFICIAL_HOST):
        return None
    if parts.username is not None or parts.password is not None:
        return None
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    netloc = OFFICIAL_HOST if port in (None, 80, 443) else f"{OFFICIAL_HOST}:{port}"
    return urlunsplit(("https", netloc, path, "", ""))


def _official_url_from(contexts: tuple[Mapping, ...], keys: tuple[str, ...]) -> Optional[str]:
    """Return the first official URL found under ``keys`` in ``contexts``."""
    for context in contexts:
        if not isinstance(context, Mapping):
            continue
        for key in keys:
            if key in context:
                url = _normalize_url(context[key])
                if url is not None:
                    return url
    return None


def _bill_url(session: str, bill_number: str) -> str:
    return BILL_URL_TEMPLATE.format(session=session, bill_number=bill_number)


def _committee_url(session: Optional[str], committee_id: Optional[str]) -> Optional[str]:
    if not session or not committee_id:
        return None
    return COMMITTEE_URL_TEMPLATE.format(session=session, committee_id=committee_id)


def _fiscal_url(session: str, bill_number: str) -> str:
    return FISCAL_NOTE_URL_TEMPLATE.format(session=session, bill_number=bill_number)


def _session_optional(value: Any) -> Optional[str]:
    if value is None or value is _MISSING:
        return None
    try:
        return _normalize_session(value, "interim_committee.session")
    except ValueError:
        return None


def _normalize_committee(value: Any, session: str) -> Optional[dict]:
    if value is None or value is _MISSING or value is False:
        return None
    if isinstance(value, (list, tuple)):
        for entry in value:
            normalized = _normalize_committee(entry, session)
            if normalized is not None:
                return normalized
        return None
    committee_id = None
    name = None
    url_value = None
    committee_session = None

    if isinstance(value, str):
        text = _clean_text(value)
        if text is None:
            return None
        if text.startswith(("/", "http://", "https://", "wyoleg.gov")):
            url_value = text
        elif re.fullmatch(r"[A-Za-z]{1,5}\d{1,4}[A-Za-z]?", text):
            committee_id = text
        else:
            match = re.match(r"^([A-Za-z]{1,5}\d{1,4})\s*[-:]\s*(.+)$", text)
            if match:
                committee_id, name = match.group(1), match.group(2)
            else:
                name = text
    elif isinstance(value, Mapping):
        if not value:
            return None
        for nested_key in ("interim_committee", "committee"):
            nested = value.get(nested_key)
            if isinstance(nested, Mapping):
                value = nested
                break
        committee_id = _clean_text(_first_context((value,), _COMMITTEE_ID_KEYS))
        name = _clean_text(_first_context((value,), _COMMITTEE_NAME_KEYS))
        url_value = _first_context((value,), _COMMITTEE_URL_KEYS)
        committee_session = _first_context(
            (value,), ("session", "session_year", "sessionYear", "Session", "year")
        )
        if committee_id is None and name is None and url_value is None:
            return None
    else:
        raise ValueError("interim_committee: must be a mapping, string, or null")

    if committee_id is not None:
        committee_id = re.sub(r"\s+", "", committee_id).upper()
        if "/" in committee_id:
            committee_id = committee_id.rstrip("/").rsplit("/", 1)[-1].upper()
    if name is not None:
        name = _clean_text(name)
    resolved_session = _session_optional(committee_session) or session
    if isinstance(value, Mapping):
        official_url = _official_url_from((value,), _COMMITTEE_URL_KEYS)
    else:
        official_url = _normalize_url(url_value)
    if official_url is None:
        official_url = _committee_url(resolved_session, committee_id)
    if committee_id is None and official_url is not None:
        tail = official_url.rstrip("/").rsplit("/", 1)[-1]
        if re.fullmatch(r"[A-Za-z]{1,5}\d{1,4}[A-Za-z]?", tail):
            committee_id = tail.upper()
    return {
        "committee_id": committee_id,
        "name": name,
        "session": resolved_session,
        "official_url": official_url,
    }


def _committee_from_sponsorships(contexts: tuple[Mapping, ...]) -> Any:
    entries = _first_context(contexts, _SPONSOR_KEYS)
    if isinstance(entries, (str, Mapping)):
        entries = [entries]
    if not isinstance(entries, (list, tuple)):
        return None
    for entry in entries:
        if isinstance(entry, str):
            text = _clean_text(entry)
            if text is not None and "committee" in text.lower():
                return text
            continue
        if not isinstance(entry, Mapping):
            continue
        entity_type = _clean_text(
            _first_context((entry,), ("entity_type", "entityType", "type", "kind"))
        )
        classification = _clean_text(
            _first_context((entry,), ("classification", "role", "sponsorship_type"))
        )
        organization = _first_context(
            (entry,), ("organization", "committee", "interim_committee")
        )
        is_organization = (
            (entity_type is not None and entity_type.lower() in
             ("organization", "organisation", "committee", "interim_committee"))
            or (classification is not None and "committee" in classification.lower())
            or isinstance(organization, Mapping)
        )
        if not is_organization:
            continue
        if isinstance(organization, Mapping):
            return organization
        if isinstance(organization, str):
            return organization
        name = _clean_text(
            _first_context(
                (entry,), ("name", "organization_name", "committee_name", "Name")
            )
        )
        if name is not None:
            return name
    return None


def _finite_number(value: Any) -> Optional[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return value


def _normalize_fiscal_note(
    value: Any, session: str, bill_number: str
) -> Optional[dict]:
    if value is None or value is _MISSING or value is False:
        return None
    if value is True:
        return {
            "official_url": _fiscal_url(session, bill_number),
            "summary": None,
            "fiscal_impact": None,
            "date": None,
        }
    url_value = None
    summary = None
    impact = None
    date = None

    if isinstance(value, str):
        text = _clean_text(value)
        if text is None:
            return None
        if text.startswith(("/", "http://", "https://", "wyoleg.gov", "www.wyoleg.gov")):
            url_value = text
        else:
            summary = text
    elif isinstance(value, Mapping):
        if not value:
            return None
        for nested_key in (
            "fiscal_note",
            "fiscalNote",
            "FiscalNote",
            "document",
            "document_metadata",
        ):
            nested = value.get(nested_key)
            if isinstance(nested, Mapping):
                value = nested
                break
        url_value = _first_context((value,), _FISCAL_URL_KEYS)
        summary = _clean_text(_first_context((value,), _FISCAL_SUMMARY_KEYS))
        impact_value = _first_context((value,), _FISCAL_IMPACT_KEYS)
        impact = _finite_number(impact_value)
        if impact is None and isinstance(impact_value, str):
            impact = _clean_text(impact_value)
        date = _clean_text(_first_context((value,), _FISCAL_DATE_KEYS))
    elif isinstance(value, (list, tuple)):
        for entry in value:
            normalized = _normalize_fiscal_note(entry, session, bill_number)
            if normalized is not None:
                return normalized
        return None
    else:
        raise ValueError("fiscal_note: must be a mapping, string, list, or null")

    if isinstance(value, Mapping):
        official_url = _official_url_from((value,), _FISCAL_URL_KEYS)
    else:
        official_url = _normalize_url(url_value)
    if official_url is None:
        official_url = _fiscal_url(session, bill_number)
    if summary is None and impact is None and date is None and url_value is None:
        return None
    return {
        "official_url": official_url,
        "summary": summary,
        "fiscal_impact": impact,
        "date": date,
    }


def _fiscal_from_documents(contexts: tuple[Mapping, ...]) -> Any:
    documents = _first_context(contexts, ("documents", "document", "attachments"))
    if isinstance(documents, Mapping):
        documents = [documents]
    if not isinstance(documents, (list, tuple)):
        return None
    for document in documents:
        if not isinstance(document, Mapping):
            continue
        label = _clean_text(
            _first_context(
                (document,),
                ("note", "type", "name", "title", "document_type", "category"),
            )
        )
        if label is not None and "fiscal" in label.lower():
            return {
                "official_url": _first_context((document,), _FISCAL_URL_KEYS),
                "summary": _first_context(
                    (document,), ("summary", "description", "fiscal_summary")
                ),
                "fiscal_impact": _first_context((document,), _FISCAL_IMPACT_KEYS),
                "date": _first_context((document,), _FISCAL_DATE_KEYS),
            }
    return None


def _normalize_timestamp(value: Any) -> Optional[str]:
    text = _clean_text(value)
    if text is None:
        return None
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _observed_at(contexts: tuple[Mapping, ...]) -> str:
    value = _first_context(contexts, _TIMESTAMP_KEYS)
    if value is None:
        return DEFAULT_OBSERVED_AT
    return _normalize_timestamp(value) or DEFAULT_OBSERVED_AT


def _expand_contexts(raw: Mapping) -> tuple[Mapping, ...]:
    """Return payload contexts from the innermost bill mapping outward."""
    chain: list[Mapping] = []
    seen: set[int] = set()
    current: Any = raw
    while isinstance(current, Mapping) and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        nested = None
        for key in _WRAPPER_KEYS + _BILL_WRAPPER_KEYS:
            candidate = current.get(key)
            if isinstance(candidate, Mapping):
                nested = candidate
                break
        if nested is None:
            break
        current = nested
    chain.reverse()
    return tuple(chain)


def _split_contexts(
    raw: Any,
    interim_committee: Any,
    fiscal_note: Any,
    committee: Any,
) -> tuple[tuple[Mapping, ...], Any, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError("payload: must be a mapping")

    context_tuple = _expand_contexts(raw)

    committee_value = committee if committee is not None else interim_committee
    if committee_value is None:
        committee_value = _first_context(context_tuple, _COMMITTEE_KEYS)
    if committee_value is None or committee_value is _MISSING:
        committee_value = _committee_from_sponsorships(context_tuple)

    fiscal_value = fiscal_note
    if fiscal_value is None:
        fiscal_value = _first_context(context_tuple, _FISCAL_NOTE_KEYS)
    if fiscal_value is None or fiscal_value is _MISSING:
        fiscal_value = _fiscal_from_documents(context_tuple)
    if fiscal_value is None or fiscal_value is _MISSING:
        fiscal_url = _first_context(
            context_tuple,
            ("fiscal_note_url", "fiscalNoteUrl", "FiscalNoteURL"),
        )
        if fiscal_url is not None:
            fiscal_value = {"official_url": fiscal_url}
    if fiscal_value is None or fiscal_value is _MISSING:
        fiscal_impact = _first_context(
            context_tuple,
            ("fiscal_impact", "fiscalImpact", "FiscalImpact"),
        )
        if fiscal_impact is not None:
            fiscal_value = {"fiscal_impact": fiscal_impact}
    return context_tuple, committee_value, fiscal_value


def _record_from_contexts(
    contexts: tuple[Mapping, ...], committee_value: Any, fiscal_value: Any
) -> dict:
    chamber = _chamber_hint(contexts)
    number_value = _first_context(contexts, _BILL_NUMBER_KEYS)
    if number_value is None:
        raise ValueError("bill_number: is required")
    if isinstance(number_value, int) and not isinstance(number_value, bool):
        bare_number = str(number_value)
    elif isinstance(number_value, str):
        bare_number = number_value.strip()
    else:
        bare_number = ""
    if re.fullmatch(r"\d+[A-Za-z]?", bare_number):
        type_value = _first_context(contexts, _CLASSIFICATION_KEYS)
        if isinstance(type_value, str):
            prefix_hint = _PREFIX_ALIASES.get(
                type_value.strip().upper().replace(".", "")
            )
            if prefix_hint is not None:
                number_value = prefix_hint + bare_number
    bill_number, chamber, classification = _normalize_bill_number(
        number_value, chamber
    )

    session_value = _first_context(contexts, _SESSION_KEYS)
    if session_value is None:
        session_value = _session_from_bill_id(contexts)
    if session_value is None:
        raise ValueError("session: is required")
    session = _normalize_session(session_value)

    title = _clean_text(_first_context(contexts, _TITLE_KEYS))
    summary = _clean_text(_first_context(contexts, _SUMMARY_KEYS))
    status_value = _first_context(contexts, _STATUS_KEYS)
    if isinstance(status_value, Mapping):
        status_value = _first_context(
            (status_value,), ("description", "name", "status", "text", "action")
        )
    elif isinstance(status_value, (list, tuple)) and status_value:
        status_value = status_value[-1]
        if isinstance(status_value, Mapping):
            status_value = _first_context(
                (status_value,), ("description", "name", "status", "text", "action")
            )
    status = _clean_text(status_value)
    if status is None:
        status = _status_from_actions(contexts)

    official_url = _official_url_from(contexts, _URL_KEYS)
    if official_url is None:
        official_url = _bill_url(session, bill_number)

    return {
        "record_type": RECORD_TYPE,
        "jurisdiction_id": JURISDICTION_ID,
        "jurisdiction_kind": JURISDICTION_KIND,
        "state": STATE_CODE,
        "session": session,
        "bill_id": f"{STATE_CODE}-{session}-{bill_number}",
        "bill_number": bill_number,
        "chamber": chamber,
        "classification": classification,
        "title": title,
        "summary": summary,
        "status": status,
        "official_url": official_url,
        "interim_committee": _normalize_committee(committee_value, session),
        "fiscal_note": _normalize_fiscal_note(fiscal_value, session, bill_number),
        "methodology_version": METHODOLOGY_VERSION,
    }


def _session_from_bill_id(contexts: tuple[Mapping, ...]) -> Any:
    value = _first_context(contexts, ("bill_id", "billId", "BillId", "BillID"))
    if isinstance(value, str):
        match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", value)
        if match is not None:
            return match.group(1)
    return None


def _status_from_actions(contexts: tuple[Mapping, ...]) -> Optional[str]:
    actions = _first_context(contexts, ("actions", "history", "bill_history"))
    if isinstance(actions, Mapping):
        actions = [actions]
    if not isinstance(actions, (list, tuple)) or not actions:
        return None
    for action in reversed(actions):
        if not isinstance(action, Mapping):
            continue
        text = _clean_text(
            _first_context(
                (action,), ("description", "action", "status", "text", "name")
            )
        )
        if text is not None:
            return text
    return None


def normalize_wy_bill(
    raw: Any,
    interim_committee: Any = None,
    fiscal_note: Any = None,
    *,
    committee: Any = None,
    committee_payload: Any = None,
    fiscal_note_payload: Any = None,
) -> dict:
    """Normalize a Wyoming Legislature payload into a canonical record.

    ``raw`` may be a flat bill payload, a mapping with ``bill``,
    ``interim_committee`` and ``fiscal_note`` members, or a wrapped payload.
    Optional committee and fiscal-note payloads may also be supplied as
    arguments.  The result always has the same keys; missing optional values
    are ``None``.  Personal names, party data and source commentary are
    excluded by construction because only whitelisted public-record fields
    are read.
    """
    if committee is None:
        committee = committee_payload
    if fiscal_note is None:
        fiscal_note = fiscal_note_payload
    contexts, committee_value, fiscal_value = _split_contexts(
        raw, interim_committee, fiscal_note, committee
    )
    return _record_from_contexts(contexts, committee_value, fiscal_value)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def _source_snapshot(raw: Any) -> SourceSnapshot:
    record = normalize_wy_bill(raw)
    body = _canonical_json(record)
    contexts, _, _ = _split_contexts(raw, None, None, None)
    return SourceSnapshot(
        source_url=record["official_url"],
        retrieved_at=_observed_at(contexts),
        record_id=record["bill_id"],
        body_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        items={
            record["bill_id"]: {
                key: value for key, value in record.items() if key != "bill_id"
            }
        },
    )


def diff_wy_bills(
    before_raw: Any,
    after_raw: Any,
    incomplete_fetch: bool = False,
) -> dict:
    """Return GovernanceDiff evidence between two payloads for one bill.

    Both payloads are normalized first, so source-specific key ordering and
    bill-number formatting do not affect the comparison.  Comparing different
    stable bill IDs is rejected.
    """
    before = _source_snapshot(before_raw)
    after = _source_snapshot(after_raw)
    if before.record_id != after.record_id:
        raise ValueError("bill_id: both payloads must describe the same bill")
    return diff_snapshots(before, after, incomplete_fetch=incomplete_fetch)
