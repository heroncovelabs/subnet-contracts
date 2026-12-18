"""Fetcher for state-legislature bill and committee-hearing records.

:class:`StateLegFetcher` retrieves raw public records for the locked pilot
states (:data:`PILOT_STATES`: NY, SC, FL, WY) and wraps every response in a
:class:`FetchResult` carrying SHA-256 provenance of the exact bytes received:

- ``fetch_bill(state, session, bill_id)`` fetches one bill record;
- ``fetch_committee_hearings(state, session)`` fetches the committee
  hearing / meeting listing for a session.

Bill identifiers are canonicalised per state before the URL is built, e.g.
``"s. 1234-a"`` becomes ``"S1234A"`` in New York and ``"hb 1"`` becomes
``"HB0001"`` in Wyoming. URLs come from :data:`DEFAULT_ENDPOINTS`, whose
templates may use ``{session}``, ``{bill}``, ``{prefix}`` and ``{number}``;
callers can override any template through ``endpoints``.

HTTP is injectable: ``transport`` is any callable taking a URL and returning
an :class:`HttpResponse`. The default, :func:`urllib_transport`, uses only the
standard library. The clock is injectable too, so tests are deterministic.
Non-2xx statuses, transport failures and oversized bodies raise
:class:`StateLegFetchError`. A New York Open Legislation API key, when given,
is sent as the ``key`` query parameter but never recorded in provenance.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

__all__ = [
    "DEFAULT_ENDPOINTS",
    "PILOT_STATES",
    "FetchResult",
    "HttpResponse",
    "StateLegFetchError",
    "StateLegFetcher",
    "canonical_bill_id",
    "urllib_transport",
    "verify_provenance",
]

SCHEMA = "sunlight.state_leg_fetch.v1"
PILOT_STATES: tuple[str, ...] = ("NY", "SC", "FL", "WY")
KINDS: tuple[str, ...] = ("bill", "committee_hearings")
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
USER_AGENT = "subnet-contracts-sunlight/1 (+public-records)"

DEFAULT_ENDPOINTS: Mapping[str, Mapping[str, str]] = {
    "NY": {
        "bill": "https://legislation.nysenate.gov/api/3/bills/{session}/{bill}",
        "committee_hearings": "https://legislation.nysenate.gov/api/3/agendas/{session}",
    },
    "SC": {
        "bill": "https://www.scstatehouse.gov/billsearch.php"
                "?billnumbers={number}&session={session}&summary=B",
        "committee_hearings": "https://www.scstatehouse.gov/meetings.php",
    },
    "FL": {
        "bill": "https://www.flsenate.gov/Session/Bill/{session}/{number}",
        "committee_hearings": "https://www.flsenate.gov/Committees/Calendar/{session}",
    },
    "WY": {
        "bill": "https://wyoleg.gov/Legislation/{session}/{bill}",
        "committee_hearings": "https://wyoleg.gov/Committees/{session}",
    },
}

# Bill-type prefixes accepted per state; NY alone allows an amendment letter.
_PREFIXES: Mapping[str, frozenset[str]] = {
    "NY": frozenset({"S", "A", "J", "K", "B", "C", "E", "L", "R"}),
    "SC": frozenset({"H", "S"}),
    "FL": frozenset({"HB", "SB", "HJR", "SJR", "HCR", "SCR", "HR", "SR", "HM", "SM"}),
    "WY": frozenset({"HB", "SF", "HJ", "SJ"}),
}
_BILL_ID = re.compile(r"^([A-Z]+)(\d{1,5})([A-Z]?)$")
_SEPARATORS = re.compile(r"[\s.\-_]+")


class StateLegFetchError(RuntimeError):
    """A fetch failed; ``status`` is ``None`` when no HTTP response arrived."""

    def __init__(self, message: str, url: str, status: int | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.status = status


@dataclass(frozen=True)
class HttpResponse:
    """What a transport returns: final status, raw body and content type."""

    status: int
    body: bytes
    content_type: str | None = None


Transport = Callable[[str], HttpResponse]


@dataclass(frozen=True)
class FetchResult:
    """One fetched record with the provenance of its exact bytes."""

    state: str
    kind: str
    session: int
    bill_id: str | None
    url: str
    status: int
    content_type: str | None
    body: bytes
    sha256: str
    fetched_at: str

    def provenance(self) -> dict[str, Any]:
        """Return the JSON-compatible provenance record (body excluded)."""
        return {
            "schema": SCHEMA,
            "jurisdiction_id": f"state-{self.state.lower()}",
            "state": self.state,
            "kind": self.kind,
            "session": self.session,
            "bill_id": self.bill_id,
            "url": self.url,
            "status": self.status,
            "content_type": self.content_type,
            "byte_length": len(self.body),
            "sha256": self.sha256,
            "fetched_at": self.fetched_at,
        }

    def json(self) -> Any:
        """Decode the body as UTF-8 JSON."""
        return json.loads(self.body.decode("utf-8"))


def urllib_transport(url: str, *, timeout: float = 30.0) -> HttpResponse:
    """Default standard-library transport; HTTP error statuses are returned."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return HttpResponse(response.status, response.read(),
                                response.headers.get("Content-Type"))
    except urllib.error.HTTPError as error:
        return HttpResponse(error.code, error.read() or b"",
                            error.headers.get("Content-Type") if error.headers else None)


