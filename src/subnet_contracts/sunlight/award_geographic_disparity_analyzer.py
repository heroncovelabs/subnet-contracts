"""Deterministic geographic disparity analysis of public award ledgers.

The public entry points are :class:`DisparityRecord` and
:func:`analyzeAwardGeographicDisparity`.  Given an iterable of award records
that each name a region and an amount, the analyzer groups the awards by
region and reports, for every region, its share of the ledger total, its
share relative to the most-funded region and the objective rules that
characterise it.  Concentration of the regional shares is reported alongside
the per-region rows.

Only the recorded region, amount and vendor of each award are measured; no
judgement about any region, vendor, recipient or official is made.

Awards
------
``awards`` is an iterable (not a mapping, string or bytes) of mappings.  Each
award mapping has:

``region``
    Non-empty string naming the geographic region.  Surrounding and repeated
    internal whitespace is collapsed.  Regions are distinct when their names
    differ only by case, so the display name is the case-insensitive
    smallest spelling seen for the region.
``amount``
    Whole-cent :class:`~decimal.Decimal`, ``int`` (not ``bool``) or decimal
    string such as ``"1250000.00"``, ``"$1,250.50"`` or ``"(500.00)"``
    (accounting negative).  Floats and booleans are rejected because they
    cannot represent cents exactly.  Negative amounts (de-obligations) are
    kept and reduce the region and ledger totals.
``award_id`` (optional)
    Non-blank string or ``int`` (not ``bool``) identifying the award; must
    be unique across the ledger so a duplicated record cannot inflate a
    region's total.
``vendor`` (optional)
    Non-empty string; normalized as ``region`` and used only to count the
    distinct vendors recorded for a region.

Unknown keys are ignored.

Options
-------
``options`` is ``None`` or a mapping with any of:

``disparity_threshold``
    A region is flagged ``outlier_region`` when its share of the ledger
    total is strictly above this fraction.  Default
    :data:`DEFAULT_DISPARITY_THRESHOLD` (``0.30``).  Must be greater than
    ``0`` and at most ``1``.
``dominant_threshold``
    A region is flagged ``dominant_region`` when its share of the ledger
    total is strictly above this fraction.  Default
    :data:`DEFAULT_DOMINANT_THRESHOLD` (``0.50``).  Must be greater than
    ``0`` and at most ``1``, and not lower than ``disparity_threshold``.
``min_regions``
    Minimum number of regions (with awards) in the ledger before
    ``outlier_region`` is assessed; defaults to and is never less than
    :data:`MIN_REGIONS` (``2``).
``top_n``
    Number of top regions listed in the concentration block, default ``3``
    (and never less than ``1``).

Shares and arithmetic
---------------------
Amounts are summed as exact integer cents and every ratio is computed from
integers and rounded half-up, so results never depend on the caller's
Decimal context and are deterministic.  For a region ``amount`` and a
positive ledger net total::

    share            = amount / total          (four decimals, "0.6667")
    share_pct        = amount * 100 / total    (two decimals, "66.67")
    relative_to_top  = amount / top_amount     (four decimals, "1.0000")

``top_n_share`` is the combined share of the first ``top_n`` regions and the
ledger ``hhi`` is the Herfindahl-Hirschman index of the regional shares on
the conventional 0-to-10,000 scale (two decimals, ``"5555.56"``).  HHI is
computed from the region totals exactly as
:func:`subnet_contracts.sunlight.vendor_concentration_index.build_vendor_concentration_index`
computes it for vendors.

When the net total is zero, concentration is not meaningful: HHI is
``"0.00"``, every share and percentage is zero and ``relative_to_top`` is
``"0.0000"``; share-based values (``top_region_share``, ``top_n_share``,
``relative_to_top``) are ``None`` because no region holds a share of the
total.  When the net total is negative the region with the smallest (most
negative) amount is the ``top_region``, share-based values are ``None`` and
shares are the honest signed fractions of the net total.  With no awards
``top_region`` is ``None`` and ``top_region_share`` and ``top_n_share`` are
``None``.

Labels
------
Each region carries sorted, objective, rule-based labels:

* ``"outlier_region"`` -- at least ``min_regions`` regions are present, the
  net total is positive and the share is strictly above
  ``disparity_threshold``;
* ``"dominant_region"`` -- the net total is positive and the share is
  strictly above ``dominant_threshold``;
* ``"above_average"`` -- the net total is positive and the amount is
  strictly above the equal regional average;
* ``"below_average"`` -- the net total is positive and the amount is
  strictly below the equal regional average;
* ``"negative_amount"`` -- the region's net amount is negative.

The concentration block carries sorted ledger labels: ``"single_region"``
(one region), ``"no_total_amount"`` (net total is zero) and exactly one
disparity band when the net total is positive -- ``"highly_disparate"``
(HHI at least :data:`HHI_HIGHLY_DISPARATE`), ``"moderately_disparate"``
(HHI at least :data:`HHI_MODERATELY_DISPARATE`) or ``"balanced"`` (below).

Records and output
------------------
Rows are :class:`DisparityRecord` instances ordered by amount descending and,
on ties, by region key ascending (ascending amount when the net total is
negative).  :func:`analyzeAwardGeographicDisparity` returns::

    {
        "regions": [DisparityRecord, ...],
        "concentration": {
            "region_count", "award_count", "total_amount", "hhi",
            "top_region", "top_region_key", "top_region_share",
            "top_n_regions", "top_n_share", "labels",
        },
    }

Malformed input raises :class:`TypeError` for a wrong container or value
type and :class:`ValueError` for a missing field, blank text, invalid
amount, unknown option, inconsistent thresholds or duplicate ``award_id``.
Inputs are never mutated.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "DEFAULT_DISPARITY_THRESHOLD",
    "DEFAULT_DOMINANT_THRESHOLD",
    "DEFAULT_OPTIONS",
    "HHI_HIGHLY_DISPARATE",
    "HHI_MODERATELY_DISPARATE",
    "MIN_REGIONS",
    "DisparityRecord",
    "analyzeAwardGeographicDisparity",
]

DEFAULT_DISPARITY_THRESHOLD = 0.30
DEFAULT_DOMINANT_THRESHOLD = 0.50
DEFAULT_OPTIONS: dict[str, Any] = {
    "disparity_threshold": DEFAULT_DISPARITY_THRESHOLD,
    "dominant_threshold": DEFAULT_DOMINANT_THRESHOLD,
    "min_regions": 2,
    "top_n": 3,
}
MIN_REGIONS = 2
HHI_HIGHLY_DISPARATE = Decimal(5000)
HHI_MODERATELY_DISPARATE = Decimal(2500)
_OPTION_KEYS = frozenset(DEFAULT_OPTIONS)


@dataclass(frozen=True)
class DisparityRecord:
    """Per-region totals, shares and objective disparity labels.

    ``region`` is the normalized display name and ``region_key`` its
    case-folded grouping key.  ``amount`` is the net regional total as a
    two-decimal string; ``share`` (four decimals), ``share_pct`` (two
    decimals, 0-100 scale) and ``relative_to_top`` (four decimals) are
    derived from exact integer cents and read ``"0.0000"`` / ``"0.00"`` when
    the net total is zero.  ``is_outlier`` and ``is_dominant`` are true when
    the region carries the ``outlier_region`` and ``dominant_region`` labels,
    ``is_flagged`` is true when either label is present, and ``labels`` holds
    the sorted rule labels.
    """

    region: str
    region_key: str
    award_count: int
    vendor_count: int
    amount: str
    share: str
    share_pct: str
    relative_to_top: str | None
    is_outlier: bool
    is_dominant: bool
    labels: tuple[str, ...]

    @property
    def is_flagged(self) -> bool:
        """True when the region carries a disparity label."""
        return self.is_outlier or self.is_dominant

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dictionary view of the record."""
        return {
            "region": self.region,
            "region_key": self.region_key,
            "award_count": self.award_count,
            "vendor_count": self.vendor_count,
            "amount": self.amount,
            "share": self.share,
            "share_pct": self.share_pct,
            "relative_to_top": self.relative_to_top,
            "is_outlier": self.is_outlier,
            "is_dominant": self.is_dominant,
            "is_flagged": self.is_flagged,
            "labels": list(self.labels),
        }


