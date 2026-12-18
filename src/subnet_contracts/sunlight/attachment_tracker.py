"""Track agenda PDF and exhibit attachments across public-record snapshots.

A snapshot is the list of attachments linked from a municipal or legislative
agenda at one point in time, either as a sequence of attachment objects or as
an object whose ``attachments`` key holds that sequence. Each attachment is::

    {"url": str, "sha256": str | None, "title": str (optional),
     "error": str (optional)}

``sha256`` is the hex digest of the fetched file, or ``None`` when the fetch
failed; ``error`` may then describe the failure. :func:`diff_attachments`
compares two snapshots by URL and reports:

- ``added``: URLs linked only in the later snapshot;
- ``removed``: URLs linked only in the earlier snapshot;
- ``replaced``: URLs whose file changed silently (same URL, different SHA-256);
- ``broken``: URLs in the later snapshot whose fetch failed.

A URL with a failed fetch in either snapshot has no digest to compare, so it
is never reported as ``replaced``. All output is JSON-compatible and sorted by
URL, so the same input always produces identical results. Only the standard
library is used.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["CHANGE_KINDS", "diff_attachments"]

CHANGE_KINDS = ("added", "replaced", "removed", "broken")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_DEFAULT_ERROR = "fetch failed"


def _attachment(entry: Any, label: str) -> dict:
    """Validate one attachment and return its normalized form."""
    if not isinstance(entry, Mapping):
        raise ValueError(f"{label}: must be an object")
    url = entry.get("url")
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{label}.url: must be a non-empty string")
    digest = entry.get("sha256")
    if digest is not None:
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest.lower()):
            raise ValueError(f"{label}.sha256: must be a 64-character hex digest or null")
        digest = digest.lower()
    title = entry.get("title")
    if title is not None and not isinstance(title, str):
        raise ValueError(f"{label}.title: must be a string")
    error = entry.get("error")
    if error is not None and not isinstance(error, str):
        raise ValueError(f"{label}.error: must be a string")
    if digest is not None and error:
        raise ValueError(f"{label}: a fetch with an error cannot have a sha256")
    return {
        "url": url.strip(),
        "sha256": digest,
        "title": title,
        "error": (error or _DEFAULT_ERROR) if digest is None else None,
    }


def _index(snapshot: Any, name: str) -> dict[str, dict]:
    """Validate a snapshot and return its attachments keyed by URL.

    A URL linked more than once is collapsed into one attachment; the links
    must agree on the digest, since one fetch cannot yield two files.
    """
    if isinstance(snapshot, Mapping):
        snapshot = snapshot.get("attachments")
        name = f"{name}.attachments"
    if isinstance(snapshot, (str, bytes)) or not isinstance(snapshot, Sequence):
        raise TypeError(f"{name}: must be a sequence of attachments")
    by_url: dict[str, dict] = {}
    for position, entry in enumerate(snapshot):
        attachment = _attachment(entry, f"{name}[{position}]")
        seen = by_url.get(attachment["url"])
        if seen is None:
            by_url[attachment["url"]] = attachment
        elif seen["sha256"] != attachment["sha256"]:
            raise ValueError(f"{name}[{position}]: conflicting sha256 for a repeated url")
        elif seen["title"] is None:
            seen["title"] = attachment["title"]
    return by_url


def diff_attachments(before: Any, after: Any) -> dict:
    """Compare two attachment snapshots and return the changes by kind.

    The result holds one list per kind in :data:`CHANGE_KINDS`, each sorted
    by URL, plus ``unchanged`` (URLs in both snapshots that are neither
    replaced nor broken) and ``counts`` for every kind. A new URL whose fetch
    failed is reported as both ``added`` and ``broken``. Inputs are never
    mutated.
    """
    old = _index(before, "before")
    new = _index(after, "after")

    result: dict[str, Any] = {kind: [] for kind in CHANGE_KINDS}
    unchanged = 0
    for url in sorted(old.keys() | new.keys()):
        prior, current = old.get(url), new.get(url)
        if current is None:
            result["removed"].append(
                {"url": url, "title": prior["title"], "sha256": prior["sha256"]}
            )
            continue
        title = current["title"] if current["title"] is not None else (prior or {}).get("title")
        if prior is None:
            result["added"].append({"url": url, "title": title, "sha256": current["sha256"]})
        if current["sha256"] is None:
            result["broken"].append({
                "url": url,
                "title": title,
                "error": current["error"],
                "last_sha256": None if prior is None else prior["sha256"],
            })
        if prior is None or current["sha256"] is None:
            continue
        if prior["sha256"] is not None and prior["sha256"] != current["sha256"]:
            result["replaced"].append({
                "url": url,
                "title": title,
                "sha256_before": prior["sha256"],
                "sha256_after": current["sha256"],
            })
        else:
            unchanged += 1

    result["unchanged"] = unchanged
    result["counts"] = {kind: len(result[kind]) for kind in CHANGE_KINDS}
    result["counts"]["unchanged"] = unchanged
    return result
