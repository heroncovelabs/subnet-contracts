"""Deterministic public-evidence comparisons shared by governance adapters.

Items are JSON objects, supplied either as a mapping keyed by record ID or as
a list of objects with a string ``record_id`` or ``id`` field. Fields are
compared independently, with nested JSON values compared structurally.

The reserved ``attachments`` field is a list of JSON objects. Attachments may
have a stable ``record_id``, ``id`` or ``name`` and a ``sha256`` or
``body_sha256`` content hash. When a hash is present, URL fields do not affect
content identity. Without a hash, URL changes remain observable but cannot
prove that attachment bytes changed.

Incomplete fetches suppress missing records, fields and attachments.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
from typing import Any, Literal

__all__ = [
    "SourceSnapshot",
    "SemanticChange",
    "diff_snapshots",
    "render_evidence_html",
]

ChangeKind = Literal["added", "removed", "modified", "attachment_changed"]
_HASH = re.compile(r"[0-9a-fA-F]{64}")
_URL_FIELDS = frozenset({"url", "source_url", "download_url", "storage_uri"})
_KINDS = frozenset({"added", "removed", "modified", "attachment_changed"})

@dataclass(frozen=True)
class SourceSnapshot:
    source_url: str
    retrieved_at: str
    record_id: str
    body_sha256: str
    items: Any

@dataclass(frozen=True)
class SemanticChange:
    kind: ChangeKind
    record_id: str
    field: str
    before: Any
    after: Any
    source_url: str
    observed_at: str

def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value

def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or _HASH.fullmatch(value) is None:
        raise ValueError(f"{label}: must be a hexadecimal SHA-256 digest")
    return value.lower()

def _json_value(value: Any) -> Any:
    """Copy JSON values, rejecting ambiguous keys, non-finite numbers and cycles."""
    active: set[int] = set()

    def copy(node: Any) -> Any:
        if node is None or isinstance(node, (str, bool, int)):
            return node
        if isinstance(node, float):
            if not math.isfinite(node):
                raise ValueError("values: numbers must be finite")
            return node
        if not isinstance(node, (Mapping, list)):
            raise ValueError("values: must contain only JSON-compatible values")
        marker = id(node)
        if marker in active:
            raise ValueError("values: cyclic containers are not supported")
        active.add(marker)
        try:
            if isinstance(node, Mapping):
                if any(not isinstance(key, str) for key in node):
                    raise ValueError("values: object keys must be strings")
                return {key: copy(node[key]) for key in sorted(node)}
            return [copy(item) for item in node]
        finally:
            active.remove(marker)

    try:
        return copy(value)
    except RecursionError:
        raise ValueError("values: nesting is too deep") from None

def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    )

def _attachments(value: Any) -> dict[str, dict]:
    if not isinstance(value, list):
        raise ValueError("attachments: must be a list")
    result: dict[str, dict] = {}
    for attachment in value:
        if not isinstance(attachment, dict):
            raise ValueError("attachments: entries must be objects")
        hashes = [
            _digest(attachment[field], f"attachments.{field}")
            for field in ("sha256", "body_sha256")
            if field in attachment
        ]
        if len(set(hashes)) > 1:
            raise ValueError("attachments: content hashes disagree")
        content = dict(attachment)
        if hashes:
            for field in ("sha256", "body_sha256"):
                content.pop(field, None)
            for field in _URL_FIELDS:
                content.pop(field, None)
            content["sha256"] = hashes[0]

        identity = None
        for field in ("record_id", "id", "name"):
            if field in attachment:
                identity = field + ":" + _text(
                    attachment[field], f"attachments.{field}"
                )
                break
        if identity is None:
            if hashes:
                identity = "sha256:" + hashes[0]
            else:
                for field in sorted(_URL_FIELDS):
                    if field in attachment:
                        identity = field + ":" + _text(
                            attachment[field], f"attachments.{field}"
                        )
                        break
        if identity is None:
            identity = "json:" + _canonical(content)
        if identity in result:
            raise ValueError("attachments: duplicate attachment identity")
        result[identity] = content
    return result

def _prepare(snapshot: SourceSnapshot) -> tuple[dict, dict[str, dict]]:
    if not isinstance(snapshot, SourceSnapshot):
        raise TypeError("snapshot: must be a SourceSnapshot")
    metadata = {
        "source_url": _text(snapshot.source_url, "source_url"),
        "retrieved_at": _text(snapshot.retrieved_at, "retrieved_at"),
        "record_id": _text(snapshot.record_id, "record_id"),
        "body_sha256": _digest(snapshot.body_sha256, "body_sha256"),
    }
    items = _json_value(snapshot.items)
    records: dict[str, dict] = {}
    if isinstance(items, dict):
        entries = items.items()
    elif isinstance(items, list):
        entries = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("items: entries must be objects")
            identity = item.get("record_id", item.get("id"))
            entries.append((identity, item))
    else:
        raise ValueError("items: must be an object or a list")

    for identity, item in entries:
        identity = _text(identity, "items.record_id")
        if identity in records:
            raise ValueError("items: duplicate record identity")
        if not isinstance(item, dict):
            raise ValueError("items: entries must be objects")
        for field in ("record_id", "id"):
            if field in item and item[field] != identity:
                raise ValueError("items: record identity does not match its key")
        if "attachments" in item:
            _attachments(item["attachments"])
        records[identity] = item
    return metadata, records

def diff_snapshots(
    before: SourceSnapshot,
    after: SourceSnapshot,
    *,
    incomplete_fetch: bool = False,
) -> dict:
    """Return JSON-compatible evidence with deterministically ordered changes.

    Each change uses the fields of ``SemanticChange``. Empty ``field`` denotes
    an entire record. Provenance on every change identifies the after snapshot;
    both snapshot metadata objects are also included in the result.

    Body hashes are evidence metadata, not shortcuts for semantic comparison.
    """
    if not isinstance(incomplete_fetch, bool):
        raise TypeError("incomplete_fetch: must be a boolean")
    old_meta, old = _prepare(before)
    new_meta, new = _prepare(after)
    changes: list[dict] = []

    def add(kind: ChangeKind, identity: str, field: str, was: Any, now: Any) -> None:
        change = SemanticChange(
            kind, identity, field, was, now,
            new_meta["source_url"], new_meta["retrieved_at"],
        )
        changes.append({
            "kind": change.kind,
            "record_id": change.record_id,
            "field": change.field,
            "before": change.before,
            "after": change.after,
            "source_url": change.source_url,
            "observed_at": change.observed_at,
        })

    for identity in sorted(old.keys() | new.keys()):
        if identity not in old:
            add("added", identity, "", None, new[identity])
            continue
        if identity not in new:
            if not incomplete_fetch:
                add("removed", identity, "", old[identity], None)
            continue

        was, now = old[identity], new[identity]
        for field in sorted(was.keys() | now.keys()):
            if field not in now and incomplete_fetch:
                continue
            previous = was.get(field)
            current = now.get(field)
            if field == "attachments":
                old_attachments = _attachments(previous if field in was else [])
                new_attachments = _attachments(current if field in now else [])
                if incomplete_fetch:
                    new_attachments = {
                        **{
                            key: value for key, value in old_attachments.items()
                            if key not in new_attachments
                        },
                        **new_attachments,
                    }
                if _canonical(old_attachments) != _canonical(new_attachments):
                    add(
                        "attachment_changed", identity, field,
                        [old_attachments[key] for key in sorted(old_attachments)],
                        [new_attachments[key] for key in sorted(new_attachments)],
                    )
            elif field not in was:
                add("added", identity, field, None, current)
            elif field not in now:
                add("removed", identity, field, previous, None)
            elif _canonical(previous) != _canonical(current):
                add("modified", identity, field, previous, current)

    return {
        "before": old_meta,
        "after": new_meta,
        "incomplete_fetch": incomplete_fetch,
        "changes": changes,
    }

def render_evidence_html(diff_result: Any) -> str:
    """Render escaped, self-contained evidence without scripts or remote assets.

    URLs are displayed as text, so untrusted URL schemes cannot become active
    links. Malformed result objects are rejected rather than partially rendered.
    """
    result = _json_value(diff_result)
    if not isinstance(result, dict):
        raise ValueError("diff_result: must be an object")
    if not isinstance(result.get("incomplete_fetch"), bool):
        raise ValueError("diff_result.incomplete_fetch: must be a boolean")
    for label in ("before", "after"):
        metadata = result.get(label)
        if not isinstance(metadata, dict):
            raise ValueError("diff_result: snapshot metadata must be objects")
        for field in ("source_url", "retrieved_at", "record_id", "body_sha256"):
            _text(metadata.get(field), f"diff_result.{label}.{field}")
    changes = result.get("changes")
    if not isinstance(changes, list):
        raise ValueError("diff_result.changes: must be a list")

    required = (
        "kind", "record_id", "field", "before", "after", "source_url", "observed_at"
    )
    for change in changes:
        if not isinstance(change, dict) or any(
            field not in change for field in required
        ):
            raise ValueError("diff_result.changes: malformed change")
        if not isinstance(change["kind"], str) or change["kind"] not in _KINDS:
            raise ValueError("diff_result.changes: unsupported change kind")
        for field in ("record_id", "source_url", "observed_at"):
            _text(change[field], f"diff_result.changes.{field}")
        if not isinstance(change["field"], str):
            raise ValueError("diff_result.changes.field: must be a string")

    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        "<title>Governance evidence</title></head><body>",
        "<h1>Governance evidence</h1>",
    ]
    for label in ("before", "after"):
        parts.append(f"<h2>{label.title()} snapshot</h2><pre>")
        parts.append(escape(_canonical(result[label]), quote=True))
        parts.append("</pre>")
    if result["incomplete_fetch"]:
        parts.append("<p>Incomplete fetch: removal alerts are suppressed.</p>")
    parts.append(
        "<table><caption>Semantic changes</caption><thead><tr>"
        + "".join(f"<th>{field}</th>" for field in required)
        + "</tr></thead><tbody>"
    )
    for change in sorted(
        changes,
        key=lambda value: (
            value["record_id"], value["field"], value["kind"], _canonical(value)
        ),
    ):
        parts.append("<tr>")
        for field in required:
            value = change[field]
            text = _canonical(value) if field in ("before", "after") else value
            parts.append("<td><pre>" + escape(text, quote=True) + "</pre></td>")
        parts.append("</tr>")
    parts.append("</tbody></table>")
    if not changes:
        parts.append("<p>No semantic changes.</p>")
    parts.append("</body></html>")
    return "".join(parts)