@dataclass
class _RegionTotals:
    display: str
    count: int = 0
    cents: int = 0
    vendors: set[str] = field(default_factory=set)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label} must be a non-empty string")
    return text


def _optional_text(raw: Mapping[str, Any], key: str, label: str) -> str | None:
    if key not in raw or raw[key] is None:
        return None
    return _text(raw[key], f"{label}.{key}")


def _optional_award_id(raw: Mapping[str, Any], label: str) -> str | None:
    value = raw.get("award_id")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}.award_id must be a string or int")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}.award_id must not be blank")
    return text


def _cents(value: Any, label: str) -> int:
    if isinstance(value, (bool, float)):
        raise TypeError(
            f"{label} must be a Decimal, int or decimal string, "
            f"not {type(value).__name__}"
        )
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = "".join(value.split()).replace(",", "").replace("$", "")
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1]
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label} is not a number: {value!r}") from None
        if negative:
            amount = -amount
    else:
        raise TypeError(
            f"{label} must be a Decimal, int or decimal string, "
            f"not {type(value).__name__}"
        )
    if not amount.is_finite():
        raise ValueError(f"{label} must be finite")
    # Scale by hand in integer space so the check never depends on the
    # caller's Decimal context, which may carry very small precision.
    sign, digits, exponent = amount.as_tuple()
    coefficient = int("".join(str(digit) for digit in digits)) if digits else 0
    if exponent >= -2:
        result = coefficient * 10 ** (exponent + 2)
    else:
        divisor = 10 ** (-2 - exponent)
        whole, remainder = divmod(coefficient, divisor)
        if remainder:
            raise ValueError(f"{label} must be a whole number of cents")
        result = whole
    return -result if sign else result


