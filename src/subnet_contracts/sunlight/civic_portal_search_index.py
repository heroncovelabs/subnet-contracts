"""Deterministic zero-backend civic portal search index (Sunlight).

:func:`build_civic_search_index` turns public meetings, matter dossiers (open
or historical), ordinances and roll-call votes into a JSON-compatible inverted
index that a static civic portal can ship next to its pages and search in the
browser.  The same records always produce an equal index, and
:func:`query_civic_index` works on an index read back with :func:`json.loads`.

A record is a mapping with these fields::

    {
        "kind": "meeting" | "matter" | "ordinance" | "vote",  # required
        "id": "M-2026-03-10",                                # required string
        "jurisdiction": "Bluffton, SC",                      # required
        "title": "Town Council regular meeting",             # required
        "body": "Town Council",                              # optional
        "date": "2026-03-10",                                # optional ISO date
        "status": "open" | "historical",                     # matters only
        "official_id": "ORD-2026-14",                        # optional
        "matter_id": "26-0113",                              # optional
        "summary": "Second reading of the parking ...",      # optional
        "url": "https://records.example.gov/...",            # optional
    }

Only these fields are read; anything else is ignored.  ``body`` is the
governing body (council, commission, board) that handled the record.
``official_id`` is the identifier assigned by the source system and
``matter_id`` links an ordinance, vote or meeting item to a matter's file
number; both are looked up as official identifiers.

Text is folded to lowercase ASCII and split into alphanumeric terms;
stopwords and single characters are dropped.  Id, official id and title terms
weigh :data:`TITLE_WEIGHT` per occurrence; body and summary terms weigh one.

Queries are whitespace-separated words plus optional filters:

* ``body:<name>`` -- governing body, compared ignoring case and punctuation
  (``body:town-council`` matches ``"Town Council"``);
* ``kind:<kind>`` -- one of :data:`RECORD_KINDS`;
* ``status:open`` / ``status:historical`` -- matter dossier status;
* ``from:YYYY-MM-DD`` / ``to:YYYY-MM-DD`` -- inclusive date range (undated
  records are excluded once either bound is set).

A record whose official id or matter id equals a query word (ignoring case and
punctuation) is returned with the ``official_id`` badge.  Otherwise every word
must match the record's text and the result carries the ``inferred_match``
badge.  Only the Python standard library is used.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "BADGE_INFERRED_MATCH",
    "BADGE_OFFICIAL_ID",
    "INDEX_VERSION",
    "MATTER_STATUSES",
    "RECORD_KINDS",
    "TITLE_WEIGHT",
    "build_civic_search_index",
    "query_civic_index",
]

INDEX_VERSION = 1
TITLE_WEIGHT = 3
RECORD_KINDS = ("meeting", "matter", "ordinance", "vote")
MATTER_STATUSES = ("open", "historical")
BADGE_OFFICIAL_ID = "official_id"
BADGE_INFERRED_MATCH = "inferred_match"
MIN_TERM_LENGTH = 2

_TOKEN = re.compile(r"[a-z0-9]+")
_SPACE = re.compile(r"\s+")
_FILTERS = ("body", "kind", "status", "from", "to")
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
        "is", "it", "its", "of", "on", "or", "that", "the", "this", "to",
        "was", "were", "with",
    }
)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _terms(text: str) -> list[str]:
    return [
        token
        for token in _TOKEN.findall(_fold(text).replace("'", ""))
        if len(token) >= MIN_TERM_LENGTH and token not in _STOPWORDS
    ]


def _key(text: str) -> str:
    """Compare identifiers and names ignoring case, accents and punctuation."""
    return "".join(_TOKEN.findall(_fold(text)))


def _required_text(raw: Mapping[str, Any], field: str, label: str) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}.{field} must be a non-empty string")
    return _SPACE.sub(" ", value).strip()


def _optional_text(raw: Mapping[str, Any], field: str, label: str) -> str | None:
    value = raw.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label}.{field} must be a string")
    return _SPACE.sub(" ", value).strip() or None


def _iso_date(value: str, label: str) -> str:
    try:
        return datetime.date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be an ISO date (YYYY-MM-DD)") from None


def _status(raw: Mapping[str, Any], kind: str, label: str) -> str | None:
    status = raw.get("status")
    if kind == "matter":
        if status not in MATTER_STATUSES:
            raise ValueError(f"{label}.status must be one of {', '.join(MATTER_STATUSES)}")
        return status
    if status is not None:
        raise ValueError(f"{label}.status is only allowed on matter records")
    return None


def _normalize(raw: Any, label: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise TypeError(f"{label} must be a mapping")
    kind = raw.get("kind")
    if kind not in RECORD_KINDS:
        raise ValueError(f"{label}.kind must be one of {', '.join(RECORD_KINDS)}")
    record_id = _required_text(raw, "id", label)
    jurisdiction = _required_text(raw, "jurisdiction", label)
    date = _optional_text(raw, "date", label)
    return {
        "ref": f"{kind}:{_key(jurisdiction)}:{record_id}",
        "kind": kind,
        "id": record_id,
        "jurisdiction": jurisdiction,
        "body": _optional_text(raw, "body", label),
        "title": _required_text(raw, "title", label),
        "date": None if date is None else _iso_date(date, f"{label}.date"),
        "status": _status(raw, kind, label),
        "official_id": _optional_text(raw, "official_id", label),
        "matter_id": _optional_text(raw, "matter_id", label),
        "url": _optional_text(raw, "url", label),
        "_summary": _optional_text(raw, "summary", label) or "",
    }


def build_civic_search_index(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build a static, JSON-compatible search index over civic records.

    Returns a mapping with:

    * ``version`` -- :data:`INDEX_VERSION`;
    * ``documents`` -- normalized records ordered by kind (in
      :data:`RECORD_KINDS` order), jurisdiction key, then id.  Each carries
      ``ref`` (``"<kind>:<jurisdiction key>:<id>"``), ``kind``, ``id``,
      ``jurisdiction``, ``body``, ``title``, ``date``, ``status``,
      ``official_id``, ``matter_id`` and ``url``;
    * ``postings`` -- term to ``[document_position, weight]`` pairs, terms
      sorted and pairs ordered by position;
    * ``official_ids`` -- identifier key to sorted document positions, built
      from ``official_id`` and ``matter_id``.

    Raises :class:`TypeError` or :class:`ValueError` on malformed input or
    duplicate ``(kind, jurisdiction, id)`` records.
    """
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError("records must be an iterable of mappings")

    staged: dict[tuple[int, str, str], dict[str, Any]] = {}
    for position, raw in enumerate(records):
        label = f"records[{position}]"
        record = _normalize(raw, label)
        key = (RECORD_KINDS.index(record["kind"]), _key(record["jurisdiction"]), record["id"])
        if key in staged:
            raise ValueError(f"{label} duplicates {record['ref']}")
        staged[key] = record

    documents: list[dict[str, Any]] = []
    postings: dict[str, list[list[int]]] = {}
    official_ids: dict[str, list[int]] = {}
    for number, key in enumerate(sorted(staged)):
        document = staged[key]
        summary = document.pop("_summary")
        counts: dict[str, int] = {}
        heading = " ".join(
            filter(None, (document["id"], document["official_id"], document["title"]))
        )
        for term in _terms(heading):
            counts[term] = counts.get(term, 0) + TITLE_WEIGHT
        for term in _terms(f"{document['body'] or ''} {summary}"):
            counts[term] = counts.get(term, 0) + 1
        for term, weight in counts.items():
            postings.setdefault(term, []).append([number, weight])
        for identifier in (document["official_id"], document["matter_id"]):
            identifier_key = _key(identifier or "")
            if identifier_key and number not in official_ids.get(identifier_key, []):
                official_ids.setdefault(identifier_key, []).append(number)
        documents.append(document)

    return {
        "version": INDEX_VERSION,
        "documents": documents,
        "postings": {term: postings[term] for term in sorted(postings)},
        "official_ids": {key: official_ids[key] for key in sorted(official_ids)},
    }


