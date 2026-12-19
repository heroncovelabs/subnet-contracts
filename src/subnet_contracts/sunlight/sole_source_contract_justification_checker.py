"""Deterministic checks for sole-source contract justification records.

The public entry points are :class:`SoleSourceRecord` and
:func:`check_sole_source_justification`.  A sole-source (non-competitive)
procurement is only justified when the public record states each required
statutory element.  The four elements are :data:`REQUIRED_ELEMENTS`, in the
order they are always reported:

``"unique_vendor_capacity"``
    The vendor is the only source able to perform the work.  ``basis`` is
    the recorded reason (for example ``"sole manufacturer of the pump"``)
    and ``evidence_ref`` is an ``https://`` document that supports it; both
    are required.
``"emergency_basis"``
    An emergency exists.  ``basis`` is the recorded emergency (for example
    ``"water main broke; replacement needed within 24 hours"``) and is
    required; ``evidence_ref`` is optional.
``"cost_analysis"``
    The cost is fair and reasonable.  ``basis`` is the recorded analysis (for
    example ``"price compared with last year's award and catalog list"``) and
    is required; ``evidence_ref`` is optional.
``"notice_posted"``
    The public notice was posted.  ``evidence_ref`` is the ``https://`` URL
    of the posted notice and is required; ``basis`` is an optional note (for
    example ``"posted 2026-06-01"``).

Each element is recorded as a :class:`JustificationElement` (or a mapping
with the same keys) and is checked independently of the others.  An element
counts as present only when ``present`` is ``True``, its required text
(``basis`` and/or ``evidence_ref``) is non-blank, and, when ``present_date``
is given and the record's ``signed_date`` is known, ``present_date`` is not
after ``signed_date``.  A missing element is reported once, with the reasons
it did not count.

Only the recorded fields are measured; the checker makes no judgement about
any official, vendor or procurement beyond the statutory elements listed
above.  Text is whitespace-collapsed, element order never affects the
result, inputs are never mutated, and every output value is JSON-compatible
(lists are sorted or in :data:`REQUIRED_ELEMENTS` order).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "CHECK_STATUS_COMPLETE",
    "CHECK_STATUS_INCOMPLETE",
    "ELEMENT_COST_ANALYSIS",
    "ELEMENT_EMERGENCY_BASIS",
    "ELEMENT_NOTICE_POSTED",
    "ELEMENT_UNIQUE_VENDOR_CAPACITY",
    "REQUIRED_ELEMENTS",
    "JustificationElement",
    "SoleSourceRecord",
    "check_sole_source_justification",
]

ELEMENT_UNIQUE_VENDOR_CAPACITY = "unique_vendor_capacity"
ELEMENT_EMERGENCY_BASIS = "emergency_basis"
ELEMENT_COST_ANALYSIS = "cost_analysis"
ELEMENT_NOTICE_POSTED = "notice_posted"

#: Required statutory elements, in the order they are always reported.
REQUIRED_ELEMENTS: tuple[str, ...] = (
    ELEMENT_UNIQUE_VENDOR_CAPACITY,
    ELEMENT_EMERGENCY_BASIS,
    ELEMENT_COST_ANALYSIS,
    ELEMENT_NOTICE_POSTED,
)

CHECK_STATUS_INCOMPLETE = "incomplete"
CHECK_STATUS_COMPLETE = "complete"

# Which inputs each element needs before it counts as present.
_ELEMENT_RULES: dict[str, dict[str, bool]] = {
    ELEMENT_UNIQUE_VENDOR_CAPACITY: {"basis": True, "evidence_ref": True},
    ELEMENT_EMERGENCY_BASIS: {"basis": True, "evidence_ref": False},
    ELEMENT_COST_ANALYSIS: {"basis": True, "evidence_ref": False},
    ELEMENT_NOTICE_POSTED: {"basis": False, "evidence_ref": True},
}

_DATE_FORMAT = "must be a YYYY-MM-DD date string"


def _text(value: Any, label: str) -> str:
    """Return whitespace-collapsed text; a non-string raises TypeError, blank ValueError."""
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}: must be a non-empty string")
    return text


def _date(value: Any, label: str) -> date:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise TypeError(f"{label}: {_DATE_FORMAT}, got {type(value).__name__}")
    text = value.strip()
    if len(text) != 10:
        raise ValueError(f"{label}: {_DATE_FORMAT}, got {value!r}")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: {_DATE_FORMAT}, got {value!r}") from None


def _https_url(value: Any, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError(f"{label}: must be an https:// URL, got {value!r}")
    return url


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (int, Decimal, str)):
        raise TypeError(f"{label}: must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "").replace(" ", "")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label}: is not a valid amount: {value!r}") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite: {value!r}")
    if amount < 0:
        raise ValueError(f"{label}: must not be negative: {value!r}")
    return amount


def _normalize_element_name(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError(f"element: must be a string, got {type(value).__name__}")
    name = "_".join(value.strip().lower().replace("-", " ").split())
    if name not in _ELEMENT_RULES:
        raise ValueError(f"element: must be one of {list(REQUIRED_ELEMENTS)}, got {value!r}")
    return name


@dataclass(frozen=True)
class JustificationElement:
    """One statutory element as recorded in a sole-source justification.

    ``present`` records whether the record asserts the element.  ``basis``
    and ``evidence_ref`` are whitespace-collapsed; a blank value is kept as
    ``None`` so that :func:`check_sole_source_justification` reports the
    element as missing with its reasons rather than failing the whole
    record.  ``evidence_ref`` must be an ``https://`` URL when supplied and
    ``present_date`` a ``YYYY-MM-DD`` date; neither is required.
    """

    element: str
    present: bool = False
    basis: str | None = None
    evidence_ref: str | None = None
    present_date: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "element", _normalize_element_name(self.element))
        if not isinstance(self.present, bool):
            raise TypeError("present: must be a bool")
        for field in ("basis", "evidence_ref"):
            value = getattr(self, field)
            if value is not None:
                if not isinstance(value, str):
                    raise TypeError(f"{field}: must be a string or None, got {type(value).__name__}")
                object.__setattr__(self, field, " ".join(value.split()) or None)
        if self.evidence_ref is not None:
            object.__setattr__(self, "evidence_ref", _https_url(self.evidence_ref, "evidence_ref"))
        if self.present_date is not None:
            object.__setattr__(self, "present_date", _date(self.present_date, "present_date").isoformat())

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], label: str = "element") -> "JustificationElement":
        """Build an element from a mapping with the same keys."""
        if "element" not in data:
            raise ValueError(f"{label}: is missing 'element'")
        return cls(
            element=data["element"],
            present=data.get("present", False),
            basis=data.get("basis"),
            evidence_ref=data.get("evidence_ref"),
            present_date=data.get("present_date"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "element": self.element,
            "present": self.present,
            "basis": self.basis,
            "evidence_ref": self.evidence_ref,
            "present_date": self.present_date,
        }


@dataclass(frozen=True)
class SoleSourceRecord:
    """One sole-source contract justification as published by a jurisdiction.

    ``contract_id`` and ``vendor`` are required.  ``amount`` (int, Decimal or
    non-negative numeric string; floats are rejected), ``signed_date``
    (``YYYY-MM-DD``), ``solicitation_id``, ``jurisdiction`` and ``elements``
    (an iterable of :class:`JustificationElement` or mappings) are optional.
    Each element is validated on construction, an element name may be
    recorded at most once, and the stored ``elements`` are ordered as in
    :data:`REQUIRED_ELEMENTS`.  Values are normalized the way the sibling
    Sunlight record types do: text is whitespace-collapsed, dates become
    ``YYYY-MM-DD`` strings and amounts become :class:`~decimal.Decimal`.
    """

    contract_id: str
    vendor: str
    elements: tuple[JustificationElement, ...] = ()
    amount: Decimal | None = None
    signed_date: str | None = None
    solicitation_id: str | None = None
    jurisdiction: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "contract_id", _text(self.contract_id, "contract_id"))
        object.__setattr__(self, "vendor", _text(self.vendor, "vendor"))
        if self.amount is not None:
            object.__setattr__(self, "amount", _amount(self.amount, "amount"))
        if self.signed_date is not None:
            object.__setattr__(self, "signed_date", _date(self.signed_date, "signed_date").isoformat())
        if self.solicitation_id is not None:
            object.__setattr__(self, "solicitation_id", _text(self.solicitation_id, "solicitation_id"))
        if self.jurisdiction is not None:
            object.__setattr__(self, "jurisdiction", _text(self.jurisdiction, "jurisdiction"))
        object.__setattr__(self, "elements", self._normalize_elements())

    def _normalize_elements(self) -> tuple[JustificationElement, ...]:
        raw = self.elements
        if raw is None:
            return ()
        if isinstance(raw, (str, bytes, bytearray, Mapping)) or not isinstance(raw, Iterable):
            raise TypeError("elements: must be an iterable of JustificationElement or mappings")
        by_name: dict[str, JustificationElement] = {}
        for index, item in enumerate(raw):
            label = f"elements[{index}]"
            if isinstance(item, JustificationElement):
                element = item
            elif isinstance(item, Mapping):
                element = JustificationElement.from_mapping(item, label)
            else:
                raise TypeError(
                    f"{label}: must be a JustificationElement or mapping, got {type(item).__name__}"
                )
            if element.element in by_name:
                raise ValueError(f"{label}: duplicate element {element.element!r}")
            by_name[element.element] = element
        return tuple(by_name[name] for name in REQUIRED_ELEMENTS if name in by_name)

    def element(self, name: str) -> JustificationElement | None:
        """Return the recorded element called ``name`` (normalized) or ``None``."""
        wanted = _normalize_element_name(name)
        for element in self.elements:
            if element.element == wanted:
                return element
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "vendor": self.vendor,
            "amount": None if self.amount is None else str(self.amount),
            "signed_date": self.signed_date,
            "solicitation_id": self.solicitation_id,
            "jurisdiction": self.jurisdiction,
            "elements": [element.to_dict() for element in self.elements],
        }


def _as_record(record: Any) -> SoleSourceRecord:
    if isinstance(record, SoleSourceRecord):
        return record
    if isinstance(record, Mapping):
        for key in ("contract_id", "vendor"):
            if key not in record:
                raise ValueError(f"record: is missing {key!r}")
        return SoleSourceRecord(
            contract_id=record["contract_id"],
            vendor=record["vendor"],
            elements=record.get("elements", ()),
            amount=record.get("amount"),
            signed_date=record.get("signed_date"),
            solicitation_id=record.get("solicitation_id"),
            jurisdiction=record.get("jurisdiction"),
        )
    raise TypeError(f"record: must be a SoleSourceRecord or mapping, got {type(record).__name__}")


def _missing_reasons(element: JustificationElement, signed: date | None) -> list[str]:
    """Return the reasons ``element`` does not count as present (empty when it does)."""
    reasons: list[str] = []
    rules = _ELEMENT_RULES[element.element]
    if not element.present:
        reasons.append("marked not present")
    if rules["basis"] and element.basis is None:
        reasons.append(f"{element.element} basis is required")
    if rules["evidence_ref"] and element.evidence_ref is None:
        reasons.append(f"{element.element} evidence_ref is required")
    if element.present_date is not None and signed is not None:
        if date.fromisoformat(element.present_date) > signed:
            reasons.append(
                f"{element.element} present_date {element.present_date} "
                f"is after signed_date {signed.isoformat()}"
            )
    return reasons


def _assess(element: JustificationElement, signed: date | None) -> dict[str, Any]:
    reasons = _missing_reasons(element, signed)
    return {
        "element": element.element,
        "present": not reasons,
        "basis": element.basis,
        "evidence_ref": element.evidence_ref,
        "present_date": element.present_date,
        "reasons": reasons,
    }


def _summary(contract_id: str, vendor: str, missing: list[str]) -> str:
    if not missing:
        return (
            f"Sole-source justification for {contract_id} from {vendor} "
            f"records all {len(REQUIRED_ELEMENTS)} required elements."
        )
    return (
        f"Sole-source justification for {contract_id} from {vendor} "
        f"is missing {len(missing)} of {len(REQUIRED_ELEMENTS)} required elements: "
        f"{', '.join(missing)}."
    )


def check_sole_source_justification(record: Any) -> dict[str, Any]:
    """Check one sole-source justification for its statutory elements.

    ``record`` is a :class:`SoleSourceRecord` or a mapping with the same
    keys.  Returns a dictionary with:

    ``contract_id``, ``vendor``, ``amount``, ``signed_date``,
    ``solicitation_id``, ``jurisdiction``
        the normalized record fields (``amount`` is a :class:`Decimal` or
        ``None``);
    ``status``
        :data:`CHECK_STATUS_COMPLETE` when no element is missing, otherwise
        :data:`CHECK_STATUS_INCOMPLETE`;
    ``compliant``
        ``True`` when ``status`` is complete;
    ``missing_elements``
        names of the missing elements in :data:`REQUIRED_ELEMENTS` order;
    ``required_elements``
        the four names of :data:`REQUIRED_ELEMENTS`;
    ``elements``
        one entry per required element, in :data:`REQUIRED_ELEMENTS` order,
        each with ``present`` (a bool), the recorded ``basis``,
        ``evidence_ref`` and ``present_date``, and ``reasons`` (why a
        missing element does not count; empty when present);
    ``summary``
        one factual sentence restating the result.

    Raises :class:`TypeError` for a non-record input and :class:`ValueError`
    for a malformed record (including a missing required key).  Inputs are
    never mutated.
    """
    checked = _as_record(record)
    signed = None if checked.signed_date is None else date.fromisoformat(checked.signed_date)
    by_name = {element.element: element for element in checked.elements}

    rows: list[dict[str, Any]] = []
    missing: list[str] = []
    for name in REQUIRED_ELEMENTS:
        element = by_name.get(name)
        if element is None:
            row = {
                "element": name,
                "present": False,
                "basis": None,
                "evidence_ref": None,
                "present_date": None,
                "reasons": ["not recorded"],
            }
        else:
            row = _assess(element, signed)
        rows.append(row)
        if not row["present"]:
            missing.append(name)

    complete = not missing
    return {
        "contract_id": checked.contract_id,
        "vendor": checked.vendor,
        "amount": checked.amount,
        "signed_date": checked.signed_date,
        "solicitation_id": checked.solicitation_id,
        "jurisdiction": checked.jurisdiction,
        "status": CHECK_STATUS_COMPLETE if complete else CHECK_STATUS_INCOMPLETE,
        "compliant": complete,
        "missing_elements": missing,
        "required_elements": list(REQUIRED_ELEMENTS),
        "elements": rows,
        "summary": _summary(checked.contract_id, checked.vendor, missing),
    }
