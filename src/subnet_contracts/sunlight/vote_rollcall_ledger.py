"""Deterministic per-matter roll-call vote ledgers for permanent dossier pages.

:func:`build_vote_ledger` records every roll call taken on one matter (a
bill, ordinance or resolution) together with the official sources that
publish it, and returns one JSON-compatible ledger::

    {
        "matter_id": "R-2026-001",
        "rollcalls": [
            {
                "rollcall_id": "rc-1",
                "date": "2026-03-10",
                "body": "Town Council" | None,
                "question": "On adoption" | None,
                "result": "Adopted" | None,
                "counts": {"aye": 5, "nay": 1, "abstain": 0, "absent": 1},
                "total": 7,
                "sources": [{"url": "https://...", "label": "Minutes" | None}],
            },
            ...
        ],
        "totals": {"aye": ..., "nay": ..., "abstain": ..., "absent": ...},
        "rollcall_count": 1,
        "sources": ["https://..."],
        "ledger_digest": "<sha256 hex of the canonical JSON above>",
    }

Each input roll call supplies either published ``counts`` or a list of
individual ``votes`` values, which are reduced to counts; voter names are
never copied.  Every roll call must cite at least one official ``http(s)``
source.  Roll calls are ordered by ``(date, rollcall_id)`` and sources are
de-duplicated, so the same records always produce the same ledger and digest
regardless of input order.

Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any
from urllib.parse import urlsplit

__all__ = ["VOTE_CATEGORIES", "build_vote_ledger", "ledger_digest"]

VOTE_CATEGORIES = ("aye", "nay", "abstain", "absent")

_VOTE_ALIASES = {
    "aye": "aye",
    "ayes": "aye",
    "yes": "aye",
    "yea": "aye",
    "yeas": "aye",
    "y": "aye",
    "nay": "nay",
    "nays": "nay",
    "no": "nay",
    "noes": "nay",
    "n": "nay",
    "abstain": "abstain",
    "abstained": "abstain",
    "abstention": "abstain",
    "present": "abstain",
    "recused": "abstain",
    "absent": "absent",
    "excused": "absent",
    "not voting": "absent",
    "not_voting": "absent",
}
_SPACE = re.compile(r"\s+")


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _optional_text(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _text(value, label)


def _date(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an ISO date string")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be an ISO date string") from None


def _url(value: Any, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{label} must be an absolute http(s) URL")
    return url


def _category(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a vote string")
    category = _VOTE_ALIASES.get(_SPACE.sub(" ", value).strip().lower())
    if category is None:
        raise ValueError(f"{label} has unknown vote value {value!r}")
    return category


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def _counts(record: Mapping, label: str) -> dict:
    has_counts = "counts" in record
    has_votes = "votes" in record
    if has_counts == has_votes:
        raise ValueError(f"{label} must provide exactly one of 'counts' or 'votes'")
    counts = dict.fromkeys(VOTE_CATEGORIES, 0)
    if has_counts:
        published = record["counts"]
        if not isinstance(published, Mapping):
            raise ValueError(f"{label}.counts must be an object")
        for key, value in published.items():
            category = _category(key, f"{label}.counts")
            counts[category] += _count(value, f"{label}.counts[{key!r}]")
    else:
        votes = record["votes"]
        if isinstance(votes, (str, bytes)) or not isinstance(votes, Sequence):
            raise ValueError(f"{label}.votes must be a list")
        for index, vote in enumerate(votes):
            if isinstance(vote, Mapping):
                vote = vote.get("vote")
            counts[_category(vote, f"{label}.votes[{index}]")] += 1
    return counts


def _sources(value: Any, label: str) -> list[dict]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or not value:
        raise ValueError(f"{label} must be a non-empty list of official citations")
    by_url: dict[str, str | None] = {}
    for index, source in enumerate(value):
        item_label = f"{label}[{index}]"
        if isinstance(source, Mapping):
            url = _url(source.get("url"), f"{item_label}.url")
            source_label = _optional_text(source.get("label"), f"{item_label}.label")
        else:
            url = _url(source, item_label)
            source_label = None
        if by_url.get(url) is None:
            by_url[url] = source_label
    return [{"url": url, "label": by_url[url]} for url in sorted(by_url)]


def _rollcall(record: Any, label: str) -> dict:
    if not isinstance(record, Mapping):
        raise ValueError(f"{label} must be an object")
    counts = _counts(record, label)
    return {
        "rollcall_id": _text(record.get("rollcall_id"), f"{label}.rollcall_id"),
        "date": _date(record.get("date"), f"{label}.date"),
        "body": _optional_text(record.get("body"), f"{label}.body"),
        "question": _optional_text(record.get("question"), f"{label}.question"),
        "result": _optional_text(record.get("result"), f"{label}.result"),
        "counts": counts,
        "total": sum(counts.values()),
        "sources": _sources(record.get("sources"), f"{label}.sources"),
    }


def ledger_digest(ledger: Mapping) -> str:
    """Return the SHA-256 hex digest of a ledger's canonical JSON form.

    The ``ledger_digest`` field itself is excluded so the digest of a built
    ledger can be recomputed and compared.
    """
    body = {key: value for key, value in ledger.items() if key != "ledger_digest"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_vote_ledger(matter_id: Any, rollcalls: Any) -> dict:
    """Build the deterministic roll-call ledger for one matter.

    Raises :class:`ValueError` for malformed input or duplicate roll-call ids.
    """
    matter = _text(matter_id, "matter_id")
    if isinstance(rollcalls, (str, bytes, Mapping)) or not isinstance(rollcalls, Sequence):
        raise ValueError("rollcalls must be a list")
    entries = [_rollcall(record, f"rollcalls[{index}]") for index, record in enumerate(rollcalls)]
    seen: set[str] = set()
    for entry in entries:
        if entry["rollcall_id"] in seen:
            raise ValueError(f"duplicate rollcall_id {entry['rollcall_id']!r}")
        seen.add(entry["rollcall_id"])
    entries.sort(key=lambda entry: (entry["date"], entry["rollcall_id"]))
    ledger = {
        "matter_id": matter,
        "rollcalls": entries,
        "totals": {
            category: sum(entry["counts"][category] for entry in entries)
            for category in VOTE_CATEGORIES
        },
        "rollcall_count": len(entries),
        "sources": sorted({source["url"] for entry in entries for source in entry["sources"]}),
    }
    ledger["ledger_digest"] = ledger_digest(ledger)
    return ledger