def _state(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("state: must be a string")
    state = value.strip().upper()
    if state not in PILOT_STATES:
        raise ValueError(f"state: {value!r} is not a pilot state ({', '.join(PILOT_STATES)})")
    return state


def _session(value: Any) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("session: must be a positive integer")
    return value


def _parse_bill(state: str, bill_id: Any) -> tuple[str, str, str]:
    """Return ``(canonical_id, prefix, number)`` for ``bill_id`` in ``state``."""
    if not isinstance(bill_id, str):
        raise TypeError("bill_id: must be a string")
    text = _SEPARATORS.sub("", bill_id).upper()
    match = _BILL_ID.match(text)
    if match is None:
        raise ValueError(f"bill_id: invalid bill identifier {bill_id!r}")
    prefix, digits, suffix = match.groups()
    if prefix not in _PREFIXES[state]:
        raise ValueError(f"bill_id: prefix {prefix!r} is not used in {state}")
    if suffix and state != "NY":
        raise ValueError(f"bill_id: amendment suffix is only valid in NY, got {bill_id!r}")
    number = str(int(digits))
    if number == "0":
        raise ValueError(f"bill_id: bill number must be positive, got {bill_id!r}")
    padded = number.zfill(4) if state == "WY" else number
    return f"{prefix}{padded}{suffix}", prefix, number


def canonical_bill_id(state: str, bill_id: str) -> str:
    """Return the canonical bill identifier for ``bill_id`` in ``state``."""
    return _parse_bill(_state(state), bill_id)[0]


def verify_provenance(result: FetchResult) -> bool:
    """Return ``True`` when ``result.body`` still matches its recorded digest."""
    return hashlib.sha256(result.body).hexdigest() == result.sha256


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StateLegFetcher:
    """Fetch pilot-state legislature records through an injectable transport."""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        endpoints: Mapping[str, Mapping[str, str]] | None = None,
        ny_api_key: str | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes: must be a positive integer")
        self._transport = transport or urllib_transport
        self._clock = clock or _utc_now
        self._endpoints = {state: dict(DEFAULT_ENDPOINTS[state]) for state in PILOT_STATES}
        for state, templates in (endpoints or {}).items():
            for kind, template in templates.items():
                if kind not in KINDS:
                    raise ValueError(f"endpoints: unknown kind {kind!r}")
                self._endpoints[_state(state)][kind] = template
        self._ny_api_key = ny_api_key
        self._max_bytes = max_bytes

    def fetch_bill(self, state: str, session: Any, bill_id: str) -> FetchResult:
        """Fetch one bill record for ``state`` and ``session``."""
        state, session = _state(state), _session(session)
        canonical, prefix, number = _parse_bill(state, bill_id)
        url = self._endpoints[state]["bill"].format(
            session=session, bill=canonical, prefix=prefix, number=number)
        return self._fetch(state, "bill", session, canonical, url)

    def fetch_committee_hearings(self, state: str, session: Any) -> FetchResult:
        """Fetch the committee hearing listing for ``state`` and ``session``."""
        state, session = _state(state), _session(session)
        url = self._endpoints[state]["committee_hearings"].format(session=session)
        return self._fetch(state, "committee_hearings", session, None, url)

    def _request_url(self, state: str, url: str) -> str:
        if state != "NY" or not self._ny_api_key:
            return url
        return f"{url}{'&' if '?' in url else '?'}{urlencode({'key': self._ny_api_key})}"

    def _fetch(self, state: str, kind: str, session: int, bill_id: str | None,
               url: str) -> FetchResult:
        try:
            response = self._transport(self._request_url(state, url))
        except (OSError, ValueError) as error:
            raise StateLegFetchError(f"transport failed for {url}: {error}", url) from None
        if not isinstance(response, HttpResponse):
            raise TypeError("transport: must return an HttpResponse")
        if not isinstance(response.body, bytes):
            raise TypeError("transport: response body must be bytes")
        if not 200 <= response.status < 300:
            raise StateLegFetchError(f"HTTP {response.status} for {url}", url, response.status)
        if len(response.body) > self._max_bytes:
            raise StateLegFetchError(
                f"response for {url} exceeds {self._max_bytes} bytes", url, response.status)
        fetched_at = self._clock()
        if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
            raise ValueError("clock: must return a timezone-aware datetime")
        return FetchResult(
            state=state,
            kind=kind,
            session=session,
            bill_id=bill_id,
            url=url,
            status=response.status,
            content_type=response.content_type,
            body=response.body,
            sha256=hashlib.sha256(response.body).hexdigest(),
            fetched_at=fetched_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        )
