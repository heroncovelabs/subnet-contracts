"""Deterministic Keep-a-Changelog markdown for finalized governance diffs.

``render_governance_changelog`` consumes the JSON-compatible results of
:func:`subnet_contracts.governance_diff.diff_snapshots` (including Finney
adapter output) and renders a deterministic changelog.  Changes are grouped by
the finalized ``after`` snapshot's block identity and UTC calendar date,
newest first.  ``removed`` changes are treated as breaking public-evidence
removals and are highlighted in a dedicated section.

Only the Python standard library is used.  No wall-clock time or network
access is consulted.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = ["render_governance_changelog"]

_CHANGE_KINDS = frozenset({"added", "removed", "modified", "attachment_changed"})
_CATEGORY_BY_KIND = {
    "added": "Added",
    "modified": "Changed",
    "attachment_changed": "Changed",
    "removed": "Removed",
}
_REQUIRED_CHANGE_FIELDS = (
    "kind",
    "record_id",
    "field",
    "before",
    "after",
    "source_url",
    "observed_at",
)
_HASH = re.compile(r"[0-9a-fA-F]{64}")
_FINNEY_BLOCK = re.compile(
    r"^finney://netuid/(?P<netuid>[^/]+)/block/(?P<number>[0-9]+)/(?P<hash>[^/]+)/?$"
)
_GENERIC_BLOCK_PATH = re.compile(
    r"(?:^|/)block/(?P<number>[0-9]+)(?:/(?P<hash>[^/]+))?/?$"
)
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")
_UNKNOWN = "unknown"


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value


def _digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or _HASH.fullmatch(value) is None:
        raise ValueError(f"{label}: must be a hexadecimal SHA-256 digest")
    return value.lower()


def _json_value(value: Any, label: str) -> Any:
    """Copy JSON values, rejecting ambiguous keys, non-finite numbers/cycles."""
    active: set[int] = set()

    def copy(node: Any) -> Any:
        if node is None or isinstance(node, (str, bool, int)):
            return node
        if isinstance(node, float):
            if not math.isfinite(node):
                raise ValueError(f"{label}: numbers must be finite")
            return node
        if not isinstance(node, (Mapping, list)):
            raise ValueError(f"{label}: must contain only JSON-compatible values")
        marker = id(node)
        if marker in active:
            raise ValueError(f"{label}: cyclic containers are not supported")
        active.add(marker)
        try:
            if isinstance(node, Mapping):
                if any(not isinstance(key, str) for key in node):
                    raise ValueError(f"{label}: object keys must be strings")
                return {key: copy(node[key]) for key in sorted(node)}
            return [copy(item) for item in node]
        finally:
            active.remove(marker)

    try:
        return copy(value)
    except RecursionError:
        raise ValueError(f"{label}: nesting is too deep") from None


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    )


def _escape(text: str) -> str:
    """Escape untrusted markdown without changing whitespace."""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def _cell(value: Any) -> str:
    """Escape untrusted text for a single-line markdown context."""
    return _escape(" ".join(str(value).split()))


def _code_span(text: str) -> str:
    """Wrap literal text in a CommonMark code span."""
    if "`" not in text:
        return f"`{text}`"
    longest = max(len(match.group(0)) for match in re.finditer(r"`+", text))
    delimiter = "`" * (longest + 1)
    padding = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{delimiter}{padding}{text}{padding}{delimiter}"


def _literal(value: Any) -> str:
    """Render collapsed untrusted text as inert code when that is safe."""
    text = " ".join(str(value).split())
    unsafe = any(ord(char) < 0x20 or ord(char) == 0x7F for char in text)
    unsafe = unsafe or any(char in text for char in "\\`*[]<>|#")
    if unsafe:
        return _escape(text)
    return _code_span(text)


def _json_literal(value: Any) -> str:
    """Render canonical JSON exactly, escaping it when it contains raw HTML."""
    canonical = _canonical(value)
    if any(char in canonical for char in "<>`") or any(
        ord(char) < 0x20 or ord(char) == 0x7F for char in canonical
    ):
        return _escape(canonical)
    return _code_span(canonical)


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def _block_from_source(source_url: str) -> dict[str, Any] | None:
    """Extract finalized block identity from Finney or generic provenance."""
    text = source_url.strip()
    finney = _FINNEY_BLOCK.fullmatch(text)
    if finney is not None:
        number = int(finney.group("number"))
        block_hash = finney.group("hash")
        netuid = finney.group("netuid")
        return {
            "identity": ("finney", netuid, number, block_hash),
            "label": f"Block {number}",
            "number": number,
            "hash": block_hash,
            "netuid": netuid,
        }
    try:
        path = urlsplit(text).path
    except ValueError:
        return None
    generic = _GENERIC_BLOCK_PATH.search(path)
    if generic is None:
        return None
    number = int(generic.group("number"))
    block_hash = generic.group("hash")
    return {
        "identity": ("block", text, number, block_hash),
        "label": f"Block {number}",
        "number": number,
        "hash": block_hash,
        "netuid": None,
    }


def _normalize_metadata(value: Any, label: str) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    metadata: dict[str, str] = {}
    for field in ("source_url", "retrieved_at", "record_id"):
        if field in value:
            metadata[field] = _text(value[field], f"{label}.{field}")
    if "body_sha256" in value:
        metadata["body_sha256"] = _digest(
            value["body_sha256"], f"{label}.body_sha256"
        )
    return metadata


def _normalize_change(value: Any, label: str) -> dict:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    missing = [field for field in _REQUIRED_CHANGE_FIELDS if field not in value]
    if missing:
        raise ValueError(f"{label}: missing fields {', '.join(missing)}")
    kind = value["kind"]
    if not isinstance(kind, str) or kind not in _CHANGE_KINDS:
        raise ValueError(f"{label}: unsupported change kind")
    field = value["field"]
    if not isinstance(field, str):
        raise ValueError(f"{label}.field: must be a string")
    return {
        "kind": kind,
        "record_id": _text(value["record_id"], f"{label}.record_id"),
        "field": field,
        "before": _json_value(value["before"], f"{label}.before"),
        "after": _json_value(value["after"], f"{label}.after"),
        "source_url": _text(value["source_url"], f"{label}.source_url"),
        "observed_at": _text(value["observed_at"], f"{label}.observed_at"),
    }


def _normalize_diff(value: Any, index: int) -> dict:
    label = f"diffs[{index}]"
    if not isinstance(value, Mapping):
        raise ValueError(f"{label}: must be an object")
    changes = value.get("changes")
    if not isinstance(changes, list):
        raise ValueError(f"{label}.changes: must be a list")
    incomplete_fetch = value.get("incomplete_fetch", False)
    if not isinstance(incomplete_fetch, bool):
        raise ValueError(f"{label}.incomplete_fetch: must be a boolean")
    return {
        "before": _normalize_metadata(value.get("before"), f"{label}.before"),
        "after": _normalize_metadata(value.get("after"), f"{label}.after"),
        "incomplete_fetch": incomplete_fetch,
        "changes": [
            _normalize_change(change, f"{label}.changes[{position}]")
            for position, change in enumerate(changes)
        ],
    }


def _change_sort_key(change: Mapping[str, Any]) -> tuple:
    return (
        change["record_id"],
        change["field"],
        change["kind"],
        _canonical(change["before"]),
        _canonical(change["after"]),
        change["source_url"],
        change["observed_at"],
    )


def _evidence_id(change: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(change).encode("utf-8")).hexdigest()


def _group_identity(diff: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve the finalized after-source identity and UTC date for a diff."""
    after = diff["after"] or {}
    source_url = after.get("source_url")
    record_id = after.get("record_id")
    if source_url is None and diff["changes"]:
        # Metadata-less diffs still get a stable provenance fallback.
        source_url = min(
            change["source_url"] for change in diff["changes"]
        )
    block = _block_from_source(source_url) if source_url is not None else None
    if block is not None:
        identity = block["identity"]
        label = block["label"]
        number = block["number"]
        block_hash = block["hash"]
        netuid = block["netuid"]
    else:
        number = None
        block_hash = None
        netuid = None
        if source_url is not None:
            identity = ("source", source_url, record_id)
            label = record_id if record_id is not None else source_url
        elif record_id is not None:
            identity = ("record", record_id)
            label = record_id
        else:
            identity = ("unknown",)
            label = "Unknown block"

    retrieved_at = after.get("retrieved_at")
    parsed = _parse_timestamp(retrieved_at)
    date_label = _UNKNOWN if parsed is None else parsed.date().isoformat()
    date_ordinal = None if parsed is None else parsed.date().toordinal()
    return {
        "identity": identity,
        "label": label,
        "number": number,
        "hash": block_hash,
        "netuid": netuid,
        "date": date_label,
        "date_ordinal": date_ordinal,
        "sort_identity": _canonical(identity),
        "source_url": source_url,
        "record_id": record_id,
        "retrieved_at": retrieved_at,
    }


