"""Deterministic normalization and diffs of public capital bond records.

The engine compares municipal or county capital bond resolutions and
debt-authorization notices taken from official public records.  It reports
exact principal changes and field-level differences and never comments on
people or policy choices.  Only the Python standard library is used; all
money arithmetic uses :class:`decimal.Decimal`.

Input record
------------
A raw record is a mapping such as::

    {
        "resolution_number": "2026-14",
        "jurisdiction": "Suffolk County, NY",
        "document_type": "Bond Resolution",
        "purpose": "Road reconstruction",
        "principal_amount": "$4,500,000.00",
        "maturity_years": [2027, 2028, 2029],
        "adopted_on": "2026-03-10",
        "resolution_url": "https://records.example.gov/res-2026-14.pdf",
    }

Identity is read from ``resolution_id``, ``resolution_number`` or ``id`` (in
that order).  ``principal_amount`` (or ``principal``) must be a ``Decimal``,
an ``int`` (not ``bool``) or a decimal string optionally carrying a leading
``$`` and thousands separators; floats, non-finite and negative values are
rejected.  ``maturity_years`` is a single year or a sequence of calendar
years between 1900 and 2200; it is returned sorted and de-duplicated.  The
official link is read from ``resolution_url``, ``source_url`` or ``url`` and
must be an absolute HTTP(S) URL without credentials.

``document_type`` (or ``type``) is classified as ``"debt_authorization_notice"``
when its text mentions a notice and ``"bond_resolution"`` otherwise
(including when absent).

Diff output
-----------
:func:`diff_bond_resolutions` keys records by ``(jurisdiction,
resolution_id)`` and returns ``added``, ``removed`` and ``changed`` lists,
an ``unchanged`` list of keys, and ``totals`` with the exact ``before`` and
``after`` principal sums and their ``delta``.  Every list is sorted by key.
Inputs are never mutated.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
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
from typing import Any
from urllib.parse import urlsplit

__all__ = ["COMPARED_FIELDS", "normalize_bond_resolution", "diff_bond_resolutions"]

COMPARED_FIELDS = (
    "document_type",
    "purpose",
    "principal_amount",
    "maturity_years",
    "adopted_on",
    "resolution_url",
)

_ID_FIELDS = ("resolution_id", "resolution_number", "id")
_PRINCIPAL_FIELDS = ("principal_amount", "principal")
_URL_FIELDS = ("resolution_url", "source_url", "url")
_MIN_YEAR = 1900
_MAX_YEAR = 2200
_ZERO = Decimal(0)
_AMOUNT_RE = re.compile(r"^\$?\d{1,3}(,\d{3})*(\.\d+)?$|^\$?\d+(\.\d+)?$")

# Principal sums must be exact; unexpected rounding is an error rather than a
# silently wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)


def _first(record: Mapping[str, Any], fields: tuple[str, ...]) -> Any:
    for field in fields:
        if record.get(field) is not None:
            return record[field]
    return None


def _text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a string")
    text = " ".join(value.split())
    return text or None


def _identifier(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError("resolution_id: must be a string or integer identifier")
    text = " ".join(str(value).split())
    if not text:
        raise ValueError("resolution_id: must not be blank")
    return text


def _principal(value: Any) -> Decimal:
    if value is None:
        raise ValueError("principal_amount: is required")
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError("principal_amount: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        text = value.strip()
        if not _AMOUNT_RE.match(text):
            raise ValueError("principal_amount: not a valid decimal amount")
        amount = Decimal(text.lstrip("$").replace(",", ""))
    else:
        amount = Decimal(value)
        if not amount.is_finite():
            raise ValueError("principal_amount: must be finite")
    if amount < 0:
        raise ValueError("principal_amount: must not be negative")
    # Canonicalize signed zero so equal amounts always render the same way.
    return _ZERO if amount == 0 else amount


def _year(value: Any) -> int:
    if isinstance(value, bool):
        raise TypeError("maturity_years: entries must be integers or digit strings")
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int):
        raise TypeError("maturity_years: entries must be integers or digit strings")
    if not _MIN_YEAR <= value <= _MAX_YEAR:
        raise ValueError(
            f"maturity_years: {value} outside {_MIN_YEAR}-{_MAX_YEAR}"
        )
    return value


def _maturity_years(value: Any) -> list[int]:
    if value is None:
        return []
    if isinstance(value, (int, str)):
        return [_year(value)]
    if not isinstance(value, Iterable) or isinstance(value, (bytes, Mapping)):
        raise TypeError("maturity_years: must be a year or a sequence of years")
    return sorted({_year(item) for item in value})


def _date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise TypeError("adopted_on: must be a date or ISO date string")
    try:
        return date.fromisoformat(value.strip()[:10]).isoformat()
    except ValueError:
        raise ValueError("adopted_on: not a valid ISO date") from None


def _url(value: Any) -> str:
    if value is None:
        raise ValueError("resolution_url: is required")
    if not isinstance(value, str):
        raise TypeError("resolution_url: must be a string")
    url = value.strip()
    if not url or any(char.isspace() or not char.isprintable() for char in url):
        raise ValueError("resolution_url: must be non-empty without whitespace")
    try:
        parts = urlsplit(url)
        parts.port  # Accessing the port raises ValueError when it is out of range.
    except ValueError:
        raise ValueError("resolution_url: is not a valid absolute URL") from None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("resolution_url: must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("resolution_url: must not include credentials")
    return url


def _document_type(value: Any) -> str:
    text = _text(value, "document_type")
    if text is not None and "notice" in text.lower():
        return "debt_authorization_notice"
    return "bond_resolution"


def normalize_bond_resolution(record: Mapping[str, Any]) -> dict[str, Any]:
    """Return a canonical bond resolution or debt-authorization notice.

    The result has ``resolution_id``, ``jurisdiction``, ``document_type``,
    ``purpose``, ``principal_amount`` (``Decimal``), ``maturity_years``
    (sorted ``int`` list), ``final_maturity_year``, ``adopted_on`` (ISO date
    or ``None``) and ``resolution_url``.
    """
    if not isinstance(record, Mapping):
        raise TypeError("record: must be a mapping")
    resolution_id = _first(record, _ID_FIELDS)
    if resolution_id is None:
        raise ValueError("record: missing resolution_id, resolution_number or id")
    maturity_years = _maturity_years(record.get("maturity_years"))
    return {
        "resolution_id": _identifier(resolution_id),
        "jurisdiction": _text(record.get("jurisdiction"), "jurisdiction"),
        "document_type": _document_type(_first(record, ("document_type", "type"))),
        "purpose": _text(record.get("purpose"), "purpose"),
        "principal_amount": _principal(_first(record, _PRINCIPAL_FIELDS)),
        "maturity_years": maturity_years,
        "final_maturity_year": maturity_years[-1] if maturity_years else None,
        "adopted_on": _date(record.get("adopted_on")),
        "resolution_url": _url(_first(record, _URL_FIELDS)),
    }


def _index(
    records: Iterable[Mapping[str, Any]], label: str
) -> dict[tuple[str, str], dict[str, Any]]:
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError(f"{label}: must be a sequence of records")
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in records:
        record = normalize_bond_resolution(raw)
        key = (record["jurisdiction"] or "", record["resolution_id"])
        if key in indexed:
            raise ValueError(f"{label}: duplicate resolution {key!r}")
        indexed[key] = record
    return indexed


def _key(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "jurisdiction": record["jurisdiction"],
        "resolution_id": record["resolution_id"],
    }


def diff_bond_resolutions(
    before: Iterable[Mapping[str, Any]], after: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Compare two snapshots of bond records and report exact differences.

    Each ``changed`` entry carries the record key, ``changes`` mapping each
    differing field in :data:`COMPARED_FIELDS` to ``{"before", "after"}``,
    the exact ``principal_delta`` and both normalized records.
    """
    old = _index(before, "before")
    new = _index(after, "after")
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []

    with localcontext(_EXACT_CONTEXT):
        for key in sorted(old.keys() | new.keys()):
            prior, current = old.get(key), new.get(key)
            if prior is None:
                added.append(current)
                continue
            if current is None:
                removed.append(prior)
                continue
            changes = {
                field: {"before": prior[field], "after": current[field]}
                for field in COMPARED_FIELDS
                if prior[field] != current[field]
            }
            if not changes:
                unchanged.append(_key(prior))
                continue
            changed.append(
                {
                    **_key(prior),
                    "changes": changes,
                    "principal_delta": current["principal_amount"]
                    - prior["principal_amount"],
                    "before": prior,
                    "after": current,
                }
            )
        before_total = sum((r["principal_amount"] for r in old.values()), _ZERO)
        after_total = sum((r["principal_amount"] for r in new.values()), _ZERO)
        delta = after_total - before_total

    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
        "totals": {"before": before_total, "after": after_total, "delta": delta},
    }
