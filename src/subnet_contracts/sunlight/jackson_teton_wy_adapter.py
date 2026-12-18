"""Normalize Jackson / Teton County, Wyoming dockets into ``AgendaDiff`` records.

Supported publishers are the Town of Jackson, Teton County and their Joint
Information Meeting (JIM). A docket payload is a JSON object::

    {
        "jurisdiction": "Town of Jackson",      # or "Teton County", "JIM"
        "document_type": "agenda",              # or "voucher"
        "meeting_date": "2026-03-02",
        "source_url": "https://www.jacksonwy.gov/AgendaCenter/...",  # optional
        "items": [{"id": "4a", "title": "...", "amount": "1250.00"}],
    }

Each item needs a string or integer ``id`` (or ``record_id``) and a
``title``. ``amount`` is required for vouchers and optional for agendas; it
is a decimal string or integer in dollars and is reported in whole cents.
An item ``source_url`` overrides the docket URL, which in turn defaults to the
publisher's agenda centre. Every URL must be HTTPS on an official domain.

Only the fields above are carried over. Payee, presenter, submitter and other
free-form people fields are dropped so records hold no personal names.

Comparing against an optional previous payload of the same docket yields
``added``, ``removed`` and ``modified`` records; unchanged items are omitted.
Without a previous payload every item is reported as ``added``.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from urllib.parse import urlsplit

__all__ = ["AgendaDiff", "normalize_jackson_teton_docket"]

ChangeKind = Literal["added", "removed", "modified"]
DocumentType = Literal["agenda", "voucher"]

_TOWN = "town_of_jackson_wy"
_COUNTY = "teton_county_wy"
_JIM = "jackson_teton_jim_wy"

_BODIES = {
    _TOWN: "Town of Jackson Town Council",
    _COUNTY: "Teton County Board of County Commissioners",
    _JIM: "Joint Information Meeting",
}
_DEFAULT_URLS = {
    _TOWN: "https://www.jacksonwy.gov/AgendaCenter",
    _COUNTY: "https://www.tetoncountywy.gov/AgendaCenter",
    _JIM: "https://www.tetoncountywy.gov/AgendaCenter",
}
_OFFICIAL_DOMAINS = {
    _TOWN: ("jacksonwy.gov",),
    _COUNTY: ("tetoncountywy.gov",),
    _JIM: ("jacksonwy.gov", "tetoncountywy.gov"),
}
_ALIASES = {
    "townofjackson": _TOWN,
    "townofjacksonwy": _TOWN,
    "jackson": _TOWN,
    "jacksonwy": _TOWN,
    "toj": _TOWN,
    "tetoncounty": _COUNTY,
    "tetoncountywy": _COUNTY,
    "tetoncountywyoming": _COUNTY,
    "jim": _JIM,
    "jointinformationmeeting": _JIM,
}
_COMPARED_FIELDS = ("title", "amount_cents", "source_url")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class AgendaDiff:
    jurisdiction: str
    body: str
    document_type: DocumentType
    meeting_date: str
    record_id: str
    change: ChangeKind
    title: str
    amount_cents: int | None
    changed_fields: tuple[str, ...]
    source_url: str


@dataclass(frozen=True)
class _Docket:
    jurisdiction: str
    document_type: DocumentType
    meeting_date: str
    items: dict[str, dict[str, Any]]


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _jurisdiction(value: Any) -> str:
    key = re.sub(r"[^a-z]", "", _text(value, "jurisdiction").lower())
    if key not in _ALIASES:
        raise ValueError(f"jurisdiction: unsupported publisher {value!r}")
    return _ALIASES[key]


def _document_type(value: Any) -> DocumentType:
    kind = _text(value, "document_type").lower()
    if kind == "agenda" or kind == "voucher":
        return kind
    raise ValueError("document_type: must be 'agenda' or 'voucher'")


def _meeting_date(value: Any) -> str:
    try:
        return date.fromisoformat(_text(value, "meeting_date")).isoformat()
    except ValueError as exc:
        raise ValueError("meeting_date: must be an ISO date (YYYY-MM-DD)") from exc


def _source_url(value: Any, jurisdiction: str, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    official = any(
        host == domain or host.endswith("." + domain)
        for domain in _OFFICIAL_DOMAINS[jurisdiction]
    )
    if parts.scheme != "https" or parts.username or parts.password or not official:
        raise ValueError(f"{label}: must be an HTTPS URL on an official domain")
    return url


def _record_id(item: Mapping[str, Any], label: str) -> str:
    value = item.get("id", item.get("record_id"))
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return _text(value, f"{label}.id")


def _amount_cents(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{label}: must be a decimal string or integer")
    text = value.replace(",", "").replace("$", "").strip() if isinstance(value, str) else value
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{label}: must be a decimal string or integer") from exc
    if not amount.is_finite() or amount * 100 != (amount * 100).to_integral_value():
        raise ValueError(f"{label}: must be a finite amount in whole cents")
    return int(amount * 100)


def _parse(payload: Any) -> _Docket:
    if not isinstance(payload, Mapping):
        raise ValueError("payload: must be a JSON object")
    jurisdiction = _jurisdiction(payload.get("jurisdiction"))
    document_type = _document_type(payload.get("document_type"))
    meeting_date = _meeting_date(payload.get("meeting_date"))
    docket_url = _source_url(
        payload.get("source_url", _DEFAULT_URLS[jurisdiction]), jurisdiction, "source_url"
    )
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raise ValueError("items: must be a list")
    items: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw_items):
        label = f"items[{index}]"
        if not isinstance(item, Mapping):
            raise ValueError(f"{label}: must be a JSON object")
        record_id = _record_id(item, label)
        if record_id in items:
            raise ValueError(f"{label}.id: duplicate record ID {record_id!r}")
        amount = item.get("amount")
        if amount is None and document_type == "voucher":
            raise ValueError(f"{label}.amount: required for vouchers")
        items[record_id] = {
            "title": _text(item.get("title"), f"{label}.title"),
            "amount_cents": None if amount is None else _amount_cents(amount, f"{label}.amount"),
            "source_url": _source_url(
                item.get("source_url", docket_url), jurisdiction, f"{label}.source_url"
            ),
        }
    return _Docket(jurisdiction, document_type, meeting_date, items)


def _record(
    docket: _Docket,
    record_id: str,
    change: ChangeKind,
    fields: Mapping[str, Any],
    changed_fields: tuple[str, ...] = (),
) -> AgendaDiff:
    return AgendaDiff(
        jurisdiction=docket.jurisdiction,
        body=_BODIES[docket.jurisdiction],
        document_type=docket.document_type,
        meeting_date=docket.meeting_date,
        record_id=record_id,
        change=change,
        title=fields["title"],
        amount_cents=fields["amount_cents"],
        changed_fields=changed_fields,
        source_url=fields["source_url"],
    )


def normalize_jackson_teton_docket(
    payload: Any, previous: Any | None = None
) -> tuple[AgendaDiff, ...]:
    """Return canonical records for ``payload``, diffed against ``previous``.

    Records follow the current docket order, then removed items in their
    previous order. Raises ``ValueError`` for malformed payloads, unofficial
    source URLs, or a ``previous`` payload describing a different docket.
    """
    current = _parse(payload)
    if previous is None:
        return tuple(
            _record(current, record_id, "added", fields)
            for record_id, fields in current.items.items()
        )
    prior = _parse(previous)
    identity = ("jurisdiction", "document_type", "meeting_date")
    if any(getattr(current, name) != getattr(prior, name) for name in identity):
        raise ValueError("previous: must describe the same docket")
    records: list[AgendaDiff] = []
    for record_id, fields in current.items.items():
        before = prior.items.get(record_id)
        if before is None:
            records.append(_record(current, record_id, "added", fields))
            continue
        changed = tuple(name for name in _COMPARED_FIELDS if before[name] != fields[name])
        if changed:
            records.append(_record(current, record_id, "modified", fields, changed))
    for record_id, fields in prior.items.items():
        if record_id not in current.items:
            records.append(_record(prior, record_id, "removed", fields))
    return tuple(records)