def _render_change(change: Mapping[str, Any]) -> str:
    record = _literal(change["record_id"])
    field = _literal(change["field"]) if change["field"] else _code_span("(record)")
    before = _json_literal(change["before"])
    after = _json_literal(change["after"])
    evidence = _evidence_id(change)
    kind = change["kind"]
    if kind == "added":
        text = f"{record} {field}: added; after {after}"
    elif kind == "removed":
        text = f"**BREAKING** {record} {field}: removed; before {before}"
    elif kind == "attachment_changed":
        text = (
            f"{record} {field}: attachment changed; "
            f"before {before}; after {after}"
        )
    else:
        text = f"{record} {field}: changed; before {before}; after {after}"
    return f"- {text}; evidence `{evidence}`"


def _group_sort_key(group: Mapping[str, Any]) -> tuple:
    number = group["number"]
    return (
        group["date_ordinal"] if group["date_ordinal"] is not None else -1,
        1 if number is not None else 0,
        number if number is not None else -1,
        group["sort_identity"],
    )


def _render_group(group: Mapping[str, Any]) -> str:
    changes = group["changes"]
    counts = {
        "added": sum(change["kind"] == "added" for change in changes),
        "changed": sum(
            change["kind"] in ("modified", "attachment_changed")
            for change in changes
        ),
        "removed": sum(change["kind"] == "removed" for change in changes),
    }
    lines = [f"## [{_cell(group['label'])}] - {group['date']}", ""]
    if group["number"] is not None:
        lines.append(f"- Finalized block: `{group['number']}`")
    if group["hash"] is not None:
        lines.append(f"- Block hash: {_literal(group['hash'])}")
    for record_id in sorted(group["record_ids"]):
        lines.append(f"- Record: {_literal(record_id)}")
    for source_url in sorted(group["source_urls"]):
        lines.append(f"- Source: {_literal(source_url)}")
    for observed_at in sorted(group["observed_ats"]):
        lines.append(f"- Observed at: {_literal(observed_at)}")
    for before_hash, after_hash in sorted(
        group["evidence"],
        key=lambda pair: (pair[0] or "", pair[1] or ""),
    ):
        before = _UNKNOWN if before_hash is None else before_hash
        after = _UNKNOWN if after_hash is None else after_hash
        lines.append(
            f"- Evidence hashes: before `{before}`, after `{after}`"
        )
    lines.append(
        f"- Changes: {len(changes)} (added {counts['added']}, "
        f"changed {counts['changed']}, removed {counts['removed']})"
    )
    if counts["removed"]:
        noun = "change" if counts["removed"] == 1 else "changes"
        lines.append(
            f"- **BREAKING:** {counts['removed']} removed {noun}."
        )
    if group["incomplete_fetch"]:
        lines.append("- Incomplete fetch: removal alerts are suppressed.")

    categories = {"Added": [], "Changed": [], "Removed": []}
    for change in sorted(changes, key=_change_sort_key):
        categories[_CATEGORY_BY_KIND[change["kind"]]].append(change)
    breaking = categories["Removed"]
    if breaking:
        lines += ["", "### Breaking Changes", ""]
        lines.extend(_render_change(change) for change in breaking)
    for heading in ("Added", "Changed", "Removed"):
        entries = categories[heading]
        if not entries:
            continue
        lines += ["", f"### {heading}", ""]
        lines.extend(_render_change(change) for change in entries)
    return "\n".join(lines)


