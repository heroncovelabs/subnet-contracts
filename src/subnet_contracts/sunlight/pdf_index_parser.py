"""Extract dated agenda, minutes and packet PDF links from municipal index pages.

Many municipalities publish meeting records as a plain HTML directory page
that links to one PDF per agenda, set of minutes or meeting packet.
:func:`extract_pdf_links` turns such a page into a deterministic inventory::

    {"url": str, "kind": "agenda" | "minutes" | "packet" | "other",
     "date": "YYYY-MM-DD" | None, "text": str}

- ``url`` is absolute: relative hrefs are resolved against the page URL, or
  against the page's ``<base href>`` when one is present. Fragments are
  dropped and the scheme and host are lowercased, so links that differ only
  in those respects are deduplicated into one entry.
- ``kind`` is taken from keywords in the link text, falling back to the URL
  path. "minutes" wins over "packet", which wins over "agenda", so an
  "Agenda Packet" is a packet.
- ``date`` is the first valid calendar date found in the link text, falling
  back to the URL path. Numeric (``2026-03-04``, ``20260304``,
  ``03/04/2026``) and written (``March 4, 2026``, ``4 Mar 2026``) forms are
  recognised; impossible dates such as ``2026-02-30`` are ignored.
- ``text`` is the link text with whitespace collapsed.

Only ``http`` and ``https`` links whose path ends in ``.pdf`` are kept.
Entries are sorted by date (undated last), then kind, then URL, so the same
page always yields the same inventory. Only the standard library is used.
"""
from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

__all__ = ["KINDS", "extract_pdf_links"]

KINDS = ("agenda", "minutes", "packet", "other")
# Checked in priority order: the first kind named in the text wins.
_KIND_PRIORITY = ("minutes", "packet", "agenda")

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"), ("feb", "february"), ("mar", "march"),
            ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
            ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
            ("nov", "november"), ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_SEP = r"[-_./ ]"
# Each pattern yields named groups ``y``, ``m`` and ``d``; ``m`` may be a name.
_DATE_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"(?<!\d)(?P<y>\d{{4}})(?P<s>{_SEP})(?P<m>\d{{1,2}})(?P=s)(?P<d>\d{{1,2}})(?!\d)",
        rf"(?<!\d)(?P<m>\d{{1,2}})(?P<s>{_SEP})(?P<d>\d{{1,2}})(?P=s)(?P<y>\d{{4}})(?!\d)",
        r"(?<!\d)(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})(?!\d)",
        rf"(?<![a-z])(?P<m>{_MONTH})\.?[ _-]*(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?[ _-]*(?P<y>\d{{4}})(?!\d)",
        rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[ _-]*(?P<m>{_MONTH})\.?,?[ _-]*(?P<y>\d{{4}})(?!\d)",
    )
)


class _AnchorCollector(HTMLParser):
    """Collect ``(href, text)`` pairs and the first ``<base href>``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.base_href: str | None = None
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "base" and self.base_href is None:
            self.base_href = dict(attrs).get("href")
        elif tag == "a":
            self._close_anchor()
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._close_anchor()

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def close(self) -> None:
        super().close()
        self._close_anchor()

    def _close_anchor(self) -> None:
        if self._href is not None:
            self.anchors.append((self._href, " ".join("".join(self._text).split())))
        self._href = None
        self._text = []


def _normalize_url(href: str, base: str) -> str | None:
    """Resolve ``href`` against ``base``; return it if it is an http(s) PDF link."""
    parts = urlsplit(urljoin(base, href.strip()))
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    if not parts.path.lower().endswith(".pdf"):
        return None
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, "")
    )


def _find_date(text: str) -> str | None:
    """Return the earliest valid date in ``text`` as ISO ``YYYY-MM-DD``."""
    found: list[tuple[int, str]] = []
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            month = match["m"]
            month_number = _MONTHS[month.lower()] if month.isalpha() else int(month)
            try:
                day = date(int(match["y"]), month_number, int(match["d"]))
            except ValueError:
                continue
            found.append((match.start(), day.isoformat()))
            break
    return min(found)[1] if found else None


def _find_kind(text: str) -> str | None:
    lowered = text.lower()
    return next((kind for kind in _KIND_PRIORITY if kind in lowered), None)


def extract_pdf_links(html: str, base_url: str) -> list[dict]:
    """Return the deduplicated, dated PDF link inventory of an index page.

    ``base_url`` is the address the page was fetched from. See the module
    docstring for the entry shape and ordering. When one PDF is linked more
    than once, the entry keeps the first non-empty text, and the kind and date
    of the first link that provides them.
    """
    if not isinstance(html, str):
        raise TypeError("html: must be a string")
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("base_url: must be a non-empty string")

    collector = _AnchorCollector()
    collector.feed(html)
    collector.close()
    base = base_url.strip()
    if collector.base_href and collector.base_href.strip():
        base = urljoin(base, collector.base_href.strip())

    by_url: dict[str, dict] = {}
    for href, text in collector.anchors:
        url = _normalize_url(href, base)
        if url is None:
            continue
        path = unquote(urlsplit(url).path)
        entry = {
            "url": url,
            "kind": _find_kind(text) or _find_kind(path),
            "date": _find_date(text) or _find_date(path),
            "text": text,
        }
        seen = by_url.setdefault(url, entry)
        for field in ("kind", "date", "text"):
            if not seen[field]:
                seen[field] = entry[field]

    for entry in by_url.values():
        entry["kind"] = entry["kind"] or "other"
    return sorted(
        by_url.values(),
        key=lambda e: (e["date"] is None, e["date"] or "", KINDS.index(e["kind"]), e["url"]),
    )
