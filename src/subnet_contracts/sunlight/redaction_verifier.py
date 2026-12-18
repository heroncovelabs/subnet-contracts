"""Scrub accidental personal data from public-comment exports before publishing.

Public-comment exports sometimes carry personal data that a commenter typed
into a free-text field. Before such an export is published as a static civic
feed, every string value is scanned for:

- U.S. Social Security numbers (``123-45-6789``, ``123 45 6789``, or nine
  digits directly after an ``SSN`` / ``Social Security No.`` label);
- email addresses;
- North American phone numbers (``(202) 555-0100``, ``+1 202.555.0100``);
- payment card numbers (13 to 19 digits that pass the Luhn check).

Matches are replaced with ``[REDACTED:<KIND>]`` tokens. Official identifiers
are left intact: Regulations.gov docket and document ids (``EPA-HQ-OW-2026-0101``,
``FDA-2026-N-1234``), numbers introduced by a ``Docket No.`` / ``Case No.`` /
``File No.`` label, caller-supplied docket ids, email addresses on official
government domains, and caller-supplied agency contact emails and phones.

The input is never mutated, and the result is deterministic for a given input.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["find_pii", "sanitize_civic_export"]

DEFAULT_OFFICIAL_EMAIL_DOMAINS = ("gov", "mil")

KINDS = ("card", "email", "phone", "ssn")

_EMAIL = re.compile(
    r"(?<![\w.%+-])(?P<pii>[A-Za-z0-9._%+-]+@(?P<domain>(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}))\b"
)
_SSN = re.compile(
    r"(?<![\w-])(?P<pii>(?!000|666|9\d\d)\d{3}(?P<sep>[- ])(?!00)\d{2}(?P=sep)(?!0000)\d{4})(?![\w-])"
)
_SSN_LABELED = re.compile(
    r"\b(?:SSN|Social\s+Security(?:\s+(?:Number|No\.?|#))?)\s*[:#]?\s*(?P<pii>\d{9})\b",
    re.IGNORECASE,
)
_PHONE = re.compile(
    r"(?<![\w+-])(?P<pii>(?:\+?1[-.\s]?)?(?:\([2-9]\d{2}\)\s?|[2-9]\d{2}[-.\s])[2-9]\d{2}[-.\s]\d{4})(?![\w-])"
)
_CARD = re.compile(r"(?<![\w-])(?P<pii>\d(?:[ -]?\d){12,18})(?![\w-])")

# Checked in priority order: an earlier kind wins when two matches overlap.
_DETECTORS = (
    ("email", _EMAIL),
    ("ssn", _SSN),
    ("ssn", _SSN_LABELED),
    ("card", _CARD),
    ("phone", _PHONE),
)

_REGULATIONS_GOV_ID = re.compile(
    r"\b[A-Z]{2,}(?:-[A-Z]+)*-(?:19|20)\d{2}-(?:[A-Z]{1,4}-)?\d{4,}(?:-\d{4,})?\b"
)
_LABELED_DOCKET = re.compile(
    r"\b(?i:docket|case|file)\s+(?i:no\.?|number|#)\s*:?\s*[A-Z0-9](?:[A-Z0-9-]*[A-Z0-9])?"
)


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _phone_key(text: str) -> str:
    digits = re.sub(r"\D", "", text)
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def _overlaps(start: int, end: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start < other_end and other_start < end for other_start, other_end in spans)


def _protected_spans(text: str, official_dockets: frozenset[str]) -> list[tuple[int, int]]:
    spans = [m.span() for m in _REGULATIONS_GOV_ID.finditer(text)]
    spans.extend(m.span() for m in _LABELED_DOCKET.finditer(text))
    for docket in official_dockets:
        start = text.find(docket)
        while start != -1:
            spans.append((start, start + len(docket)))
            start = text.find(docket, start + 1)
    return spans


class _Policy:
    def __init__(
        self,
        agency_contacts: Iterable[str],
        official_dockets: Iterable[str],
        official_email_domains: Iterable[str],
    ) -> None:
        emails, phones = set(), set()
        for contact in _strings(agency_contacts, "agency_contacts"):
            if "@" in contact:
                emails.add(contact.casefold())
            else:
                phones.add(_phone_key(contact))
        self.emails = frozenset(emails)
        self.phones = frozenset(phones)
        self.dockets = frozenset(_strings(official_dockets, "official_dockets"))
        self.domains = tuple(
            domain.casefold().lstrip(".")
            for domain in _strings(official_email_domains, "official_email_domains")
        )

    def is_allowed(self, kind: str, match: re.Match[str]) -> bool:
        value = match.group("pii")
        if kind == "email":
            domain = match.group("domain").casefold()
            return value.casefold() in self.emails or any(
                domain == allowed or domain.endswith("." + allowed) for allowed in self.domains
            )
        if kind == "phone":
            return _phone_key(value) in self.phones
        if kind == "card":
            return not _luhn_valid(re.sub(r"\D", "", value))
        return False


def _strings(values: Iterable[str], label: str) -> list[str]:
    if isinstance(values, str) or not isinstance(values, Iterable):
        raise ValueError(f"{label}: must be an iterable of strings")
    items = []
    for index, value in enumerate(values):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label}[{index}]: must be a non-empty string")
        items.append(value.strip())
    return items


def _scan(text: str, policy: _Policy) -> list[tuple[int, int, str]]:
    blocked = _protected_spans(text, policy.dockets)
    findings: list[tuple[int, int, str]] = []
    for kind, pattern in _DETECTORS:
        for match in pattern.finditer(text):
            start, end = match.span("pii")
            if _overlaps(start, end, blocked):
                continue
            # Allowed values still block weaker overlapping kinds (e.g. a phone
            # inside an agency email address).
            blocked.append((start, end))
            if not policy.is_allowed(kind, match):
                findings.append((start, end, kind))
    return sorted(findings)


def find_pii(
    text: str,
    *,
    agency_contacts: Iterable[str] = (),
    official_dockets: Iterable[str] = (),
    official_email_domains: Iterable[str] = DEFAULT_OFFICIAL_EMAIL_DOMAINS,
) -> list[dict[str, Any]]:
    """Return the personal-data matches in ``text`` as ``kind``/``start``/``end`` dicts.

    Matches are ordered by position; preserved identifiers and contacts are
    not reported.
    """
    if not isinstance(text, str):
        raise ValueError("text: must be a string")
    policy = _Policy(agency_contacts, official_dockets, official_email_domains)
    return [
        {"kind": kind, "start": start, "end": end} for start, end, kind in _scan(text, policy)
    ]


def _redact(text: str, policy: _Policy) -> tuple[str, list[str]]:
    findings = _scan(text, policy)
    pieces, cursor = [], 0
    for start, end, kind in findings:
        pieces.append(text[cursor:start])
        pieces.append(f"[REDACTED:{kind.upper()}]")
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces), [kind for _, _, kind in findings]


def sanitize_civic_export(
    export: Any,
    *,
    agency_contacts: Iterable[str] = (),
    official_dockets: Iterable[str] = (),
    official_email_domains: Iterable[str] = DEFAULT_OFFICIAL_EMAIL_DOMAINS,
) -> dict[str, Any]:
    """Return a redacted copy of a JSON-like ``export`` and a redaction report.

    Every string value nested in mappings, lists and tuples is scrubbed;
    mapping keys and non-string scalars are kept as-is, and tuples become
    lists. ``agency_contacts`` lists official emails or phone numbers to keep
    (phones compare by digits, ignoring a leading ``1`` country code),
    ``official_dockets`` lists docket ids to keep verbatim, and email
    addresses on ``official_email_domains`` (and their subdomains) are kept.

    The report gives ``redaction_count``, ``redactions_by_kind`` and the
    sorted JSONPath-style ``redacted_paths`` of every changed value.
    """
    policy = _Policy(agency_contacts, official_dockets, official_email_domains)
    by_kind = dict.fromkeys(KINDS, 0)
    paths: list[str] = []

    def walk(value: Any, path: str) -> Any:
        if isinstance(value, str):
            redacted, kinds = _redact(value, policy)
            if kinds:
                paths.append(path)
                for kind in kinds:
                    by_kind[kind] += 1
            return redacted
        if isinstance(value, Mapping):
            return {key: walk(item, f"{path}.{key}") for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk(item, f"{path}[{index}]") for index, item in enumerate(value)]
        return value

    sanitized = walk(export, "$")
    return {
        "export": sanitized,
        "redaction_count": sum(by_kind.values()),
        "redactions_by_kind": by_kind,
        "redacted_paths": sorted(paths),
    }
