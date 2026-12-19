"""Index Planning Board and Zoning Board of Appeals docket applications.

Each application is a :class:`ZoningDocketEntry` describing one docket item
before a municipal land-use board:

- ``docket_id``: the board's docket/application number, unique per index.
- ``board``: ``"planning_board"`` or ``"zba"`` (Zoning Board of Appeals).
- ``application_type``: ``"area_variance"``, ``"use_variance"``,
  ``"site_plan"`` or ``"special_permit"``.
- ``parcel``: the section-block-lot (SBL) tax map identifier, for example
  ``"12.-3-45"`` or ``"123.04-1-7.1"``. Leading zeros are dropped from numeric
  parts, so ``"012-03-045"`` and ``"12-3-45"`` index as the same parcel.
- ``parcel_link``: how the docket was tied to the parcel. ``"official_id"``
  means the SBL is printed on the application or board record itself;
  ``"inferred_match"`` means it was derived (for example from a street
  address lookup) and must not be presented as an official record.
- ``status``: the disposition, one of :data:`STATUSES`. ``pending``,
  ``scheduled`` and ``adjourned`` are open; the rest are final.
- ``hearings``: ISO ``YYYY-MM-DD`` dates the application was heard.

:func:`index_zoning_dockets` returns a JSON-compatible index grouping docket
IDs by parcel, application type, board and status, with every parcel link
listed under its basis. :func:`filter_open_dockets` lists the applications
still awaiting a decision. Output is sorted, so the same input always gives
identical results. Only the standard library is used.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

__all__ = [
    "APPLICATION_TYPES",
    "BOARDS",
    "LINK_BASES",
    "OPEN_STATUSES",
    "STATUSES",
    "ZoningDocketEntry",
    "filter_open_dockets",
    "index_zoning_dockets",
    "normalize_parcel",
]

BOARDS = ("planning_board", "zba")
APPLICATION_TYPES = ("area_variance", "use_variance", "site_plan", "special_permit")
LINK_BASES = ("official_id", "inferred_match")
OPEN_STATUSES = ("pending", "scheduled", "adjourned")
STATUSES = OPEN_STATUSES + (
    "approved",
    "approved_with_conditions",
    "denied",
    "withdrawn",
)

_SBL_SEPARATOR = re.compile(r"\s*-\s*")
_SBL_PART = re.compile(r"[0-9A-Z]+(?:\.[0-9A-Z]*)*")


def normalize_parcel(value: str) -> str:
    """Return the canonical section-block-lot form of ``value``.

    The three parts are separated by ``-``; dots inside a part are kept, and
    leading zeros are dropped from each numeric piece (``"012.-03-045"``
    becomes ``"12.-3-45"``). Raises :class:`ValueError` for anything that is
    not exactly three parts.
    """
    if not isinstance(value, str):
        raise TypeError("parcel must be a string")
    parts = _SBL_SEPARATOR.split(value.strip().upper())
    if len(parts) != 3 or not all(_SBL_PART.fullmatch(part) for part in parts):
        raise ValueError(f"parcel must be section-block-lot, got {value!r}")
    return "-".join(
        ".".join(str(int(piece)) if piece.isdigit() else piece for piece in part.split("."))
        for part in parts
    )


def _choice(value: Any, name: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {allowed}, got {value!r}")
    return value


@dataclass(frozen=True)
class ZoningDocketEntry:
    """One Planning Board or ZBA application, validated on construction."""

    docket_id: str
    board: str
    application_type: str
    parcel: str
    parcel_link: str
    status: str
    hearings: tuple[str, ...] = field(default_factory=tuple)
    applicant: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.docket_id, str) or not self.docket_id.strip():
            raise ValueError("docket_id must be a non-empty string")
        _choice(self.board, "board", BOARDS)
        _choice(self.application_type, "application_type", APPLICATION_TYPES)
        _choice(self.parcel_link, "parcel_link", LINK_BASES)
        _choice(self.status, "status", STATUSES)
        if isinstance(self.hearings, str):
            raise TypeError("hearings must be a sequence of ISO dates, not a string")
        hearings = []
        for hearing in self.hearings:
            try:
                hearings.append(date.fromisoformat(hearing).isoformat())
            except (TypeError, ValueError):
                raise ValueError(f"hearing date must be ISO YYYY-MM-DD, got {hearing!r}") from None
        if self.applicant is not None and not isinstance(self.applicant, str):
            raise TypeError("applicant must be a string or None")
        object.__setattr__(self, "docket_id", self.docket_id.strip())
        object.__setattr__(self, "parcel", normalize_parcel(self.parcel))
        object.__setattr__(self, "hearings", tuple(sorted(set(hearings))))

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    def to_dict(self) -> dict:
        return {
            "docket_id": self.docket_id,
            "board": self.board,
            "application_type": self.application_type,
            "parcel": self.parcel,
            "parcel_link": self.parcel_link,
            "status": self.status,
            "open": self.is_open,
            "hearings": list(self.hearings),
            "last_hearing": self.hearings[-1] if self.hearings else None,
            "applicant": self.applicant,
        }


def _coerce(entry: Any) -> ZoningDocketEntry:
    if isinstance(entry, ZoningDocketEntry):
        return entry
    if isinstance(entry, Mapping):
        data = dict(entry)
        if "hearings" in data and not isinstance(data["hearings"], str):
            data["hearings"] = tuple(data["hearings"])
        return ZoningDocketEntry(**data)
    raise TypeError(f"entry must be a ZoningDocketEntry or mapping, got {type(entry).__name__}")


def _group(entries: list[ZoningDocketEntry], key: str) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for entry in entries:
        groups.setdefault(getattr(entry, key), []).append(entry.docket_id)
    return {name: groups[name] for name in sorted(groups)}


def index_zoning_dockets(entries: Iterable[Any]) -> dict:
    """Build a JSON-compatible index of docket applications.

    ``entries`` may hold :class:`ZoningDocketEntry` objects or mappings with
    the same fields. Raises :class:`ValueError` on a repeated ``docket_id``.
    The result holds ``entries`` (sorted by docket ID), ``by_parcel``,
    ``by_application_type``, ``by_board`` and ``by_status`` (docket IDs per
    key), and ``parcel_links`` keyed by link basis so inferred parcel matches
    are never mixed with official ones.
    """
    if isinstance(entries, (str, bytes, Mapping)):
        raise TypeError("entries must be an iterable of docket entries")
    dockets = sorted((_coerce(entry) for entry in entries), key=lambda e: e.docket_id)
    for previous, current in zip(dockets, dockets[1:]):
        if previous.docket_id == current.docket_id:
            raise ValueError(f"duplicate docket_id {current.docket_id!r}")
    return {
        "entries": [entry.to_dict() for entry in dockets],
        "by_parcel": _group(dockets, "parcel"),
        "by_application_type": _group(dockets, "application_type"),
        "by_board": _group(dockets, "board"),
        "by_status": _group(dockets, "status"),
        "parcel_links": {
            basis: [
                {"docket_id": entry.docket_id, "parcel": entry.parcel}
                for entry in dockets
                if entry.parcel_link == basis
            ]
            for basis in LINK_BASES
        },
    }


def filter_open_dockets(index: Mapping, *, board: Optional[str] = None) -> list[dict]:
    """Return the open entries of ``index``, optionally limited to ``board``.

    Open means ``pending``, ``scheduled`` or ``adjourned``. Entries keep the
    index's docket ID order.
    """
    if board is not None:
        _choice(board, "board", BOARDS)
    if not isinstance(index, Mapping) or "entries" not in index:
        raise TypeError("index must be the result of index_zoning_dockets")
    return [
        {**entry, "hearings": list(entry["hearings"])}
        for entry in index["entries"]
        if entry["status"] in OPEN_STATUSES and (board is None or entry["board"] == board)
    ]
