"""Deterministic severity flags for emergency appropriation items.

The public entry points are :class:`AppropriationItem` and
:func:`flag_emergency_appropriations`.  An emergency appropriation item is a
public-record line item adopted outside the ordinary budget cycle; each
:class:`AppropriationItem` carries the recorded dollar amount, the roll-call
vote margin and the number of days of public notice that preceded adoption.
Only those recorded fields are compared against caller-supplied thresholds;
no judgement about any person or governing body is added.

Thresholds
----------
Thresholds may be passed as keyword arguments of :func:`flag_emergency_appropriations`:

    flag_emergency_appropriations(items, thresholds={"amount": "250000", "vote_margin": 2, "notice_period": 5})

or as a :class:`Thresholds` instance, or as keyword arguments of
:class:`Thresholds`.  Each threshold is optional (``None`` disables it) and
falls back to the matching entry of :data:`DEFAULT_THRESHOLDS` when omitted:

``amount``
    Non-negative :class:`~decimal.Decimal`, ``int`` or decimal string (for
    example ``"250000.00"``).  An item **exceeds** the amount threshold when
    its amount is strictly greater than it.
``vote_margin``
    Non-negative integer number of votes.  An item **exceeds** the
    vote-margin threshold when its recorded margin is strictly greater than
    it.
``notice_period``
    Non-negative integer (or decimal string) number of days.  An item
    **exceeds** the notice-period threshold when its recorded notice is
    strictly less than it.

A flag names the exceeded threshold: ``"amount"``, ``"vote_margin"`` or
``"notice_period"``, always reported in that canonical order.

Severity tiers
--------------
Tiers are evaluated in descending order and the first match wins:

* ``"critical"`` -- the item exceeds the amount threshold and reaches at
  least ``critical_multiplier`` times it (default ``2``, so "twice the amount
  threshold"), or at least ``critical_min_flags`` (default ``2``) thresholds
  are exceeded;
* ``"high"`` -- some thresholds are exceeded but the item is not critical
  while ``critical_min_flags`` is its default ``2``;
* ``"moderate"`` -- some thresholds are exceeded but the item is not critical
  while a caller raised ``critical_min_flags`` above ``2``;
* ``"low"`` -- no threshold is exceeded.

The multiplier applies only when an amount threshold is configured.

Output
------
:func:`flag_emergency_appropriations` returns a JSON-compatible dictionary
with the normalized ``thresholds``, ``total``, ``flagged_count``, ``counts``
(flagged items per severity tier, every tier present in :data:`SEVERITIES`
order), ``flagged`` (items with at least one exceeded threshold), ``by_tier``
(tier -> sorted item ids), ``tier_counts`` (items per tier, flagged or not)
and ``results``.  Each result carries ``item_id``, the normalized recorded
fields, ``exceeded`` (the flags in canonical order), ``flag_count``,
``severity`` and ``flagged``.  Results are sorted by severity rank then
``item_id`` so the same records always produce the same output regardless of
input order.

Records may be :class:`AppropriationItem` instances or mappings with the same
keys; mappings are coerced without mutating the input.  Only the Python
standard library is used, and all arithmetic is exact
:class:`~decimal.Decimal` arithmetic carried out in a local context.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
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
    "FLAG_AMOUNT",
    "FLAG_NOTICE_PERIOD",
    "FLAG_VOTE_MARGIN",
    "FLAGS",
    "SEVERITIES",
    "SEVERITY_CRITICAL",
    "SEVERITY_HIGH",
    "SEVERITY_LOW",
    "SEVERITY_MODERATE",
    "AppropriationItem",
    "Thresholds",
    "flag_emergency_appropriations",
]

FLAG_AMOUNT = "amount"
FLAG_VOTE_MARGIN = "vote_margin"
FLAG_NOTICE_PERIOD = "notice_period"
FLAGS: tuple[str, ...] = (FLAG_AMOUNT, FLAG_VOTE_MARGIN, FLAG_NOTICE_PERIOD)

SEVERITY_CRITICAL = "critical"
SEVERITY_HIGH = "high"
SEVERITY_MODERATE = "moderate"
SEVERITY_LOW = "low"
SEVERITIES: tuple[str, ...] = (
    SEVERITY_CRITICAL,
    SEVERITY_HIGH,
    SEVERITY_MODERATE,
    SEVERITY_LOW,
)
_SEVERITY_RANK = {severity: rank for rank, severity in enumerate(SEVERITIES)}

DEFAULT_THRESHOLDS: Mapping[str, Any] = MappingProxyType(
    {
        "amount": Decimal("100000.00"),
        "vote_margin": 0,
        "notice_period": 3,
        "critical_min_flags": 2,
        "critical_multiplier": Decimal(2),
    }
)
_THRESHOLD_KEYS = frozenset(DEFAULT_THRESHOLDS)

_ZERO = Decimal(0)

# Exact comparisons: rounding during threshold arithmetic would be an error.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)


def _decimal(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label} must be a Decimal, int or decimal string")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label} must not be blank")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label} is not a decimal number: {value!r}") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label} must be finite")
    if amount < 0:
        raise ValueError(f"{label} must not be negative")
    # Canonicalise signed zero so equal amounts compare and render identically.
    return _ZERO if amount == 0 else amount


def _int(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an int")
    if value < minimum:
        raise ValueError(f"{label} must be at least {minimum}, got {value}")
    return value


def _item_id(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("item_id must be a non-empty string")
    text = " ".join(value.split())
    if not text:
        raise ValueError("item_id must be a non-empty string")
    return text


def _optional_text(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label} must not be blank")
    return text


@dataclass(frozen=True)
class AppropriationItem:
    """One emergency appropriation item as recorded in the public record.

    ``amount`` accepts a non-negative :class:`~decimal.Decimal`, ``int`` or
    decimal string and is stored as a ``Decimal``; floats are rejected because
    they cannot represent cents exactly.  ``vote_margin`` is the non-negative
    integer number of votes by which the item passed and ``notice_days`` is
    the non-negative number of days of public notice given before adoption.
    ``title`` is an optional, non-blank display label.
    """

    item_id: str
    amount: Decimal
    vote_margin: int
    notice_days: int
    title: str | None = None

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        set_field(self, "item_id", _item_id(self.item_id))
        set_field(self, "amount", _decimal(self.amount, f"{self.item_id} amount"))
        set_field(self, "vote_margin", _int(self.vote_margin, f"{self.item_id} vote_margin"))
        set_field(self, "notice_days", _int(self.notice_days, f"{self.item_id} notice_days"))
        set_field(self, "title", _optional_text(self.title, f"{self.item_id} title"))


@dataclass(frozen=True)
class Thresholds:
    """Resolved emergency-appropriation thresholds.

    Every attribute defaults to :data:`DEFAULT_THRESHOLDS`; pass ``None``
    explicitly to disable a threshold.  ``critical_min_flags`` is the number
    of exceeded thresholds that makes an item ``"critical"`` and
    ``critical_multiplier`` is the multiple of the amount threshold an item
    must reach to be ``"critical"`` on the amount flag alone.
    """

    amount: Decimal | None = DEFAULT_THRESHOLDS["amount"]
    vote_margin: int | None = DEFAULT_THRESHOLDS["vote_margin"]
    notice_period: Decimal | None = DEFAULT_THRESHOLDS["notice_period"]
    critical_min_flags: int = DEFAULT_THRESHOLDS["critical_min_flags"]
    critical_multiplier: Decimal = DEFAULT_THRESHOLDS["critical_multiplier"]

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        set_field(self, "amount", None if self.amount is None else _decimal(self.amount, "thresholds.amount"))
        set_field(
            self,
            "vote_margin",
            None if self.vote_margin is None else _int(self.vote_margin, "thresholds.vote_margin"),
        )
        set_field(
            self,
            "notice_period",
            None if self.notice_period is None else _decimal(self.notice_period, "thresholds.notice_period"),
        )
        set_field(
            self,
            "critical_min_flags",
            _int(self.critical_min_flags, "thresholds.critical_min_flags", minimum=1),
        )
        set_field(
            self,
            "critical_multiplier",
            _decimal(self.critical_multiplier, "thresholds.critical_multiplier"),
        )
        if self.critical_multiplier < 1:
            raise ValueError("thresholds.critical_multiplier must be at least 1")

    def as_dict(self) -> dict[str, Any]:
        """Return the normalized thresholds as a plain dictionary."""
        return {field.name: getattr(self, field.name) for field in fields(self)}


def _coerce_thresholds(thresholds: Any) -> Thresholds:
    if thresholds is None:
        return Thresholds()
    if isinstance(thresholds, Thresholds):
        return thresholds
    if not isinstance(thresholds, Mapping):
        raise TypeError("thresholds must be a Thresholds instance, a mapping or None")
    unknown = sorted(set(thresholds) - _THRESHOLD_KEYS, key=str)
    if unknown:
        raise ValueError(f"thresholds: unknown key(s) {unknown!r}")
    return Thresholds(**_filled_thresholds(thresholds))


def _filled_thresholds(overrides: Mapping[str, Any]) -> dict[str, Any]:
    filled = dict(DEFAULT_THRESHOLDS)
    filled.update(overrides)
    return filled


def _coerce_item(record: Any, index: int) -> AppropriationItem:
    if isinstance(record, AppropriationItem):
        return record
    if isinstance(record, Mapping):
        allowed = {"item_id", "amount", "vote_margin", "notice_days", "title"}
        unknown = sorted(set(record) - allowed, key=str)
        if unknown:
            raise ValueError(f"items[{index}]: unknown key(s) {unknown!r}")
        for key in ("item_id", "amount", "vote_margin", "notice_days"):
            if key not in record:
                raise ValueError(f"items[{index}]: missing required key {key!r}")
        return AppropriationItem(**{key: record[key] for key in allowed if key in record})
    raise TypeError(
        f"items[{index}] must be an AppropriationItem or a mapping, not {type(record).__name__}"
    )


def _exceeded_flags(item: AppropriationItem, thresholds: Thresholds) -> list[str]:
    exceeded: list[str] = []
    if thresholds.amount is not None and item.amount > thresholds.amount:
        exceeded.append(FLAG_AMOUNT)
    if thresholds.vote_margin is not None and item.vote_margin > thresholds.vote_margin:
        exceeded.append(FLAG_VOTE_MARGIN)
    if thresholds.notice_period is not None and Decimal(item.notice_days) < thresholds.notice_period:
        exceeded.append(FLAG_NOTICE_PERIOD)
    return exceeded


def _severity(item: AppropriationItem, exceeded: list[str], thresholds: Thresholds) -> str:
    with localcontext(_EXACT_CONTEXT):
        amount_is_critical = False
        if thresholds.amount is not None and FLAG_AMOUNT in exceeded:
            # "Exceeds the multiplier threshold" includes reaching it exactly.
            amount_is_critical = item.amount >= thresholds.amount * thresholds.critical_multiplier
    if not exceeded:
        return SEVERITY_LOW
    if amount_is_critical or len(exceeded) >= thresholds.critical_min_flags:
        return SEVERITY_CRITICAL
    if thresholds.critical_min_flags == 2:
        return SEVERITY_HIGH
    return SEVERITY_MODERATE


def _collect_items(items: Any) -> list[AppropriationItem]:
    if isinstance(items, (Mapping, str, bytes, bytearray)):
        raise TypeError("items must be an iterable of AppropriationItem or mappings")

    collected: list[AppropriationItem] = []
    seen: set[str] = set()
    for index, record in enumerate(items):
        item = _coerce_item(record, index)
        if item.item_id in seen:
            raise ValueError(f"items[{index}]: duplicate item_id {item.item_id!r}")
        seen.add(item.item_id)
        collected.append(item)
    return collected


def flag_emergency_appropriations(
    items: Iterable[AppropriationItem | Mapping[str, Any]],
    *,
    thresholds: Thresholds | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Flag emergency appropriation ``items`` against ``thresholds``.

    ``items`` is an iterable of :class:`AppropriationItem` instances or
    mappings with the same keys and unique ``item_id`` values; the input is
    never mutated.  ``thresholds`` may be a :class:`Thresholds` instance, a
    mapping of threshold overrides merged over :data:`DEFAULT_THRESHOLDS`, or
    ``None`` for the defaults.

    See the module docstring for threshold semantics, severity tiers and the
    returned dictionary.  Results are deterministic: sorted by severity rank
    then ``item_id``.
    """
    resolved = _coerce_thresholds(thresholds)
    collected = _collect_items(items)

    results: list[dict[str, Any]] = []
    for item in collected:
        exceeded = _exceeded_flags(item, resolved)
        results.append(
            {
                "item_id": item.item_id,
                "title": item.title,
                "amount": item.amount,
                "vote_margin": item.vote_margin,
                "notice_days": item.notice_days,
                "exceeded": exceeded,
                "flag_count": len(exceeded),
                "severity": _severity(item, exceeded, resolved),
                "flagged": bool(exceeded),
            }
        )
    results.sort(key=lambda row: (_SEVERITY_RANK[row["severity"]], row["item_id"]))

    counts: dict[str, int] = dict.fromkeys(SEVERITIES, 0)
    tier_counts: dict[str, int] = dict.fromkeys(SEVERITIES, 0)
    by_tier: dict[str, list[str]] = {severity: [] for severity in SEVERITIES}
    for row in results:
        tier_counts[row["severity"]] += 1
        if row["flagged"]:
            counts[row["severity"]] += 1
            by_tier[row["severity"]].append(row["item_id"])

    flagged = [row for row in results if row["flagged"]]
    return {
        "thresholds": resolved.as_dict(),
        "total": len(results),
        "flagged_count": len(flagged),
        "flagged": flagged,
        "counts": counts,
        "tier_counts": tier_counts,
        "by_tier": by_tier,
        "results": results,
    }
