"""Fetch Congress.gov API v3 bills and committee hearings for pilot districts.

:class:`CongressGovFetcher` pages through ``/bill/{congress}`` listings, loads
each bill's detail and keeps only bills sponsored from a locked pilot district
(NY-18, NY-01, NY-12, SC-01, WY-AL). Actions are fetched for kept bills only.
Committee hearings listed under ``/hearing/{congress}/{chamber}`` are attached
to every kept bill whose actions name one of the hearing's committees.
Records are normalized with :func:`normalize_congress_bill`.

HTTP is injectable: ``http_get(url, headers)`` returns ``(status, body)``.
The API key travels in the ``X-Api-Key`` header, never in a URL, so it cannot
leak into provenance. Every request yields a provenance entry with the URL,
HTTP status, fetch time and the SHA-256 of the response body.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode

from subnet_contracts.sunlight.congress_v3_adapter import (
    PILOT_DISTRICTS,
    normalize_congress_bill,
)

__all__ = [
    "API_BASE",
    "SCHEMA",
    "CongressGovError",
    "CongressGovFetcher",
    "urllib_http_get",
]

API_BASE = "https://api.congress.gov/v3"
SCHEMA = "sunlight.congress_gov_fetch.v1"

HttpGet = Callable[[str, Mapping[str, str]], tuple[int, bytes]]

_CHAMBERS = ("house", "senate", "nochamber")
_MAX_PAGE_SIZE = 250


class CongressGovError(RuntimeError):
    """Raised when a Congress.gov request fails or returns unusable data."""


def urllib_http_get(url: str, headers: Mapping[str, str], timeout: float = 30.0) -> tuple[int, bytes]:
    """Default transport: a stdlib GET returning ``(status, body)``."""
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _positive_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}: must be a positive integer")
    return value


def _committee_codes(entries: Any) -> set[str]:
    if isinstance(entries, Mapping):
        entries = entries.get("item")
    if not isinstance(entries, list):
        return set()
    return {
        entry["systemCode"].strip().lower()
        for entry in entries
        if isinstance(entry, Mapping) and isinstance(entry.get("systemCode"), str)
    }


class CongressGovFetcher:
    """Congress.gov API v3 client filtered to the locked pilot districts."""

    def __init__(
        self,
        api_key: str,
        *,
        http_get: HttpGet | None = None,
        clock: Callable[[], datetime] | None = None,
        base_url: str = API_BASE,
        districts: Iterable[str] = PILOT_DISTRICTS,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("api_key: must be a non-empty string")
        districts = frozenset(districts)
        if not districts or not districts <= PILOT_DISTRICTS:
            raise ValueError("districts: must be a non-empty subset of the pilot districts")
        self._api_key = api_key.strip()
        self._http_get = http_get or urllib_http_get
        self._clock = clock or _utc_now
        self._base_url = base_url.rstrip("/")
        self.districts = districts

    def _get(self, path: str, provenance: list[dict], **params: Any) -> Mapping:
        query = urlencode(sorted({"format": "json", **params}.items()))
        url = f"{self._base_url}{path}?{query}"
        fetched_at = self._clock()
        if fetched_at.tzinfo is None:
            raise ValueError("clock: must return a timezone-aware datetime")
        status, body = self._http_get(url, {"X-Api-Key": self._api_key, "Accept": "application/json"})
        provenance.append({
            "url": url,
            "http_status": status,
            "fetched_at": fetched_at.astimezone(timezone.utc).isoformat(),
            "body_sha256": hashlib.sha256(body).hexdigest(),
        })
        if status != 200:
            raise CongressGovError(f"GET {url}: HTTP {status}")
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            raise CongressGovError(f"GET {url}: response is not valid JSON") from None
        if not isinstance(payload, Mapping):
            raise CongressGovError(f"GET {url}: response must be a JSON object")
        return payload

    def _list(self, path: str, key: str, provenance: list[dict], page_size: int, max_pages: int) -> list:
        items: list = []
        for page in range(max_pages):
            payload = self._get(path, provenance, limit=page_size, offset=page * page_size)
            entries = payload.get(key, [])
            if not isinstance(entries, list):
                raise CongressGovError(f"{path}: {key!r} must be a list")
            items.extend(entries)
            pagination = payload.get("pagination")
            if not entries or not isinstance(pagination, Mapping) or not pagination.get("next"):
                break
        return items

    def _hearings(
        self, congress: int, chamber: str, provenance: list[dict], page_size: int, max_pages: int
    ) -> list[tuple[Mapping, set[str], dict]]:
        """Return ``(payload, committee codes, provenance entry)`` per hearing."""
        hearings = []
        listed = self._list(f"/hearing/{congress}/{chamber}", "hearings", provenance, page_size, max_pages)
        for item in listed:
            if not isinstance(item, Mapping):
                raise CongressGovError("hearings: entries must be objects")
            jacket = _positive_int(item.get("jacketNumber"), "hearings.jacketNumber")
            payload = self._get(f"/hearing/{congress}/{chamber}/{jacket}", provenance)
            hearing = payload.get("hearing")
            codes = _committee_codes(hearing.get("committees") if isinstance(hearing, Mapping) else None)
            hearings.append((payload, codes, provenance[-1]))
        return hearings

    def fetch_pilot_bills(
        self,
        congress: int,
        *,
        bill_type: str | None = None,
        hearing_chambers: Iterable[str] = (),
        page_size: int = _MAX_PAGE_SIZE,
        max_pages: int = 1,
    ) -> dict:
        """Return pilot-district bills of ``congress`` with their provenance.

        The result is ``{"schema", "congress", "districts", "records",
        "provenance"}``. Each record is ``{"bill", "provenance"}`` where
        ``bill`` is a normalized bill and ``provenance`` lists the requests
        that produced it; the top-level ``provenance`` lists every request in
        the order it was made. Records are sorted by ``record_id``.
        """
        congress = _positive_int(congress, "congress")
        page_size = _positive_int(page_size, "page_size")
        if page_size > _MAX_PAGE_SIZE:
            raise ValueError(f"page_size: must be at most {_MAX_PAGE_SIZE}")
        max_pages = _positive_int(max_pages, "max_pages")
        chambers = sorted(set(hearing_chambers))
        if any(chamber not in _CHAMBERS for chamber in chambers):
            raise ValueError(f"hearing_chambers: must be drawn from {_CHAMBERS}")
        path = f"/bill/{congress}"
        if bill_type is not None:
            if not isinstance(bill_type, str) or not bill_type.strip():
                raise ValueError("bill_type: must be a non-empty string")
            path += "/" + quote(bill_type.strip().lower(), safe="")

        log: list[dict] = []
        listed = self._list(path, "bills", log, page_size, max_pages)

        kept = []
        seen = set()
        for item in listed:
            if not isinstance(item, Mapping):
                raise CongressGovError("bills: entries must be objects")
            kind = item.get("type")
            if not isinstance(kind, str) or not kind.strip():
                raise CongressGovError("bills.type: must be a non-empty string")
            number = item.get("number")
            if isinstance(number, str) and number.strip().isdigit():
                number = int(number)
            number = _positive_int(number, "bills.number")
            bill_path = f"/bill/{congress}/{quote(kind.strip().lower(), safe='')}/{number}"
            if bill_path in seen:
                continue
            seen.add(bill_path)

            start = len(log)
            detail = self._get(bill_path, log)
            if not set(normalize_congress_bill(detail)["districts"]) & self.districts:
                continue
            actions = self._get(f"{bill_path}/actions", log, limit=_MAX_PAGE_SIZE)
            kept.append((detail, actions, log[start:]))

        hearings = []
        for chamber in chambers:
            hearings.extend(self._hearings(congress, chamber, log, page_size, max_pages))

        records = []
        for detail, actions, requests in kept:
            bill = normalize_congress_bill(detail, actions=actions)
            committees = {code for action in bill["actions"] for code in action["committees"]}
            matched = [(payload, entry) for payload, codes, entry in hearings if codes & committees]
            if matched:
                bill = normalize_congress_bill(
                    detail, actions=actions, hearings=[payload for payload, _ in matched]
                )
                requests = requests + [entry for _, entry in matched]
            records.append({"bill": bill, "provenance": requests})
        records.sort(key=lambda record: record["bill"]["record_id"])

        return {
            "schema": SCHEMA,
            "congress": congress,
            "districts": sorted(self.districts),
            "records": records,
            "provenance": log,
        }
