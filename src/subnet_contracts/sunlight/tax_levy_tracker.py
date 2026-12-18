"""Deterministic fiscal-year comparisons of public property tax levy notices.

The tracker compares annual property tax levy notices published by
municipalities, counties and school districts.  It reports exact signed
dollar changes between fiscal years with links to the official notices and
never comments on people or policy choices.  Only the Python standard library
is used; all money and percentage arithmetic uses :class:`decimal.Decimal`.

Input
-----
:func:`compare_tax_levies` accepts a sequence of notice mappings::

    [
        {
            "jurisdiction_id": "example-county",
            "jurisdiction_type": "county",
            "fiscal_year": 2026,
            "levy_amount": "18250000.00",
            "notice_url": "https://records.example.gov/fy2026-levy.pdf",
            "notice_title": "FY2026 Property Tax Levy Notice",
            "published_at": "2025-09-15",
        },
        ...
    ]

``jurisdiction_type`` must be ``"municipal"``, ``"county"`` or
``"school_district"`` and must be the same on every notice for a
jurisdiction.  ``fiscal_year`` is a positive ``int`` (not ``bool``).
``levy_amount`` is a non-negative :class:`~decimal.Decimal`, ``int`` or
decimal string; floats, booleans, non-finite values and malformed strings are
rejected.  ``notice_url`` must be an absolute HTTP(S) URL; ``notice_title``
and ``published_at`` are optional non-blank strings.  A jurisdiction may have
only one notice per fiscal year.

Output
------
The result has ``jurisdictions`` sorted by ``jurisdiction_id`` and a
``summary`` of counts.  Each jurisdiction lists its ``notices`` in fiscal-year
order and one ``changes`` entry per pair of adjacent notices.  A change
carries ``from_fiscal_year``, ``to_fiscal_year``, ``years_between``,
``prior_levy``, ``current_levy``, ``delta``, ``percentage``,
``prior_notice`` and ``current_notice``.  ``percentage`` is::

    (current_levy - prior_levy) / prior_levy * 100

computed at a fixed 28-digit precision; it is ``None`` when the prior levy is
zero.  Dollar deltas are exact.  Inputs are never mutated.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import (
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    Overflow,
    localcontext,
)
from typing import Any
from urllib.parse import urlsplit

__all__ = ["compare_tax_levies"]

JURISDICTION_TYPES = ("municipal", "county", "school_district")

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)

# Dollar subtraction must be exact; unexpected rounding is an error.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Percentages may repeat, so a fixed precision keeps them deterministic
# regardless of the caller's context.
_PERCENT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _fiscal_year(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    if value <= 0:
        raise ValueError(f"{label}: must be positive")
    return value


def _levy_amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        text = _text(value, label)
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal amount") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must not be negative")
    # Canonicalize signed zero so equal amounts always render the same way.
    return _ZERO if amount == 0 else amount


def _notice_url(value: Any, label: str) -> str:
    url = _text(value, label)
    if any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in url):
        raise ValueError(f"{label}: must not contain whitespace or control characters")
    try:
        parts = urlsplit(url)
        parts.port  # Raises ValueError for a malformed or out-of-range port.
    except ValueError:
        raise ValueError(f"{label}: is not a valid absolute URL") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError(f"{label}: must use the http or https scheme")
    if not parts.hostname:
        raise ValueError(f"{label}: must include a hostname")
    if parts.username is not None or parts.password is not None:
        raise ValueError(f"{label}: must not include credentials")
    return url


def _optional_text(notice: Mapping[str, Any], field: str, label: str) -> str | None:
    value = notice.get(field)
    return None if value is None else _text(value, f"{label}.{field}")


def _normalize_notice(notice: Any, label: str) -> dict[str, Any]:
    if not isinstance(notice, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    for field in (
        "jurisdiction_id",
        "jurisdiction_type",
        "fiscal_year",
        "levy_amount",
        "notice_url",
    ):
        if field not in notice:
            raise ValueError(f"{label}: missing {field}")
    jurisdiction_type = _text(
        notice["jurisdiction_type"], f"{label}.jurisdiction_type"
    )
    if jurisdiction_type not in JURISDICTION_TYPES:
        raise ValueError(
            f"{label}.jurisdiction_type: unknown type {jurisdiction_type!r}"
        )
    return {
        "jurisdiction_id": _text(
            notice["jurisdiction_id"], f"{label}.jurisdiction_id"
        ),
        "jurisdiction_type": jurisdiction_type,
        "fiscal_year": _fiscal_year(notice["fiscal_year"], f"{label}.fiscal_year"),
        "levy_amount": _levy_amount(notice["levy_amount"], f"{label}.levy_amount"),
        "notice": {
            "notice_url": _notice_url(notice["notice_url"], f"{label}.notice_url"),
            "title": _optional_text(notice, "notice_title", label),
            "published_at": _optional_text(notice, "published_at", label),
        },
    }


def _percentage(prior: Decimal, delta: Decimal) -> Decimal | None:
    if prior == 0:
        return None
    with localcontext(_PERCENT_CONTEXT):
        return delta / prior * _HUNDRED


def _change(prior: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    with localcontext(_EXACT_CONTEXT):
        delta = current["levy_amount"] - prior["levy_amount"]
    return {
        "from_fiscal_year": prior["fiscal_year"],
        "to_fiscal_year": current["fiscal_year"],
        "years_between": current["fiscal_year"] - prior["fiscal_year"],
        "prior_levy": prior["levy_amount"],
        "current_levy": current["levy_amount"],
        "delta": delta,
        "percentage": _percentage(prior["levy_amount"], delta),
        "prior_notice": dict(prior["notice"]),
        "current_notice": dict(current["notice"]),
    }


def compare_tax_levies(notices: Any) -> dict[str, Any]:
    """Compare property tax levy notices across fiscal years.

    ``notices`` is a sequence of notice mappings as documented in the module
    docstring.  Returns per-jurisdiction notices in fiscal-year order, exact
    year-over-year dollar and percentage deltas, and summary counts.
    """
    if isinstance(notices, (str, bytes, bytearray, Mapping)) or not isinstance(
        notices, Sequence
    ):
        raise TypeError("notices: must be a sequence of levy notices")

    grouped: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(notices):
        label = f"notices[{index}]"
        notice = _normalize_notice(raw, label)
        jurisdiction_id = notice["jurisdiction_id"]
        group = grouped.setdefault(
            jurisdiction_id,
            {"jurisdiction_type": notice["jurisdiction_type"], "by_year": {}},
        )
        if group["jurisdiction_type"] != notice["jurisdiction_type"]:
            raise ValueError(
                f"{label}.jurisdiction_type: conflicts with earlier notices for "
                f"{jurisdiction_id!r}"
            )
        if notice["fiscal_year"] in group["by_year"]:
            raise ValueError(
                f"{label}: duplicate fiscal year {notice['fiscal_year']} for "
                f"{jurisdiction_id!r}"
            )
        group["by_year"][notice["fiscal_year"]] = notice

    jurisdictions: list[dict[str, Any]] = []
    for jurisdiction_id in sorted(grouped):
        group = grouped[jurisdiction_id]
        ordered = [group["by_year"][year] for year in sorted(group["by_year"])]
        jurisdictions.append(
            {
                "jurisdiction_id": jurisdiction_id,
                "jurisdiction_type": group["jurisdiction_type"],
                "notices": [
                    {
                        "fiscal_year": notice["fiscal_year"],
                        "levy_amount": notice["levy_amount"],
                        "notice": dict(notice["notice"]),
                    }
                    for notice in ordered
                ],
                "changes": [
                    _change(prior, current)
                    for prior, current in zip(ordered, ordered[1:])
                ],
            }
        )

    return {
        "jurisdictions": jurisdictions,
        "summary": {
            "jurisdiction_count": len(jurisdictions),
            "notice_count": sum(len(item["notices"]) for item in jurisdictions),
            "change_count": sum(len(item["changes"]) for item in jurisdictions),
            "by_type": {
                kind: sum(
                    1 for item in jurisdictions if item["jurisdiction_type"] == kind
                )
                for kind in JURISDICTION_TYPES
            },
        },
    }