def render_governance_changelog(
    diffs: Sequence[Mapping[str, Any]],
    *,
    title: str = "Governance Changelog",
) -> str:
    """Render GovernanceDiff results as deterministic Keep-a-Changelog markdown.

    ``diffs`` is a list or tuple of mappings produced by
    :func:`subnet_contracts.governance_diff.diff_snapshots`.  Non-empty
    changes are grouped by the finalized after-source block identity and UTC
    calendar date, newest first.  The input is never mutated and no wall-clock
    time or network access is used.
    """
    if isinstance(diffs, (str, bytes, bytearray)) or not isinstance(
        diffs, Sequence
    ):
        raise TypeError("diffs: must be a sequence of GovernanceDiff results")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")

    groups: dict[tuple, dict[str, Any]] = {}
    for index, raw_diff in enumerate(diffs):
        diff = _normalize_diff(raw_diff, index)
        if not diff["changes"]:
            continue
        resolved = _group_identity(diff)
        key = (resolved["date_ordinal"], resolved["identity"])
        group = groups.get(key)
        if group is None:
            group = {
                **resolved,
                "record_ids": set(),
                "source_urls": set(),
                "observed_ats": set(),
                "evidence": set(),
                "incomplete_fetch": False,
                "changes": [],
            }
            groups[key] = group
        if resolved["record_id"] is not None:
            group["record_ids"].add(resolved["record_id"])
        if resolved["source_url"] is not None:
            group["source_urls"].add(resolved["source_url"])
        if resolved["retrieved_at"] is not None:
            group["observed_ats"].add(resolved["retrieved_at"])
        before = diff["before"] or {}
        after = diff["after"] or {}
        group["evidence"].add(
            (before.get("body_sha256"), after.get("body_sha256"))
        )
        group["incomplete_fetch"] = (
            group["incomplete_fetch"] or diff["incomplete_fetch"]
        )
        group["changes"].extend(diff["changes"])

    ordered = sorted(groups.values(), key=_group_sort_key, reverse=True)
    header = "\n".join(
        [
            f"# {_cell(title)}",
            "",
            "All notable changes to this project will be documented in this file.",
            "",
            "The format is based on "
            "[Keep a Changelog](https://keepachangelog.com/en/1.0.0/).",
        ]
    )
    if not ordered:
        return header + "\n\nNo governance changes observed.\n"
    body = "\n\n".join(_render_group(group) for group in ordered)
    return header + "\n\n" + body.rstrip("\n") + "\n"