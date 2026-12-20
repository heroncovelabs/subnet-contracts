"""Deterministic continuing-disclosure checks for municipal bond records.

The public entry point is :func:`checkMunicipalBondDisclosure`.  It inspects a
batch of municipal bond disclosure records -- the standardized reports an
issuer files after a bond sale to keep investors informed -- against the
required continuing-disclosure fields and the filing deadlines, and emits a
stable, sorted list of :class:`DisclosureFinding` values.

The checker is a single-issuer disclosure review tool.  It validates that the
records carry the fields an investor needs to identify the filing and judge
whether it is current, and it compares each filing date with the deadline
derived from the event it reports.  It never makes a judgement about any
person or policy choice, and reports facts only.

Disclosure record
-----------------
A record is a mapping (or a :class:`MunicipalBondDisclosure`) with these keys:

``bond_id`` (required, non-empty string)
    Stable identifier of the bond issue, for example ``"NY-SUFFOLK-2026A"``.
    Must be unique within a batch.
``issuer`` (required, non-empty string)
    Name of the issuing municipality or authority.
``cik`` (required, non-empty string or non-negative integer)
    Central Index Key of the issuer: 1-10 ASCII digits.  Leading zeros are
    stripped during normalization (``"0000012345"`` becomes ``"12345"``).
``cusip`` (required, non-empty string)
    Nine-character CUSIP security identifier (letters and digits; no vowels,
    and the final check digit is verified).  The common 6- or 8-character
    prefix is also accepted and checked only for its length and alphabet.
``event_type`` (required)
    One of the values in :data:`EVENT_TYPES`: ``"annual_financial"``,
    ``"quarterly_report"``, ``"budget"``, ``"audit"``, ``"material_event"``,
    ``"rating_change"`` or ``"default_notice"``.
``event_date`` (required)
    Date of the event being reported and start of the filing clock (a
    :class:`datetime.date` or ``YYYY-MM-DD`` string; a ``datetime`` with a
    zero time component is accepted).
``filed_at`` (optional)
    Date the filing was submitted.  ``None`` or a blank string means the
    filing is still outstanding.  A filing recorded before the event date is
    rejected by the dataclass and reported as an invalid field by the checker.
``filing_url`` (optional)
    Absolute public ``http(s)`` URL of the filed document.  Required once
    ``filed_at`` is set; credentials and fragments are rejected.

:class:`MunicipalBondDisclosure` is a value object that rejects malformed
data: a missing or unusable value raises ``ValueError`` at construction time
rather than producing a finding.  :func:`checkMunicipalBondDisclosure` accepts
both :class:`MunicipalBondDisclosure` values and plain mappings, and turns
problems in mapping records into findings instead of raising, so one bad
record never hides the rest of the batch.

Deadlines
---------
Every clock starts the day *after* the event date (the event day itself is
never counted).  The due date is the deadline day inclusive: a filing is
overdue only when ``as_of`` falls after it.  A filing dated on or before the
due date is on time; a filing dated after the due date is overdue as soon as
``as_of`` passes the due date.

======================================  ===============  ==========================
event_type                              deadline         severity when overdue
======================================  ===============  ==========================
``annual_financial``                    335 days         ``error``
``quarterly_report``                    45 days          ``warning``
``budget``                              120 days         ``warning``
``audit``                               90 days          ``warning``
``material_event``                      10 days          ``error``
``rating_change``                       10 days          ``error``
``default_notice``                      1 day            ``error``
======================================  ===============  ==========================

Findings
--------
Each finding has ``code`` (``"missing_field"``, ``"invalid_field"`` or
``"overdue_filing"``), ``severity`` (``"error"`` or ``"warning"``), ``field``
(the field concerned), ``message`` (a human-readable sentence), ``bond_id``
(``None`` for a batch-level duplicate identifier), and the optional
``event_type``/``due_date`` of an overdue-filing finding.  A required field
that is absent or blank yields ``missing_field``; a value that is present but
unusable yields ``invalid_field``.  Problems are reported per field and do not
stop the remaining checks for the same record.  Duplicate ``bond_id`` values
in the batch produce one batch-level ``invalid_field`` finding on ``bond_id``
with ``bond_id=None``.

Findings are returned sorted by ``(bond_id or "", code, field, event_type or "",
due_date or "", message)`` so identical inputs always give identical output;
the input records and mapping sequences are never mutated.  Only the Python
standard library is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "SEVERITY_ERROR",
    "SEVERITY_WARNING",
    "SEVERITIES",
    "FINDING_MISSING_FIELD",
    "FINDING_INVALID_FIELD",
    "FINDING_OVERDUE_FILING",
    "FINDING_CODES",
    "EVENT_TYPES",
    "DEADLINE_DAYS",
    "OVERDUE_SEVERITY",
    "CUSIP_ALPHABET",
    "DisclosureFinding",
    "MunicipalBondDisclosure",
    "checkMunicipalBondDisclosure",
    "deadline_for",
]

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITIES = (SEVERITY_ERROR, SEVERITY_WARNING)

FINDING_MISSING_FIELD = "missing_field"
FINDING_INVALID_FIELD = "invalid_field"
FINDING_OVERDUE_FILING = "overdue_filing"
FINDING_CODES = (FINDING_MISSING_FIELD, FINDING_INVALID_FIELD, FINDING_OVERDUE_FILING)

EVENT_TYPES = (
    "annual_financial",
    "quarterly_report",
    "budget",
    "audit",
    "material_event",
    "rating_change",
    "default_notice",
)

# Number of calendar days after the event date on which the filing is due.
DEADLINE_DAYS = {
    "annual_financial": 335,
    "quarterly_report": 45,
    "budget": 120,
    "audit": 90,
    "material_event": 10,
    "rating_change": 10,
    "default_notice": 1,
}

OVERDUE_SEVERITY = {
    "annual_financial": SEVERITY_ERROR,
    "quarterly_report": SEVERITY_WARNING,
    "budget": SEVERITY_WARNING,
    "audit": SEVERITY_WARNING,
    "material_event": SEVERITY_ERROR,
    "rating_change": SEVERITY_ERROR,
    "default_notice": SEVERITY_ERROR,
}

_CUSIP_DIGITS = "0123456789"
_CUSIP_CONSONANTS = "BCDFGHJKLMNPQRSTVWXYZ"
# CUSIP issuer codes omit vowels so they cannot spell words; check digits may
# also be "*" (a control character) per the ANSI X9.6/ANSI 9.22 standard.
CUSIP_ALPHABET = frozenset(_CUSIP_DIGITS + _CUSIP_CONSONANTS + "*")

_REQUIRED_TEXT_FIELDS = ("bond_id", "issuer", "event_type")


@dataclass(frozen=True)
class DisclosureFinding:
    """One deterministic observation about a disclosure record or batch.

    ``bond_id`` identifies the record (``None`` for batch-level findings such
    as a duplicate identifier).  ``code`` is one of :data:`FINDING_CODES`,
    ``severity`` one of ``"error"``/``"warning"`` and ``field`` the record key
    the finding concerns.  ``event_type`` and ``due_date`` (ISO ``YYYY-MM-DD``)
    are populated for overdue-filing findings and ``None`` otherwise.
    """

    code: str
    severity: str
    field: str
    message: str
    bond_id: str | None = None
    event_type: str | None = None
    due_date: str | None = None


def _clean_text(value: Any) -> str | None:
    """Collapse whitespace; return ``None`` for a blank or non-string value."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _clean_token(value: Any) -> str | None:
    """Strip surrounding whitespace without collapsing interior whitespace."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        if value.time() == datetime.min.time():
            return value.date()
        raise ValueError(f"{label}: must be a date, not a datetime with a time component")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            try:
                return date.fromisoformat(text)
            except ValueError:
                pass
    raise ValueError(f"{label}: must be a YYYY-MM-DD date, got {value!r}")


def _normalize_cik(value: str) -> str:
    if not value.isascii() or not value.isdigit():
        raise ValueError("cik: must contain ASCII digits only")
    if len(value) > 10:
        raise ValueError("cik: must be at most 10 digits")
    return value.lstrip("0") or "0"


def _us_cusip_check_digit(body: str) -> str:
    """Return the CUSIP check digit for the first eight characters of ``body``."""
    total = 0
    for index, char in enumerate(body):
        if char.isdigit():
            digit = int(char)
        elif char == "*":
            digit = 36
        else:
            digit = ord(char) - ord("A") + 10
        if index % 2 == 1:
            digit *= 2
        total += digit // 10 + digit % 10
    return str((10 - total % 10) % 10)


def _normalize_cusip(value: str) -> str:
    upper = value.upper()
    if len(upper) not in (6, 8, 9):
        raise ValueError("cusip: must be 6, 8 or 9 characters long")
    if any(char not in CUSIP_ALPHABET for char in upper):
        raise ValueError("cusip: contains characters outside the CUSIP alphabet")
    if len(upper) == 9 and _us_cusip_check_digit(upper[:8]) != upper[8]:
        raise ValueError("cusip: check digit does not match")
    return upper


def _normalize_url(value: str) -> str:
    url = value.strip()
    if not url or any(char.isspace() or not char.isprintable() for char in url):
        raise ValueError("filing_url: must be a non-empty URL without whitespace")
    try:
        parts = urlsplit(url)
        parts.port  # Raises ValueError when the port is out of range.
    except ValueError:
        raise ValueError("filing_url: is not a valid absolute URL") from None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("filing_url: must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("filing_url: must not include credentials")
    if parts.fragment:
        raise ValueError("filing_url: must not include a fragment")
    return url


@dataclass(frozen=True)
class MunicipalBondDisclosure:
    """One normalized municipal bond continuing-disclosure record.

    All text fields are whitespace-normalized strings, ``cik`` without
    leading zeros, ``cusip`` upper-cased and ``event_date``/``filed_at``
    normalized to :class:`datetime.date`.
    """

    bond_id: str
    issuer: str
    cik: str
    cusip: str
    event_type: str
    event_date: date
    filed_at: date | None = None
    filing_url: str | None = None

    def __post_init__(self) -> None:
        for field in _REQUIRED_TEXT_FIELDS:
            value = getattr(self, field)
            if not isinstance(value, str):
                raise ValueError(f"{field}: must be a non-empty string, got {value!r}")
            text = _clean_text(value)
            if text is None:
                raise ValueError(f"{field}: must be a non-empty string, got {value!r}")
            object.__setattr__(self, field, text)
        cik = self.cik
        if isinstance(cik, int) and not isinstance(cik, bool):
            if cik < 0:
                raise ValueError("cik: must not be negative")
            cik = str(cik)
        elif isinstance(cik, str):
            cik = _clean_token(cik)
            if cik is None:
                raise ValueError("cik: is required")
        else:
            raise ValueError(f"cik: must be a string or integer, got {cik!r}")
        object.__setattr__(self, "cik", _normalize_cik(cik))
        cusip = self.cusip
        if not isinstance(cusip, str):
            raise ValueError(f"cusip: must be a string, got {cusip!r}")
        cusip = _clean_token(cusip)
        if cusip is None:
            raise ValueError("cusip: is required")
        object.__setattr__(self, "cusip", _normalize_cusip(cusip))
        if self.event_type not in EVENT_TYPES:
            raise ValueError(
                f"event_type: must be one of {', '.join(EVENT_TYPES)}, got {self.event_type!r}"
            )
        event_date = _parse_date(self.event_date, "event_date")
        object.__setattr__(self, "event_date", event_date)
        filed_at = self.filed_at
        if filed_at is not None:
            filed_at = _parse_date(filed_at, "filed_at")
            if filed_at < event_date:
                raise ValueError("filed_at: must not be before event_date")
            object.__setattr__(self, "filed_at", filed_at)
        if self.filing_url is not None:
            if not isinstance(self.filing_url, str):
                raise ValueError("filing_url: must be a string")
            object.__setattr__(self, "filing_url", _normalize_url(self.filing_url))
        elif filed_at is not None:
            raise ValueError("filing_url: is required when filed_at is set")

    @property
    def deadline(self) -> date:
        """Inclusive due date for this record's filing."""
        return deadline_for(self.event_type, self.event_date)

    def is_filed(self) -> bool:
        """Whether a filing date has been recorded."""
        return self.filed_at is not None


