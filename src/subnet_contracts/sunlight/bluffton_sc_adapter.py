"""Normalize Town of Bluffton, SC public meeting dockets into AgendaDiff items.

Payloads are JSON objects describing one published agenda::

    {
        "body": "Town Council",
        "meeting_date": "2026-03-10",
        "source_url": "https://www.townofbluffton.sc.gov/agendas/2026-03-10",
        "items": [
            {"item_number": "7.1", "title": "...", "section": "New Business",
             "case_number": "COFA-01-26-001", "url": "attachments/7-1.pdf"}
        ]
    }

Supported bodies are the Town Council, the Planning Commission and the
Historic Preservation Commission; common abbreviations are accepted. Items
may also be supplied under ``agenda_items``. Item URLs are resolved against
the docket ``source_url`` and must use http or https.

Only the documented record fields are copied, so free-form fields such as
applicant, presenter or contact details never reach the normalized output.
Item IDs are derived from the jurisdiction, body, meeting date and item
number (or case number when no item number is published), so re-fetching the
same docket yields the same IDs.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

__all__ = ["AgendaDiffItem", "JURISDICTION", "normalize_bluffton_docket"]

JURISDICTION = "us-sc-bluffton"
_BODIES = {
    "town_council": "town_council",
    "council": "town_council",
    "tc": "town_council",
    "planning_commission": "planning_commission",
    "planning": "planning_commission",
    "pc": "planning_commission",
    "historic_preservation_commission": "historic_preservation_commission",
    "historic_preservation": "historic_preservation_commission",
    "hpc": "historic_preservation_commission",
}
_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class AgendaDiffItem:
    item_id: str
    jurisdiction: str
    body: str
    meeting_date: str
    item_number: str
    title: str
    section: str
    case_number: str
    source_url: str


def _clean(value: Any, label: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    text = _SPACE.sub(" ", value).strip()
    if required and not text:
        raise ValueError(f"{label}: must be a non-empty string")
    return text


def _body(value: Any) -> str:
    key = re.sub(r"[^a-z]+", "_", _clean(value, "body", required=True).lower())
    key = key.strip("_").removeprefix("town_of_bluffton_")
    if key not in _BODIES:
        raise ValueError(f"body: unsupported Bluffton body {value!r}")
    return _BODIES[key]


def _meeting_date(value: Any) -> str:
    text = _clean(value, "meeting_date", required=True)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise ValueError(f"meeting_date: unrecognized date {text!r}") from None


def _url(value: Any, base: str, label: str) -> str:
    text = urljoin(base, _clean(value, label, required=True))
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{label}: must be an absolute http(s) URL")
    return text


def _item_id(body: str, meeting_date: str, key: str) -> str:
    material = json.dumps(
        [JURISDICTION, body, meeting_date, key.lower()],
        separators=(",", ":"), ensure_ascii=True,
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"{JURISDICTION}:{body}:{meeting_date}:{digest[:16]}"


def normalize_bluffton_docket(payload: Mapping[str, Any]) -> list[AgendaDiffItem]:
    """Return canonical AgendaDiff items for one Bluffton docket payload.

    Raises ``ValueError`` for malformed payloads, unsupported bodies,
    unparseable dates, invalid URLs and duplicate item keys.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload: must be an object")
    body = _body(payload.get("body"))
    meeting_date = _meeting_date(payload.get("meeting_date"))
    docket_url = _url(payload.get("source_url"), "", "source_url")
    items = payload.get("items", payload.get("agenda_items", []))
    if not isinstance(items, list):
        raise ValueError("items: must be a list")

    result: list[AgendaDiffItem] = []
    seen: set[str] = set()
    for index, raw in enumerate(items):
        label = f"items[{index}]"
        if not isinstance(raw, Mapping):
            raise ValueError(f"{label}: must be an object")
        item_number = _clean(raw.get("item_number"), f"{label}.item_number")
        case_number = _clean(raw.get("case_number"), f"{label}.case_number")
        key = item_number or case_number
        if not key:
            raise ValueError(f"{label}: needs an item_number or case_number")
        item_id = _item_id(body, meeting_date, key)
        if item_id in seen:
            raise ValueError(f"{label}: duplicate item key {key!r}")
        seen.add(item_id)
        url = raw.get("url")
        result.append(AgendaDiffItem(
            item_id=item_id,
            jurisdiction=JURISDICTION,
            body=body,
            meeting_date=meeting_date,
            item_number=item_number,
            title=_clean(raw.get("title"), f"{label}.title", required=True),
            section=_clean(raw.get("section"), f"{label}.section"),
            case_number=case_number,
            source_url=docket_url if url in (None, "") else _url(url, docket_url, f"{label}.url"),
        ))
    return result
