"""Check upstream civic portal payloads against an expected source contract.

A record that vanishes from a fetched agenda, docket or minutes listing is
only evidence of a deletion when the fetch itself is trustworthy. A portal
outage or a redesign that renames fields can make every record look deleted.
:func:`check_source_contract` therefore classifies each fetch before any
removal is reported:

- ``"outage"``: the upstream did not serve usable content (non-2xx status,
  empty or undecodable body, a body that is not the expected format, or a
  configured maintenance marker in the body);
- ``"drift"``: content was served but no longer matches the contract
  (records location missing, required fields or attributes missing, an
  empty listing, or more records gone than the contract tolerates);
- ``"ok"``: the payload matches the contract.

The guard fails closed: removed record ids are reported as ``removed_ids``
(and ``deletions_confirmed`` is true) only when the status is ``"ok"``.
Otherwise previously seen ids that could not be confirmed present are listed
as ``unverified_ids`` and no deletion is asserted.

A payload is a mapping ``{"status": int, "body": str | bytes}``. A contract
is a mapping::

    {"source": str, "format": "json" | "html", "id_field": str,
     "required_fields": [str, ...],          # optional, default none
     "records_path": [str, ...],             # json only, default top level
     "record_tag": str,                      # html only, default "tr"
     "container_id": str,                    # html only, optional
     "outage_markers": [str, ...],           # optional, case-insensitive
     "min_records": int,                     # optional, default 1
     "max_removed_fraction": float}          # optional, default 0.5

For JSON sources ``id_field`` and ``required_fields`` name keys of each
record object. For HTML sources they name attributes of each ``record_tag``
element carrying ``id_field``; only elements inside the element whose
``id`` is ``container_id`` count when it is given. Only the recorded payload
structure is measured. Output is JSON-compatible with sorted lists, so the
same input always yields the same result. Only the standard library is used.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from html.parser import HTMLParser
from typing import Any

__all__ = ["FORMATS", "STATUSES", "check_source_contract"]

FORMATS = ("json", "html")
STATUSES = ("ok", "drift", "outage")

_DEFAULT_MIN_RECORDS = 1
_DEFAULT_MAX_REMOVED_FRACTION = 0.5


class _SourceIssue(Exception):
    """Raised while reading a payload; carries the status and a reason."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _RecordParser(HTMLParser):
    """Collect attributes of record elements, optionally inside a container."""

    def __init__(self, record_tag: str, id_attr: str, container_id: str | None) -> None:
        super().__init__(convert_charrefs=True)
        self.record_tag = record_tag
        self.id_attr = id_attr
        self.container_id = container_id
        self.container_found = False
        self.records: list[dict[str, str]] = []
        self._container_depth = 0
        self._open_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value if value is not None else "" for name, value in attrs}
        self._open_tags.append(tag)
        if self._container_depth:
            self._container_depth += 1
        elif self.container_id is not None and values.get("id") == self.container_id:
            self.container_found = True
            self._container_depth = 1
        inside = self.container_id is None or self._container_depth > 0
        if inside and tag == self.record_tag and self.id_attr in values:
            self.records.append(values)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        # Pop back to the matching open tag so unclosed children do not
        # leave the container depth out of step with the document.
        if tag not in self._open_tags:
            return
        while self._open_tags:
            popped = self._open_tags.pop()
            if self._container_depth:
                self._container_depth -= 1
            if popped == tag:
                break


def _string_list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise TypeError(f"contract.{label}: must be a list of strings")
    items = list(value)
    if not all(isinstance(item, str) and item for item in items):
        raise ValueError(f"contract.{label}: must contain non-empty strings")
    return items


def _validate_contract(contract: Any) -> dict:
    """Validate a contract and return it with defaults applied."""
    if not isinstance(contract, Mapping):
        raise TypeError("contract: must be a mapping")
    source = contract.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("contract.source: must be a non-empty string")
    fmt = contract.get("format")
    if fmt not in FORMATS:
        raise ValueError(f"contract.format: must be one of {FORMATS}")
    id_field = contract.get("id_field")
    if not isinstance(id_field, str) or not id_field:
        raise ValueError("contract.id_field: must be a non-empty string")
    min_records = contract.get("min_records", _DEFAULT_MIN_RECORDS)
    if isinstance(min_records, bool) or not isinstance(min_records, int) or min_records < 0:
        raise ValueError("contract.min_records: must be a non-negative integer")
    max_removed = contract.get("max_removed_fraction", _DEFAULT_MAX_REMOVED_FRACTION)
    if (
        isinstance(max_removed, bool)
        or not isinstance(max_removed, (int, float))
        or not 0 <= max_removed <= 1
    ):
        raise ValueError("contract.max_removed_fraction: must be a number from 0 to 1")
    record_tag = contract.get("record_tag", "tr")
    if not isinstance(record_tag, str) or not record_tag:
        raise ValueError("contract.record_tag: must be a non-empty string")
    container_id = contract.get("container_id")
    if container_id is not None and (not isinstance(container_id, str) or not container_id):
        raise ValueError("contract.container_id: must be a non-empty string")
    return {
        "source": source.strip(),
        "format": fmt,
        "id_field": id_field,
        "required_fields": _string_list(contract.get("required_fields"), "required_fields"),
        "records_path": _string_list(contract.get("records_path"), "records_path"),
        "record_tag": record_tag.lower(),
        "container_id": container_id,
        "outage_markers": [
            marker.lower()
            for marker in _string_list(contract.get("outage_markers"), "outage_markers")
        ],
        "min_records": min_records,
        "max_removed_fraction": max_removed,
    }