def deadline_for(event_type: str, event_date: date | str) -> date:
    """Return the inclusive filing deadline for ``event_type`` after ``event_date``.

    ``event_type`` must be a member of :data:`EVENT_TYPES` and ``event_date``
    a date or ``YYYY-MM-DD`` string.  The day after the event date counts as
    day one, so ``deadline_for("default_notice", "2026-03-01")`` is dated
    ``2026-03-02``.
    """
    if event_type not in DEADLINE_DAYS:
        raise ValueError(
            f"event_type: must be one of {', '.join(EVENT_TYPES)}, got {event_type!r}"
        )
    start = _parse_date(event_date, "event_date")
    return date.fromordinal(start.toordinal() + DEADLINE_DAYS[event_type])


def _absent(value: Any) -> bool:
    """Whether a value counts as absent: ``None`` or a blank string."""
    return value is None or (isinstance(value, str) and not value.strip())


def _validate_required_text(value: Any) -> tuple[str | None, str | None]:
    """Return ``(clean_value, problem)`` for a required text field.

    ``problem`` is ``None`` when the value is usable and otherwise the problem
    phrase: ``"is required"`` marks a missing field, any other phrase marks a
    present-but-invalid value.
    """
    if _absent(value):
        return None, "is required"
    if not isinstance(value, str):
        return None, "must be a string"
    return _clean_text(value), None


