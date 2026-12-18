"""Deterministic static citizen search index (Sunlight).

:func:`build_search_index` turns public agenda items, resolutions and federal
rules into a JSON-compatible inverted index that can be published as a static
file next to a civic site.  :func:`index_to_json` serializes it canonically
(sorted keys, no insignificant whitespace), so the same documents always yield
byte-identical output.  :func:`search_index` evaluates a query against an
index, including one read back with :func:`json.loads`.

A document is a mapping with these fields::

    {
        "kind": "agenda_item" | "resolution" | "federal_rule",  # required
        "id": "7.1" | "R-2026-14" | "2026-01234",                # required string
        "title": "Stormwater drainage easement",                 # required
        "body": "Staff report ...",                              # optional
        "date": "2026-03-10",                                    # optional
        "url": "https://records.example.gov/...",                # optional
    }

Only these fields are read; anything else is ignored.  Text is folded to
lowercase ASCII and split into alphanumeric terms; stopwords and single
characters are dropped.  Id and title terms weigh :data:`TITLE_WEIGHT` per
occurrence and body terms weigh one, so a federal rule can be found by its
document number.

Queries are whitespace-separated terms that must all match.  ``-term``
excludes documents containing the term and ``term*`` matches any indexed term
with that prefix.  Results are ranked by score, then newest date, then index
order.  Only the Python standard library is used.
"""

from __future__ import annotations

import datetime
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "DOCUMENT_KINDS",
    "INDEX_VERSION",
    "TITLE_WEIGHT",
    "build_search_index",
    "index_to_json",
    "search_index",
]

INDEX_VERSION = 1
TITLE_WEIGHT = 3
DOCUMENT_KINDS = ("agenda_item", "resolution", "federal_rule")
MIN_TERM_LENGTH = 2

_TOKEN = re.compile(r"[a-z0-9]+")
_SPACE = re.compile(r"\s+")
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
        "is", "it", "its", "of", "on", "or", "that", "the", "this", "to",
        "was", "were", "with",
    }
)