def _read_body(payload: Any, contract: dict) -> str:
    """Return the decoded body, raising an outage issue when unusable."""
    if not isinstance(payload, Mapping):
        raise TypeError("payload: must be a mapping")
    status = payload.get("status")
    if isinstance(status, bool) or not isinstance(status, int):
        raise ValueError("payload.status: must be an integer HTTP status")
    body = payload.get("body")
    if body is None:
        body = ""
    if isinstance(body, bytes):
        try:
            body = body.decode("utf-8")
        except UnicodeDecodeError:
            raise _SourceIssue("outage", "undecodable_body") from None
    if not isinstance(body, str):
        raise TypeError("payload.body: must be str, bytes or None")
    if not 200 <= status < 300:
        raise _SourceIssue("outage", f"http_status_{status}")
    if not body.strip():
        raise _SourceIssue("outage", "empty_body")
    lowered = body.lower()
    for marker in contract["outage_markers"]:
        if marker in lowered:
            raise _SourceIssue("outage", "outage_marker")
    return body


def _record_id(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _json_records(body: str, contract: dict) -> list[Mapping]:
    try:
        document = json.loads(body)
    except ValueError:
        raise _SourceIssue("outage", "not_json") from None
    node: Any = document
    for key in contract["records_path"]:
        if not isinstance(node, Mapping) or key not in node:
            raise _SourceIssue("drift", "records_path_missing")
        node = node[key]
    if isinstance(node, (str, bytes)) or not isinstance(node, Sequence):
        raise _SourceIssue("drift", "records_not_list")
    if not all(isinstance(record, Mapping) for record in node):
        raise _SourceIssue("drift", "record_not_object")
    return list(node)


def _html_records(body: str, contract: dict) -> list[Mapping]:
    parser = _RecordParser(contract["record_tag"], contract["id_field"], contract["container_id"])
    parser.feed(body)
    parser.close()
    if contract["container_id"] is not None and not parser.container_found:
        raise _SourceIssue("drift", "container_missing")
    return parser.records


def _extract_ids(records: list[Mapping], contract: dict) -> list[str]:
    """Return the record ids, raising a drift issue on a contract mismatch."""
    ids: set[str] = set()
    for record in records:
        if any(field not in record for field in contract["required_fields"]):
            raise _SourceIssue("drift", "required_field_missing")
        record_id = _record_id(record.get(contract["id_field"]))
        if record_id is None:
            raise _SourceIssue("drift", "record_id_invalid")
        ids.add(record_id)
    if len(ids) < contract["min_records"]:
        raise _SourceIssue("drift", "too_few_records")
    return sorted(ids)


def _previous_ids(previous_ids: Any) -> set[str]:
    if previous_ids is None:
        return set()
    if isinstance(previous_ids, (str, bytes)) or not isinstance(previous_ids, Iterable):
        raise TypeError("previous_ids: must be an iterable of record ids")
    ids: set[str] = set()
    for value in previous_ids:
        record_id = _record_id(value)
        if record_id is None:
            raise ValueError("previous_ids: must contain non-empty strings or integers")
        ids.add(record_id)
    return ids


def check_source_contract(payload: Any, contract: Any, previous_ids: Any = None) -> dict:
    """Classify one upstream fetch and report record removals fail-closed.

    ``previous_ids`` are the record ids seen in the last trusted fetch of the
    same source. The result holds ``source``, ``status`` (one of
    :data:`STATUSES`), ``reason`` (``None`` when ok), ``record_count``,
    ``record_ids``, ``added_ids``, ``removed_ids``, ``unverified_ids`` and
    ``deletions_confirmed``. Malformed contracts or payload envelopes raise
    ``TypeError`` or ``ValueError``; problems with the upstream content are
    reported in the result. Inputs are never mutated.
    """
    spec = _validate_contract(contract)
    before = _previous_ids(previous_ids)
    status, reason, current = "ok", None, []
    try:
        body = _read_body(payload, spec)
        reader = _json_records if spec["format"] == "json" else _html_records
        current = _extract_ids(reader(body, spec), spec)
        removed = before.difference(current)
        if before and len(removed) / len(before) > spec["max_removed_fraction"]:
            raise _SourceIssue("drift", "mass_removal")
    except _SourceIssue as issue:
        status, reason = issue.status, issue.reason

    ok = status == "ok"
    removed_ids = sorted(before.difference(current))
    return {
        "source": spec["source"],
        "status": status,
        "reason": reason,
        "record_count": len(current) if ok else 0,
        "record_ids": current if ok else [],
        "added_ids": sorted(set(current).difference(before)) if ok else [],
        "removed_ids": removed_ids if ok else [],
        "unverified_ids": [] if ok else sorted(before),
        "deletions_confirmed": ok and bool(removed_ids),
    }
