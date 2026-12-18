"""Deterministic normalization of Legistar Web API council payloads.

Legistar (``https://webapi.legistar.com/v1/{client}/...``) publishes municipal
council calendars, agendas and legislative matters for many jurisdictions,
including the New York City Council (client ``nyc``).  This module turns the
raw JSON returned by the ``events`` and ``matters`` endpoints into canonical
agenda records:

* stable, namespaced identifiers (``legistar:{client}:matter:{MatterId}``),
* official Web API source URLs for every event and matter,
* meeting timestamps in a fixed ISO 8601 shape (local wall-clock time, as
  Legistar publishes it without an offset),
* sorted, validated attachment links.

Only public record fields are carried over.  Person-level fields such as
sponsors, movers, seconders and roll calls are deliberately not emitted, and
no commentary is added: values are copied or reformatted, never interpreted.

Any deviation from the expected shape (missing required keys, wrong types,
unparseable dates, non-HTTP(S) links, duplicate IDs) raises
:class:`LegistarSchemaError` naming the offending JSON path, so upstream schema
drift is reported explicitly instead of silently producing partial records.

Only the Python standard library is used; no clock or network is consulted.
"""
from __future__ import annotations

import datetime
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "LegistarSchemaError",
    "normalize_legistar_events",
    "normalize_legistar_matters",
]

API_BASE = "https://webapi.legistar.com/v1"

_CLIENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?"
    r"(Z|[+-]00:00)?$"
)
_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp]\.?[Mm]\.?)?$")


