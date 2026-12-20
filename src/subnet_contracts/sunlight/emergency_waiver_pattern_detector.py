"""Detect emergency-procurement waiver patterns in public award records.

The public entry point is :func:`detectEmergencyWaiverPatterns`.  It groups
public award records by the statutory justification cited for a non-competitive
(emergency) procurement waiver, then reports patterns that are only described
by the recorded fields: a large award, a signal that the waiver was used
outside a declared emergency window, or repeated reliance on the same
justification by one agency.  Only the recorded figures are compared against
configurable thresholds; no judgement about any official, vendor or agency is
made and nothing is fetched over the network.

Awards
------
``awards`` is an iterable of mappings.  Each mapping carries at least:

* ``agency`` -- the awarding agency name (aliases: ``awarding_agency``,
  ``department``).  Names are matched ignoring case and repeated whitespace;
  the spelling of the first award seen for an agency is reported.
* ``justification_code`` -- the statutory or regulatory citation for the
  waiver (aliases: ``justification``, ``authority_code``, ``code``), a
  non-blank string or integer.  Codes are matched ignoring case, surrounding
  whitespace and repeated internal whitespace; the first spelling seen is
  reported.

and optionally:

* ``award_id`` -- a unique identifier (aliases: ``contract_id``, ``id``),
  unique across the whole input when supplied;
* ``amount`` -- the award amount as an :class:`int`, :class:`~decimal.Decimal`
  or string such as ``"$1,250,000.00"``.  Floats and booleans are rejected
  because their representation is inexact.  Amounts are stored to the cent;
  a missing amount counts as zero;
* ``award_date`` -- a :class:`~datetime.date` or ISO ``YYYY-MM-DD`` string;
* ``justification_text`` -- the full justification text, carried through for
  context and never parsed;
* ``in_emergency`` -- an optional bool stating whether the award was made
  inside a declared emergency.  ``False`` is inconsistent with an emergency
  waiver and is reported as the ``not_in_emergency`` signal.

Thresholds
----------
``thresholds`` is ``None`` (all defaults) or a mapping with any of:

``high_value_amount``
    Non-negative amount (default ``250000``).  Every award whose amount is at
    least this value is reported with signal ``"high_value"``.
``repeat_min_awards``
    Integer (or integer string), at least 2 (default ``3``).  An
    ``(agency, justification_code)`` group containing at least this many
    awards is reported with signal ``"repeated_use"`` on every one of its
    awards.
``repeat_min_share``
    Decimal strictly between 0 and 1 (default ``0.5``).  An agency's use of
    one justification code is repeated when those awards are strictly more
    than this share of the agency's waiver awards; groups that already reach
    ``repeat_min_awards`` are repeated regardless of share.

Evaluation relative to an agency's own awards means share does not change
when other agencies are added to the input.  Awards with no signal are not
returned, but they still count toward their agency's totals and share.
Unknown keys raise :class:`ValueError`.

Results
-------
:func:`detectEmergencyWaiverPatterns` returns a tuple of
:class:`EmergencyWaiverPattern`, one per award that carries at least one
signal, ordered by ``agency`` (case-insensitive, then as reported),
``justification_code`` (case-insensitive, then as reported), then
``award_date`` ascending (undated awards last) and finally input position.
Awards with no signal are simply not returned, so an input containing no
patterns yields an empty tuple.

All arithmetic is exact :class:`~decimal.Decimal` arithmetic carried out in a
local context, so the result never depends on the caller's decimal context.
Amounts are reported as strings quantized to cents, rounded half-up.  Inputs
are never mutated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from types import MappingProxyType
from typing import Any

__all__ = [
    "DEFAULT_THRESHOLDS",
    "SIGNAL_HIGH_VALUE",
    "SIGNAL_NOT_IN_EMERGENCY",
    "SIGNAL_REPEATED_USE",
    "SIGNALS",
    "EmergencyWaiverPattern",
    "Thresholds",
    "detectEmergencyWaiverPatterns",
]

SIGNAL_HIGH_VALUE = "high_value"
SIGNAL_NOT_IN_EMERGENCY = "not_in_emergency"
SIGNAL_REPEATED_USE = "repeated_use"
# Canonical order in which signals are reported.
SIGNALS: tuple[str, ...] = (
    SIGNAL_HIGH_VALUE,
    SIGNAL_NOT_IN_EMERGENCY,
    SIGNAL_REPEATED_USE,
)

DEFAULT_THRESHOLDS: Mapping[str, Any] = MappingProxyType(
    {
        "high_value_amount": Decimal("250000"),
        "repeat_min_awards": 3,
        "repeat_min_share": Decimal("0.5"),
    }
)
_THRESHOLD_KEYS = frozenset(DEFAULT_THRESHOLDS)

_AGENCY_FIELDS = ("agency", "awarding_agency", "department")
_CODE_FIELDS = ("justification_code", "justification", "authority_code", "code")
_AWARD_ID_FIELDS = ("award_id", "contract_id", "id")

_ZERO = Decimal(0)
_ONE = Decimal(1)
_CENTS = Decimal("0.01")

# Threshold comparisons and share arithmetic must be exact; unexpected
# rounding is an error rather than a silently wrong comparison.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
_REPORT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)


@dataclass(frozen=True)
class EmergencyWaiverPattern:
    """One award that exhibits at least one emergency-waiver pattern.

    ``award_index`` is the award's 0-based position in the input and
    ``award_date`` is an ISO ``YYYY-MM-DD`` string or ``None``.  ``amount`` is
    a two-decimal string.  ``agency_award_count`` and ``agency_award_total``
    describe every award the agency made under the same justification code
    (regardless of whether those awards were themselves flagged), and
    ``justification_share`` is the group's share of the agency's waiver awards
    as a four-decimal string.  ``signals`` lists the triggered signals in the
    canonical order of :data:`SIGNALS`.
    """

    award_index: int
    award_id: str | None
    agency: str
    justification_code: str
    justification_text: str | None
    amount: str
    award_date: str | None
    in_emergency: bool | None
    agency_award_count: int
    agency_award_total: str
    justification_share: str
    signals: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "award_index": self.award_index,
            "award_id": self.award_id,
            "agency": self.agency,
            "justification_code": self.justification_code,
            "justification_text": self.justification_text,
            "amount": self.amount,
            "award_date": self.award_date,
            "in_emergency": self.in_emergency,
            "agency_award_count": self.agency_award_count,
            "agency_award_total": self.agency_award_total,
            "justification_share": self.justification_share,
            "signals": list(self.signals),
        }


def _decimal(value: Any, label: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise TypeError(f"{label} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = value.strip().replace(",", "").removeprefix("$")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label} is not a decimal number: {value!r}") from None
    else:
        raise TypeError(f"{label} must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"{label} must be finite")
    # Canonicalise signed zero so equal amounts compare and render identically.
    return _ZERO if amount == 0 else amount


@dataclass(frozen=True)
class Thresholds:
    """Resolved emergency-waiver pattern thresholds.

    See the module docstring for the meaning of each threshold.
    """

    high_value_amount: Decimal = DEFAULT_THRESHOLDS["high_value_amount"]
    repeat_min_awards: int = DEFAULT_THRESHOLDS["repeat_min_awards"]
    repeat_min_share: Decimal = DEFAULT_THRESHOLDS["repeat_min_share"]

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        amount = _decimal(self.high_value_amount, "thresholds.high_value_amount")
        if amount < 0:
            raise ValueError("thresholds.high_value_amount must not be negative")
        set_field(self, "high_value_amount", amount)

        min_awards = self.repeat_min_awards
        if isinstance(min_awards, str):
            text = min_awards.strip()
            try:
                if not text:
                    raise ValueError(text)
                min_awards = int(text)
            except ValueError:
                raise ValueError(
                    f"thresholds.repeat_min_awards is not an integer: {self.repeat_min_awards!r}"
                ) from None
        if isinstance(min_awards, bool) or not isinstance(min_awards, int):
            raise TypeError("thresholds.repeat_min_awards must be an int")
        if min_awards < 2:
            raise ValueError("thresholds.repeat_min_awards must be at least 2")
        set_field(self, "repeat_min_awards", min_awards)

        share = _decimal(self.repeat_min_share, "thresholds.repeat_min_share")
        if share <= 0 or share >= 1:
            raise ValueError("thresholds.repeat_min_share must be greater than 0 and less than 1")
        set_field(self, "repeat_min_share", share)

    def as_dict(self) -> dict[str, Any]:
        """Return the normalized thresholds as a plain dictionary."""
        return {
            "high_value_amount": self.high_value_amount,
            "repeat_min_awards": self.repeat_min_awards,
            "repeat_min_share": self.repeat_min_share,
        }


def _coerce_thresholds(thresholds: Any) -> Thresholds:
    if thresholds is None:
        return Thresholds()
    if isinstance(thresholds, Thresholds):
        return thresholds
    if not isinstance(thresholds, Mapping):
        raise TypeError("thresholds must be a Thresholds instance, a mapping or None")
    unknown = sorted((key for key in thresholds if key not in _THRESHOLD_KEYS), key=str)
    if unknown:
        raise ValueError(f"thresholds: unknown key(s) {unknown!r}")
    merged = dict(DEFAULT_THRESHOLDS)
    merged.update(thresholds)
    return Thresholds(**merged)


def _is_present(mapping: Mapping[str, Any], fields: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping and mapping[name] is not None:
            return name, mapping[name]
    return None, None


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must not be blank")
    return text


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    return " ".join(value.split()) or None


def _parse_date(value: Any, field: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{field} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{field} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{field} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _cents(amount: Decimal) -> Decimal:
    with localcontext(_REPORT_CONTEXT):
        quantized = amount.quantize(_CENTS, rounding=ROUND_HALF_UP)
    return _ZERO if quantized == 0 else quantized


def _money(amount: Decimal) -> str:
    return f"{_cents(amount):f}"


def _share_text(part: int, total: int) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str((Decimal(part) / Decimal(total)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def _parse_award(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    label = f"awards[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping, got {type(raw).__name__}")
    for key in raw:
        if not isinstance(key, str):
            raise TypeError(f"{label} keys must be strings, got {type(key).__name__}")

    agency_field, agency_value = _is_present(raw, _AGENCY_FIELDS)
    if agency_field is None:
        raise ValueError(f"{label} must include an agency field: " + ", ".join(_AGENCY_FIELDS))
    agency = _required_text(agency_value, f"{label}.{agency_field}")

    code_field, code_value = _is_present(raw, _CODE_FIELDS)
    if code_field is None:
        raise ValueError(f"{label} must include a justification code field: " + ", ".join(_CODE_FIELDS))
    if isinstance(code_value, bool) or not isinstance(code_value, (str, int)):
        raise TypeError(f"{label}.{code_field} must be a string")
    code = " ".join(str(code_value).split())
    if not code:
        raise ValueError(f"{label}.{code_field} must not be blank")

    id_field, id_value = _is_present(raw, _AWARD_ID_FIELDS)
    award_id = None
    if id_field is not None:
        if isinstance(id_value, bool) or not isinstance(id_value, (str, int)):
            raise TypeError(f"{label}.{id_field} must be a string")
        award_id = " ".join(str(id_value).split())
        if award_id:
            if award_id in seen_ids:
                raise ValueError(f"{label}: duplicate award_id {award_id!r}")
            seen_ids.add(award_id)
        else:
            award_id = None

    amount_value = raw.get("amount")
    amount = _ZERO if amount_value is None else _decimal(amount_value, f"{label}.amount")
    award_date = _parse_date(raw.get("award_date"), f"{label}.award_date")

    in_emergency = raw.get("in_emergency")
    if in_emergency is not None and not isinstance(in_emergency, bool):
        raise TypeError(f"{label}.in_emergency must be a bool")

    return {
        "index": index,
        "award_id": award_id,
        "agency": agency,
        "code": code,
        "text": _optional_text(raw.get("justification_text"), f"{label}.justification_text"),
        "amount": amount,
        "cents": _cents(amount),
        "date": award_date,
        "in_emergency": in_emergency,
    }


def _parse_awards(awards: Any) -> list[dict[str, Any]]:
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")
    seen_ids: set[str] = set()
    return [_parse_award(raw, index, seen_ids) for index, raw in enumerate(awards)]


def detectEmergencyWaiverPatterns(
    awards: Iterable[Mapping[str, Any]],
    thresholds: Thresholds | Mapping[str, Any] | None = None,
) -> tuple[EmergencyWaiverPattern, ...]:
    """Return one :class:`EmergencyWaiverPattern` per award showing a pattern.

    ``awards`` is an iterable of award mappings and ``thresholds`` a
    :class:`Thresholds` instance, a mapping of threshold overrides merged over
    :data:`DEFAULT_THRESHOLDS`, or ``None`` for the defaults.  See the module
    docstring for the accepted fields, threshold semantics and output order.

    Raises :class:`TypeError` for malformed input and :class:`ValueError` for
    invalid values, a missing agency or justification code, or a duplicate
    ``award_id``.  The input is never mutated.
    """
    limits = _coerce_thresholds(thresholds)
    parsed = _parse_awards(awards)

    # Group counts and totals per agency and per (agency, justification code).
    agency_count: dict[str, int] = {}
    agency_label: dict[str, str] = {}
    code_label: dict[tuple[str, str], str] = {}
    group_count: dict[tuple[str, str], int] = {}
    group_total: dict[tuple[str, str], Decimal] = {}
    for award in parsed:
        agency_key = award["agency"].casefold()
        code_key = award["code"].casefold()
        key = (agency_key, code_key)
        agency_label.setdefault(agency_key, award["agency"])
        code_label.setdefault(key, award["code"])
        agency_count[agency_key] = agency_count.get(agency_key, 0) + 1
        group_count[key] = group_count.get(key, 0) + 1
        # Sum the cent-quantized amounts under the report context so the
        # group total never depends on the caller's decimal context.
        with localcontext(_REPORT_CONTEXT):
            group_total[key] = group_total.get(key, _ZERO) + award["cents"]

    # Whether an (agency, justification_code) group counts as repeated use.
    repeated: dict[tuple[str, str], bool] = {}
    for key, count in group_count.items():
        total_count = agency_count[key[0]]
        with localcontext(_EXACT_CONTEXT):
            repeated[key] = count >= limits.repeat_min_awards or Decimal(count) > (
                limits.repeat_min_share * Decimal(total_count)
            )

    patterns: list[EmergencyWaiverPattern] = []
    for award in parsed:
        agency_key = award["agency"].casefold()
        code_key = award["code"].casefold()
        key = (agency_key, code_key)
        count = group_count[key]
        total = group_total[key]
        total_count = agency_count[agency_key]

        signals: list[str] = []
        if award["cents"] >= limits.high_value_amount:
            signals.append(SIGNAL_HIGH_VALUE)
        if award["in_emergency"] is False:
            signals.append(SIGNAL_NOT_IN_EMERGENCY)
        if repeated[key]:
            signals.append(SIGNAL_REPEATED_USE)
        if not signals:
            continue

        patterns.append(
            EmergencyWaiverPattern(
                award_index=award["index"],
                award_id=award["award_id"],
                agency=agency_label[agency_key],
                justification_code=code_label[key],
                justification_text=award["text"],
                amount=_money(award["amount"]),
                award_date=None if award["date"] is None else award["date"].isoformat(),
                in_emergency=award["in_emergency"],
                agency_award_count=count,
                agency_award_total=_money(total),
                justification_share=_share_text(count, total_count),
                signals=tuple(signals),
            )
        )

    # award_date is ISO YYYY-MM-DD, so string order is chronological order.
    patterns.sort(
        key=lambda pattern: (
            pattern.agency.casefold(),
            pattern.agency,
            pattern.justification_code.casefold(),
            pattern.justification_code,
            pattern.award_date is None,
            pattern.award_date or "",
            pattern.award_index,
        )
    )
    return tuple(patterns)