def _format_ratio(numerator: int, denominator: int, digits: int) -> str:
    """Format ``numerator / denominator`` rounded half-up to ``digits`` places."""
    if denominator == 0:
        raise ValueError("denominator must not be zero")
    scale = 10**digits
    sign = "-" if (numerator < 0) != (denominator < 0) else ""
    quotient, remainder = divmod(abs(numerator) * scale, abs(denominator))
    if 2 * remainder >= abs(denominator):
        quotient += 1
    if quotient == 0:
        sign = ""
    text = str(quotient).rjust(digits + 1, "0")
    return f"{sign}{text[:-digits]}.{text[-digits:]}"


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}{whole}.{fraction:02d}"


def _fraction(value: Any, label: str) -> int:
    """Return an option fraction in ``(0, 1]`` scaled by ten thousand."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise TypeError(f"{label} must be a real number")
    fraction = value if isinstance(value, Decimal) else Decimal(str(value))
    if not fraction.is_finite():
        raise ValueError(f"{label} must be finite")
    if fraction <= 0 or fraction > 1:
        raise ValueError(f"{label} must be greater than 0 and at most 1: {value!r}")
    scaled = int(fraction * 10_000)
    if Decimal(scaled) != fraction.scaleb(4):
        raise ValueError(f"{label} must be a multiple of 0.0001: {value!r}")
    return scaled


def _count(value: Any, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an int")
    if value < minimum:
        raise ValueError(f"{label} must be at least {minimum}: {value!r}")
    return value


def _parse_options(options: Any) -> dict[str, Any]:
    if options is None:
        merged = dict(DEFAULT_OPTIONS)
    else:
        if not isinstance(options, Mapping):
            raise TypeError("options must be a mapping or None")
        unknown = sorted(set(options) - _OPTION_KEYS)
        if unknown:
            raise ValueError(f"unknown option keys: {unknown}")
        merged = {**DEFAULT_OPTIONS, **options}
    disparity = _fraction(merged["disparity_threshold"], "options.disparity_threshold")
    dominant = _fraction(merged["dominant_threshold"], "options.dominant_threshold")
    if dominant < disparity:
        raise ValueError(
            "options.dominant_threshold must not be lower than "
            "options.disparity_threshold"
        )
    return {
        "disparity": disparity,
        "dominant": dominant,
        "min_regions": _count(merged["min_regions"], "options.min_regions", MIN_REGIONS),
        "top_n": _count(merged["top_n"], "options.top_n", 1),
    }


@dataclass(frozen=True)
class _ParsedAward:
    region_key: str
    region: str
    cents: int
    vendor_key: str | None


def _gather(awards: Any) -> list[_ParsedAward]:
    if isinstance(awards, (Mapping, str, bytes, bytearray)) or not isinstance(
        awards, Iterable
    ):
        raise TypeError("awards must be an iterable of mappings")
    parsed: list[_ParsedAward] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(awards):
        label = f"awards[{index}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label} must be a mapping")
        for key in ("region", "amount"):
            if key not in raw:
                raise ValueError(f"{label} must include {key!r}")
        region = _text(raw["region"], f"{label}.region")
        award_id = _optional_award_id(raw, label)
        if award_id is not None:
            if award_id in seen_ids:
                raise ValueError(f"{label}: duplicate award_id {award_id!r}")
            seen_ids.add(award_id)
        vendor = _optional_text(raw, "vendor", label)
        parsed.append(
            _ParsedAward(
                region_key=region.casefold(),
                region=region,
                cents=_cents(raw["amount"], f"{label}.amount"),
                vendor_key=vendor.casefold() if vendor is not None else None,
            )
        )
    return parsed


def _ledger_labels(total: int, hhi: Decimal) -> list[str]:
    labels: set[str] = set()
    if total == 0:
        labels.add("no_total_amount")
    elif total > 0:
        if hhi >= HHI_HIGHLY_DISPARATE:
            labels.add("highly_disparate")
        elif hhi >= HHI_MODERATELY_DISPARATE:
            labels.add("moderately_disparate")
        else:
            labels.add("balanced")
    return sorted(labels)


def analyzeAwardGeographicDisparity(
    awards: Iterable[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze deterministic per-region award shares and disparities.

    See the module docstring for the accepted award fields, the options and
    the shape of the returned dictionary.
    """
    parsed = _gather(awards)
    limits = _parse_options(options)

    regions: dict[str, _RegionTotals] = {}
    for award in parsed:
        totals = regions.get(award.region_key)
        if totals is None:
            totals = regions[award.region_key] = _RegionTotals(display=award.region)
        elif award.region < totals.display:
            totals.display = award.region
        totals.count += 1
        totals.cents += award.cents
        if award.vendor_key is not None:
            totals.vendors.add(award.vendor_key)

    total = sum(totals.cents for totals in regions.values())
    region_count = len(regions)
    if total > 0:
        ordered = sorted(regions.items(), key=lambda item: (-item[1].cents, item[0]))
    elif total < 0:
        ordered = sorted(regions.items(), key=lambda item: (item[1].cents, item[0]))
    else:
        ordered = sorted(regions.items())
    top_cents = ordered[0][1].cents if ordered else 0

    rows: list[DisparityRecord] = []
    for key, totals in ordered:
        cents = totals.cents
        if total == 0:
            share = "0.0000"
            share_pct = "0.00"
        else:
            share = _format_ratio(cents, total, 4)
            share_pct = _format_ratio(cents * 100, total, 2)
        if total > 0:
            relative: str | None = _format_ratio(cents, top_cents, 4)
            scaled = cents * 10_000
            is_outlier = (
                region_count >= limits["min_regions"]
                and scaled > limits["disparity"] * total
            )
            is_dominant = scaled > limits["dominant"] * total
        elif total < 0:
            relative = None
            is_outlier = False
            is_dominant = False
        else:
            relative = "0.0000"
            is_outlier = False
            is_dominant = False
        labels: set[str] = set()
        if cents < 0:
            labels.add("negative_amount")
        if is_outlier:
            labels.add("outlier_region")
        if is_dominant:
            labels.add("dominant_region")
        if total > 0:
            # Above/below the equal regional average without division.
            compared = cents * region_count
            if compared > total:
                labels.add("above_average")
            elif compared < total:
                labels.add("below_average")
        rows.append(
            DisparityRecord(
                region=totals.display,
                region_key=key,
                award_count=totals.count,
                vendor_count=len(totals.vendors),
                amount=_money(cents),
                share=share,
                share_pct=share_pct,
                relative_to_top=relative,
                is_outlier=is_outlier,
                is_dominant=is_dominant,
                labels=tuple(sorted(labels)),
            )
        )

    if total == 0 or not regions:
        hhi = "0.00"
        top_region_share: str | None = None
    else:
        squared = sum(totals.cents * totals.cents for totals in regions.values()) * 10000
        hhi = _format_ratio(squared, total * total, 2)
        top_region_share = rows[0].share if total > 0 else None
    ledger_labels = _ledger_labels(total, Decimal(hhi))
    if region_count == 1:
        ledger_labels = sorted({*ledger_labels, "single_region"})
    top_n_totals = ordered[: limits["top_n"]]
    concentration: dict[str, Any] = {
        "region_count": region_count,
        "award_count": len(parsed),
        "total_amount": _money(total),
        "hhi": hhi,
        "top_region": rows[0].region if rows else None,
        "top_region_key": rows[0].region_key if rows else None,
        "top_region_share": top_region_share,
        "top_n_regions": [
            {
                "region": row.region,
                "region_key": row.region_key,
                "amount": row.amount,
                "share": row.share,
                "share_pct": row.share_pct,
            }
            for row in rows[: limits["top_n"]]
        ],
        "top_n_share": (
            _format_ratio(sum(totals.cents for _, totals in top_n_totals), total, 4)
            if total > 0
            else None
        ),
        "labels": ledger_labels,
    }
    return {"regions": rows, "concentration": concentration}
