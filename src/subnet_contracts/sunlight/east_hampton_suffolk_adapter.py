"""Sunlight on Government adapter for East Hampton and Suffolk County dockets.

Two public sources are normalised into canonical ``AgendaDiff`` records:

- Town of East Hampton (including Montauk) Town Board resolutions, tagged by
  hamlet (``hamlet:montauk``);
- Suffolk County Legislature introductory resolutions, tagged by legislative
  district (``district:ld-02``).

A raw payload is a mapping with a ``meeting_date`` (``YYYY-MM-DD`` or
``MM/DD/YYYY``) and a list of items. Each record carries the official link to
the source document; links must use HTTPS on the jurisdiction's own domains.

Records describe public actions only. Fields naming people (sponsors, movers,
seconders, voters) are never copied, and no commentary is added: the status
is mapped onto a fixed vocabulary and compared with ``previous_status`` when
the source supplies one.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

__all__ = [
    "AgendaDiff",
    "normalize_east_hampton_docket",
    "normalize_suffolk_docket",
]

ChangeKind = Literal["added", "status_changed", "unchanged"]

EAST_HAMPTON_JURISDICTION = "town-of-east-hampton-ny"
SUFFOLK_JURISDICTION = "suffolk-county-legislature-ny"

_EAST_HAMPTON_HOSTS = ("ehamptonny.gov",)
_SUFFOLK_HOSTS = ("suffolkcountyny.gov", "scnylegislature.us")

_HAMLETS = frozenset({
    "amagansett",
    "east-hampton",
    "east-hampton-north",
    "montauk",
    "napeague",
    "northwest-harbor",
    "sag-harbor",
    "springs",
    "wainscott",
})
_SUFFOLK_DISTRICTS = range(1, 19)

_STATUSES = {
    "adopted": "adopted",
    "approved": "adopted",
    "passed": "adopted",
    "failed": "failed",
    "defeated": "failed",
    "pending": "pending",
    "introduced": "pending",
    "laid on the table": "pending",
    "tabled": "tabled",
    "withdrawn": "withdrawn",
    "vetoed": "vetoed",
}

_EAST_HAMPTON_NUMBER = re.compile(r"\d{4}-\d{1,5}")
_SUFFOLK_NUMBER = re.compile(r"(?:I\.?R\.?\s*)?(\d{1,5})-(\d{4})", re.IGNORECASE)
_DISTRICT = re.compile(r"(?:LD|district)?\s*(\d{1,2})", re.IGNORECASE)


@dataclass(frozen=True)
class AgendaDiff:
    jurisdiction: str
    record_id: str
    meeting_date: str
    title: str
    status: str
    previous_status: str | None
    change: ChangeKind
    tags: tuple[str, ...]
    official_url: str
    content_sha256: str

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["tags"] = list(self.tags)
        return result


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _meeting_date(value: Any) -> str:
    text = _text(value, "meeting_date")
    for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    raise ValueError("meeting_date: must be YYYY-MM-DD or MM/DD/YYYY")


def _status(value: Any, label: str) -> str:
    key = _text(value, label).lower()
    if key not in _STATUSES:
        raise ValueError(f"{label}: unknown status {key!r}")
    return _STATUSES[key]


def _official_url(value: Any, label: str, hosts: tuple[str, ...]) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not any(
        host == allowed or host.endswith("." + allowed) for allowed in hosts
    ):
        raise ValueError(f"{label}: must be an https link on {', '.join(hosts)}")
    return url


def _listed(item: Mapping[str, Any], single: str, plural: str) -> list[Any]:
    if plural in item:
        values = item[plural]
        if not isinstance(values, list):
            raise ValueError(f"{plural}: must be a list")
        return values
    return [item[single]] if item.get(single) is not None else []


def _hamlet_tags(item: Mapping[str, Any], label: str) -> list[str]:
    tags = []
    for value in _listed(item, "hamlet", "hamlets"):
        slug = "-".join(_text(value, f"{label}.hamlet").lower().split())
        if slug not in _HAMLETS:
            raise ValueError(f"{label}.hamlet: unknown East Hampton hamlet {value!r}")
        tags.append(f"hamlet:{slug}")
    return tags


def _district_tags(item: Mapping[str, Any], label: str) -> list[str]:
    tags = []
    for value in _listed(item, "district", "districts"):
        if isinstance(value, bool):
            number = None
        elif isinstance(value, int):
            number = value
        else:
            match = _DISTRICT.fullmatch(_text(value, f"{label}.district"))
            number = int(match.group(1)) if match else None
        if number not in _SUFFOLK_DISTRICTS:
            raise ValueError(f"{label}.district: must be a legislative district 1-18")
        tags.append(f"district:ld-{number:02d}")
    return tags


def _items(payload: Any, key: str) -> list[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        raise ValueError("payload: must be a mapping")
    items = payload.get(key)
    if not isinstance(items, list):
        raise ValueError(f"{key}: must be a list")
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ValueError(f"{key}[{index}]: must be a mapping")
    return items


def _record(
    jurisdiction: str,
    record_id: str,
    meeting_date: str,
    item: Mapping[str, Any],
    label: str,
    tags: list[str],
    hosts: tuple[str, ...],
) -> AgendaDiff:
    status = _status(item.get("status"), f"{label}.status")
    previous = item.get("previous_status")
    previous_status = None if previous is None else _status(previous, f"{label}.previous_status")
    if previous_status is None:
        change: ChangeKind = "added"
    elif previous_status != status:
        change = "status_changed"
    else:
        change = "unchanged"
    fields = {
        "jurisdiction": jurisdiction,
        "record_id": record_id,
        "meeting_date": meeting_date,
        "title": _text(item.get("title"), f"{label}.title"),
        "status": status,
        "previous_status": previous_status,
        "change": change,
        "tags": sorted(set(tags)),
        "official_url": _official_url(item.get("url"), f"{label}.url", hosts),
    }
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fields["tags"] = tuple(fields["tags"])
    return AgendaDiff(
        **fields,
        content_sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )


def _sorted_unique(records: list[AgendaDiff]) -> tuple[AgendaDiff, ...]:
    seen: set[str] = set()
    for record in records:
        if record.record_id in seen:
            raise ValueError(f"record_id: duplicate {record.record_id!r}")
        seen.add(record.record_id)
    return tuple(sorted(records, key=lambda record: record.record_id))


def normalize_east_hampton_docket(payload: Mapping[str, Any]) -> tuple[AgendaDiff, ...]:
    """Normalise a Town of East Hampton Town Board resolution payload.

    Items need ``resolution_number`` (``YYYY-NNNN``), ``title``, ``status`` and
    ``url``; ``hamlet``/``hamlets`` and ``previous_status`` are optional.
    """
    items = _items(payload, "resolutions")
    meeting_date = _meeting_date(payload.get("meeting_date"))
    records = []
    for index, item in enumerate(items):
        label = f"resolutions[{index}]"
        number = _text(item.get("resolution_number"), f"{label}.resolution_number")
        if _EAST_HAMPTON_NUMBER.fullmatch(number) is None:
            raise ValueError(f"{label}.resolution_number: must look like YYYY-NNNN")
        year, sequence = number.split("-")
        records.append(_record(
            EAST_HAMPTON_JURISDICTION,
            f"east-hampton:{year}-{int(sequence):04d}",
            meeting_date,
            item,
            label,
            _hamlet_tags(item, label),
            _EAST_HAMPTON_HOSTS,
        ))
    return _sorted_unique(records)


def normalize_suffolk_docket(payload: Mapping[str, Any]) -> tuple[AgendaDiff, ...]:
    """Normalise a Suffolk County Legislature docket payload.

    Items need ``intro_number`` (``NNNN-YYYY``, optionally prefixed ``I.R.``),
    ``title``, ``status`` and ``url``; ``district``/``districts`` (1-18 or
    ``"LD 2"``) and ``previous_status`` are optional.
    """
    items = _items(payload, "dockets")
    meeting_date = _meeting_date(payload.get("meeting_date"))
    records = []
    for index, item in enumerate(items):
        label = f"dockets[{index}]"
        number = _text(item.get("intro_number"), f"{label}.intro_number")
        match = _SUFFOLK_NUMBER.fullmatch(number)
        if match is None:
            raise ValueError(f"{label}.intro_number: must look like NNNN-YYYY")
        records.append(_record(
            SUFFOLK_JURISDICTION,
            f"suffolk:ir-{match.group(2)}-{int(match.group(1)):04d}",
            meeting_date,
            item,
            label,
            _district_tags(item, label),
            _SUFFOLK_HOSTS,
        ))
    return _sorted_unique(records)
