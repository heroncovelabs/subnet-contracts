"""Normalize legislative roll-call payloads into canonical vote-tally records.

:func:`normalize_rollcall` accepts one roll-call record, as a decoded JSON
object or as JSON text, from one of these publishers (``source``):

``congress``  Congress.gov API v3 ``/house-vote`` response (``houseRollCallVote``)
``ny``        New York Open Legislation bill vote entry (``memberVotes`` groups)
``sc``        South Carolina General Assembly roll-call record
``fl``        Florida Legislature roll-call record
``wy``        Wyoming Legislature roll-call record
``nyc``       New York City Council Legistar event item with its ``votes`` list

and returns one JSON-compatible record::

    {"rollcall_id", "source", "jurisdiction", "chamber", "bill_id", "date",
     "roll_call_number", "question", "result", "url",
     "counts": {"yeas", "nays", "abstain", "absent"}, "total"}

Counts are copied from published totals or, where a publisher lists
individual votes, counted from the vote values. Member names, member
identifiers and party labels are never copied: party subtotals are summed and
member lists are reduced to counts. Question and result texts are copied with
whitespace collapsed and are never interpreted.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date
from typing import Any
from urllib.parse import urlsplit

__all__ = ["SOURCES", "normalize_rollcall"]

JURISDICTIONS = {
    "congress": "US",
    "ny": "US-NY",
    "sc": "US-SC",
    "fl": "US-FL",
    "wy": "US-WY",
    "nyc": "US-NY-NYC",
}
SOURCES = tuple(sorted(JURISDICTIONS))

_CATEGORIES = ("yeas", "nays", "abstain", "absent")
_CONGRESS_BILL_TYPES = frozenset(
    {"HR", "S", "HJRES", "SJRES", "HCONRES", "SCONRES", "HRES", "SRES"}
)
_CONGRESS_TOTALS = {
    "yeas": ("yeaTotal",),
    "nays": ("nayTotal",),
    "abstain": ("presentTotal",),
    "absent": ("notVotingTotal",),
}
# Open Legislation vote codes: AYEWR is "aye without recommendation",
# ABD is abstained, EXC is excused and ABS is absent.
_NY_CODES = {
    "AYE": "yeas",
    "AYEWR": "yeas",
    "NAY": "nays",
    "ABD": "abstain",
    "EXC": "absent",
    "ABS": "absent",
}
_NY_VOTE_TYPES = frozenset({"FLOOR", "COMMITTEE"})
_SC_TOTALS = {
    "yeas": ("yeas",),
    "nays": ("nays",),
    "abstain": ("abstain",),
    "absent": ("excused", "not_voting"),
}
_FL_TOTALS = {
    "yeas": ("yeas",),
    "nays": ("nays",),
    "abstain": ("abstain",),
    "absent": ("not_voting",),
}
_WY_TOTALS = {
    "yeas": ("ayes",),
    "nays": ("nays",),
    "abstain": ("conflicts",),
    "absent": ("excused", "absent"),
}
# Legistar VoteValueName values, lower-cased.
_VOTE_VALUES = {
    "affirmative": "yeas",
    "aye": "yeas",
    "yes": "yeas",
    "negative": "nays",
    "nay": "nays",
    "no": "nays",
    "abstain": "abstain",
    "conflict": "abstain",
    "recused": "abstain",
    "present": "abstain",
    "absent": "absent",
    "excused": "absent",
    "medical": "absent",
    "non-voting": "absent",
}
_CHAMBERS = {
    "H": "house",
    "HOUSE": "house",
    "S": "senate",
    "SENATE": "senate",
    "ASSEMBLY": "assembly",
}
_DIGITS = re.compile(r"[0-9]+")
_NY_PRINT_NO = re.compile(r"[A-Z][0-9]+[A-Z]?")
_SC_BILL = re.compile(r"([HS])\s*0*([0-9]+)")
_FL_SESSION = re.compile(r"[0-9]{4}[A-Z]?")
_FL_BILL = re.compile(r"(?:CS/)*([HS])(B|CR|JR|M|R)\s*0*([0-9]+)")
_WY_BILL = re.compile(r"([HS])([A-Z]{1,2})\s*0*([0-9]+)")
_NYC_URL = "https://webapi.legistar.com/v1/nyc/EventItems/{}/Votes"


def _object(value: Any, label: str) -> Mapping:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _count(value: Any, label: str) -> int:
    if isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label}: must be a non-negative integer")
    return value


def _positive_int(value: Any, label: str) -> int:
    value = _count(value, label)
    if value < 1:
        raise ValueError(f"{label}: must be a positive integer")
    return value


def _date(value: Any, label: str) -> str:
    text = _text(value, label)
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    text = _text(value, label)
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc or " " in text:
        raise ValueError(f"{label}: must be an http(s) URL")
    return text


def _chamber(value: Any, label: str) -> str:
    chamber = _CHAMBERS.get(_text(value, label).upper())
    if chamber is None:
        raise ValueError(f"{label}: unknown chamber")
    return chamber


def _match(pattern: re.Pattern, value: Any, label: str) -> re.Match:
    match = pattern.fullmatch(_text(value, label).upper())
    if match is None:
        raise ValueError(f"{label}: unrecognized format")
    return match


def _totals(record: Mapping, fields: Mapping[str, tuple[str, ...]], label: str) -> dict:
    """Sum published totals; ``yeas`` and ``nays`` are required, others default to 0."""
    counts = {}
    for category in _CATEGORIES:
        total = 0
        for field in fields[category]:
            value = record.get(field)
            if value is None and category in ("yeas", "nays"):
                raise ValueError(f"{label}.{field}: is required")
            total += 0 if value is None else _count(value, f"{label}.{field}")
        counts[category] = total
    return counts


def _congress(payload: Mapping) -> dict:
    vote = payload.get("houseRollCallVote", payload)
    vote = _object(vote, "houseRollCallVote")
    congress = _positive_int(vote.get("congress"), "congress")
    session = _positive_int(vote.get("sessionNumber"), "sessionNumber")
    number = _positive_int(vote.get("rollCallNumber"), "rollCallNumber")

    bill_id = None
    if vote.get("legislationType") is not None:
        bill_type = _text(vote["legislationType"], "legislationType").upper()
        if bill_type not in _CONGRESS_BILL_TYPES:
            raise ValueError("legislationType: unsupported bill type")
        bill_number = _positive_int(vote.get("legislationNumber"), "legislationNumber")
        bill_id = f"{congress}-{bill_type.lower()}-{bill_number}"

    party_totals = vote.get("votePartyTotal")
    if not isinstance(party_totals, list) or not party_totals:
        raise ValueError("votePartyTotal: must be a non-empty list")
    counts = dict.fromkeys(_CATEGORIES, 0)
    for entry in party_totals:
        subtotal = _totals(_object(entry, "votePartyTotal"), _CONGRESS_TOTALS, "votePartyTotal")
        for category in _CATEGORIES:
            counts[category] += subtotal[category]

    return {
        "key": [congress, session, number],
        "chamber": "house",
        "bill_id": bill_id,
        "date": _date(vote.get("startDate"), "startDate"),
        "roll_call_number": number,
        "question": _optional_text(vote.get("voteQuestion"), "voteQuestion"),
        "result": _optional_text(vote.get("result"), "result"),
        "url": _url(vote.get("sourceDataURL"), "sourceDataURL"),
        "counts": counts,
    }


def _ny(payload: Mapping) -> dict:
    bill = _object(payload.get("billId"), "billId")
    session = _positive_int(bill.get("session"), "billId.session")
    base = _match(_NY_PRINT_NO, bill.get("basePrintNo"), "billId.basePrintNo").group()
    print_no = base
    if bill.get("printNo") is not None:
        print_no = _match(_NY_PRINT_NO, bill["printNo"], "billId.printNo").group()
    vote_type = _text(payload.get("voteType"), "voteType").upper()
    if vote_type not in _NY_VOTE_TYPES:
        raise ValueError("voteType: must be FLOOR or COMMITTEE")
    vote_date = _date(payload.get("voteDate"), "voteDate")

    # Open Legislation publishes Senate votes; committee votes name their chamber.
    chamber = "senate"
    committee = payload.get("committee")
    if vote_type == "COMMITTEE" and committee is not None:
        chamber = _chamber(_object(committee, "committee").get("chamber"), "committee.chamber")

    groups = _object(payload.get("memberVotes"), "memberVotes")
    groups = _object(groups.get("items", groups), "memberVotes.items")
    counts = dict.fromkeys(_CATEGORIES, 0)
    for code, group in groups.items():
        category = _NY_CODES.get(str(code).upper())
        if category is None:
            raise ValueError(f"memberVotes: unknown vote code {code!r}")
        group = _object(group, f"memberVotes.{code}")
        if group.get("size") is not None:
            size = _count(group["size"], f"memberVotes.{code}.size")
        elif isinstance(group.get("items"), list):
            size = len(group["items"])
        else:
            raise ValueError(f"memberVotes.{code}: must have a size or an items list")
        counts[category] += size

    return {
        "key": [session, print_no, vote_type.lower(), vote_date],
        "chamber": chamber,
        "bill_id": f"{session}-{base}",
        "date": vote_date,
        "roll_call_number": None,
        "question": None,
        "result": None,
        "url": _url(payload.get("url"), "url"),
        "counts": counts,
    }


def _sc(payload: Mapping) -> dict:
    session = _positive_int(payload.get("session"), "session")
    chamber = _chamber(payload.get("body"), "body")
    if chamber not in ("house", "senate"):
        raise ValueError("body: must be House or Senate")
    number = _positive_int(payload.get("rollcall"), "rollcall")
    bill_id = None
    if payload.get("bill") is not None:
        prefix, digits = _match(_SC_BILL, payload["bill"], "bill").groups()
        bill_id = f"{prefix} {int(digits)}"
    return {
        "key": [session, chamber, number],
        "chamber": chamber,
        "bill_id": bill_id,
        "date": _date(payload.get("date"), "date"),
        "roll_call_number": number,
        "question": _optional_text(payload.get("question"), "question"),
        "result": _optional_text(payload.get("result"), "result"),
        "url": _url(payload.get("url"), "url"),
        "counts": _totals(payload, _SC_TOTALS, "rollcall"),
    }


def _fl(payload: Mapping) -> dict:
    session = _match(_FL_SESSION, payload.get("session"), "session").group()
    chamber = _chamber(payload.get("chamber"), "chamber")
    if chamber not in ("house", "senate"):
        raise ValueError("chamber: must be House or Senate")
    number = _positive_int(payload.get("sequence"), "sequence")
    prefix, kind, digits = _match(_FL_BILL, payload.get("bill_number"), "bill_number").groups()
    return {
        "key": [session, chamber, number],
        "chamber": chamber,
        "bill_id": f"us-fl:{session}:{prefix}{kind}{int(digits)}",
        "date": _date(payload.get("vote_date"), "vote_date"),
        "roll_call_number": number,
        "question": _optional_text(payload.get("motion"), "motion"),
        "result": _optional_text(payload.get("result"), "result"),
        "url": _url(payload.get("url"), "url"),
        "counts": _totals(payload, _FL_TOTALS, "rollcall"),
    }


def _wy(payload: Mapping) -> dict:
    year = _positive_int(payload.get("year"), "year")
    chamber = _chamber(payload.get("chamber"), "chamber")
    if chamber not in ("house", "senate"):
        raise ValueError("chamber: must be House or Senate")
    number = _positive_int(payload.get("rollCallNumber"), "rollCallNumber")
    prefix, kind, digits = _match(_WY_BILL, payload.get("billNum"), "billNum").groups()
    return {
        "key": [year, chamber, number],
        "chamber": chamber,
        "bill_id": f"{year}-{prefix}{kind}{int(digits):04d}",
        "date": _date(payload.get("voteDate"), "voteDate"),
        "roll_call_number": number,
        "question": _optional_text(payload.get("motion"), "motion"),
        "result": _optional_text(payload.get("result"), "result"),
        "url": _url(payload.get("url"), "url"),
        "counts": _totals(payload, _WY_TOTALS, "rollcall"),
    }


def _nyc(payload: Mapping) -> dict:
    item_id = _positive_int(payload.get("EventItemId"), "EventItemId")
    votes = payload.get("votes")
    if not isinstance(votes, list):
        raise ValueError("votes: must be a list")
    counts = dict.fromkeys(_CATEGORIES, 0)
    for vote in votes:
        value = _text(_object(vote, "votes").get("VoteValueName"), "votes.VoteValueName")
        category = _VOTE_VALUES.get(value.lower())
        if category is None:
            raise ValueError(f"votes.VoteValueName: unknown vote value {value!r}")
        counts[category] += 1
    return {
        "key": [item_id],
        "chamber": "council",
        "bill_id": _optional_text(payload.get("EventItemMatterFile"), "EventItemMatterFile"),
        "date": _date(payload.get("EventDate"), "EventDate"),
        "roll_call_number": None,
        "question": _optional_text(payload.get("EventItemActionName"), "EventItemActionName"),
        "result": _optional_text(payload.get("EventItemPassedFlagName"), "EventItemPassedFlagName"),
        "url": _NYC_URL.format(item_id),
        "counts": counts,
    }


_PARSERS = {
    "congress": _congress,
    "ny": _ny,
    "sc": _sc,
    "fl": _fl,
    "wy": _wy,
    "nyc": _nyc,
}


def normalize_rollcall(payload: Any, *, source: str) -> dict:
    """Return the canonical vote-tally record for one roll-call ``payload``.

    ``payload`` is a JSON object (or ``str``/``bytes`` JSON text) in the shape
    published by ``source``, one of :data:`SOURCES`. ``rollcall_id`` is
    ``"<jurisdiction>:<source-specific identity>"`` and is stable for the same
    roll call. Malformed payloads raise :class:`ValueError` naming the field.
    """
    if source not in _PARSERS:
        raise ValueError(f"source: must be one of {', '.join(SOURCES)}")
    if isinstance(payload, (str, bytes, bytearray)):
        try:
            payload = json.loads(payload)
        except ValueError:
            raise ValueError("payload: must be valid JSON") from None
    fields = _PARSERS[source](_object(payload, "payload"))
    jurisdiction = JURISDICTIONS[source]
    counts = fields["counts"]
    return {
        "rollcall_id": ":".join([jurisdiction, *map(str, fields["key"])]),
        "source": source,
        "jurisdiction": jurisdiction,
        "chamber": fields["chamber"],
        "bill_id": fields["bill_id"],
        "date": fields["date"],
        "roll_call_number": fields["roll_call_number"],
        "question": fields["question"],
        "result": fields["result"],
        "url": fields["url"],
        "counts": counts,
        "total": sum(counts.values()),
    }
