"""Detect split-purchase patterns in a contract award ledger.

The public entry point is :func:`detectProcurementSplitThresholds`.  A split
purchase is a requirement broken into several smaller awards, each at or below
a competition threshold, whose combined value exceeds it.  The detector groups
awards by ``(agency, vendor)``, chains awards whose dates are closely spaced,
and flags every chain of at least ``min_awards`` awards whose total is above
the threshold.  It only compares recorded figures; no judgement about any
agency or vendor is made and nothing is fetched over the network.

Awards
------
``awards`` is an iterable of mappings, each carrying:

* ``agency`` -- the awarding agency (non-blank string);
* ``vendor`` -- the recipient vendor (non-blank string);
* ``amount`` -- an :class:`int`, :class:`~decimal.Decimal` or string such as
  ``"$9,500.00"``; floats and booleans are rejected as inexact, negative
  amounts are rejected;
* ``award_date`` -- a :class:`~datetime.date` or ISO ``YYYY-MM-DD`` string;

and optionally ``award_id`` (string or int, unique when supplied).  Agency and
vendor names are matched ignoring case and repeated whitespace; the first
spelling seen is reported.

Awards strictly above the threshold were already large enough to require
competition, so they never take part in a split.  Undated awards cannot be
spaced in time and are ignored as well.

Options
-------
``options`` is ``None`` (all defaults) or a mapping with any of:

``threshold``
    Positive amount (default ``10000``).  A chain is flagged when its total is
    strictly greater than this value.
``window_days``
    Non-negative integer (default ``30``).  Consecutive awards (by date) to
    the same vendor from the same agency belong to one chain when they are at
    most this many days apart.
``min_awards``
    Integer, at least 2 (default ``2``).  Minimum number of awards in a
    flagged chain.

Unknown keys raise :class:`ValueError`.

Results
-------
A tuple of :class:`SplitPurchaseFlag` ordered by first award date, agency,
vendor (case-insensitive) and the first award's input position.  Amounts are
reported as strings quantized to cents.  Inputs are never mutated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any

__all__ = [
    "DEFAULT_OPTIONS",
    "SplitPurchaseFlag",
    "detectProcurementSplitThresholds",
]

DEFAULT_OPTIONS: Mapping[str, Any] = MappingProxyType(
    {
        "threshold": Decimal("10000"),
        "window_days": 30,
        "min_awards": 2,
    }
)

_CENTS = Decimal("0.01")


@dataclass(frozen=True)
class SplitPurchaseFlag:
    """A chain of closely spaced awards whose combined value exceeds the threshold.

    ``award_indices`` are 0-based input positions and ``award_ids`` the
    matching identifiers (``None`` where absent), both in chronological order.
    Dates are ISO ``YYYY-MM-DD`` strings and ``span_days`` is the number of
    days between the first and last award.  ``total_amount``, ``threshold``
    and ``excess_amount`` (total minus threshold) are two-decimal strings.
    """

    agency: str
    vendor: str
    award_indices: tuple[int, ...]
    award_ids: tuple[str | None, ...]
    first_date: str
    last_date: str
    span_days: int
    award_count: int
    total_amount: str
    threshold: str
    excess_amount: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "agency": self.agency,
            "vendor": self.vendor,
            "award_indices": list(self.award_indices),
            "award_ids": list(self.award_ids),
            "first_date": self.first_date,
            "last_date": self.last_date,
            "span_days": self.span_days,
            "award_count": self.award_count,
            "total_amount": self.total_amount,
            "threshold": self.threshold,
            "excess_amount": self.excess_amount,
        }


def _decimal(value: Any, label: str) -> Decimal:
    if isinstance(value, (bool, float)) or not isinstance(value, (int, Decimal, str)):
        raise TypeError(f"{label} must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, str):
        text = value.strip().replace(",", "").removeprefix("$")
        try:
            value = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label} is not a decimal number: {value!r}") from None
    amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label} must be finite")
    return amount


def _integer(value: Any, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an int")
    if value < minimum:
        raise ValueError(f"{label} must be at least {minimum}")
    return value


def _money(amount: Decimal) -> str:
    return f"{amount.quantize(_CENTS, rounding=ROUND_HALF_UP):f}"


def _resolve_options(options: Mapping[str, Any] | None) -> tuple[Decimal, int, int]:
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        raise TypeError("options must be a mapping or None")
    unknown = sorted((key for key in options if key not in DEFAULT_OPTIONS), key=str)
    if unknown:
        raise ValueError(f"options: unknown key(s) {unknown!r}")
    merged = {**DEFAULT_OPTIONS, **options}
    threshold = _decimal(merged["threshold"], "options.threshold")
    if threshold <= 0:
        raise ValueError("options.threshold must be positive")
    window_days = _integer(merged["window_days"], "options.window_days", 0)
    min_awards = _integer(merged["min_awards"], "options.min_awards", 2)
    return threshold, window_days, min_awards


def _name(raw: Mapping[str, Any], field: str, label: str) -> str:
    value = raw.get(field)
    if not isinstance(value, str):
        raise TypeError(f"{label}.{field} must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}.{field} must not be blank")
    return text


def _parse_date(value: Any, label: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{label} must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label} is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(f"{label} must be a date or YYYY-MM-DD string, got {type(value).__name__}")


def _parse_award(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    label = f"awards[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping, got {type(raw).__name__}")

    award_id = raw.get("award_id")
    if award_id is not None:
        if isinstance(award_id, bool) or not isinstance(award_id, (str, int)):
            raise TypeError(f"{label}.award_id must be a string or int")
        award_id = str(award_id).strip() or None
        if award_id is not None:
            if award_id in seen_ids:
                raise ValueError(f"{label}: duplicate award_id {award_id!r}")
            seen_ids.add(award_id)

    if raw.get("amount") is None:
        raise ValueError(f"{label}.amount is required")
    amount = _decimal(raw["amount"], f"{label}.amount")
    if amount < 0:
        raise ValueError(f"{label}.amount must not be negative")

    return {
        "index": index,
        "award_id": award_id,
        "agency": _name(raw, "agency", label),
        "vendor": _name(raw, "vendor", label),
        "amount": amount,
        "date": _parse_date(raw.get("award_date"), f"{label}.award_date"),
    }


def _chains(awards: list[dict[str, Any]], window_days: int) -> list[list[dict[str, Any]]]:
    chains: list[list[dict[str, Any]]] = []
    for award in sorted(awards, key=lambda item: (item["date"], item["index"])):
        if chains and (award["date"] - chains[-1][-1]["date"]).days <= window_days:
            chains[-1].append(award)
        else:
            chains.append([award])
    return chains


def detectProcurementSplitThresholds(
    awards: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[SplitPurchaseFlag, ...]:
    """Return one :class:`SplitPurchaseFlag` per suspected split purchase.

    See the module docstring for the accepted fields, options and output
    order.  Raises :class:`TypeError` for malformed input and
    :class:`ValueError` for invalid values or a duplicate ``award_id``.
    """
    threshold, window_days, min_awards = _resolve_options(options)
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(awards, Iterable):
        raise TypeError("awards must be an iterable of mappings")
    seen_ids: set[str] = set()
    parsed = [_parse_award(raw, index, seen_ids) for index, raw in enumerate(awards)]

    labels: dict[tuple[str, str], tuple[str, str]] = {}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for award in parsed:
        key = (award["agency"].casefold(), award["vendor"].casefold())
        labels.setdefault(key, (award["agency"], award["vendor"]))
        if award["date"] is not None and award["amount"] <= threshold:
            groups.setdefault(key, []).append(award)

    flags: list[SplitPurchaseFlag] = []
    for key, group in groups.items():
        agency, vendor = labels[key]
        for chain in _chains(group, window_days):
            total = sum((award["amount"] for award in chain), Decimal(0))
            if len(chain) < min_awards or total <= threshold:
                continue
            first, last = chain[0]["date"], chain[-1]["date"]
            flags.append(
                SplitPurchaseFlag(
                    agency=agency,
                    vendor=vendor,
                    award_indices=tuple(award["index"] for award in chain),
                    award_ids=tuple(award["award_id"] for award in chain),
                    first_date=first.isoformat(),
                    last_date=last.isoformat(),
                    span_days=(last - first).days,
                    award_count=len(chain),
                    total_amount=_money(total),
                    threshold=_money(threshold),
                    excess_amount=_money(total - threshold),
                )
            )

    flags.sort(
        key=lambda flag: (
            flag.first_date,
            flag.agency.casefold(),
            flag.vendor.casefold(),
            flag.award_indices[0],
        )
    )
    return tuple(flags)
