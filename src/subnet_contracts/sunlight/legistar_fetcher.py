"""Legistar Web API v1 meeting and agenda-item fetcher feeding AgendaDiff.

Legistar (``https://webapi.legistar.com/v1/{client}/...``) hosts council and
board calendars for the New York City Council (client ``nyc``) and many county
governments.  This module requests the ``events`` endpoint for a date window
(paging through Legistar's 1000-record response cap), requests
``events/{EventId}/eventitems`` for every meeting, and packages each meeting as
an agenda snapshot accepted by
:func:`subnet_contracts.sunlight.agenda_diff.diff_agendas`::

    {
        "snapshot_id": "legistar:nyc:event:21001",
        "source_url": "https://webapi.legistar.com/v1/nyc/events/21001/eventitems?...",
        "fetched_at": "2026-03-01T00:00:00Z",
        "fetch_status": "complete",
        "event": {...normalized meeting metadata...},
        "items": [...normalized agenda items...],
    }

Records are normalized by :mod:`subnet_contracts.sunlight.legistar_adapter`,
so schema drift raises :class:`LegistarSchemaError`.  A meeting whose agenda
items could not be fetched is still emitted, with ``fetch_status`` set to
``"partial"`` and an ``error`` message, so AgendaDiff suppresses removal claims
instead of reporting every item as removed.

HTTP is injectable: pass ``http_get(url) -> bytes | str`` to run without a
network.  The default transport uses :mod:`urllib.request`.  An optional API
``token`` is appended to request URLs only and never appears in emitted
``source_url`` values.  No clock is consulted: callers supply ``fetched_at``.
Only the Python standard library is used.
"""
from __future__ import annotations

import datetime
import json
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote, urlencode

from .legistar_adapter import API_BASE, LegistarSchemaError, normalize_legistar_events

__all__ = [
    "LegistarFetchError",
    "NYC_CLIENT",
    "build_event_items_url",
    "build_events_url",
    "fetch_agenda_snapshots",
    "fetch_event_items",
    "fetch_events",
    "urllib_http_get",
]

NYC_CLIENT = "nyc"
MAX_PAGE_SIZE = 1000
DEFAULT_TIMEOUT_S = 30.0

HttpGet = Callable[[str], Any]


class LegistarFetchError(RuntimeError):
    """Raised when a Legistar request fails or returns an undecodable body."""

    def __init__(self, url: str, message: str) -> None:
        super().__init__(f"{url}: {message}")
        self.url = url


def urllib_http_get(url: str, *, timeout: float = DEFAULT_TIMEOUT_S) -> bytes:
    """Default transport: GET ``url`` as JSON and return the raw response body."""
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _check_client(client: Any) -> str:
    # Reuse the adapter's slug validation so both modules accept the same clients.
    normalize_legistar_events([], client=client)
    return client


def _check_date(value: Any, label: str) -> datetime.date:
    if isinstance(value, datetime.datetime) or not isinstance(value, (datetime.date, str)):
        raise ValueError(f"{label}: must be a datetime.date or 'YYYY-MM-DD' string")
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{label}: must be a 'YYYY-MM-DD' date") from None
    return value


def _check_event_id(event_id: Any) -> int:
    if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
        raise ValueError("event_id: must be a positive integer")
    return event_id


def _with_query(path: str, params: Mapping[str, Any]) -> str:
    return f"{path}?{urlencode(params, quote_via=quote, safe='$')}"


def _with_token(url: str, token: str | None) -> str:
    if token is None:
        return url
    if not isinstance(token, str) or not token:
        raise ValueError("token: must be a non-empty string or None")
    return f"{url}&{urlencode({'token': token}, quote_via=quote)}"


def build_events_url(
    client: str,
    *,
    start_date: datetime.date | str,
    end_date: datetime.date | str,
    body_name: str | None = None,
    top: int = MAX_PAGE_SIZE,
    skip: int = 0,
) -> str:
    """Return the ``events`` URL for meetings with ``start_date <= EventDate < end_date``.

    ``body_name`` optionally restricts results to one Legistar body, such as
    ``"City Council"`` or ``"Committee on Finance"``.
    """
    client = _check_client(client)
    start = _check_date(start_date, "start_date")
    end = _check_date(end_date, "end_date")
    if end <= start:
        raise ValueError("end_date: must be after start_date")
    if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= MAX_PAGE_SIZE:
        raise ValueError(f"top: must be an integer between 1 and {MAX_PAGE_SIZE}")
    if isinstance(skip, bool) or not isinstance(skip, int) or skip < 0:
        raise ValueError("skip: must be a non-negative integer")
    clauses = [
        f"EventDate ge datetime'{start.isoformat()}'",
        f"EventDate lt datetime'{end.isoformat()}'",
    ]
    if body_name is not None:
        if not isinstance(body_name, str) or not body_name.strip():
            raise ValueError("body_name: must be a non-empty string or None")
        escaped = " ".join(body_name.split()).replace("'", "''")
        clauses.append(f"EventBodyName eq '{escaped}'")
    params = {
        "$filter": " and ".join(clauses),
        "$orderby": "EventDate,EventId",
        "$top": top,
        "$skip": skip,
    }
    return _with_query(f"{API_BASE}/{client}/events", params)


def build_event_items_url(client: str, event_id: int) -> str:
    """Return the ``eventitems`` URL for one meeting, including matter attachments."""
    client = _check_client(client)
    event_id = _check_event_id(event_id)
    return _with_query(
        f"{API_BASE}/{client}/events/{event_id}/eventitems",
        {"AgendaNote": 1, "MinutesNote": 1, "Attachments": 1},
    )


