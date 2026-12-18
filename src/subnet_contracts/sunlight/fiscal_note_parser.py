"""Normalize state legislative fiscal notes into multi-year impact tables.

Sunlight on Government module for New York, South Carolina, Florida and
Wyoming fiscal notes.  A fiscal note payload is reduced to objective
public-record fields: bill identity, session, the official bill URL and a
revenue/expenditure impact table keyed by fiscal year and fund.  Preparer
names, sponsor names, party affiliation and free-text commentary are never
copied into the result.  Only the Python standard library is used and every
amount is a :class:`decimal.Decimal` with exact (trapped) arithmetic.

Input
-----
::

    {
        "state": "NY",
        "session": 2025,
        "bill_number": "S 1234",
        "url": "https://www.nysenate.gov/legislation/bills/2025/S1234",
        "impacts": [
            {"fiscal_year": "FY2026", "category": "revenue",
             "fund": "General Fund", "amount": "1,250,000.00"},
            {"fiscal_year": "2026-27", "category": "expenditure",
             "amount": "(500)"},
        ],
    }

``state`` is one of ``NY``, ``SC``, ``FL`` or ``WY`` (case-insensitive).
``session`` is the session year for NY, FL and WY and the General Assembly
number for SC (e.g. ``126`` for 2025-2026).  ``url`` is optional; when given
it must be an HTTPS URL on an official host of the state legislature,
otherwise the canonical official bill URL is derived.

Fiscal years accept ``2026``, ``"FY2026"``, ``"FY 2026"``, ``"2025-26"`` and
``"FY2025-2026"``; all normalize to the ending year label ``"FY2026"``.
Categories accept ``revenue``/``revenues`` and ``expenditure``/
``expenditures``/``expense``/``cost``.  ``fund`` defaults to ``"All Funds"``.
Amounts are a ``Decimal``, an ``int`` or a decimal string that may contain
``$``, thousands separators or accounting parentheses for negatives; floats,
booleans and non-finite values are rejected.  A repeated
(category, fund, fiscal year) cell is rejected.

Output
------
:func:`normalize_fiscal_note` returns ``state``, ``session``,
``bill_number``, ``bill_id``, ``official_url``, sorted ``fiscal_years`` and a
``revenue`` and ``expenditure`` table.  Each table has ``rows`` (one per fund,
sorted, with ``amounts`` for every fiscal year and a row ``total``),
``by_year`` column totals and a grand ``total``.  ``net`` holds ``by_year``
and ``total`` of revenue minus expenditure.  Years absent for a fund are
``Decimal(0)``.

:func:`diff_fiscal_notes` compares two notes for the same bill and reports
every changed, new or removed cell plus before/after/delta totals.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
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

__all__ = ["normalize_fiscal_note", "diff_fiscal_notes"]

CATEGORIES = ("revenue", "expenditure")
DEFAULT_FUND = "All Funds"

_CATEGORY_ALIASES = {
    "revenue": "revenue",
    "revenues": "revenue",
    "expenditure": "expenditure",
    "expenditures": "expenditure",
    "expense": "expenditure",
    "expenses": "expenditure",
    "cost": "expenditure",
    "costs": "expenditure",
}
_SC_SESSION_YEAR_OFFSET = 1773
_ZERO = Decimal(0)
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)

_BILL_RE = re.compile(r"^(?:[A-Z]{1,3}/)*([A-Z]{1,3})0*(\d{1,5})$")
_FISCAL_YEAR_RE = re.compile(r"^(?:FY)?(\d{4})(?:[-/](\d{2}|\d{4}))?$")


def _ny_url(session: int, bill: str, number: int) -> str:
    return f"https://www.nysenate.gov/legislation/bills/{session}/{bill}"


def _sc_url(session: int, bill: str, number: int) -> str:
    start = _SC_SESSION_YEAR_OFFSET + 2 * session
    return f"https://www.scstatehouse.gov/sess{session}_{start}-{start + 1}/bills/{number}.htm"


def _fl_url(session: int, bill: str, number: int) -> str:
    return f"https://www.flsenate.gov/Session/Bill/{session}/{number}"


def _wy_url(session: int, bill: str, number: int) -> str:
    return f"https://wyoleg.gov/Legislation/{session}/{bill}"


# prefixes, zero-pad width, URL builder, official hosts, session is a year
_STATES: dict[str, dict[str, Any]] = {
    "NY": {
        "prefixes": frozenset({"S", "A"}),
        "width": 0,
        "url": _ny_url,
        "hosts": frozenset({
            "nysenate.gov",
            "www.nysenate.gov",
            "legislation.nysenate.gov",
            "nyassembly.gov",
            "www.nyassembly.gov",
        }),
        "year_session": True,
    },
    "SC": {
        "prefixes": frozenset({"H", "S"}),
        "width": 0,
        "url": _sc_url,
        "hosts": frozenset({"scstatehouse.gov", "www.scstatehouse.gov"}),
        "year_session": False,
    },
    "FL": {
        "prefixes": frozenset({
            "HB", "SB", "HJR", "SJR", "HM", "SM", "HR", "SR", "HCR", "SCR",
        }),
        "width": 0,
        "url": _fl_url,
        "hosts": frozenset({
            "flsenate.gov",
            "www.flsenate.gov",
            "myfloridahouse.gov",
            "www.myfloridahouse.gov",
        }),
        "year_session": True,
    },
    "WY": {
        "prefixes": frozenset({"HB", "SF", "HJ", "SJ"}),
        "width": 4,
        "url": _wy_url,
        "hosts": frozenset({"wyoleg.gov", "www.wyoleg.gov"}),
        "year_session": True,
    },
}


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _state(value: Any) -> str:
    state = _text(value, "state").upper()
    if state not in _STATES:
        raise ValueError(f"state: unsupported state {state!r}")
    return state


def _session(value: Any, state: str) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("session: must be an integer or digit string")
    if _STATES[state]["year_session"]:
        if not 1900 <= value <= 2999:
            raise ValueError("session: must be a four-digit session year")
    elif value <= 0:
        raise ValueError("session: must be a positive General Assembly number")
    return value


def _bill(value: Any, state: str) -> tuple[str, int]:
    compact = re.sub(r"[\s.]", "", _text(value, "bill_number").upper())
    match = _BILL_RE.match(compact)
    config = _STATES[state]
    if match is None or match.group(1) not in config["prefixes"]:
        raise ValueError(f"bill_number: not a valid {state} bill number {value!r}")
    number = int(match.group(2))
    if number == 0:
        raise ValueError("bill_number: bill number must be positive")
    return f"{match.group(1)}{number:0{config['width']}d}", number


def _official_url(value: Any, state: str, derived: str) -> str:
    if value is None:
        return derived
    url = _text(value, "url")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError("url: is not a valid URL") from None
    if (
        parts.scheme != "https"
        or parts.username is not None
        or (parts.hostname or "") not in _STATES[state]["hosts"]
    ):
        raise ValueError(f"url: must be an https URL on an official {state} legislature host")
    return url


def _fiscal_year(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise TypeError(f"{label}: must be an integer or string")
    compact = re.sub(r"\s", "", str(value)).upper()
    match = _FISCAL_YEAR_RE.match(compact)
    if match is None:
        raise ValueError(f"{label}: not a recognized fiscal year {value!r}")
    start = int(match.group(1))
    end_text = match.group(2)
    if end_text is None:
        return f"FY{start}"
    end = start + 1
    if end_text != str(end)[-len(end_text):]:
        raise ValueError(f"{label}: fiscal year range must span consecutive years")
    return f"FY{end}"


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "")
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1].strip()
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal amount {value!r}") from None
        if negative:
            if amount.is_signed():
                raise ValueError(f"{label}: not a valid decimal amount {value!r}")
            amount = -amount
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    return _ZERO if amount == 0 else amount


def _category(value: Any, label: str) -> str:
    key = _text(value, label).lower()
    if key not in _CATEGORY_ALIASES:
        raise ValueError(f"{label}: unknown category {value!r}")
    return _CATEGORY_ALIASES[key]


def _cells(raw: Any) -> dict[tuple[str, str, str], Decimal]:
    if isinstance(raw, (str, bytes, bytearray)) or not isinstance(raw, Sequence):
        raise TypeError("impacts: must be a sequence of impact mappings")
    cells: dict[tuple[str, str, str], Decimal] = {}
    for index, entry in enumerate(raw):
        label = f"impacts[{index}]"
        if not isinstance(entry, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        for field in ("fiscal_year", "category", "amount"):
            if field not in entry:
                raise ValueError(f"{label}: missing {field}")
        category = _category(entry["category"], f"{label}.category")
        fund = DEFAULT_FUND
        if entry.get("fund") is not None:
            fund = _text(entry["fund"], f"{label}.fund")
        year = _fiscal_year(entry["fiscal_year"], f"{label}.fiscal_year")
        key = (category, fund, year)
        if key in cells:
            raise ValueError(f"{label}: duplicate {category} cell for {fund!r} {year}")
        cells[key] = _amount(entry["amount"], f"{label}.amount")
    return cells


def _table(
    cells: Mapping[tuple[str, str, str], Decimal], category: str, years: list[str]
) -> dict[str, Any]:
    funds = sorted({fund for cat, fund, _ in cells if cat == category})
    rows = []
    by_year = {year: _ZERO for year in years}
    for fund in funds:
        amounts = {year: cells.get((category, fund, year), _ZERO) for year in years}
        for year, amount in amounts.items():
            by_year[year] += amount
        rows.append({"fund": fund, "amounts": amounts, "total": sum(amounts.values(), _ZERO)})
    return {"rows": rows, "by_year": by_year, "total": sum(by_year.values(), _ZERO)}


def _parse(payload: Any) -> tuple[dict[str, Any], dict[tuple[str, str, str], Decimal]]:
    if not isinstance(payload, Mapping):
        raise TypeError("payload: must be a mapping")
    for field in ("state", "session", "bill_number", "impacts"):
        if field not in payload:
            raise ValueError(f"payload: missing {field}")
    state = _state(payload["state"])
    session = _session(payload["session"], state)
    bill, number = _bill(payload["bill_number"], state)
    derived = _STATES[state]["url"](session, bill, number)
    identity = {
        "state": state,
        "session": session,
        "bill_number": bill,
        "bill_id": f"{state}-{session}-{bill}",
        "official_url": _official_url(payload.get("url"), state, derived),
    }
    return identity, _cells(payload["impacts"])


def normalize_fiscal_note(payload: Any) -> dict[str, Any]:
    """Normalize one fiscal note payload into a multi-year impact table.

    See the module docstring for accepted input and the result shape.  The
    input is never mutated and unknown fields (including any names or
    commentary) are dropped.
    """
    identity, cells = _parse(payload)
    years = sorted({year for _, _, year in cells})
    with localcontext(_EXACT_CONTEXT):
        tables = {category: _table(cells, category, years) for category in CATEGORIES}
        net_by_year = {
            year: tables["revenue"]["by_year"][year] - tables["expenditure"]["by_year"][year]
            for year in years
        }
        net = {"by_year": net_by_year, "total": sum(net_by_year.values(), _ZERO)}
    return {**identity, "fiscal_years": years, **tables, "net": net}


def diff_fiscal_notes(before: Any, after: Any) -> dict[str, Any]:
    """Compare two fiscal note payloads for the same bill.

    Returns ``bill_id``, the ``official_url`` of ``after``, a ``changes`` list
    of cells whose status is ``"changed"``, ``"new"`` or ``"removed"``
    (sorted by category, fund and fiscal year; a missing side is
    ``Decimal(0)``) and ``totals`` with exact ``before``/``after``/``delta``
    for revenue, expenditure and net.
    """
    old_identity, old = _parse(before)
    new_identity, new = _parse(after)
    if old_identity["bill_id"] != new_identity["bill_id"]:
        raise ValueError(
            f"fiscal notes describe different bills: "
            f"{old_identity['bill_id']} != {new_identity['bill_id']}"
        )
    changes = []
    with localcontext(_EXACT_CONTEXT):
        for key in sorted(old.keys() | new.keys()):
            if key not in old:
                status = "new"
            elif key not in new:
                status = "removed"
            elif old[key] != new[key]:
                status = "changed"
            else:
                continue
            category, fund, year = key
            old_amount = old.get(key, _ZERO)
            new_amount = new.get(key, _ZERO)
            changes.append({
                "category": category,
                "fund": fund,
                "fiscal_year": year,
                "status": status,
                "before": old_amount,
                "after": new_amount,
                "delta": new_amount - old_amount,
            })

        def total(cells: Mapping[tuple[str, str, str], Decimal], category: str) -> Decimal:
            return sum((v for (cat, _, _), v in cells.items() if cat == category), _ZERO)

        totals = {}
        for category in CATEGORIES:
            old_total, new_total = total(old, category), total(new, category)
            totals[category] = {
                "before": old_total,
                "after": new_total,
                "delta": new_total - old_total,
            }
        old_net = totals["revenue"]["before"] - totals["expenditure"]["before"]
        new_net = totals["revenue"]["after"] - totals["expenditure"]["after"]
        totals["net"] = {"before": old_net, "after": new_net, "delta": new_net - old_net}
    return {
        "bill_id": new_identity["bill_id"],
        "official_url": new_identity["official_url"],
        "changes": changes,
        "totals": totals,
    }
