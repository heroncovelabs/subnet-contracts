"""Deterministic CivicPlus Agenda Center fetcher for pilot municipal boards.

East Hampton NY, Bluffton SC, Jackson WY and Tuxedo NY publish board agendas,
minutes and packets through the CivicPlus Agenda Center.  This module keeps a
fixed registry of those boards (:data:`BOARDS`), builds the Agenda Center
search URL for one board and date window (:func:`build_search_url`), and
fetches and parses the listing page (:func:`fetch_board_agendas`) into the
canonical record produced by
:func:`subnet_contracts.sunlight.civicplus_adapter.normalize_civicplus_packet`,
tagged with the board it describes.

Network access goes through an injected ``transport`` callable, and the fetch
timestamp is supplied by the caller, so the same responses always produce the
same output.  :func:`urllib_transport` provides a standard-library transport
for live use.  Only the Python standard library is used.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from subnet_contracts.sunlight.civicplus_adapter import normalize_civicplus_packet

__all__ = [
    "AgendaBoard",
    "BOARDS",
    "FetchResponse",
    "build_search_url",
    "fetch_all_boards",
    "fetch_board_agendas",
    "get_board",
    "urllib_transport",
]

_USER_AGENT = "subnet-contracts-sunlight/1 (+civicplus-agenda-fetcher)"


@dataclass(frozen=True)
class AgendaBoard:
    """One board's category in a municipality's CivicPlus Agenda Center."""

    key: str
    municipality: str
    state: str
    board: str
    site_url: str
    category_id: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "municipality": self.municipality,
            "state": self.state,
            "board": self.board,
            "site_url": self.site_url,
            "category_id": self.category_id,
        }


@dataclass(frozen=True)
class FetchResponse:
    """What a transport returns for one HTTP GET."""

    status: int
    body: bytes | str
    content_type: str | None = None
    truncated: bool = False


Transport = Callable[[str], FetchResponse]

_EAST_HAMPTON = ("Town of East Hampton", "NY", "https://ehamptonny.gov")
_BLUFFTON = ("Town of Bluffton", "SC", "https://www.townofbluffton.sc.gov")
_JACKSON = ("Town of Jackson", "WY", "https://www.jacksonwy.gov")
_TUXEDO = ("Town of Tuxedo", "NY", "https://www.tuxedogov.org")

BOARDS: tuple[AgendaBoard, ...] = tuple(
    AgendaBoard(key, municipality, state, board, site_url, category_id)
    for key, (municipality, state, site_url), board, category_id in (
        ("east_hampton_ny.town_board", _EAST_HAMPTON, "Town Board", 2),
        ("east_hampton_ny.planning_board", _EAST_HAMPTON, "Planning Board", 4),
        ("east_hampton_ny.zoning_board_of_appeals", _EAST_HAMPTON, "Zoning Board of Appeals", 5),
        ("bluffton_sc.town_council", _BLUFFTON, "Town Council", 1),
        ("bluffton_sc.planning_commission", _BLUFFTON, "Planning Commission", 3),
        ("jackson_wy.town_council", _JACKSON, "Town Council", 1),
        ("jackson_wy.planning_commission", _JACKSON, "Planning Commission", 6),
        ("tuxedo_ny.town_board", _TUXEDO, "Town Board", 1),
        ("tuxedo_ny.planning_board", _TUXEDO, "Planning Board", 3),
    )
)
_BOARDS_BY_KEY = {board.key: board for board in BOARDS}


def get_board(key: str) -> AgendaBoard:
    """Return the registered board for ``key``; unknown keys raise ``KeyError``."""
    try:
        return _BOARDS_BY_KEY[key]
    except KeyError:
        raise KeyError(f"unknown CivicPlus board: {key!r}") from None


def _search_date(value: date | None, name: str) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError(f"{name}: must be a date")
    return value.strftime("%m/%d/%Y")


def build_search_url(
    board: AgendaBoard, *, start: date | None = None, end: date | None = None
) -> str:
    """Build the Agenda Center search URL for ``board`` between ``start`` and ``end``.

    Either bound may be omitted.  A ``start`` after ``end`` raises
    :class:`ValueError`.
    """
    if start is not None and end is not None and start > end:
        raise ValueError("start: must not be after end")
    query = urlencode(
        {
            "term": "",
            "CIDs": f"{board.category_id},",
            "startDate": _search_date(start, "start"),
            "endDate": _search_date(end, "end"),
            "dateRange": "",
            "dateSelector": "",
        },
        safe="/,",
    )
    return f"{board.site_url}/AgendaCenter/Search/?{query}"


def fetch_board_agendas(
    board: AgendaBoard,
    *,
    transport: Transport,
    fetched_at: str | datetime,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Fetch and parse one board's Agenda Center listing.

    Returns the :func:`normalize_civicplus_packet` record with an added
    ``board`` entry.  Transport errors propagate to the caller.
    """
    url = build_search_url(board, start=start, end=end)
    response = transport(url)
    record = normalize_civicplus_packet({
        "url": url,
        "fetched_at": fetched_at,
        "status": response.status,
        "content_type": response.content_type,
        "body": response.body,
        "truncated": response.truncated,
    })
    record["board"] = board.to_dict()
    return record


def fetch_all_boards(
    *,
    transport: Transport,
    fetched_at: str | datetime,
    boards: Iterable[AgendaBoard] = BOARDS,
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, Any]]:
    """Fetch every board in ``boards`` (default: all registered), ordered by key."""
    return [
        fetch_board_agendas(board, transport=transport, fetched_at=fetched_at, start=start, end=end)
        for board in sorted(boards, key=lambda board: board.key)
    ]


def urllib_transport(timeout: float = 30.0, max_bytes: int = 5_000_000) -> Transport:
    """Return a live transport built on :mod:`urllib.request`.

    HTTP error statuses are returned as responses rather than raised; bodies
    longer than ``max_bytes`` are cut and flagged as truncated.
    """

    def fetch(url: str) -> FetchResponse:
        request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read(max_bytes + 1)
            return FetchResponse(
                status=response.status,
                body=body[:max_bytes],
                content_type=response.headers.get("Content-Type"),
                truncated=len(body) > max_bytes,
            )

    return fetch
