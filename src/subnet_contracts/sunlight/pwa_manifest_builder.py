"""Deterministic static-site PWA manifests and civic feed discovery maps.

The public entry points are :func:`build_pwa_manifest`,
:func:`build_feed_directory` and :func:`render_static_files`.  They produce the
files a zero-backend, mobile-friendly civic portal needs to be installable and
to advertise its public-record feeds:

* a W3C web app manifest (``manifest.webmanifest``);
* a notification-channel index (``feeds/channels.json``) mapping each channel
  (for example ``agendas`` or ``minutes``) to the feeds that publish it;
* a per-jurisdiction feed discovery map (``feeds/index.json`` plus one
  ``feeds/<jurisdiction>.json`` file per jurisdiction).

Outputs depend only on the inputs: lists are sorted, duplicates are rejected or
collapsed, and JSON is serialized with sorted keys and fixed separators so the
same records always yield byte-identical files.  Feeds are described by their
publishing body and record type only; no commentary or individual-level data is
produced.
"""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any, Iterable, Mapping

__all__ = ["build_pwa_manifest", "build_feed_directory", "render_static_files"]

DISPLAY_MODES = ("fullscreen", "standalone", "minimal-ui", "browser")
FEED_FORMATS = {
    "atom": "application/atom+xml",
    "json": "application/feed+json",
    "rss": "application/rss+xml",
}
ICON_MEDIA_TYPES = {
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}