def _validate_cik(value: Any) -> tuple[str | None, str | None]:
    if _absent(value):
        return None, "is required"
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            return None, "must not be negative"
        value = str(value)
    if not isinstance(value, str):
        return None, "must be a string or integer"
    text = _clean_token(value)
    if not text:
        return None, "is required"
    try:
        return _normalize_cik(text), None
    except ValueError as exc:
        return None, str(exc).split(": ", 1)[1]


def _validate_cusip(value: Any) -> tuple[str | None, str | None]:
    if _absent(value):
        return None, "is required"
    if not isinstance(value, str):
        return None, "must be a string"
    try:
        return _normalize_cusip(_clean_token(value)), None
    except ValueError as exc:
        return None, str(exc).split(": ", 1)[1]


def _validate_event_type(value: Any) -> tuple[str | None, str | None]:
    if _absent(value):
        return None, "is required"
    if not isinstance(value, str):
        return None, "must be one of " + ", ".join(EVENT_TYPES)
    text = _clean_token(value)
    if text not in EVENT_TYPES:
        return None, f"must be one of {', '.join(EVENT_TYPES)}, got {text!r}"
    return text, None


def _validate_date(value: Any, label: str, required: bool) -> tuple[date | None, str | None]:
    if _absent(value):
        return None, ("is required" if required else None)
    try:
        return _parse_date(value, label), None
    except ValueError as exc:
        return None, str(exc).split(": ", 1)[1]


