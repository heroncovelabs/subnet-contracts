"""Map Yubot backlog issues onto bounded Graded task packets.

The public entry point is :func:`map_backlog_to_packets`.  It turns a list
of structured backlog items into public repo task intents, each with a
disjoint file scope and a numbered list of acceptance criteria.  Inputs are
never mutated, nothing outside the arguments is read, and equivalent inputs
always produce the same result regardless of item order.

Backlog items
-------------
Each item is a mapping with these keys:

* ``id`` (required): non-empty string, unique across the backlog.
* ``title`` (required): non-empty string.
* ``files`` (required): non-empty list of repo-relative POSIX paths.
* ``acceptance`` (required): non-empty list of non-empty strings.
* ``repo`` (optional, default ``"public"``): ``"public"`` or ``"private"``.
* ``summary`` (optional, default ``""``): string.
* ``priority`` (optional, default ``0``): integer; higher maps first.

Strings are stripped of surrounding whitespace.  Paths must not be
absolute, contain backslashes, or contain empty, ``.`` or ``..`` segments;
duplicate paths within one item are collapsed.  Structural problems raise
:class:`TypeError` (wrong type) or :class:`ValueError` (bad value), with
messages prefixed by the offending location such as ``backlog[2].files``.

Selection
---------
Items are considered in order of descending ``priority`` and then ascending
``id``.  A valid item is skipped, with a reason, instead of becoming a
packet when:

* ``"private_repo"``: it targets the private repo; Graded packets are only
  issued for public repo work.
* ``"too_many_files"``: it lists more than ``max_files`` paths.
* ``"too_many_criteria"``: it lists more than ``max_criteria`` criteria.
* ``"file_scope_conflict"``: one of its paths equals, contains, or lies
  inside a path already claimed by an earlier packet.
* ``"packet_limit_reached"``: ``max_packets`` packets were already issued.

Output
------
A plain :class:`dict` with keys ``packets`` and ``skipped``.  Each packet
has, in insertion order: ``packet_id``, ``issue_id``, ``title``, ``repo``
(always ``"public repo"``), ``intent``, ``allowed_paths`` (sorted),
``acceptance_criteria`` (list of ``{"id": "C1", "statement": ...}``),
``priority`` and ``signed_by`` (``"The Ormas team"``).  ``packet_id`` is
``"graded-"`` plus the first 16 hex digits of a SHA-256 over the packet's
canonical content.  Each skipped entry is ``{"issue_id", "reason"}`` in
selection order.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["SIGNATURE", "map_backlog_to_packets"]

SIGNATURE = "The Ormas team"

_REPOS = {"public": "public repo", "private": "private repo"}


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{field}: must not be empty")
    return text


def _require_limit(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < 1:
        raise ValueError(f"{field}: must be >= 1")
    return value


def _require_list(value: Any, field: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f"{field}: must be a list")
    if not value:
        raise ValueError(f"{field}: must not be empty")
    return value


def _normalize_path(value: Any, field: str) -> str:
    path = _require_text(value, field)
    if path.startswith("/"):
        raise ValueError(f"{field}: must be a relative path")
    if "\\" in path:
        raise ValueError(f"{field}: must use '/' separators")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError(f"{field}: must not contain empty, '.' or '..' segments")
    return path


def _parse_item(item: Any, field: str) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise TypeError(f"{field}: must be a mapping")

    repo = _require_text(item.get("repo", "public"), f"{field}.repo")
    if repo not in _REPOS:
        raise ValueError(f"{field}.repo: must be 'public' or 'private'")

    summary = item.get("summary", "")
    if not isinstance(summary, str):
        raise TypeError(f"{field}.summary: must be a string")

    priority = item.get("priority", 0)
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise TypeError(f"{field}.priority: must be an integer")

    files = _require_list(item.get("files"), f"{field}.files")
    paths = sorted(
        {_normalize_path(p, f"{field}.files[{i}]") for i, p in enumerate(files)}
    )
    acceptance = _require_list(item.get("acceptance"), f"{field}.acceptance")
    criteria = [
        _require_text(c, f"{field}.acceptance[{i}]")
        for i, c in enumerate(acceptance)
    ]

    return {
        "id": _require_text(item.get("id"), f"{field}.id"),
        "title": _require_text(item.get("title"), f"{field}.title"),
        "summary": summary.strip(),
        "repo": repo,
        "priority": priority,
        "paths": paths,
        "criteria": criteria,
    }


def _paths_overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _build_packet(item: Mapping[str, Any]) -> dict[str, Any]:
    intent = f"Resolve backlog issue {item['id']} in the public repo: {item['title']}."
    if item["summary"]:
        intent += f" {item['summary']}"
    intent += " Change only the allowed paths and meet every acceptance criterion."
    criteria = [
        {"id": f"C{n}", "statement": text}
        for n, text in enumerate(item["criteria"], start=1)
    ]
    body = {
        "issue_id": item["id"],
        "title": item["title"],
        "repo": _REPOS["public"],
        "intent": intent,
        "allowed_paths": list(item["paths"]),
        "acceptance_criteria": criteria,
        "priority": item["priority"],
        "signed_by": SIGNATURE,
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {"packet_id": f"graded-{digest[:16]}", **body}


def map_backlog_to_packets(
    backlog: Sequence[Mapping[str, Any]],
    *,
    max_files: int = 8,
    max_criteria: int = 6,
    max_packets: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """Map backlog items to Graded packets and report skipped items.

    See the module docstring for the item schema, validation rules,
    selection order, skip reasons, and the exact output shape.
    """

    max_files = _require_limit(max_files, "max_files")
    max_criteria = _require_limit(max_criteria, "max_criteria")
    max_packets = _require_limit(max_packets, "max_packets")
    if isinstance(backlog, (str, bytes)) or not isinstance(backlog, Sequence):
        raise TypeError("backlog: must be a list")

    items = [_parse_item(item, f"backlog[{i}]") for i, item in enumerate(backlog)]
    seen: set[str] = set()
    for i, item in enumerate(items):
        if item["id"] in seen:
            raise ValueError(f"backlog[{i}].id: duplicate id {item['id']!r}")
        seen.add(item["id"])
    items.sort(key=lambda item: (-item["priority"], item["id"]))

    packets: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    claimed: list[str] = []
    for item in items:
        if item["repo"] != "public":
            reason = "private_repo"
        elif len(item["paths"]) > max_files:
            reason = "too_many_files"
        elif len(item["criteria"]) > max_criteria:
            reason = "too_many_criteria"
        elif any(_paths_overlap(p, c) for p in item["paths"] for c in claimed):
            reason = "file_scope_conflict"
        elif len(packets) >= max_packets:
            reason = "packet_limit_reached"
        else:
            packets.append(_build_packet(item))
            claimed.extend(item["paths"])
            continue
        skipped.append({"issue_id": item["id"], "reason": reason})

    return {"packets": packets, "skipped": skipped}