def _check_index(index: Any) -> None:
    if (
        not isinstance(index, Mapping)
        or index.get("version") != INDEX_VERSION
        or not isinstance(index.get("documents"), list)
        or not isinstance(index.get("postings"), Mapping)
        or not isinstance(index.get("official_ids"), Mapping)
    ):
        raise TypeError(f"index must be a version {INDEX_VERSION} civic search index")


def _parse_query(query: str) -> tuple[list[str], dict[str, str]]:
    """Split a query into free-text words and ``name:value`` filters."""
    words: list[str] = []
    filters: dict[str, str] = {}
    for token in query.split():
        name, sep, value = token.partition(":")
        name = name.lower()
        if not sep or name not in _FILTERS:
            words.append(token)
            continue
        if not value:
            raise ValueError(f"filter {name}: needs a value")
        if name in filters:
            raise ValueError(f"filter {name}: given more than once")
        if name == "kind" and value not in RECORD_KINDS:
            raise ValueError(f"kind: must be one of {', '.join(RECORD_KINDS)}")
        if name == "status" and value not in MATTER_STATUSES:
            raise ValueError(f"status: must be one of {', '.join(MATTER_STATUSES)}")
        if name in ("from", "to"):
            value = _iso_date(value, f"{name}:")
        filters[name] = value
    if filters.get("from", "") > filters.get("to", "9999-12-31"):
        raise ValueError("from: must not be after to:")
    return words, filters


