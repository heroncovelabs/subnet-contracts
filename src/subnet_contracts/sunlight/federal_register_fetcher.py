"""Fetch proposed rules from the Federal Register API v1 for RuleClock.

``fetch_proposed_rules`` queries ``/api/v1/documents.json`` for documents of
type ``PRORULE``, follows ``next_page_url`` links up to a page limit, and
normalises every result with :func:`normalize_federal_rule`. Each HTTP
response yields a provenance receipt recording the URL, the fetch instant and
the SHA-256 digest and length of the exact response bytes, so a stored
payload can later be checked against what was fetched.

The HTTP transport and the clock are injectable: a transport is any callable
taking a URL and a timeout in seconds and returning the response body as
bytes. The default transport uses :mod:`urllib.request`; no third-party
packages are required.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import urlencode

from subnet_contracts.sunlight.federal_ruleclock import normalize_federal_rule

__all__ = [
    "FEDERAL_REGISTER_DOCUMENTS_URL",
    "FederalRegisterFetchError",
    "build_documents_url",
    "fetch_proposed_rules",
    "make_receipt",
    "urllib_transport",
    "verify_receipt",
]

FEDERAL_REGISTER_DOCUMENTS_URL = "https://www.federalregister.gov/api/v1/documents.json"
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_PER_PAGE = 1000

_FIELDS = (
    "abstract",
    "agencies",
    "comments_close_on",
    "docket_ids",
    "document_number",
    "html_url",
    "publication_date",
    "title",
    "type",
)

Transport = Callable[[str, float], bytes]


class FederalRegisterFetchError(RuntimeError):
    """Raised when the Federal Register API cannot be fetched or parsed."""


def urllib_transport(url: str, timeout: float) -> bytes:
    """GET ``url`` with :mod:`urllib.request` and return the response body."""
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "subnet-contracts-ruleclock"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise FederalRegisterFetchError(f"{url}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise FederalRegisterFetchError(f"{url}: {exc}") from exc


def _positive_int(value: Any, label: str, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label}: must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label}: must be at most {maximum}")
    return value


def _iso_date(value: date | str, label: str) -> str:
    if isinstance(value, datetime):
        raise ValueError(f"{label}: must be a date, not a datetime")
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _utc_timestamp(moment: datetime) -> str:
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise ValueError("clock: must return a timezone-aware datetime")
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def build_documents_url(
    *,
    agencies: Iterable[str] = (),
    published_on_or_after: date | str | None = None,
    comments_close_on_or_after: date | str | None = None,
    per_page: int = 100,
    page: int = 1,
) -> str:
    """Build a documents search URL for proposed rules, newest first.

    Agency slugs and query parameters are sorted so equal inputs always yield
    the same URL.
    """
    if isinstance(agencies, str):
        raise ValueError("agencies: must be an iterable of slugs, not a string")
    params: list[tuple[str, str]] = [("conditions[type][]", "PRORULE")]
    for slug in sorted(set(agencies)):
        if not isinstance(slug, str) or not slug.strip():
            raise ValueError("agencies: slugs must be non-empty strings")
        params.append(("conditions[agencies][]", slug.strip()))
    if published_on_or_after is not None:
        params.append(
            (
                "conditions[publication_date][gte]",
                _iso_date(published_on_or_after, "published_on_or_after"),
            )
        )
    if comments_close_on_or_after is not None:
        params.append(
            (
                "conditions[comment_date][gte]",
                _iso_date(comments_close_on_or_after, "comments_close_on_or_after"),
            )
        )
    params.extend(("fields[]", field) for field in _FIELDS)
    params.append(("order", "newest"))
    params.append(("page", str(_positive_int(page, "page"))))
    params.append(("per_page", str(_positive_int(per_page, "per_page", MAX_PER_PAGE))))
    return f"{FEDERAL_REGISTER_DOCUMENTS_URL}?{urlencode(params)}"


def make_receipt(url: str, body: bytes, fetched_at: datetime) -> dict[str, Any]:
    """Return a SHA-256 provenance receipt for one fetched response body."""
    return {
        "url": url,
        "fetched_at_utc": _utc_timestamp(fetched_at),
        "sha256": hashlib.sha256(body).hexdigest(),
        "byte_length": len(body),
    }


def verify_receipt(receipt: dict[str, Any], body: bytes) -> bool:
    """Return whether ``body`` is byte-for-byte the response ``receipt`` describes."""
    return (
        receipt.get("byte_length") == len(body)
        and receipt.get("sha256") == hashlib.sha256(body).hexdigest()
    )


def _decode_page(url: str, body: Any) -> tuple[list[Any], str | None]:
    if not isinstance(body, (bytes, bytearray)):
        raise FederalRegisterFetchError(f"{url}: transport must return bytes")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FederalRegisterFetchError(f"{url}: response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise FederalRegisterFetchError(f"{url}: response must be a JSON object")
    results = payload.get("results", [])
    if not isinstance(results, list):
        raise FederalRegisterFetchError(f"{url}: 'results' must be a list")
    next_url = payload.get("next_page_url")
    if next_url is not None and (
        not isinstance(next_url, str)
        or not next_url.startswith(FEDERAL_REGISTER_DOCUMENTS_URL + "?")
    ):
        raise FederalRegisterFetchError(
            f"{url}: next_page_url must stay on {FEDERAL_REGISTER_DOCUMENTS_URL}"
        )
    return results, next_url


def fetch_proposed_rules(
    *,
    transport: Transport = urllib_transport,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    agencies: Iterable[str] = (),
    published_on_or_after: date | str | None = None,
    comments_close_on_or_after: date | str | None = None,
    per_page: int = 100,
    max_pages: int = 10,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    pilot_jurisdictions: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Fetch, normalise and receipt Federal Register proposed rules.

    Returns ``{"rules": [...], "receipts": [...], "truncated": bool}``.
    ``rules`` are RuleClock records sorted by ``document_id``, one per
    document number (the first page's copy wins). ``truncated`` is true when
    ``max_pages`` was reached while a further page was still advertised. A
    result that RuleClock cannot normalise raises ``ValueError`` naming the
    page URL and result index.
    """
    _positive_int(max_pages, "max_pages")
    if pilot_jurisdictions is not None:
        pilot_jurisdictions = list(pilot_jurisdictions)
    url: str | None = build_documents_url(
        agencies=agencies,
        published_on_or_after=published_on_or_after,
        comments_close_on_or_after=comments_close_on_or_after,
        per_page=per_page,
    )
    rules: dict[str, dict[str, Any]] = {}
    receipts: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    while url is not None and len(receipts) < max_pages:
        if url in seen_urls:
            raise FederalRegisterFetchError(f"{url}: pagination loop detected")
        seen_urls.add(url)
        body = transport(url, timeout)
        results, next_url = _decode_page(url, body)
        receipt = make_receipt(url, bytes(body), clock())
        receipt["result_count"] = len(results)
        receipts.append(receipt)
        for index, result in enumerate(results):
            try:
                rule = normalize_federal_rule(result, pilot_jurisdictions=pilot_jurisdictions)
            except (KeyError, ValueError) as exc:
                raise ValueError(f"{url}: results[{index}]: {exc}") from exc
            rules.setdefault(rule["document_id"], rule)
        url = next_url
    return {
        "rules": [rules[key] for key in sorted(rules)],
        "receipts": receipts,
        "truncated": url is not None,
    }
