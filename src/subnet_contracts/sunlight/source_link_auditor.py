"""Audit of official source links across generated Sunlight portal pages.

:func:`audit_source_links` takes the HTML pages of a portal build -- a mapping
of page name to text (or UTF-8 bytes) -- collects every ``<a href>`` that
points at an *official* government host and checks each distinct URL once
through an injected ``check`` callable.  No network access happens here: the
caller decides how a URL is fetched (``urllib``, a recorded fixture, ...).

Official hosts
--------------
A link is official when it is an absolute ``http``/``https`` URL whose host
equals one of ``official_domains`` or is a subdomain of one.  The default,
:data:`OFFICIAL_DOMAINS`, covers the ``gov``, ``mil`` and ``us`` top-level
domains.  Relative links, other schemes and other hosts are ignored.  The
fragment is dropped before checking because it is never sent to the server.

Checks
------
``check(url)`` must return a mapping with:

* ``status`` (required): the final HTTP status code (int in ``100..599``) or
  ``None`` when the request failed without a response;
* ``final_url`` (optional str): the URL reached after following redirects, or
  the ``Location`` of an unfollowed redirect;
* ``error`` (optional str): a description of a failed request.

An exception raised by ``check`` is recorded as a broken link; a malformed
return value raises :class:`TypeError` or :class:`ValueError`.

Each URL is classified as:

* ``"ok"``: a 2xx status at the original URL;
* ``"redirected"``: a 3xx status, or a 2xx status reached at a different URL.
  ``offsite`` is ``True`` when the redirect target is not an official host;
* ``"broken"``: any other status, no response, or a failing check.

The report lists every checked URL with the pages linking to it, plus one
finding per page and non-``ok`` URL.  ``ok`` is ``True`` only when there are
no findings.  Everything is sorted, so the same input and check results always
yield the same report.  Only the Python standard library is used.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit, urlunsplit

__all__ = [
    "LINK_STATUSES",
    "OFFICIAL_DOMAINS",
    "audit_source_links",
    "is_official_url",
]

LINK_OK = "ok"
LINK_REDIRECTED = "redirected"
LINK_BROKEN = "broken"
LINK_STATUSES = (LINK_OK, LINK_REDIRECTED, LINK_BROKEN)

OFFICIAL_DOMAINS = ("gov", "mil", "us")

CheckFn = Callable[[str], Mapping[str, Any]]


class _AnchorCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for name, value in attrs:
            if name == "href" and value:
                self.hrefs.append(value)


def _normalize_domains(domains: Iterable[str]) -> tuple[str, ...]:
    if isinstance(domains, str):
        raise TypeError("official_domains must be an iterable of strings, not a string")
    normalized = []
    for domain in domains:
        if not isinstance(domain, str) or not domain.strip(" ."):
            raise ValueError("official_domains entries must be non-empty strings")
        normalized.append(domain.strip(" .").lower())
    if not normalized:
        raise ValueError("official_domains must not be empty")
    return tuple(sorted(set(normalized)))


def _host(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    return host.rstrip(".")


def _host_is_official(host: str | None, domains: tuple[str, ...]) -> bool:
    if host is None:
        return False
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def is_official_url(url: str, official_domains: Iterable[str] = OFFICIAL_DOMAINS) -> bool:
    """Return whether ``url`` is an absolute http(s) URL on an official host."""
    return _host_is_official(_host(url.strip()), _normalize_domains(official_domains))


def _canonical(url: str) -> str:
    """Lower-case scheme and host, drop the fragment; keep path and query as is."""
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, ""))


def _page_text(name: Any, content: Any) -> str:
    if not isinstance(name, str) or not name:
        raise TypeError("page names must be non-empty strings")
    if isinstance(content, bytes):
        return content.decode("utf-8")
    if not isinstance(content, str):
        raise TypeError(f"page {name!r} content must be str or bytes")
    return content


def _official_links(text: str, domains: tuple[str, ...]) -> set[str]:
    collector = _AnchorCollector()
    collector.feed(text)
    collector.close()
    return {
        _canonical(href)
        for href in collector.hrefs
        if _host_is_official(_host(href.strip()), domains)
    }


def _validate_result(url: str, result: Any) -> tuple[int | None, str | None, str | None]:
    if not isinstance(result, Mapping):
        raise TypeError(f"check result for {url} must be a mapping")
    if "status" not in result:
        raise ValueError(f"check result for {url} is missing 'status'")
    status = result["status"]
    if status is not None:
        if isinstance(status, bool) or not isinstance(status, int):
            raise TypeError(f"check result status for {url} must be an int or None")
        if not 100 <= status <= 599:
            raise ValueError(f"check result status for {url} must be between 100 and 599: {status}")
    final_url = result.get("final_url")
    if final_url is not None and (not isinstance(final_url, str) or not final_url.strip()):
        raise TypeError(f"check result final_url for {url} must be a non-empty string or None")
    error = result.get("error")
    if error is not None and not isinstance(error, str):
        raise TypeError(f"check result error for {url} must be a string or None")
    return status, final_url.strip() if final_url else None, error


def _classify(url: str, status: int | None, final_url: str | None) -> str:
    if status is None:
        return LINK_BROKEN
    if 300 <= status <= 399:
        return LINK_REDIRECTED
    if not 200 <= status <= 299:
        return LINK_BROKEN
    if final_url is not None and _canonical(final_url) != url:
        return LINK_REDIRECTED
    return LINK_OK


def _check_link(url: str, check: CheckFn, domains: tuple[str, ...]) -> dict[str, Any]:
    try:
        result = check(url)
    except Exception as exc:  # a failing request is a broken link, not an audit failure
        status, final_url, error = None, None, f"{type(exc).__name__}: {exc}"
    else:
        status, final_url, error = _validate_result(url, result)
    classification = _classify(url, status, final_url)
    offsite = (
        classification == LINK_REDIRECTED
        and final_url is not None
        and not _host_is_official(_host(final_url), domains)
    )
    return {
        "url": url,
        "status": classification,
        "http_status": status,
        "final_url": final_url,
        "offsite": offsite,
        "error": error,
    }


def _message(link: dict[str, Any]) -> str:
    if link["status"] == LINK_REDIRECTED:
        target = link["final_url"] or "an unknown location"
        where = " to a non-official host" if link["offsite"] else ""
        return f"official source link redirects{where}: {link['url']} -> {target}"
    if link["http_status"] is not None:
        return f"official source link is broken (HTTP {link['http_status']}): {link['url']}"
    reason = link["error"] or "no response"
    return f"official source link is broken ({reason}): {link['url']}"


def audit_source_links(
    pages: Mapping[str, str | bytes],
    check: CheckFn,
    *,
    official_domains: Iterable[str] = OFFICIAL_DOMAINS,
) -> dict[str, Any]:
    """Check every official source link in ``pages`` and report broken or redirected ones."""
    if not isinstance(pages, Mapping):
        raise TypeError("pages must be a mapping of page name to HTML")
    if not callable(check):
        raise TypeError("check must be callable")
    domains = _normalize_domains(official_domains)

    linking_pages: dict[str, list[str]] = {}
    for name in sorted(pages):
        for url in sorted(_official_links(_page_text(name, pages[name]), domains)):
            linking_pages.setdefault(url, []).append(name)

    links = []
    findings = []
    for url in sorted(linking_pages):
        link = _check_link(url, check, domains)
        link["pages"] = linking_pages[url]
        links.append(link)
        if link["status"] != LINK_OK:
            message = _message(link)
            findings.extend(
                {"page": page, "url": url, "code": link["status"], "message": message}
                for page in link["pages"]
            )
    findings.sort(key=lambda finding: (finding["page"], finding["url"]))

    counts = {status: 0 for status in LINK_STATUSES}
    for link in links:
        counts[link["status"]] += 1
    return {
        "ok": not findings,
        "pages_scanned": len(pages),
        "links_checked": len(links),
        "counts": counts,
        "links": links,
        "findings": findings,
    }
