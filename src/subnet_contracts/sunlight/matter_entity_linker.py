"""Link recurring civic matters across agendas, minutes, and attachments.

The same matter (a resolution, ordinance, or docket) shows up in many public
records, rarely written the same way twice: ``Res. No. 2024-015`` on the
agenda, ``Resolution 2024-15`` in the minutes, and an attachment titled only
``Exhibit A - Water Rate Study.pdf``. Each input record is::

    {"record_id": str, "source": "agenda" | "minutes" | "attachment",
     "title": str, "matter_id": str | None (optional)}

:func:`link_matters` groups records into matters in two passes:

1. **Official ID.** A record carrying a docket/resolution ID, either in
   ``matter_id`` or written in its title, joins the matter keyed by the
   normalized ID (``Res. No. 2024-015`` becomes ``RES-2024-15``). These links
   are tagged ``official_id``.
2. **Inferred match.** A record with no ID is compared by normalized title
   (lowercased, IDs, numbering, procedural phrases and filler words removed)
   using token Jaccard similarity. It joins the best-scoring matter at or
   above ``min_similarity``; ID-less records that only resemble each other
   form an ``inferred:`` matter. These links are tagged ``inferred_match``
   and carry their score.

A record whose best score is shared by more than one matter is reported as
``ambiguous`` rather than guessed; a record with nothing to match on is
``unlinked``. Two distinct official IDs are never merged, even when their
titles are identical (annual budget resolutions recur under new numbers).
All output is JSON-compatible and sorted, so the same input always produces
identical results. Only the standard library is used.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "LINK_BASES",
    "SOURCES",
    "link_matters",
    "normalize_matter_id",
    "normalize_title",
    "title_similarity",
]

LINK_BASES = ("official_id", "inferred_match")
SOURCES = ("agenda", "minutes", "attachment")
DEFAULT_MIN_SIMILARITY = 0.8

_PREFIXES = {
    "resolution": "RES",
    "res": "RES",
    "ordinance": "ORD",
    "ord": "ORD",
    "docket": "DKT",
    "dkt": "DKT",
    "bill": "BILL",
    "file": "FILE",
}
_ID_IN_TEXT = re.compile(
    r"\b(?P<prefix>resolution|res|ordinance|ord|docket|dkt|bill|file)\b\.?\s*"
    r"(?:(?:no|number)\b\.?\s*|#\s*)?"
    r"(?P<number>(?:[a-z]+\s*[-/]\s*)?[a-z]*\d[a-z0-9]*(?:\s*[-/.]\s*[a-z0-9]+)*)",
    re.IGNORECASE,
)
_BARE_ID = re.compile(r"(?:[a-z]+[-/])?[a-z]*\d[a-z0-9]*(?:[-/.][a-z0-9]+)*", re.IGNORECASE)
_SEGMENT_SPLIT = re.compile(r"\s*[-/.]\s*")
_ITEM_NUMBER = re.compile(r"^\s*(?:item\s+)?\d+(?:\.[a-z0-9]+)*[.)]?\s+", re.IGNORECASE)
_FILE_EXTENSION = re.compile(r"\.(?:pdf|docx?|xlsx?|txt|html?)\s*$", re.IGNORECASE)
_NON_WORD = re.compile(r"[^a-z0-9]+")
_PROCEDURAL_LEADS = (
    ("discussion", "and", "possible", "action", "on"),
    ("first", "reading", "of"),
    ("second", "reading", "of"),
    ("public", "hearing", "on"),
    ("consideration", "of"),
    ("approval", "of"),
    ("adoption", "of"),
    ("discussion", "of"),
    ("presentation", "of"),
    ("action", "on"),
)
_FILLER_WORDS = frozenset({
    "a", "an", "and", "the", "of", "to", "for", "on", "in", "re",
    "exhibit", "attachment", "staff", "report", "memo",
})


def normalize_matter_id(value: str) -> str | None:
    """Return the canonical form of a docket/resolution ID, or ``None``.

    Prefixes are mapped to a short code, separators to ``-``, and leading
    zeros are dropped from numeric segments, so ``Res. No. 2024-015`` and
    ``RESOLUTION 2024/15`` both become ``RES-2024-15``. A bare number such
    as ``24-0153`` keeps no prefix. Text without a recognizable ID gives
    ``None``.
    """
    if not isinstance(value, str):
        raise TypeError("matter id must be a string")
    text = value.strip()
    match = _ID_IN_TEXT.search(text)
    if match is not None:
        prefix = _PREFIXES[match.group("prefix").lower()]
        number = match.group("number")
    elif _BARE_ID.fullmatch(text):
        prefix, number = None, text
    else:
        return None
    segments = [
        str(int(segment)) if segment.isdigit() else segment.upper()
        for segment in _SEGMENT_SPLIT.split(number)
    ]
    return "-".join(([prefix] if prefix else []) + segments)


def normalize_title(title: str) -> str:
    """Return ``title`` reduced to the words that identify its matter.

    Removes embedded IDs, file extensions, agenda item numbering, leading
    procedural phrases (``Consideration of``, ``Public hearing on``, ...),
    punctuation, and filler words, then lowercases and collapses spaces.
    """
    if not isinstance(title, str):
        raise TypeError("title must be a string")
    text = _FILE_EXTENSION.sub("", title)
    text = _ITEM_NUMBER.sub("", text)
    text = _ID_IN_TEXT.sub(" ", text)
    words = _NON_WORD.sub(" ", text.lower()).split()
    stripped = True
    while stripped:
        stripped = False
        for lead in _PROCEDURAL_LEADS:
            if tuple(words[: len(lead)]) == lead:
                words = words[len(lead):]
                stripped = True
    return " ".join(word for word in words if word not in _FILLER_WORDS)


def title_similarity(left: str, right: str) -> float:
    """Return the token Jaccard similarity of two normalized titles.

    Empty titles carry no evidence and always score ``0.0``.
    """
    a, b = set(left.split()), set(right.split())
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a | b), 4)


def _record(entry: Any, label: str) -> dict:
    """Validate one record and return its normalized form."""
    if not isinstance(entry, Mapping):
        raise ValueError(f"{label}: must be an object")
    record_id = entry.get("record_id")
    if not isinstance(record_id, str) or not record_id.strip():
        raise ValueError(f"{label}.record_id: must be a non-empty string")
    source = entry.get("source")
    if source not in SOURCES:
        raise ValueError(f"{label}.source: must be one of {', '.join(SOURCES)}")
    title = entry.get("title", "")
    if not isinstance(title, str):
        raise ValueError(f"{label}.title: must be a string")
    raw_id = entry.get("matter_id")
    if raw_id is not None and not isinstance(raw_id, str):
        raise ValueError(f"{label}.matter_id: must be a string or null")

    official_id = id_origin = None
    if raw_id is not None and raw_id.strip():
        official_id = normalize_matter_id(raw_id)
        if official_id is None:
            raise ValueError(f"{label}.matter_id: not a recognizable docket or resolution id")
        id_origin = "matter_id"
    else:
        match = _ID_IN_TEXT.search(title)
        if match is not None:
            official_id = normalize_matter_id(match.group(0))
            id_origin = "title"
    return {
        "record_id": record_id.strip(),
        "source": source,
        "title": title,
        "normalized_title": normalize_title(title),
        "official_id": official_id,
        "id_origin": id_origin,
    }


def _best_matches(normalized: str, matters: dict[str, dict], threshold: float):
    """Return the best score and the matter keys that reach it."""
    best, keys = 0.0, []
    for key, matter in matters.items():
        score = max(title_similarity(normalized, t) for t in matter["titles"])
        if score < threshold or score < best:
            continue
        if score > best:
            best, keys = score, []
        keys.append(key)
    return best, sorted(keys)


def link_matters(records: Any, *, min_similarity: float = DEFAULT_MIN_SIMILARITY) -> dict:
    """Group public records into matters and tag how each record was linked.

    Returns ``{"matters", "links", "ambiguous", "unlinked", "counts"}``.
    Every entry in ``links`` has a ``basis`` from :data:`LINK_BASES`;
    ``official_id`` links name the ID they matched on, ``inferred_match``
    links name the normalized title and the similarity score. Inputs are
    never mutated.
    """
    if isinstance(records, (str, bytes)) or not isinstance(records, Sequence):
        raise TypeError("records: must be a sequence of records")
    if isinstance(min_similarity, bool) or not isinstance(min_similarity, (int, float)):
        raise TypeError("min_similarity: must be a number")
    if not 0 < min_similarity <= 1:
        raise ValueError("min_similarity: must be in (0, 1]")

    parsed: list[dict] = []
    seen_ids: set[str] = set()
    for position, entry in enumerate(records):
        record = _record(entry, f"records[{position}]")
        if record["record_id"] in seen_ids:
            raise ValueError(f"records[{position}].record_id: duplicate {record['record_id']!r}")
        seen_ids.add(record["record_id"])
        parsed.append(record)
    # Inferred matters depend on which records are seen first; fix that order.
    parsed.sort(key=lambda record: record["record_id"])

    matters: dict[str, dict] = {}
    links: list[dict] = []
    for record in parsed:
        if record["official_id"] is None:
            continue
        key = record["official_id"]
        matter = matters.setdefault(key, {"official_id": key, "titles": [], "records": []})
        matter["records"].append(record["record_id"])
        if record["normalized_title"]:
            matter["titles"].append(record["normalized_title"])
        links.append({
            "record_id": record["record_id"],
            "source": record["source"],
            "matter": key,
            "basis": "official_id",
            "matched_on": key,
            "id_origin": record["id_origin"],
            "score": None,
        })

    ambiguous: list[dict] = []
    unlinked: list[dict] = []
    for record in parsed:
        if record["official_id"] is not None:
            continue
        normalized = record["normalized_title"]
        if not normalized:
            unlinked.append({"record_id": record["record_id"], "reason": "no official id or title"})
            continue
        candidates = {key: m for key, m in matters.items() if m["titles"]}
        score, keys = _best_matches(normalized, candidates, min_similarity)
        if len(keys) > 1:
            ambiguous.append({"record_id": record["record_id"], "candidates": keys, "score": score})
            continue
        if keys:
            key = keys[0]
        else:
            key, score = f"inferred:{normalized}", 1.0
            matters[key] = {"official_id": None, "titles": [], "records": []}
        matters[key]["records"].append(record["record_id"])
        matters[key]["titles"].append(normalized)
        links.append({
            "record_id": record["record_id"],
            "source": record["source"],
            "matter": key,
            "basis": "inferred_match",
            "matched_on": normalized,
            "id_origin": None,
            "score": score,
        })

    # An inferred matter with a single record linked nothing to anything.
    for key in [k for k, m in matters.items() if m["official_id"] is None and len(m["records"]) == 1]:
        record_id = matters.pop(key)["records"][0]
        links = [link for link in links if link["record_id"] != record_id]
        unlinked.append({"record_id": record_id, "reason": "no matching matter"})

    by_record = {record["record_id"]: record for record in parsed}
    matter_list = [
        {
            "matter": key,
            "official_id": matter["official_id"],
            "titles": sorted(set(matter["titles"])),
            "record_ids": sorted(matter["records"]),
            "sources": sorted({by_record[r]["source"] for r in matter["records"]}),
        }
        for key, matter in sorted(matters.items())
    ]
    links.sort(key=lambda link: link["record_id"])
    ambiguous.sort(key=lambda item: item["record_id"])
    unlinked.sort(key=lambda item: item["record_id"])
    counts = {basis: sum(1 for link in links if link["basis"] == basis) for basis in LINK_BASES}
    counts.update(matters=len(matter_list), ambiguous=len(ambiguous), unlinked=len(unlinked))
    return {
        "matters": matter_list,
        "links": links,
        "ambiguous": ambiguous,
        "unlinked": unlinked,
        "counts": counts,
    }
