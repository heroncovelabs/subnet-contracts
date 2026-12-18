"""Per-jurisdiction RSS 2.0 and Atom 1.0 feeds of public-record diff items.

Sunlight on Government publishes one feed pair per jurisdiction so residents
can subscribe only to the places they care about.  A *diff item* is a mapping
with these keys::

    jurisdiction   non-empty string, e.g. "Springfield, IL"
    record_id      non-empty string, e.g. "ORD-2026-014"
    change         "added", "removed" or "modified"
    title          non-empty string shown as the item headline
    summary        optional string describing the change
    url            HTTP(S) URL of the public record
    changed_at     ISO 8601 timestamp with a UTC offset

Unknown keys are ignored.  Each item gets a stable GUID derived only from the
identifying fields (jurisdiction, record id, change, timestamp and URL), so
rewording a title or summary never makes subscribers see a "new" item.  Items
with the same GUID appear once (the first occurrence wins).  Items are ordered
newest first with the GUID as tie-breaker, feed dates come from the items (the
Unix epoch for an empty feed), and all text is XML-escaped, so the same input
always yields byte-identical output.  Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as _xml_escape

__all__ = [
    "CHANGE_KINDS",
    "GUID_PREFIX",
    "build_jurisdiction_feeds",
    "diff_item_guid",
    "jurisdiction_slug",
    "render_atom_feed",
    "render_rss_feed",
]

CHANGE_KINDS = ("added", "removed", "modified")
GUID_PREFIX = "urn:sunlight:diff:"
_GENERATOR = "Sunlight on Government RSS/Atom builder"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_SLUG_SEPARATORS = re.compile(r"[^a-z0-9]+")


# --------------------------------------------------------------------------
# Validation


def _required_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value.strip()


def _http_url(value: Any, label: str) -> str:
    url = _required_text(value, label)
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{label}: must be an HTTP(S) URL")
    if any(char.isspace() or ord(char) < 0x20 for char in url):
        raise ValueError(f"{label}: must not contain whitespace or control characters")
    return url


def _timestamp(value: Any, label: str) -> datetime:
    text = _required_text(value, label)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def jurisdiction_slug(jurisdiction: str) -> str:
    """Return the URL path segment for ``jurisdiction``, e.g. "springfield-il"."""
    name = _required_text(jurisdiction, "jurisdiction")
    slug = _SLUG_SEPARATORS.sub("-", name.lower()).strip("-")
    if not slug:
        raise ValueError(f"jurisdiction: {name!r} has no ASCII letters or digits")
    return slug


def _normalize_item(item: Any, label: str) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    change = item.get("change")
    if change not in CHANGE_KINDS:
        raise ValueError(f"{label}.change: must be one of {', '.join(CHANGE_KINDS)}")
    summary = item.get("summary")
    if summary is None:
        summary = ""
    if not isinstance(summary, str):
        raise ValueError(f"{label}.summary: must be a string")
    changed_at = _timestamp(item.get("changed_at"), f"{label}.changed_at")
    normalized = {
        "jurisdiction": _required_text(item.get("jurisdiction"), f"{label}.jurisdiction"),
        "record_id": _required_text(item.get("record_id"), f"{label}.record_id"),
        "change": change,
        "title": _required_text(item.get("title"), f"{label}.title"),
        "summary": summary.strip(),
        "url": _http_url(item.get("url"), f"{label}.url"),
        "changed_at": changed_at,
    }
    identity = {
        "jurisdiction": normalized["jurisdiction"],
        "record_id": normalized["record_id"],
        "change": change,
        "changed_at": _iso(changed_at),
        "url": normalized["url"],
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    normalized["guid"] = GUID_PREFIX + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return normalized


def diff_item_guid(item: Mapping[str, Any]) -> str:
    """Return the stable GUID of a diff item (``urn:sunlight:diff:<sha256>``)."""
    return _normalize_item(item, "item")["guid"]


def _prepare(items: Any, jurisdiction: str) -> list[dict[str, Any]]:
    """Validate ``items`` for ``jurisdiction``; de-duplicate and order newest first."""
    if isinstance(items, (str, bytes, bytearray, Mapping)) or not isinstance(items, Iterable):
        raise TypeError("items: must be an iterable of diff items")
    unique: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(items):
        normalized = _normalize_item(item, f"items[{index}]")
        if normalized["jurisdiction"] != jurisdiction:
            raise ValueError(
                f"items[{index}].jurisdiction: {normalized['jurisdiction']!r} "
                f"does not match feed jurisdiction {jurisdiction!r}"
            )
        unique.setdefault(normalized["guid"], normalized)
    return sorted(unique.values(), key=lambda entry: (-entry["changed_at"].timestamp(), entry["guid"]))


def _feed_url(base_url: str, jurisdiction: str, filename: str) -> str:
    base = _http_url(base_url, "base_url").rstrip("/")
    return f"{base}/{jurisdiction_slug(jurisdiction)}/{filename}"


def _updated(ordered: list[dict[str, Any]]) -> datetime:
    return ordered[0]["changed_at"] if ordered else _EPOCH


def _headline(entry: Mapping[str, Any]) -> str:
    return f'[{entry["change"]}] {entry["title"]}'


# --------------------------------------------------------------------------
# XML


def _is_xml_char(char: str) -> bool:
    code = ord(char)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or code >= 0x10000
    )


def _xml(value: str) -> str:
    """Escape text for XML content or attributes, replacing illegal characters."""
    cleaned = "".join(
        char if _is_xml_char(char) else "\N{REPLACEMENT CHARACTER}" for char in value
    )
    return _xml_escape(cleaned, {'"': "&quot;"})


def _element(tag: str, text: str) -> str:
    return f"<{tag}>{_xml(text)}</{tag}>"


def render_rss_feed(
    jurisdiction: str, items: Iterable[Mapping[str, Any]], *, base_url: str
) -> str:
    """Render the RSS 2.0 feed of ``jurisdiction`` at ``<base_url>/<slug>/rss.xml``.

    Every item must belong to ``jurisdiction``; a mismatch raises ValueError.
    """
    jurisdiction = _required_text(jurisdiction, "jurisdiction")
    feed_url = _feed_url(base_url, jurisdiction, "rss.xml")
    ordered = _prepare(items, jurisdiction)
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
        _element("title", f"{jurisdiction} public-record changes"),
        _element("link", feed_url),
        f'<atom:link rel="self" type="application/rss+xml" href="{_xml(feed_url)}"/>',
        _element("description", f"Changes to public records in {jurisdiction}"),
        _element("lastBuildDate", format_datetime(_updated(ordered), usegmt=True)),
        _element("generator", _GENERATOR),
    ]
    for entry in ordered:
        parts.extend(
            [
                "<item>",
                _element("title", _headline(entry)),
                _element("link", entry["url"]),
                _element("description", entry["summary"]),
                _element("category", entry["change"]),
                f'<guid isPermaLink="false">{_xml(entry["guid"])}</guid>',
                _element("pubDate", format_datetime(entry["changed_at"], usegmt=True)),
                "</item>",
            ]
        )
    parts.append("</channel></rss>")
    return "".join(parts)


def render_atom_feed(
    jurisdiction: str, items: Iterable[Mapping[str, Any]], *, base_url: str
) -> str:
    """Render the Atom 1.0 feed of ``jurisdiction`` at ``<base_url>/<slug>/atom.xml``.

    The feed URL doubles as the feed ID.  Every item must belong to
    ``jurisdiction``; a mismatch raises ValueError.
    """
    jurisdiction = _required_text(jurisdiction, "jurisdiction")
    feed_url = _feed_url(base_url, jurisdiction, "atom.xml")
    ordered = _prepare(items, jurisdiction)
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        _element("title", f"{jurisdiction} public-record changes"),
        _element("id", feed_url),
        f'<link rel="self" href="{_xml(feed_url)}"/>',
        _element("updated", _iso(_updated(ordered))),
        f"<author>{_element('name', 'Sunlight on Government')}</author>",
        _element("generator", _GENERATOR),
    ]
    for entry in ordered:
        parts.extend(
            [
                "<entry>",
                _element("id", entry["guid"]),
                _element("title", _headline(entry)),
                _element("updated", _iso(entry["changed_at"])),
                f'<link rel="alternate" href="{_xml(entry["url"])}"/>',
                f'<category term="{_xml(entry["change"])}"/>',
                f'<summary type="text">{_xml(entry["summary"])}</summary>',
                "</entry>",
            ]
        )
    parts.append("</feed>")
    return "".join(parts)


def build_jurisdiction_feeds(
    items: Iterable[Mapping[str, Any]], *, base_url: str
) -> dict[str, dict[str, str]]:
    """Group diff items by jurisdiction and render one RSS and Atom feed each.

    Returns ``{slug: {"rss": <xml>, "atom": <xml>}}`` with slugs in sorted
    order.  Two jurisdictions that share a slug raise ValueError.
    """
    if isinstance(items, (str, bytes, bytearray, Mapping)) or not isinstance(items, Iterable):
        raise TypeError("items: must be an iterable of diff items")
    _http_url(base_url, "base_url")
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    names: dict[str, str] = {}
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise TypeError(f"items[{index}]: must be a mapping")
        name = _required_text(item.get("jurisdiction"), f"items[{index}].jurisdiction")
        slug = jurisdiction_slug(name)
        if names.setdefault(slug, name) != name:
            raise ValueError(
                f"jurisdictions {names[slug]!r} and {name!r} share the feed slug {slug!r}"
            )
        grouped.setdefault(slug, []).append(item)
    return {
        slug: {
            "rss": render_rss_feed(names[slug], grouped[slug], base_url=base_url),
            "atom": render_atom_feed(names[slug], grouped[slug], base_url=base_url),
        }
        for slug in sorted(grouped)
    }