def _passes(document: Mapping[str, Any], filters: Mapping[str, str], place: str | None) -> bool:
    if place is not None and _key(document["jurisdiction"]) != place:
        return False
    if "body" in filters and _key(document["body"] or "") != _key(filters["body"]):
        return False
    if "kind" in filters and document["kind"] != filters["kind"]:
        return False
    if "status" in filters and document["status"] != filters["status"]:
        return False
    if "from" in filters or "to" in filters:
        date = document["date"]
        if date is None:
            return False
        if date < filters.get("from", date) or date > filters.get("to", date):
            return False
    return True


def query_civic_index(
    index: Mapping[str, Any],
    query: str,
    *,
    jurisdiction: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Search an index from :func:`build_civic_search_index`.

    ``query`` holds free-text words and the filters described in the module
    docstring; ``jurisdiction`` restricts results to one jurisdiction
    (compared ignoring case and punctuation) and ``limit`` caps the number of
    results.  A query without free-text words returns no results.

    Each result is the indexed document plus ``badge`` (:data:`BADGE_OFFICIAL_ID`
    or :data:`BADGE_INFERRED_MATCH`) and ``score`` (summed text weights).
    Official-id hits come first, then higher scores, then newer dates
    (undated last), then index order.
    """
    _check_index(index)
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    place: str | None = None
    if jurisdiction is not None:
        if not isinstance(jurisdiction, str) or not _key(jurisdiction):
            raise ValueError("jurisdiction must be a non-empty string")
        place = _key(jurisdiction)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")

    words, filters = _parse_query(query)
    if not words:
        return []
    terms = list(dict.fromkeys(term for word in words for term in _terms(word)))

    official: set[int] = set()
    for word in words:
        official.update(index["official_ids"].get(_key(word), []))

    postings = index["postings"]
    scores: dict[int, int] = {}
    matched: set[int] | None = None if terms else set()
    for term in terms:
        found = {number: weight for number, weight in postings.get(term, [])}
        for number, weight in found.items():
            scores[number] = scores.get(number, 0) + weight
        matched = set(found) if matched is None else matched & set(found)

    documents = index["documents"]
    results = []
    for number in sorted(official | (matched or set())):
        document = documents[number]
        if not _passes(document, filters, place):
            continue
        badge = BADGE_OFFICIAL_ID if number in official else BADGE_INFERRED_MATCH
        results.append({**document, "badge": badge, "score": scores.get(number, 0)})

    # Stable sorts from index order: newest date first (undated last), then
    # highest score, then official-id hits ahead of inferred matches.
    results.sort(key=lambda r: (r["date"] is not None, r["date"] or ""), reverse=True)
    results.sort(key=lambda r: -r["score"])
    results.sort(key=lambda r: r["badge"] != BADGE_OFFICIAL_ID)
    return results[:limit]
