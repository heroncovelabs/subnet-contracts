"""Compact Markdown status cards for Arbos agent channels.

The public entry point is :func:`format_status_card`.  It renders a quote
status, check outcomes and receipt links as a short Markdown card signed
"The Ormas team".  Output is deterministic: checks and receipts keep input
order, inputs are never mutated, and unknown keys are ignored (never copied).

Quote: ``{"quote_id": "q-1", "status": "Graded", "repo_visibility": "public"}``
Check: ``{"name": "unit tests", "outcome": "pass"}``
Receipt: ``{"label": "Receipt 1", "url": "https://example.org/r/1"}``
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

SIGNATURE = "The Ormas team"
MAX_CHECKS = 20
MAX_RECEIPTS = 10
MAX_TEXT = 80

_OUTCOMES = {
    "pass": "PASS",
    "passed": "PASS",
    "fail": "FAIL",
    "failed": "FAIL",
    "skip": "SKIP",
    "skipped": "SKIP",
    "pending": "PENDING",
}
_STATUSES = {
    "quoted": "Quoted",
    "accepted": "Accepted",
    "running": "Running",
    "graded": "Graded",
    "rejected": "Rejected",
    "expired": "Expired",
}
_VISIBILITY = {"public": "public repo", "private": "private repo"}
_ESCAPE = set("\\`*_{}[]()<>#+-!|~&")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError(f"{field} must be non-empty")
    if len(cleaned) > MAX_TEXT:
        cleaned = cleaned[: MAX_TEXT - 3].rstrip() + "..."
    return cleaned


def _escape(value: str) -> str:
    return "".join("\\" + ch if ch in _ESCAPE else ch for ch in value)


def _mapping(value: Any, field: str) -> Mapping:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be a mapping")
    return value


def _items(value: Any, field: str) -> list:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{field} must be a list")
    return list(value)


def _safe_url(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("receipt url must be a string")
    url = value.strip()
    lowered = url.lower()
    if not (lowered.startswith("https://") or lowered.startswith("http://")):
        raise ValueError("receipt url must start with http:// or https://")
    if len(url) > 500 or any(ch.isspace() for ch in url):
        raise ValueError("receipt url is invalid")
    for raw, enc in (("(", "%28"), (")", "%29"), ("<", "%3C"), (">", "%3E")):
        url = url.replace(raw, enc)
    return url


def _parse_check(raw: Any, index: int) -> tuple[str, str]:
    c = _mapping(raw, f"checks[{index}]")
    name = _text(c.get("name"), "check name")
    outcome_raw = _text(c.get("outcome"), "check outcome").lower()
    outcome = _OUTCOMES.get(outcome_raw)
    if outcome is None:
        raise ValueError(f"unknown check outcome: {outcome_raw}")
    return name, outcome


def format_status_card(
    quote: Mapping,
    checks: Iterable | None = None,
    receipts: Iterable | None = None,
) -> str:
    """Return a compact Markdown card; raises ``ValueError`` on bad input."""
    q = _mapping(quote, "quote")
    quote_id = _text(q.get("quote_id"), "quote_id").replace("`", "")
    raw_status = _text(q.get("status"), "status")
    status = _STATUSES.get(raw_status.lower())
    if status is None:
        raise ValueError(f"unknown status: {raw_status}")

    lines = [f"**Quote `{quote_id}`** - {status}"]

    vis = q.get("repo_visibility")
    if vis is not None:
        label = _VISIBILITY.get(_text(vis, "repo_visibility").lower())
        if label is None:
            raise ValueError("repo_visibility must be 'public' or 'private'")
        lines.append(f"Source: {label}")

    parsed = [_parse_check(raw, i) for i, raw in enumerate(_items(checks, "checks"))]
    lines.extend(["", "**Checks**"])
    if not parsed:
        lines.append("- none reported")
    for name, outcome in parsed[:MAX_CHECKS]:
        lines.append(f"- {outcome}: {_escape(name)}")
    if len(parsed) > MAX_CHECKS:
        lines.append(f"- ...and {len(parsed) - MAX_CHECKS} more")
    if parsed:
        order = ("PASS", "FAIL", "SKIP", "PENDING")
        tally = ", ".join(
            f"{sum(1 for _, o in parsed if o == k)} {k.lower()}" for k in order
        )
        lines.append(f"Totals: {tally}")

    receipt_list = _items(receipts, "receipts")
    lines.extend(["", "**Receipts**"])
    if not receipt_list:
        lines.append("- none yet")
    entries = []
    for i, raw in enumerate(receipt_list):
        r = _mapping(raw, f"receipts[{i}]")
        entries.append((_escape(_text(r.get("label"), "receipt label")), _safe_url(r.get("url"))))
    for label, url in entries[:MAX_RECEIPTS]:
        lines.append(f"- [{label}]({url})")
    if len(entries) > MAX_RECEIPTS:
        lines.append(f"- ...and {len(entries) - MAX_RECEIPTS} more")

    lines.extend(["", f"- {SIGNATURE}"])
    return "\n".join(lines) + "\n"
