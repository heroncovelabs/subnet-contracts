"""Deterministic roll-call vote matrices with tally verification.

Normalizes recorded roll-call votes for one or more governing bodies, checks
the tally reported in the official minutes against the individual member
votes, and renders strictly factual Markdown and HTML tables that cite the
official minutes.  Only the Python standard library is used.  Only recorded
facts are reported; no judgement about any member, body or matter is made.

Input
-----
Each :class:`RollCallRecord` is one recorded roll call on one matter::

    RollCallRecord(
        body="City Council",
        matter_id="ORD-2026-14",
        minutes_url="https://city.example.gov/minutes/2026-03-04.pdf",
        votes={"Alvarez": "aye", "Brooks": "no", "Chen": "excused"},
        reported_tally={"yea": 1, "nay": 1, "absent": 1},
    )

Votes are normalized to one of :data:`VOTE_VALUES` (``"yea"``, ``"nay"``,
``"abstain"``, ``"absent"``, ``"recused"``); common spellings such as
``"aye"``, ``"no"`` or ``"excused"`` are accepted case-insensitively and
anything else is rejected.  ``reported_tally`` (optional) maps vote values to
non-negative integer counts as printed in the minutes.  ``minutes_url`` must
be an absolute ``http`` or ``https`` URL.  A body may hold each matter ID
only once.

Output
------
:func:`build_vote_matrix` returns ``{"bodies": [...], "discrepancy_count":
n}``.  Bodies are sorted by name; each has ``body``, ``members`` (every
member recorded for that body, sorted) and ``matters`` sorted by matter ID.
Each matter has ``matter_id``, ``minutes_url``, ``votes`` (member to vote,
``None`` where the member has no recorded vote on that matter), ``counted``
(count per vote value), ``reported`` (the normalized reported tally or
``None``), ``status`` and ``discrepancies``.

``status`` is ``"verified"`` when every reported count equals the count of
member votes, ``"discrepancy"`` when at least one differs and
``"unreported"`` when the minutes give no tally.  Only vote values present in
the reported tally are compared.  Each discrepancy is a mapping with
``vote``, ``reported`` and ``counted``.

:func:`render_rollcall_markdown` and :func:`render_rollcall_html` render a
matrix from :func:`build_vote_matrix`.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlsplit

__all__ = [
    "VOTE_VALUES",
    "RollCallRecord",
    "build_vote_matrix",
    "render_rollcall_html",
    "render_rollcall_markdown",
]

VOTE_VALUES = ("yea", "nay", "abstain", "absent", "recused")

_VOTE_ALIASES = {
    "yea": "yea",
    "aye": "yea",
    "yes": "yea",
    "y": "yea",
    "nay": "nay",
    "no": "nay",
    "n": "nay",
    "abstain": "abstain",
    "abstained": "abstain",
    "abstention": "abstain",
    "absent": "absent",
    "excused": "absent",
    "not present": "absent",
    "recused": "recused",
    "recuse": "recused",
    "recusal": "recused",
}

_VOTE_LABELS = {
    "yea": "Yea",
    "nay": "Nay",
    "abstain": "Abstain",
    "absent": "Absent",
    "recused": "Recused",
}

_NOT_RECORDED = "Not recorded"
_MARKDOWN_SPECIAL = re.compile(r"([\\|`*_\[\]<>#])")
_URL_FORBIDDEN = re.compile(r"[\s<>\"]")


@dataclass(frozen=True)
class RollCallRecord:
    """One recorded roll call on one matter before one governing body."""

    body: str
    matter_id: str
    minutes_url: str
    votes: Mapping[str, str]
    reported_tally: Mapping[str, int] | None = None


# --- input normalization ----------------------------------------------------


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _vote(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    key = " ".join(value.replace("_", " ").replace("-", " ").split()).casefold()
    try:
        return _VOTE_ALIASES[key]
    except KeyError:
        raise ValueError(f"{label}: unrecognized vote {value!r}") from None


def _minutes_url(value: Any, label: str) -> str:
    url = _text(value, label)
    if _URL_FORBIDDEN.search(url):
        raise ValueError(f"{label}: must not contain whitespace, quotes or angle brackets")
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{label}: must be an absolute http(s) URL")
    return url


def _votes(value: Any, label: str) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{label}: must be a mapping of member to vote")
    if not value:
        raise ValueError(f"{label}: must record at least one member vote")
    votes: dict[str, str] = {}
    for member, vote in value.items():
        name = _text(member, f"{label} member")
        if name in votes:
            raise ValueError(f"{label}: duplicate member {name!r}")
        votes[name] = _vote(vote, f"{label}[{name!r}]")
    return votes


def _reported_tally(value: Any, label: str) -> dict[str, int] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise TypeError(f"{label}: must be a mapping of vote to count")
    tally: dict[str, int] = {}
    for key, count in value.items():
        vote = _vote(key, f"{label} key")
        if vote in tally:
            raise ValueError(f"{label}: duplicate count for {vote!r}")
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError(f"{label}[{vote!r}]: must be an integer")
        if count < 0:
            raise ValueError(f"{label}[{vote!r}]: must not be negative")
        tally[vote] = count
    return {vote: tally[vote] for vote in VOTE_VALUES if vote in tally}


def _sort_key(text: str) -> tuple[str, str]:
    return (text.casefold(), text)


# --- matrix -----------------------------------------------------------------


def build_vote_matrix(records: Iterable[RollCallRecord]) -> dict[str, Any]:
    """Group roll calls by body and matter and verify each reported tally."""
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError("records: must be an iterable of RollCallRecord")
    bodies: dict[str, dict[str, dict[str, Any]]] = {}
    for index, record in enumerate(records):
        label = f"records[{index}]"
        if not isinstance(record, RollCallRecord):
            raise TypeError(f"{label}: must be a RollCallRecord")
        body = _text(record.body, f"{label}.body")
        matter_id = _text(record.matter_id, f"{label}.matter_id")
        matters = bodies.setdefault(body, {})
        if matter_id in matters:
            raise ValueError(f"{label}: duplicate roll call for {body!r} matter {matter_id!r}")
        matters[matter_id] = {
            "minutes_url": _minutes_url(record.minutes_url, f"{label}.minutes_url"),
            "votes": _votes(record.votes, f"{label}.votes"),
            "reported": _reported_tally(record.reported_tally, f"{label}.reported_tally"),
        }

    result_bodies = []
    discrepancy_count = 0
    for body in sorted(bodies, key=_sort_key):
        matters = bodies[body]
        members = sorted(
            {member for matter in matters.values() for member in matter["votes"]},
            key=_sort_key,
        )
        rows = []
        for matter_id in sorted(matters, key=_sort_key):
            matter = matters[matter_id]
            row = _matter_row(matter_id, matter, members)
            if row["status"] == "discrepancy":
                discrepancy_count += 1
            rows.append(row)
        result_bodies.append({"body": body, "members": members, "matters": rows})
    return {"bodies": result_bodies, "discrepancy_count": discrepancy_count}


def _matter_row(matter_id: str, matter: dict[str, Any], members: list[str]) -> dict[str, Any]:
    votes = matter["votes"]
    counted = {vote: 0 for vote in VOTE_VALUES}
    for vote in votes.values():
        counted[vote] += 1
    reported = matter["reported"]
    discrepancies = []
    if reported is None:
        status = "unreported"
    else:
        discrepancies = [
            {"vote": vote, "reported": count, "counted": counted[vote]}
            for vote, count in reported.items()
            if count != counted[vote]
        ]
        status = "discrepancy" if discrepancies else "verified"
    return {
        "matter_id": matter_id,
        "minutes_url": matter["minutes_url"],
        "votes": {member: votes.get(member) for member in members},
        "counted": counted,
        "reported": reported,
        "status": status,
        "discrepancies": discrepancies,
    }


# --- rendering --------------------------------------------------------------


def _tally_check(row: Mapping[str, Any]) -> str:
    if row["status"] == "unreported":
        return "No tally reported in minutes"
    if row["status"] == "verified":
        return "Matches reported tally"
    details = "; ".join(
        f"{_VOTE_LABELS[item['vote']]} reported {item['reported']}, recorded {item['counted']}"
        for item in row["discrepancies"]
    )
    return f"DISCREPANCY: {details}"


def _vote_cell(vote: str | None) -> str:
    return _NOT_RECORDED if vote is None else _VOTE_LABELS[vote]


def _header(members: list[str]) -> list[str]:
    return ["Matter", *members, *(_VOTE_LABELS[vote] for vote in VOTE_VALUES), "Tally check", "Minutes"]


def _markdown_text(text: str) -> str:
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def render_rollcall_markdown(matrix: Mapping[str, Any]) -> str:
    """Render a :func:`build_vote_matrix` result as Markdown tables."""
    if not matrix["bodies"]:
        return "No roll-call votes recorded.\n"
    sections = []
    for body in matrix["bodies"]:
        header = _header(body["members"])
        lines = [
            f"## {_markdown_text(body['body'])}",
            "",
            "| " + " | ".join(_markdown_text(cell) for cell in header) + " |",
            "|" + " --- |" * len(header),
        ]
        for row in body["matters"]:
            url = row["minutes_url"].replace("|", "%7C")
            cells = [
                _markdown_text(row["matter_id"]),
                *(_vote_cell(vote) for vote in row["votes"].values()),
                *(str(row["counted"][vote]) for vote in VOTE_VALUES),
                _markdown_text(_tally_check(row)),
                f"[Official minutes](<{url}>)",
            ]
            lines.append("| " + " | ".join(cells) + " |")
        sections.append("\n".join(lines) + "\n")
    return "\n".join(sections)


def render_rollcall_html(matrix: Mapping[str, Any]) -> str:
    """Render a :func:`build_vote_matrix` result as HTML tables."""
    esc = html.escape
    if not matrix["bodies"]:
        return "<p>No roll-call votes recorded.</p>\n"
    sections = []
    for body in matrix["bodies"]:
        lines = [
            '<section class="rollcall-body">',
            f"<h2>{esc(body['body'])}</h2>",
            '<table class="rollcall">',
            "<thead><tr>"
            + "".join(f'<th scope="col">{esc(cell)}</th>' for cell in _header(body["members"]))
            + "</tr></thead>",
            "<tbody>",
        ]
        for row in body["matters"]:
            cells = [
                *(_vote_cell(vote) for vote in row["votes"].values()),
                *(str(row["counted"][vote]) for vote in VOTE_VALUES),
                _tally_check(row),
            ]
            lines.append(
                f'<tr class="rollcall-{row["status"]}">'
                f'<th scope="row">{esc(row["matter_id"])}</th>'
                + "".join(f"<td>{esc(cell)}</td>" for cell in cells)
                + f'<td><a href="{esc(row["minutes_url"])}">Official minutes</a></td>'
                + "</tr>"
            )
        lines.extend(["</tbody>", "</table>", "</section>"])
        sections.append("\n".join(lines) + "\n")
    return "".join(sections)
