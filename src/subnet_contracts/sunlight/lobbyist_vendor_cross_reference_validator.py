"""Deterministic lobbyist / vendor cross-reference validator.

The public entry point is :func:`validateLobbyistVendorCrossReference`.  It
compares lobbyist registrations with public vendor payment records and reports
where a registered name (the lobbyist, their firm or one of their clients)
also appears as a paid vendor, together with the aggregate amount paid.  Only
recorded names are compared; no judgement about intent is made.

Lobbyist records are mappings with ``name`` and optionally ``firm`` and
``clients`` (a list of names).  Vendor records are mappings with ``name`` (or
``vendor``) and ``amount``.  Amounts may be ``int``, ``Decimal`` or strings
such as ``"$1,250.00"``; floats are rejected.  Names are compared after
case-folding, punctuation removal and corporate-suffix stripping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

__all__ = ["VendorMatch", "validateLobbyistVendorCrossReference"]

_CENTS = Decimal("0.01")
_SUFFIXES = {"inc", "llc", "ltd", "corp", "co", "company", "corporation", "lp", "llp", "pllc"}
_ROLE_ORDER = {"lobbyist": 0, "firm": 1, "client": 2}


@dataclass(frozen=True)
class VendorMatch:
    """A registered lobbyist-side name matched to a paid vendor."""

    lobbyist: str
    matched_name: str
    match_role: str
    vendor: str
    payment_count: int
    total_amount: str


def _normalize(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    words = re.sub(r"[^a-z0-9]+", " ", name.casefold()).split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


def _parse_amount(value: Any) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"amount must be an int, Decimal or string, got {type(value).__name__}")
    if isinstance(value, (int, Decimal)):
        amount = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        negative = text.startswith("(") and text.endswith(")")
        if negative:
            text = text[1:-1]
        text = text.replace("$", "").replace(",", "").strip()
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"invalid amount: {value!r}") from None
        if negative:
            amount = -amount
    else:
        raise TypeError(f"amount must be an int, Decimal or string, got {type(value).__name__}")
    if not amount.is_finite():
        raise ValueError(f"invalid amount: {value!r}")
    return amount


def _names(record: Mapping[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    name = record.get("name")
    if isinstance(name, str) and name.strip():
        out.append(("lobbyist", name.strip()))
    firm = record.get("firm")
    if isinstance(firm, str) and firm.strip():
        out.append(("firm", firm.strip()))
    clients = record.get("clients") or []
    if isinstance(clients, str):
        clients = [clients]
    for client in clients:
        if isinstance(client, str) and client.strip():
            out.append(("client", client.strip()))
    return out


def validateLobbyistVendorCrossReference(
    lobbyists: Iterable[Mapping[str, Any]],
    vendors: Iterable[Mapping[str, Any]],
) -> list[VendorMatch]:
    """Return vendor matches for ``lobbyists`` sorted deterministically.

    Payments to the same normalized vendor name are aggregated; the reported
    ``vendor`` is the lexicographically smallest raw spelling seen.
    """
    totals: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    spellings: dict[str, str] = {}
    for record in vendors:
        raw = record.get("name", record.get("vendor"))
        key = _normalize(raw)
        if not key:
            continue
        amount = _parse_amount(record.get("amount"))
        totals[key] = totals.get(key, Decimal(0)) + amount
        counts[key] = counts.get(key, 0) + 1
        display = raw.strip()
        if key not in spellings or display < spellings[key]:
            spellings[key] = display

    matches: dict[tuple[str, str, str], VendorMatch] = {}
    for record in lobbyists:
        lobbyist_name = record.get("name")
        label = lobbyist_name.strip() if isinstance(lobbyist_name, str) else ""
        for role, name in _names(record):
            key = _normalize(name)
            if key not in totals:
                continue
            matches[(label, key, role)] = VendorMatch(
                lobbyist=label,
                matched_name=name,
                match_role=role,
                vendor=spellings[key],
                payment_count=counts[key],
                total_amount=str(totals[key].quantize(_CENTS, rounding=ROUND_HALF_UP)),
            )
    return sorted(
        matches.values(),
        key=lambda m: (m.lobbyist.casefold(), m.lobbyist, _ROLE_ORDER[m.match_role], m.vendor, m.matched_name),
    )
