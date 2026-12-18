"""Agency index: deterministic lookup tables over Federal Register documents.

Federal Register API documents (``document_number``, ``title``, ``type``,
``agencies``, ``cfr_references``, ``docket_ids``, ``publication_date``,
``comments_close_on``) for final rules, proposed rules and notices are
normalised and indexed by agency slug, CFR title, CFR title/part, docket ID,
document type and comment deadline status.

Comment status is evaluated against an explicit ``as_of`` calendar date: a
document is ``open`` through its ``comments_close_on`` date, ``closed`` after
it, and ``no_deadline`` when no close date is published. The index is
JSON-compatible, independent of input order, and records only what the
public documents state.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

__all__ = ["build_agency_index", "query_agency_rules"]

DOCUMENT_TYPES = {
    "rule": "rule",
    "proposed rule": "proposed_rule",
    "notice": "notice",
}
COMMENT_STATUSES = ("open", "closed", "no_deadline")

_SLUG_SEPARATORS = re.compile(r"[^a-z0-9]+")


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _slug(value: Any, label: str) -> str:
    slug = _SLUG_SEPARATORS.sub("-", _text(value, label).lower()).strip("-")
    if not slug:
        raise ValueError(f"{label}: must contain letters or digits")
    return slug


def _positive_int(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label}: must be a positive integer")
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label}: must be a positive integer")
    return value


def _parse_date(value: Any, label: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _list(value: Any, label: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list")
    return list(value)


def _agency_slugs(value: Any, label: str) -> list[str]:
    slugs = set()
    for position, agency in enumerate(_list(value, label)):
        item_label = f"{label}[{position}]"
        if isinstance(agency, Mapping):
            raw = agency.get("slug") or agency.get("name") or agency.get("raw_name")
            slugs.add(_slug(raw, item_label))
        else:
            slugs.add(_slug(agency, item_label))
    return sorted(slugs)


def _cfr_references(value: Any, label: str) -> list[dict[str, int | None]]:
    references = set()
    for position, reference in enumerate(_list(value, label)):
        item_label = f"{label}[{position}]"
        if not isinstance(reference, Mapping):
            raise ValueError(f"{item_label}: must be an object")
        title = _positive_int(reference.get("title"), f"{item_label}.title")
        part = reference.get("part")
        references.add((title, None if part is None else _positive_int(part, f"{item_label}.part")))
    ordered = sorted(references, key=lambda ref: (ref[0], -1 if ref[1] is None else ref[1]))
    return [{"title": title, "part": part} for title, part in ordered]


def _docket_id(value: Any, label: str) -> str:
    return _text(value, label).upper()


def _comment_status(close_on: date | None, as_of: date) -> str:
    if close_on is None:
        return "no_deadline"
    return "open" if as_of <= close_on else "closed"


def _normalize(document: Any, position: int, as_of: date) -> dict[str, Any]:
    label = f"documents[{position}]"
    if not isinstance(document, Mapping):
        raise ValueError(f"{label}: must be an object")
    raw_type = _text(document.get("type"), f"{label}.type")
    document_type = DOCUMENT_TYPES.get(raw_type.lower())
    if document_type is None:
        raise ValueError(f"{label}.type: unsupported document type {raw_type!r}")
    publication = document.get("publication_date")
    close = document.get("comments_close_on")
    close_on = None if close is None else _parse_date(close, f"{label}.comments_close_on")
    dockets = _list(document.get("docket_ids"), f"{label}.docket_ids")
    return {
        "document_number": _text(document.get("document_number"), f"{label}.document_number"),
        "title": _text(document.get("title"), f"{label}.title"),
        "document_type": document_type,
        "agency_slugs": _agency_slugs(document.get("agencies"), f"{label}.agencies"),
        "cfr_references": _cfr_references(
            document.get("cfr_references"), f"{label}.cfr_references"
        ),
        "docket_ids": sorted(
            {
                _docket_id(docket, f"{label}.docket_ids[{index}]")
                for index, docket in enumerate(dockets)
            }
        ),
        "publication_date": None
        if publication is None
        else _parse_date(publication, f"{label}.publication_date").isoformat(),
        "comments_close_on": None if close_on is None else close_on.isoformat(),
        "comment_status": _comment_status(close_on, as_of),
    }


def _cfr_part_key(title: int, part: int) -> str:
    return f"{title} CFR {part}"


def _sort_key(record: Mapping[str, Any]) -> tuple[str, str]:
    return (record["publication_date"] or "", record["document_number"])


def build_agency_index(documents: Iterable[Mapping[str, Any]], *, as_of: date | str) -> dict[str, Any]:
    """Normalise Federal Register documents and build lookup tables.

    Every lookup table maps a key to document numbers ordered by publication
    date, then document number. A document number repeated with identical
    content is indexed once; repeated with different content it is an error.
    """
    if isinstance(documents, (str, Mapping)) or not isinstance(documents, Iterable):
        raise ValueError("documents: must be a list of objects")
    reference = _parse_date(as_of, "as_of")
    records: dict[str, dict[str, Any]] = {}
    for position, document in enumerate(documents):
        record = _normalize(document, position, reference)
        existing = records.get(record["document_number"])
        if existing is not None and existing != record:
            raise ValueError(
                f"documents[{position}]: conflicting duplicate of {record['document_number']}"
            )
        records[record["document_number"]] = record

    tables: dict[str, dict[str, set[str]]] = {
        "by_agency": {},
        "by_cfr_title": {},
        "by_cfr_part": {},
        "by_docket": {},
        "by_document_type": {},
        "by_comment_status": {status: set() for status in COMMENT_STATUSES},
    }
    for number, record in records.items():
        keys = {
            "by_agency": record["agency_slugs"],
            "by_cfr_title": [str(ref["title"]) for ref in record["cfr_references"]],
            "by_cfr_part": [
                _cfr_part_key(ref["title"], ref["part"])
                for ref in record["cfr_references"]
                if ref["part"] is not None
            ],
            "by_docket": record["docket_ids"],
            "by_document_type": [record["document_type"]],
            "by_comment_status": [record["comment_status"]],
        }
        for table, table_keys in keys.items():
            for key in table_keys:
                tables[table].setdefault(key, set()).add(number)

    ordered = sorted(records.values(), key=_sort_key)
    rank = {record["document_number"]: position for position, record in enumerate(ordered)}
    index: dict[str, Any] = {
        "as_of": reference.isoformat(),
        "document_count": len(ordered),
        "documents": {record["document_number"]: record for record in ordered},
    }
    for table, entries in tables.items():
        index[table] = {
            key: sorted(numbers, key=rank.__getitem__) for key, numbers in sorted(entries.items())
        }
    return index


def query_agency_rules(
    index: Mapping[str, Any],
    *,
    agency: str | None = None,
    cfr_title: int | str | None = None,
    cfr_part: int | str | None = None,
    docket_id: str | None = None,
    document_type: str | None = None,
    comment_status: str | None = None,
) -> list[dict[str, Any]]:
    """Return indexed documents matching every given filter.

    Results are ordered by publication date, then document number. With no
    filters every indexed document is returned. ``cfr_part`` requires
    ``cfr_title``; ``document_type`` accepts ``rule``, ``proposed_rule`` or
    ``notice``; ``comment_status`` accepts ``open``, ``closed`` or
    ``no_deadline``.
    """
    lookups: list[tuple[str, str]] = []
    if agency is not None:
        lookups.append(("by_agency", _slug(agency, "agency")))
    if cfr_part is not None:
        if cfr_title is None:
            raise ValueError("cfr_part: requires cfr_title")
        title = _positive_int(cfr_title, "cfr_title")
        lookups.append(("by_cfr_part", _cfr_part_key(title, _positive_int(cfr_part, "cfr_part"))))
    elif cfr_title is not None:
        lookups.append(("by_cfr_title", str(_positive_int(cfr_title, "cfr_title"))))
    if docket_id is not None:
        lookups.append(("by_docket", _docket_id(docket_id, "docket_id")))
    if document_type is not None:
        if document_type not in DOCUMENT_TYPES.values():
            raise ValueError(f"document_type: unsupported value {document_type!r}")
        lookups.append(("by_document_type", document_type))
    if comment_status is not None:
        if comment_status not in COMMENT_STATUSES:
            raise ValueError(f"comment_status: unsupported value {comment_status!r}")
        lookups.append(("by_comment_status", comment_status))

    matches: set[str] | None = None
    for table, key in lookups:
        numbers = set(index[table].get(key, ()))
        matches = numbers if matches is None else matches & numbers
    documents = index["documents"]
    return [
        copy.deepcopy(record)
        for number, record in documents.items()
        if matches is None or number in matches
    ]