def _validate_url(value: Any, filed_at: date | None) -> tuple[str | None, str | None]:
    if _absent(value):
        if filed_at is not None:
            return None, "is required when filed_at is set"
        return None, None
    if not isinstance(value, str):
        return None, "must be a string"
    try:
        return _normalize_url(value), None
    except ValueError as exc:
        return None, str(exc).split(": ", 1)[1]


def _mapping_view(entry: Any) -> Mapping[str, Any]:
    """Return a read-only mapping view for either input representation."""
    if isinstance(entry, MunicipalBondDisclosure):
        return {
            "bond_id": entry.bond_id,
            "issuer": entry.issuer,
            "cik": entry.cik,
            "cusip": entry.cusip,
            "event_type": entry.event_type,
            "event_date": entry.event_date,
            "filed_at": entry.filed_at,
            "filing_url": entry.filing_url,
        }
    if isinstance(entry, Mapping):
        return entry
    raise TypeError(
        "bonds: entries must be mappings or MunicipalBondDisclosure values, "
        f"got {type(entry).__name__}"
    )


def _finding(
    bond_id: str | None,
    code: str,
    field: str,
    message: str,
    *,
    severity: str = SEVERITY_ERROR,
    event_type: str | None = None,
    due_date: str | None = None,
) -> DisclosureFinding:
    return DisclosureFinding(
        code=code,
        severity=severity,
        field=field,
        message=message,
        bond_id=bond_id,
        event_type=event_type,
        due_date=due_date,
    )


def _sort_key(finding: DisclosureFinding) -> tuple[str, str, str, str, str, str]:
    return (
        finding.bond_id or "",
        finding.code,
        finding.field,
        finding.event_type or "",
        finding.due_date or "",
        finding.message,
    )


