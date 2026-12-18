"""Deterministic RSS 2.0 feeds for public governance evidence.

:func:`render_governance_rss` turns the JSON-compatible results of
:func:`subnet_contracts.governance_diff.diff_snapshots` into an RSS 2.0
document.  Every semantic change becomes one ``<item>`` whose ``<guid>`` is a
content hash of the change, so the same input always produces byte-identical
output.  Evidence URLs become item links only when they are plain HTTP(S)
URLs; all text is XML-escaped and characters that XML 1.0 forbids are
replaced, so the output always parses.

Only the Python standard library is used.  No wall-clock time or network
access is consulted: the channel date is supplied by the caller.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Any
from xml.sax.saxutils import escape

from .report_html import _canonical, _normalize_diff, _parse_timestamp, _safe_url

__all__ = ["render_governance_rss"]

_GUID_PREFIX = "urn:subnet-contracts:governance:rss:"
_UNSAFE_URL = "[unsafe URL omitted]"


def _is_xml_char(char: str) -> bool:
    """Return whether ``char`` is allowed in XML 1.0 documents."""
    code = ord(char)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or code >= 0x10000
    )


def _xml_text(value: str) -> str:
    """Escape text for XML element content, replacing illegal characters."""
    return escape(
        "".join(
            char if _is_xml_char(char) else "\N{REPLACEMENT CHARACTER}"
            for char in value
        )
    )


def _element(tag: str, text: str) -> str:
    return f"<{tag}>{_xml_text(text)}</{tag}>"


def _required_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value


def _rfc822(value: datetime) -> str:
    return format_datetime(value.astimezone(timezone.utc), usegmt=True)


def _change_sort_key(change: Mapping[str, Any]) -> tuple:
    parsed = _parse_timestamp(change["observed_at"])
    stamp = parsed if parsed is not None else datetime.max.replace(tzinfo=timezone.utc)
    return (
        stamp,
        change["observed_at"],
        change["record_id"],
        change["field"],
        change["kind"],
        _canonical(change),
    )


def _item_title(change: Mapping[str, Any]) -> str:
    title = f'{change["kind"]}: {change["record_id"]}'
    if change["field"]:
        title += f' [{change["field"]}]'
    return title


def _render_item(change: Mapping[str, Any], guid: str) -> str:
    safe = _safe_url(change["source_url"])
    public = {**change, "source_url": safe if safe is not None else _UNSAFE_URL}
    parts = ["<item>", _element("title", _item_title(change))]
    if safe is not None:
        parts.append(_element("link", safe))
    parts.append(_element("description", _canonical(public)))
    parts.append(_element("category", change["kind"]))
    parts.append(f'<guid isPermaLink="false">{guid}</guid>')
    observed = _parse_timestamp(change["observed_at"])
    if observed is not None:
        parts.append(_element("pubDate", _rfc822(observed)))
    parts.append("</item>")
    return "".join(parts)


def render_governance_rss(
    diffs: Sequence[Mapping[str, Any]],
    *,
    channel_title: str,
    channel_link: str,
    description: str,
    pub_date_utc: datetime,
) -> str:
    """Render GovernanceDiff results as a deterministic RSS 2.0 document.

    ``diffs`` is a list or tuple of ``diff_snapshots`` results.  Items are
    ordered by observation time, then by record, field and kind; identical
    changes reported by several diffs appear once.  ``channel_link`` must be
    an HTTP(S) URL.  ``pub_date_utc`` is the channel publication date; naive
    datetimes are interpreted as UTC.
    """
    if isinstance(diffs, (str, bytes, bytearray)) or not isinstance(
        diffs, Sequence
    ):
        raise TypeError("diffs: must be a sequence of GovernanceDiff results")
    channel_title = _required_text(channel_title, "channel_title")
    description = _required_text(description, "description")
    link = _safe_url(_required_text(channel_link, "channel_link"))
    if link is None:
        raise ValueError("channel_link: must be an HTTP(S) URL")
    if not isinstance(pub_date_utc, datetime):
        raise TypeError("pub_date_utc: must be a datetime")
    if pub_date_utc.tzinfo is None:
        pub_date_utc = pub_date_utc.replace(tzinfo=timezone.utc)

    items: dict[str, dict] = {}
    for diff in diffs:
        for change in _normalize_diff(diff)["changes"]:
            digest = hashlib.sha256(_canonical(change).encode("utf-8")).hexdigest()
            items.setdefault(_GUID_PREFIX + digest, change)

    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0"><channel>',
        _element("title", channel_title),
        _element("link", link),
        _element("description", description),
        _element("pubDate", _rfc822(pub_date_utc)),
        _element("generator", "subnet-contracts"),
    ]
    for guid, change in sorted(
        items.items(), key=lambda entry: _change_sort_key(entry[1])
    ):
        parts.append(_render_item(change, guid))
    parts.append("</channel></rss>")
    return "".join(parts)