_SLUG = re.compile(r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
_COLOR = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$")
_SIZE = re.compile(r"^([1-9][0-9]*)x([1-9][0-9]*)$")
_LANG = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    text = value.strip()
    if not text:
        raise ValueError(f"{field} must not be empty")
    return text


def _require_slug(value: Any, field: str) -> str:
    text = _require_text(value, field)
    if not _SLUG.match(text):
        raise ValueError(f"{field} must be a lowercase slug: {value!r}")
    return text


def _require_color(value: Any, field: str) -> str:
    text = _require_text(value, field).lower()
    if not _COLOR.match(text):
        raise ValueError(f"{field} must be a #rgb or #rrggbb hex color: {value!r}")
    return text


def _require_site_path(value: Any, field: str) -> str:
    """Validate a same-origin absolute path served by a static host."""
    text = _require_text(value, field)
    if not text.startswith("/") or text.startswith("//"):
        raise ValueError(f"{field} must be a same-origin path starting with '/': {value!r}")
    if any(segment == ".." for segment in text.split("?")[0].split("/")):
        raise ValueError(f"{field} must not contain '..' segments: {value!r}")
    if any(char.isspace() for char in text):
        raise ValueError(f"{field} must not contain whitespace: {value!r}")
    return text


def _require_feed_url(value: Any, field: str) -> str:
    text = _require_text(value, field)
    if text.startswith("https://"):
        if len(text) == len("https://") or any(char.isspace() for char in text):
            raise ValueError(f"{field} is not a valid https URL: {value!r}")
        return text
    return _require_site_path(text, field)


def _build_icon(icon: Mapping[str, Any], index: int) -> dict[str, str]:
    if not isinstance(icon, Mapping):
        raise TypeError(f"icons[{index}] must be a mapping")
    src = _require_site_path(icon.get("src"), f"icons[{index}].src")
    sizes = _require_text(icon.get("sizes"), f"icons[{index}].sizes")
    if sizes != "any":
        match = _SIZE.match(sizes)
        if not match or match.group(1) != match.group(2):
            raise ValueError(f"icons[{index}].sizes must be 'any' or square 'NxN': {sizes!r}")
    suffix = posixpath.splitext(src)[1].lower()
    if suffix not in ICON_MEDIA_TYPES:
        raise ValueError(f"icons[{index}].src must end in one of {sorted(ICON_MEDIA_TYPES)}: {src!r}")
    purpose = _require_text(icon.get("purpose", "any"), f"icons[{index}].purpose")
    if purpose not in ("any", "maskable", "monochrome"):
        raise ValueError(f"icons[{index}].purpose is not supported: {purpose!r}")
    return {"purpose": purpose, "sizes": sizes, "src": src, "type": ICON_MEDIA_TYPES[suffix]}


def _icon_sort_key(icon: Mapping[str, str]) -> tuple[int, str, str]:
    width = 0 if icon["sizes"] == "any" else int(icon["sizes"].split("x")[0])
    return (width, icon["purpose"], icon["src"])


def build_pwa_manifest(
    name: str,
    *,
    short_name: str | None = None,
    description: str | None = None,
    start_url: str = "/",
    scope: str | None = None,
    display: str = "standalone",
    theme_color: str = "#1f3a5f",
    background_color: str = "#ffffff",
    lang: str = "en",
    icons: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Return a deterministic web app manifest for a static civic portal.

    ``start_url`` and ``scope`` must be same-origin paths; ``start_url`` must
    lie within ``scope`` (which defaults to ``"/"``).  Icons are validated,
    given a media type derived from their extension, de-duplicated and sorted
    by size, purpose and path.  ``short_name`` defaults to ``name`` truncated to
    12 characters, the common home-screen label limit.
    """
    full_name = _require_text(name, "name")
    short = _require_text(short_name, "short_name") if short_name is not None else full_name[:12].rstrip()
    start = _require_site_path(start_url, "start_url")
    scope_path = _require_site_path(scope, "scope") if scope is not None else "/"
    if not scope_path.endswith("/"):
        scope_path += "/"
    if not (start + "/").startswith(scope_path):
        raise ValueError(f"start_url {start!r} must be within scope {scope_path!r}")
    if display not in DISPLAY_MODES:
        raise ValueError(f"display must be one of {DISPLAY_MODES}: {display!r}")
    language = _require_text(lang, "lang")
    if not _LANG.match(language):
        raise ValueError(f"lang must be a BCP 47 language tag: {lang!r}")

    unique_icons: dict[tuple[str, str, str], dict[str, str]] = {}
    for index, icon in enumerate(icons):
        built = _build_icon(icon, index)
        unique_icons[(built["src"], built["sizes"], built["purpose"])] = built

    manifest: dict[str, Any] = {
        "background_color": _require_color(background_color, "background_color"),
        "display": display,
        "icons": sorted(unique_icons.values(), key=_icon_sort_key),
        "lang": language,
        "name": full_name,
        "scope": scope_path,
        "short_name": short,
        "start_url": start,
        "theme_color": _require_color(theme_color, "theme_color"),
    }
    if description is not None:
        manifest["description"] = _require_text(description, "description")
    return manifest


def _build_feed(feed: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(feed, Mapping):
        raise TypeError(f"feeds[{index}] must be a mapping")
    feed_format = _require_text(feed.get("format", "rss"), f"feeds[{index}].format").lower()
    if feed_format not in FEED_FORMATS:
        raise ValueError(f"feeds[{index}].format must be one of {sorted(FEED_FORMATS)}: {feed_format!r}")
    channels = feed.get("channels")
    if isinstance(channels, str) or not isinstance(channels, Iterable):
        raise TypeError(f"feeds[{index}].channels must be a list of slugs")
    channel_set = {_require_slug(channel, f"feeds[{index}].channels") for channel in channels}
    if not channel_set:
        raise ValueError(f"feeds[{index}].channels must not be empty")
    return {
        "channels": sorted(channel_set),
        "feed_id": _require_slug(feed.get("feed_id"), f"feeds[{index}].feed_id"),
        "format": feed_format,
        "jurisdiction": _require_slug(feed.get("jurisdiction"), f"feeds[{index}].jurisdiction"),
        "title": _require_text(feed.get("title"), f"feeds[{index}].title"),
        "type": FEED_FORMATS[feed_format],
        "url": _require_feed_url(feed.get("url"), f"feeds[{index}].url"),
    }


def build_feed_directory(feeds: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build the notification-channel index and per-jurisdiction discovery map.

    Each feed is a mapping with ``feed_id`` and ``jurisdiction`` slugs, a
    ``title``, a ``url`` (same-origin path or ``https://`` URL), a ``format``
    (``rss``, ``atom`` or ``json``; default ``rss``) and a non-empty list of
    ``channels`` slugs.  Duplicate ``feed_id`` values raise ``ValueError``.

    Returns a dictionary with ``feed_count``, ``channels`` (channel -> sorted
    feed ids), and ``jurisdictions`` (jurisdiction -> ``channels`` it covers and
    its sorted ``feeds``).
    """
    if isinstance(feeds, (str, bytes, Mapping)) or not isinstance(feeds, Iterable):
        raise TypeError("feeds must be an iterable of mappings")
    by_id: dict[str, dict[str, Any]] = {}
    for index, feed in enumerate(feeds):
        built = _build_feed(feed, index)
        if built["feed_id"] in by_id:
            raise ValueError(f"duplicate feed_id: {built['feed_id']!r}")
        by_id[built["feed_id"]] = built

    channels: dict[str, list[str]] = {}
    jurisdictions: dict[str, dict[str, Any]] = {}
    for feed_id in sorted(by_id):
        feed = by_id[feed_id]
        entry = jurisdictions.setdefault(feed["jurisdiction"], {"channels": set(), "feeds": []})
        entry["channels"].update(feed["channels"])
        entry["feeds"].append({key: value for key, value in feed.items() if key != "jurisdiction"})
        for channel in feed["channels"]:
            channels.setdefault(channel, []).append(feed_id)

    return {
        "channels": {channel: channels[channel] for channel in sorted(channels)},
        "feed_count": len(by_id),
        "jurisdictions": {
            code: {"channels": sorted(jurisdictions[code]["channels"]), "feeds": jurisdictions[code]["feeds"]}
            for code in sorted(jurisdictions)
        },
    }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, separators=(",", ": ")) + "\n"


def render_static_files(manifest: Mapping[str, Any], directory: Mapping[str, Any]) -> dict[str, str]:
    """Serialize a manifest and feed directory into static-site JSON files.

    Returns a mapping of site-relative file path to canonical JSON text (sorted
    keys, two-space indent, trailing newline), with paths in sorted order.
    """
    files = {
        "feeds/channels.json": _canonical_json(directory["channels"]),
        "feeds/index.json": _canonical_json(
            {
                "feed_count": directory["feed_count"],
                "jurisdictions": {
                    code: {"channels": entry["channels"], "href": f"/feeds/{code}.json"}
                    for code, entry in directory["jurisdictions"].items()
                },
            }
        ),
        "manifest.webmanifest": _canonical_json(dict(manifest)),
    }
    for code, entry in directory["jurisdictions"].items():
        files[f"feeds/{code}.json"] = _canonical_json({"jurisdiction": code, **entry})
    return {path: files[path] for path in sorted(files)}