def _check_entry(record: Mapping[str, Any], as_of: date) -> list[DisclosureFinding]:
    findings: list[DisclosureFinding] = []
    raw_owner = _clean_text(record.get("bond_id"))
    owner = raw_owner

    for field in ("bond_id", "issuer"):
        value, problem = _validate_required_text(record.get(field))
        if problem is not None:
            code = FINDING_MISSING_FIELD if problem == "is required" else FINDING_INVALID_FIELD
            findings.append(_finding(raw_owner, code, field, f"{field} {problem}"))
        elif field == "bond_id":
            owner = value

    if raw_owner is None and not _absent(record.get("bond_id")):
        # The identifier is present but has no usable text form (for example
        # an integer); fall back to its string form for the remaining checks.
        owner = _clean_text(str(record.get("bond_id"))) or None

    cik, problem = _validate_cik(record.get("cik"))
    if problem is not None:
        code = FINDING_MISSING_FIELD if problem == "is required" else FINDING_INVALID_FIELD
        findings.append(_finding(owner, code, "cik", f"cik {problem}"))

    cusip, problem = _validate_cusip(record.get("cusip"))
    if problem is not None:
        code = FINDING_MISSING_FIELD if problem == "is required" else FINDING_INVALID_FIELD
        findings.append(_finding(owner, code, "cusip", f"cusip {problem}"))

    event_type, problem = _validate_event_type(record.get("event_type"))
    if problem is not None:
        code = FINDING_MISSING_FIELD if problem == "is required" else FINDING_INVALID_FIELD
        findings.append(
            _finding(owner, code, "event_type", f"event_type {problem}")
        )

    event_date, problem = _validate_date(record.get("event_date"), "event_date", required=True)
    if problem is not None:
        code = FINDING_MISSING_FIELD if problem == "is required" else FINDING_INVALID_FIELD
        findings.append(_finding(owner, code, "event_date", f"event_date {problem}"))

    filed_at, problem = _validate_date(record.get("filed_at"), "filed_at", required=False)
    if problem is not None:
        findings.append(_finding(owner, FINDING_INVALID_FIELD, "filed_at", f"filed_at {problem}"))
        filed_at = None

    if filed_at is not None and event_date is not None and filed_at < event_date:
        findings.append(
            _finding(
                owner,
                FINDING_INVALID_FIELD,
                "filed_at",
                "filed_at must not be before event_date",
            )
        )
        filed_at = event_date  # Suppress a cascading deadline finding.

    filing_url, problem = _validate_url(record.get("filing_url"), filed_at)
    if problem is not None:
        findings.append(
            _finding(owner, FINDING_INVALID_FIELD, "filing_url", f"filing_url {problem}")
        )

    if event_type is not None and event_date is not None:
        due = deadline_for(event_type, event_date)
        overdue = filed_at is None or filed_at > due
        if overdue and as_of > due:
            status = "has not been filed" if filed_at is None else f"was filed on {filed_at.isoformat()}"
            findings.append(
                _finding(
                    owner,
                    FINDING_OVERDUE_FILING,
                    "filed_at",
                    f"{event_type} filing for the event on {event_date.isoformat()} was due "
                    f"on {due.isoformat()}; as of {as_of.isoformat()} it {status}",
                    severity=OVERDUE_SEVERITY[event_type],
                    event_type=event_type,
                    due_date=due.isoformat(),
                )
            )
    return findings


def checkMunicipalBondDisclosure(
    bonds: Iterable[Mapping[str, Any] | MunicipalBondDisclosure],
    as_of: date | str,
) -> list[DisclosureFinding]:
    """Check ``bonds`` against required fields and deadlines as of ``as_of``.

    ``bonds`` is an iterable of record mappings or :class:`MunicipalBondDisclosure`
    values.  ``as_of`` is the review date (a date or ``YYYY-MM-DD`` string); a
    filing is overdue only when a required date lies strictly before it.

    Returns a list of :class:`DisclosureFinding` sorted by
    ``(bond_id, code, field, event_type, due_date, message)``.  Field-level
    problems are reported without halting the remaining checks for the same
    record; a duplicate ``bond_id`` yields a batch-level ``invalid_field``
    finding on ``bond_id`` with ``bond_id=None``.
    """
    if isinstance(bonds, (str, bytes, Mapping)):
        raise TypeError("bonds: must be an iterable of disclosure records")
    review_date = _parse_date(as_of, "as_of")

    findings: list[DisclosureFinding] = []
    seen: dict[str, int] = {}
    duplicate_ids: set[str] = set()

    for entry in bonds:
        record = _mapping_view(entry)
        raw_id = _clean_text(record.get("bond_id"))
        if raw_id is not None:
            seen[raw_id] = seen.get(raw_id, 0) + 1
            if seen[raw_id] == 2:
                duplicate_ids.add(raw_id)
        findings.extend(_check_entry(record, review_date))

    for bond_id in sorted(duplicate_ids):
        findings.append(
            _finding(
                None,
                FINDING_INVALID_FIELD,
                "bond_id",
                f"bond_id {bond_id!r} appears {seen[bond_id]} times; identifiers must be unique",
            )
        )

    findings.sort(key=_sort_key)
    return findings