def _get_records(
    url: str, label: str, http_get: HttpGet, token: str | None
) -> list[Mapping[str, Any]]:
    try:
        body = http_get(_with_token(url, token))
    except OSError as exc:
        raise LegistarFetchError(url, f"request failed ({exc})") from exc
    if isinstance(body, (bytes, bytearray)):
        try:
            body = body.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise LegistarFetchError(url, "response is not UTF-8") from exc
    if not isinstance(body, str):
        raise LegistarFetchError(url, "transport must return bytes or str")
    try:
        records = json.loads(body)
    except json.JSONDecodeError as exc:
        raise LegistarFetchError(url, f"invalid JSON ({exc.msg})") from exc
    if not isinstance(records, list):
        raise LegistarSchemaError(label, "expected a JSON array of records")
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise LegistarSchemaError(f"{label}[{index}]", "expected a JSON object")
    return records


def _fetch_event_pages(
    client: str,
    *,
    start_date: datetime.date | str,
    end_date: datetime.date | str,
    http_get: HttpGet,
    body_name: str | None,
    token: str | None,
    page_size: int,
    max_pages: int,
) -> tuple[list[Mapping[str, Any]], bool]:
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages: must be a positive integer")
    records: list[Mapping[str, Any]] = []
    for page in range(max_pages):
        url = build_events_url(
            client,
            start_date=start_date,
            end_date=end_date,
            body_name=body_name,
            top=page_size,
            skip=page * page_size,
        )
        batch = _get_records(url, f"events[page {page}]", http_get, token)
        records.extend(batch)
        if len(batch) < page_size:
            return records, True
    return records, False


def fetch_events(
    client: str,
    *,
    start_date: datetime.date | str,
    end_date: datetime.date | str,
    http_get: HttpGet = urllib_http_get,
    body_name: str | None = None,
    token: str | None = None,
    page_size: int = MAX_PAGE_SIZE,
    max_pages: int = 50,
) -> list[Mapping[str, Any]]:
    """Fetch raw Legistar event records, following ``$skip`` pagination.

    Raises :class:`LegistarFetchError` when the transport fails or when more
    than ``max_pages`` full pages exist, so a truncated calendar is never
    mistaken for a complete one.
    """
    records, complete = _fetch_event_pages(
        client,
        start_date=start_date,
        end_date=end_date,
        http_get=http_get,
        body_name=body_name,
        token=token,
        page_size=page_size,
        max_pages=max_pages,
    )
    if not complete:
        url = build_events_url(client, start_date=start_date, end_date=end_date, body_name=body_name)
        raise LegistarFetchError(url, f"more than {max_pages} pages of events")
    return records


def fetch_event_items(
    client: str,
    event_id: int,
    *,
    http_get: HttpGet = urllib_http_get,
    token: str | None = None,
) -> list[Mapping[str, Any]]:
    """Fetch the raw agenda items (with matter attachments) for one meeting."""
    url = build_event_items_url(client, event_id)
    return _get_records(url, f"events[{event_id}].EventItems", http_get, token)


def _snapshot(
    client: str,
    event: Mapping[str, Any],
    items: list[Mapping[str, Any]],
    *,
    fetched_at: str,
    error: str | None,
) -> dict[str, Any]:
    raw = dict(event)
    raw["EventItems"] = items
    normalized = normalize_legistar_events([raw], client=client)[0]
    agenda_items = normalized.pop("agenda_items")
    snapshot = {
        "snapshot_id": normalized["event_id"],
        "source_url": build_event_items_url(client, normalized["legistar_event_id"]),
        "fetched_at": fetched_at,
        "fetch_status": "partial" if error else "complete",
        "event": normalized,
        "items": agenda_items,
    }
    if error:
        snapshot["error"] = error
    return snapshot


def _check_fetched_at(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("fetched_at: must be an ISO 8601 timestamp string")
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("fetched_at: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None:
        raise ValueError("fetched_at: must be a timezone-aware timestamp")
    return parsed.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_agenda_snapshots(
    client: str,
    *,
    start_date: datetime.date | str,
    end_date: datetime.date | str,
    fetched_at: str,
    http_get: HttpGet = urllib_http_get,
    body_name: str | None = None,
    token: str | None = None,
    page_size: int = MAX_PAGE_SIZE,
    max_pages: int = 50,
) -> list[dict[str, Any]]:
    """Fetch every meeting in the window as an AgendaDiff-ready snapshot.

    Snapshots are sorted like :func:`normalize_legistar_events` output
    (meeting date, time, event ID).  If agenda items for a meeting cannot be
    fetched, its snapshot has no items, ``fetch_status == "partial"`` and an
    ``error`` message.  Failures of the events listing itself raise
    :class:`LegistarFetchError`; schema drift raises
    :class:`LegistarSchemaError`.
    """
    fetched_at = _check_fetched_at(fetched_at)
    events = fetch_events(
        client,
        start_date=start_date,
        end_date=end_date,
        http_get=http_get,
        body_name=body_name,
        token=token,
        page_size=page_size,
        max_pages=max_pages,
    )
    normalized = normalize_legistar_events(events, client=client)
    raw_by_id = {event["EventId"]: event for event in events}
    snapshots = []
    for event in normalized:
        event_id = event["legistar_event_id"]
        try:
            items = fetch_event_items(client, event_id, http_get=http_get, token=token)
            error = None
        except LegistarFetchError as exc:
            items, error = [], str(exc)
        snapshots.append(
            _snapshot(client, raw_by_id[event_id], items, fetched_at=fetched_at, error=error)
        )
    return snapshots