class LegistarSchemaError(ValueError):
    """Raised when a Legistar payload does not match the expected schema."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path


def _load(payload: Any, label: str) -> list[Mapping[str, Any]]:
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise LegistarSchemaError(label, f"invalid JSON ({exc.msg})") from exc
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes)):
        raise LegistarSchemaError(label, "expected a JSON array of records")
    for index, record in enumerate(payload):
        if not isinstance(record, Mapping):
            raise LegistarSchemaError(f"{label}[{index}]", "expected a JSON object")
    return list(payload)


def _check_client(client: Any) -> str:
    if not isinstance(client, str) or not _CLIENT_RE.match(client):
        raise ValueError(
            "client: must be a lowercase Legistar client slug such as 'nyc'"
        )
    return client


def _require_id(record: Mapping[str, Any], key: str, path: str) -> int:
    if key not in record:
        raise LegistarSchemaError(f"{path}.{key}", "missing required field")
    value = record[key]
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise LegistarSchemaError(f"{path}.{key}", "expected a positive integer")
    return value


def _optional_id(record: Mapping[str, Any], key: str, path: str) -> int | None:
    if record.get(key) is None:
        return None
    return _require_id(record, key, path)


def _optional_text(record: Mapping[str, Any], key: str, path: str) -> str | None:
    value = record.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise LegistarSchemaError(f"{path}.{key}", "expected a string or null")
    value = " ".join(value.split())
    return value or None


def _optional_url(record: Mapping[str, Any], key: str, path: str) -> str | None:
    value = _optional_text(record, key, path)
    if value is None:
        return None
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise LegistarSchemaError(f"{path}.{key}", "expected an absolute HTTP(S) URL")
    return value


def _parse_timestamp(value: str, path: str) -> tuple[str, str | None]:
    """Split a Legistar timestamp into ``(YYYY-MM-DD, HH:MM:SS or None)``."""
    match = _TIMESTAMP_RE.match(value.strip())
    if not match:
        raise LegistarSchemaError(path, f"unparseable timestamp {value!r}")
    year, month, day, hour, minute, second, _ = match.groups()
    try:
        datetime.date(int(year), int(month), int(day))
    except ValueError:
        raise LegistarSchemaError(path, f"out-of-range date {value!r}") from None
    date = f"{year}-{month}-{day}"
    if hour is None:
        return date, None
    if int(hour) > 23 or int(minute) > 59 or int(second or 0) > 59:
        raise LegistarSchemaError(path, f"out-of-range time {value!r}")
    return date, f"{hour}:{minute}:{second or '00'}"


def _required_date(record: Mapping[str, Any], key: str, path: str) -> str:
    if key not in record:
        raise LegistarSchemaError(f"{path}.{key}", "missing required field")
    value = record[key]
    if not isinstance(value, str):
        raise LegistarSchemaError(f"{path}.{key}", "expected a date string")
    return _parse_timestamp(value, f"{path}.{key}")[0]


def _optional_date(record: Mapping[str, Any], key: str, path: str) -> str | None:
    value = _optional_text(record, key, path)
    return None if value is None else _parse_timestamp(value, f"{path}.{key}")[0]


def _optional_utc(record: Mapping[str, Any], key: str, path: str) -> str | None:
    value = _optional_text(record, key, path)
    if value is None:
        return None
    date, clock = _parse_timestamp(value, f"{path}.{key}")
    return f"{date}T{clock or '00:00:00'}Z"


def _parse_clock(record: Mapping[str, Any], key: str, path: str) -> str | None:
    """Return a 24-hour ``HH:MM`` string from values such as ``"1:30 PM"``."""
    value = _optional_text(record, key, path)
    if value is None:
        return None
    match = _CLOCK_RE.match(value)
    if not match:
        raise LegistarSchemaError(f"{path}.{key}", f"unparseable time {value!r}")
    hour, minute = int(match.group(1)), int(match.group(2))
    meridiem = (match.group(3) or "").replace(".", "").upper()
    if meridiem:
        if not 1 <= hour <= 12:
            raise LegistarSchemaError(f"{path}.{key}", f"out-of-range time {value!r}")
        hour = hour % 12 + (12 if meridiem == "PM" else 0)
    if hour > 23 or minute > 59:
        raise LegistarSchemaError(f"{path}.{key}", f"out-of-range time {value!r}")
    return f"{hour:02d}:{minute:02d}"


def _optional_list(record: Mapping[str, Any], key: str, path: str) -> list[Any]:
    value = record.get(key)
    if value is None:
        return []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise LegistarSchemaError(f"{path}.{key}", "expected an array or null")
    return list(value)


def _attachments(record: Mapping[str, Any], key: str, path: str) -> list[dict]:
    result: dict[int, dict] = {}
    for index, item in enumerate(_optional_list(record, key, path)):
        item_path = f"{path}.{key}[{index}]"
        if not isinstance(item, Mapping):
            raise LegistarSchemaError(item_path, "expected a JSON object")
        attachment_id = _require_id(item, "MatterAttachmentId", item_path)
        url = _optional_url(item, "MatterAttachmentHyperlink", item_path)
        if url is None:
            raise LegistarSchemaError(
                f"{item_path}.MatterAttachmentHyperlink", "missing required link"
            )
        if attachment_id in result:
            raise LegistarSchemaError(item_path, f"duplicate attachment {attachment_id}")
        result[attachment_id] = {
            "attachment_id": attachment_id,
            "name": _optional_text(item, "MatterAttachmentName", item_path),
            "url": url,
        }
    return [result[key_id] for key_id in sorted(result)]


def _matter_key(client: str, matter_id: int | None) -> str | None:
    return None if matter_id is None else f"legistar:{client}:matter:{matter_id}"


def _agenda_item(client: str, item: Any, path: str) -> dict:
    if not isinstance(item, Mapping):
        raise LegistarSchemaError(path, "expected a JSON object")
    sequence = item.get("EventItemAgendaSequence")
    if sequence is not None and (isinstance(sequence, bool) or not isinstance(sequence, int)):
        raise LegistarSchemaError(f"{path}.EventItemAgendaSequence", "expected an integer or null")
    matter_id = _optional_id(item, "EventItemMatterId", path)
    return {
        "item_id": _require_id(item, "EventItemId", path),
        "sequence": sequence,
        "agenda_number": _optional_text(item, "EventItemAgendaNumber", path),
        "title": _optional_text(item, "EventItemTitle", path),
        "matter_id": _matter_key(client, matter_id),
        "matter_file": _optional_text(item, "EventItemMatterFile", path),
        "matter_type": _optional_text(item, "EventItemMatterType", path),
        "matter_status": _optional_text(item, "EventItemMatterStatus", path),
        "action": _optional_text(item, "EventItemActionName", path),
        "result": _optional_text(item, "EventItemPassedFlagName", path),
        "attachments": _attachments(item, "EventItemMatterAttachments", path),
    }


def _item_sort_key(item: Mapping[str, Any]) -> tuple:
    sequence = item["sequence"]
    return (sequence is None, sequence or 0, item["item_id"])


def _event(client: str, record: Mapping[str, Any], path: str) -> dict:
    event_id = _require_id(record, "EventId", path)
    date = _required_date(record, "EventDate", path)
    clock = _parse_clock(record, "EventTime", path)
    items = [
        _agenda_item(client, item, f"{path}.EventItems[{index}]")
        for index, item in enumerate(_optional_list(record, "EventItems", path))
    ]
    seen: set[int] = set()
    for index, item in enumerate(items):
        if item["item_id"] in seen:
            raise LegistarSchemaError(
                f"{path}.EventItems[{index}]", f"duplicate agenda item {item['item_id']}"
            )
        seen.add(item["item_id"])
    items.sort(key=_item_sort_key)
    return {
        "event_id": f"legistar:{client}:event:{event_id}",
        "legistar_event_id": event_id,
        "jurisdiction": client,
        "body": _optional_text(record, "EventBodyName", path),
        "meeting_date": date,
        "meeting_time": clock,
        "meeting_start_local": None if clock is None else f"{date}T{clock}:00",
        "location": _optional_text(record, "EventLocation", path),
        "agenda_status": _optional_text(record, "EventAgendaStatusName", path),
        "minutes_status": _optional_text(record, "EventMinutesStatusName", path),
        "last_modified_utc": _optional_utc(record, "EventLastModifiedUtc", path),
        "source_url": f"{API_BASE}/{client}/events/{event_id}",
        "site_url": _optional_url(record, "EventInSiteURL", path),
        "agenda_url": _optional_url(record, "EventAgendaFile", path),
        "minutes_url": _optional_url(record, "EventMinutesFile", path),
        "agenda_items": items,
        "matter_ids": sorted(
            {item["matter_id"] for item in items if item["matter_id"] is not None},
            key=lambda key: int(key.rsplit(":", 1)[1]),
        ),
    }


def _matter(client: str, record: Mapping[str, Any], path: str) -> dict:
    matter_id = _require_id(record, "MatterId", path)
    return {
        "matter_id": _matter_key(client, matter_id),
        "legistar_matter_id": matter_id,
        "jurisdiction": client,
        "file_number": _optional_text(record, "MatterFile", path),
        "name": _optional_text(record, "MatterName", path),
        "title": _optional_text(record, "MatterTitle", path),
        "type": _optional_text(record, "MatterTypeName", path),
        "status": _optional_text(record, "MatterStatusName", path),
        "body": _optional_text(record, "MatterBodyName", path),
        "intro_date": _optional_date(record, "MatterIntroDate", path),
        "agenda_date": _optional_date(record, "MatterAgendaDate", path),
        "passed_date": _optional_date(record, "MatterPassedDate", path),
        "enactment_date": _optional_date(record, "MatterEnactmentDate", path),
        "enactment_number": _optional_text(record, "MatterEnactmentNumber", path),
        "last_modified_utc": _optional_utc(record, "MatterLastModifiedUtc", path),
        "source_url": f"{API_BASE}/{client}/matters/{matter_id}",
        "attachments": _attachments(record, "MatterAttachments", path),
    }


def _check_unique(records: list[dict], key: str, label: str) -> None:
    seen: set[int] = set()
    for index, record in enumerate(records):
        if record[key] in seen:
            raise LegistarSchemaError(f"{label}[{index}]", f"duplicate {key} {record[key]}")
        seen.add(record[key])


def normalize_legistar_events(payload: Any, *, client: str) -> list[dict]:
    """Normalize a Legistar ``events`` payload into canonical agenda records.

    ``payload`` is the decoded JSON array (or its raw ``str``/``bytes`` text)
    from ``/v1/{client}/events``, optionally expanded with ``EventItems`` and
    ``EventItemMatterAttachments``.  Records are returned sorted by meeting
    date, meeting time (untimed meetings last) and Legistar event ID; agenda
    items are sorted by agenda sequence then item ID.

    Raises :class:`LegistarSchemaError` on schema drift and :class:`ValueError`
    for an invalid ``client`` slug.
    """
    client = _check_client(client)
    records = [
        _event(client, record, f"events[{index}]")
        for index, record in enumerate(_load(payload, "events"))
    ]
    _check_unique(records, "legistar_event_id", "events")
    return sorted(
        records,
        key=lambda event: (
            event["meeting_date"],
            event["meeting_time"] is None,
            event["meeting_time"] or "",
            event["legistar_event_id"],
        ),
    )


def normalize_legistar_matters(payload: Any, *, client: str) -> list[dict]:
    """Normalize a Legistar ``matters`` payload into canonical matter records.

    ``payload`` is the decoded JSON array (or its raw ``str``/``bytes`` text)
    from ``/v1/{client}/matters``.  Records are returned sorted by Legistar
    matter ID, and sponsor or other person-level fields are not emitted.

    Raises :class:`LegistarSchemaError` on schema drift and :class:`ValueError`
    for an invalid ``client`` slug.
    """
    client = _check_client(client)
    records = [
        _matter(client, record, f"matters[{index}]")
        for index, record in enumerate(_load(payload, "matters"))
    ]
    _check_unique(records, "legistar_matter_id", "matters")
    return sorted(records, key=lambda matter: matter["legistar_matter_id"])
