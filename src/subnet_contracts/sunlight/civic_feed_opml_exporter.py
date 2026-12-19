"""Export a resident's civic feed subscriptions as an OPML 2.0 document.

A resident typically follows overlapping feeds from several levels of
government: a town council's agenda RSS, a county's Atom news feed, a state
legislature's hearing calendar (``.ics``) and federal rulemaking feeds.
:func:`export_civic_opml` bundles them into a single OPML 2.0 file that any
feed reader can import in one click.

Structure
---------
Feeds are grouped under one top-level ``<outline>`` per government tier, in
the fixed order of :data:`TIERS` (``local``, ``county``, ``state``,
``federal``).  Tiers without subscriptions are omitted.

* Atom and RSS feeds become ``type="rss"`` outlines with ``xmlUrl`` (OPML 2.0
  uses ``rss`` for every syndication format).
* iCalendar feeds become ``type="link"`` outlines with ``url``, the OPML 2.0
  convention for non-syndication resources.

Duplicates
----------
Overlapping subscriptions to the same URL are collapsed when they are
identical.  The same URL subscribed with different details (title, tier,
kind or site URL) is ambiguous and raises :class:`ValueError`.

Determinism
-----------
Within a tier feeds are sorted by case-folded title, then title, then URL, so
the output depends only on the set of subscriptions, not their order.  No
timestamps are emitted.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlsplit

__all__ = [
    "FEED_KINDS",
    "TIERS",
    "FeedSubscription",
    "export_civic_opml",
]

TIERS: tuple[str, ...] = ("local", "county", "state", "federal")
FEED_KINDS: tuple[str, ...] = ("atom", "rss", "ics")

OPML_DOCS_URL = "http://opml.org/spec2.opml"

_TIER_LABELS = {
    "local": "Local",
    "county": "County",
    "state": "State",
    "federal": "Federal",
}
_FEED_SCHEMES = frozenset({"http", "https"})
_ICS_SCHEMES = frozenset({"http", "https", "webcal"})
# Characters XML 1.0 forbids even when escaped (U+FFFE and U+FFFF included).
_XML_INVALID = re.compile("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f" + chr(0xFFFE) + chr(0xFFFF) + "]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\"<>\\^`{|}]")


def _check_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    if _XML_INVALID.search(value):
        raise ValueError(f"{field} contains characters not allowed in XML")
    return value.strip()


def _check_url(value: object, field: str, schemes: frozenset[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    url = value.strip()
    if _URL_UNSAFE.search(url):
        raise ValueError(f"{field} contains unsafe characters: {url!r}")
    parts = urlsplit(url)
    if parts.scheme.lower() not in schemes or not parts.netloc:
        allowed = ", ".join(sorted(schemes))
        raise ValueError(f"{field} must be an absolute URL with scheme {allowed}: {url!r}")
    return url


@dataclass(frozen=True)
class FeedSubscription:
    """One civic feed a resident subscribes to.

    ``tier`` is one of :data:`TIERS` and ``kind`` one of :data:`FEED_KINDS`
    (both case-insensitive).  ``url`` must be an absolute ``http``/``https``
    URL; ``ics`` feeds may also use ``webcal``.  ``html_url`` optionally points
    at the human-readable page the feed belongs to.  Text fields are stripped
    and tier/kind are normalised to lower case.
    """

    title: str
    url: str
    tier: str
    kind: str = "rss"
    html_url: str | None = None

    def __post_init__(self) -> None:
        title = _check_text(self.title, "title")
        tier = _check_text(self.tier, "tier").lower()
        if tier not in TIERS:
            raise ValueError(f"tier must be one of {TIERS}: {self.tier!r}")
        kind = _check_text(self.kind, "kind").lower()
        if kind not in FEED_KINDS:
            raise ValueError(f"kind must be one of {FEED_KINDS}: {self.kind!r}")
        schemes = _ICS_SCHEMES if kind == "ics" else _FEED_SCHEMES
        url = _check_url(self.url, "url", schemes)
        html_url = None
        if self.html_url is not None:
            html_url = _check_url(self.html_url, "html_url", _FEED_SCHEMES)
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "tier", tier)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "url", url)
        object.__setattr__(self, "html_url", html_url)


def _dedupe(subscriptions: Iterable[FeedSubscription]) -> list[FeedSubscription]:
    by_url: dict[str, FeedSubscription] = {}
    for sub in subscriptions:
        if not isinstance(sub, FeedSubscription):
            raise TypeError(f"expected FeedSubscription, got {type(sub).__name__}")
        existing = by_url.setdefault(sub.url, sub)
        if existing != sub:
            raise ValueError(f"conflicting subscriptions for the same url: {sub.url!r}")
    return list(by_url.values())


def _feed_outline(parent: ET.Element, sub: FeedSubscription) -> None:
    attrs = {"text": sub.title, "title": sub.title}
    if sub.kind == "ics":
        attrs["type"] = "link"
        attrs["url"] = sub.url
    else:
        attrs["type"] = "rss"
        attrs["version"] = "ATOM" if sub.kind == "atom" else "RSS"
        attrs["xmlUrl"] = sub.url
    if sub.html_url is not None:
        attrs["htmlUrl"] = sub.html_url
    ET.SubElement(parent, "outline", attrs)


def export_civic_opml(
    subscriptions: Iterable[FeedSubscription],
    *,
    title: str = "Sunlight Civic Feeds",
) -> str:
    """Render ``subscriptions`` as an OPML 2.0 document grouped by tier.

    Returns the document as a string starting with an XML declaration.
    Raises :class:`ValueError` when there are no subscriptions (OPML 2.0
    requires at least one outline in ``<body>``), when ``title`` is empty or
    when the same URL is subscribed with conflicting details.
    """
    doc_title = _check_text(title, "title")
    feeds = _dedupe(subscriptions)
    if not feeds:
        raise ValueError("at least one subscription is required")

    root = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = doc_title
    ET.SubElement(head, "docs").text = OPML_DOCS_URL
    body = ET.SubElement(root, "body")

    for tier in TIERS:
        tier_feeds = sorted(
            (sub for sub in feeds if sub.tier == tier),
            key=lambda sub: (sub.title.casefold(), sub.title, sub.url),
        )
        if not tier_feeds:
            continue
        label = _TIER_LABELS[tier]
        group = ET.SubElement(body, "outline", {"text": label, "title": label})
        for sub in tier_feeds:
            _feed_outline(group, sub)

    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