def _terms(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return [
        token
        for token in _TOKEN.findall(folded.lower().replace("'", ""))
        if len(token) >= MIN_TERM_LENGTH and token not in _STOPWORDS
    ]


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


def _date(raw: Mapping[str, Any], label: str) -> str | None:
    value = _optional_text(raw, "date", label)
    if value is None:
        return None
    try:
        return datetime.date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{label}.date must be an ISO date (YYYY-MM-DD)") from None


def build_search_index(documents: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build a static inverted index over public civic documents.

    Returns a mapping with:

    * ``version`` -- :data:`INDEX_VERSION`;
    * ``documents`` -- normalized documents ordered by kind (in
      :data:`DOCUMENT_KINDS` order) then id, each with ``ref``
      (``"<kind>:<id>"``), ``kind``, ``id``, ``title``, ``date`` and ``url``;
    * ``postings`` -- term to ``[document_position, weight]`` pairs, terms
      sorted and pairs ordered by position in ``documents``.

    Raises :class:`TypeError` or :class:`ValueError` on malformed input or
    duplicate ``(kind, id)`` pairs.
    """
    if isinstance(documents, (str, bytes, Mapping)):
        raise TypeError("documents must be an iterable of mappings")

    staged: dict[tuple[int, str], dict[str, Any]] = {}
    for position, raw in enumerate(documents):
        label = f"documents[{position}]"
        if not isinstance(raw, Mapping):
            raise TypeError(f"{label} must be a mapping")
        kind = raw.get("kind")
        if kind not in DOCUMENT_KINDS:
            raise ValueError(f"{label}.kind must be one of {', '.join(DOCUMENT_KINDS)}")
        doc_id = _required_text(raw, "id", label)
        key = (DOCUMENT_KINDS.index(kind), doc_id)
        if key in staged:
            raise ValueError(f"{label} duplicates {kind}:{doc_id}")
        staged[key] = {
            "ref": f"{kind}:{doc_id}",
            "kind": kind,
            "id": doc_id,
            "title": _required_text(raw, "title", label),
            "date": _date(raw, label),
            "url": _optional_text(raw, "url", label),
            "_body": _optional_text(raw, "body", label) or "",
        }

    normalized: list[dict[str, Any]] = []
    weights: dict[str, list[list[int]]] = {}
    for number, key in enumerate(sorted(staged)):
        document = staged[key]
        body = document.pop("_body")
        counts: dict[str, int] = {}
        for term in _terms(f"{document['id']} {document['title']}"):
            counts[term] = counts.get(term, 0) + TITLE_WEIGHT
        for term in _terms(body):
            counts[term] = counts.get(term, 0) + 1
        for term, weight in counts.items():
            weights.setdefault(term, []).append([number, weight])
        normalized.append(document)

    return {
        "version": INDEX_VERSION,
        "documents": normalized,
        "postings": {term: weights[term] for term in sorted(weights)},
    }


def index_to_json(index: Mapping[str, Any]) -> str:
    """Serialize an index canonically for publishing as a static file."""
    return json.dumps(index, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _check_index(index: Any) -> None:
    if (
        not isinstance(index, Mapping)
        or index.get("version") != INDEX_VERSION
        or not isinstance(index.get("documents"), list)
        or not isinstance(index.get("postings"), Mapping)
    ):
        raise TypeError(f"index must be a version {INDEX_VERSION} search index")


def _matches(postings: Mapping[str, Any], word: str) -> dict[int, int]:
    """Return document position to weight for a query word (``term*`` = prefix)."""
    if word.endswith("*"):
        prefix = word.rstrip("*")
        terms = [term for term in postings if term.startswith(prefix)]
    else:
        terms = [word] if word in postings else []
    found: dict[int, int] = {}
    for term in terms:
        for number, weight in postings[term]:
            found[number] = found.get(number, 0) + weight
    return found


def search_index(
    index: Mapping[str, Any],
    query: str,
    *,
    kinds: Iterable[str] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Evaluate ``query`` against an index from :func:`build_search_index`.

    Every positive term must match.  ``-term`` excludes documents containing
    it and ``term*`` matches indexed terms by prefix.  Punctuated tokens such
    as ``2026-01234`` are split into terms that must all match.  A query with
    no positive terms returns no results.  ``kinds`` restricts results to the
    given document kinds and ``limit`` caps the number of results.

    Results carry ``ref``, ``kind``, ``id``, ``title``, ``date``, ``url`` and
    ``score`` and are ordered by score (highest first), then date (newest
    first, undated last), then index order (kind, then id).
    """
    _check_index(index)
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    allowed: set[str] | None = None
    if kinds is not None:
        if isinstance(kinds, str):
            raise TypeError("kinds must be an iterable of document kinds")
        allowed = set(kinds)
        unknown = sorted(allowed.difference(DOCUMENT_KINDS))
        if unknown:
            raise ValueError(f"unknown document kinds: {', '.join(unknown)}")
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
    ):
        raise ValueError("limit must be a non-negative integer")

    required: list[str] = []
    excluded: list[str] = []
    for token in query.split():
        target = required
        if token.startswith("-"):
            target, token = excluded, token[1:]
        prefix = token.endswith("*")
        terms = _terms(token)
        if prefix and terms:
            terms[-1] += "*"
        target.extend(terms)
    if not required:
        return []

    postings = index["postings"]
    scores: dict[int, int] | None = None
    for word in dict.fromkeys(required):
        found = _matches(postings, word)
        if scores is None:
            scores = found
        else:
            scores = {n: scores[n] + w for n, w in found.items() if n in scores}
    for word in excluded:
        for number in _matches(postings, word):
            scores.pop(number, None)

    documents = index["documents"]
    results = [
        {**documents[number], "score": scores[number]}
        for number in sorted(scores)
        if allowed is None or documents[number]["kind"] in allowed
    ]
    # Stable sorts from index order: newest date first (undated last), then
    # highest score first.
    results.sort(
        key=lambda result: (result["date"] is not None, result["date"] or ""),
        reverse=True,
    )
    results.sort(key=lambda result: -result["score"])
    return results if limit is None else results[:limit]
