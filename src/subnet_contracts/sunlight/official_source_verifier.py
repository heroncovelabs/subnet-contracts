"""Verify that civic records cite official government sources.

:func:`verify_official_sources` checks each civic record -- a mapping with a
``source_url`` and a ``captured_at`` capture timestamp -- and returns one
:class:`SourceCheckResult` per record, in input order.

Official hosts
--------------
A source is official when it is an absolute ``http``/``https`` URL whose host
equals one of the allowlisted domains or is a subdomain of one.  The default
allowlist, :data:`OFFICIAL_DOMAINS`, covers the ``gov`` and ``us`` top-level
domains, the pilot state domains (``ny.gov``, ``sc.gov``, ``fl.gov``,
``wy.gov``) and the hosted agenda platforms ``legistar.com`` and
``civicplus.com``.  Municipalities publishing on other domains are allowed by
passing them as ``extra_domains``.

Social-media and blog hosts (:data:`SOCIAL_MEDIA_DOMAINS`,
:data:`BLOG_DOMAINS`) are always rejected, even when listed in
``extra_domains``: a repost is never the official record.

Issues
------
Each result lists issue codes, sorted:

* ``"missing_source_url"``: no ``source_url``, or a blank one;
* ``"invalid_url"``: not an absolute ``http``/``https`` URL with a host;
* ``"social_media"`` / ``"blog"``: the host is a social-media or blog site;
* ``"non_official_domain"``: any other host outside the allowlist;
* ``"missing_captured_at"``: no ``captured_at``, or a blank one;
* ``"invalid_captured_at"``: ``captured_at`` is neither a :class:`datetime`
  nor an ISO 8601 string.

A result is ``ok`` only when it has no issues.  Only the Python standard
library is used and no network access happens.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "BLOG_DOMAINS",
    "ISSUE_CODES",
    "OFFICIAL_DOMAINS",
    "SOCIAL_MEDIA_DOMAINS",
    "SourceCheckResult",
    "verify_official_sources",
]

OFFICIAL_DOMAINS: tuple[str, ...] = (
    "gov",
    "us",
    "ny.gov",
    "sc.gov",
    "fl.gov",
    "wy.gov",
    "legistar.com",
    "civicplus.com",
)

SOCIAL_MEDIA_DOMAINS: tuple[str, ...] = (
    "facebook.com",
    "fb.com",
    "instagram.com",
    "linkedin.com",
    "nextdoor.com",
    "reddit.com",
    "threads.net",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "youtu.be",
    "youtube.com",
)

BLOG_DOMAINS: tuple[str, ...] = (
    "blogger.com",
    "blogspot.com",
    "medium.com",
    "substack.com",
    "tumblr.com",
    "wordpress.com",
)

MISSING_SOURCE_URL = "missing_source_url"
INVALID_URL = "invalid_url"
SOCIAL_MEDIA = "social_media"
BLOG = "blog"
NON_OFFICIAL_DOMAIN = "non_official_domain"
MISSING_CAPTURED_AT = "missing_captured_at"
INVALID_CAPTURED_AT = "invalid_captured_at"
ISSUE_CODES: tuple[str, ...] = (
    MISSING_SOURCE_URL,
    INVALID_URL,
    SOCIAL_MEDIA,
    BLOG,
    NON_OFFICIAL_DOMAIN,
    MISSING_CAPTURED_AT,
    INVALID_CAPTURED_AT,
)


@dataclass(frozen=True)
class SourceCheckResult:
    """Outcome of checking one record's source citation and capture timestamp."""

    record_id: str
    source_url: str | None
    host: str | None
    official: bool
    issues: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


def _normalize_domains(domains: Iterable[str]) -> tuple[str, ...]:
    if isinstance(domains, str):
        raise TypeError("extra_domains must be an iterable of strings, not a string")
    normalized = set()
    for domain in domains:
        if not isinstance(domain, str) or not domain.strip(" ."):
            raise ValueError("extra_domains entries must be non-empty strings")
        normalized.add(domain.strip(" .").lower())
    return tuple(sorted(normalized))


def _host(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    return host.rstrip(".") or None


def _matches(host: str, domains: Iterable[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _url_issues(host: str, allowlist: tuple[str, ...]) -> list[str]:
    if _matches(host, SOCIAL_MEDIA_DOMAINS):
        return [SOCIAL_MEDIA]
    if _matches(host, BLOG_DOMAINS):
        return [BLOG]
    if not _matches(host, allowlist):
        return [NON_OFFICIAL_DOMAIN]
    return []


def _timestamp_issues(captured_at: Any) -> list[str]:
    if captured_at is None or (isinstance(captured_at, str) and not captured_at.strip()):
        return [MISSING_CAPTURED_AT]
    if isinstance(captured_at, datetime):
        return []
    if not isinstance(captured_at, str):
        return [INVALID_CAPTURED_AT]
    text = captured_at.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return [INVALID_CAPTURED_AT]
    return []


def _check_record(index: int, record: Any, allowlist: tuple[str, ...]) -> SourceCheckResult:
    if not isinstance(record, Mapping):
        raise TypeError(f"record {index} must be a mapping")
    record_id = record.get("id")
    record_id = str(index) if record_id is None else str(record_id)

    issues: list[str] = []
    source_url = record.get("source_url")
    host = None
    if source_url is not None and not isinstance(source_url, str):
        raise TypeError(f"record {record_id} source_url must be a string or None")
    if source_url is None or not source_url.strip():
        source_url = None
        issues.append(MISSING_SOURCE_URL)
    else:
        source_url = source_url.strip()
        host = _host(source_url)
        if host is None:
            issues.append(INVALID_URL)
        else:
            issues.extend(_url_issues(host, allowlist))
    official = host is not None and not issues

    issues.extend(_timestamp_issues(record.get("captured_at")))
    return SourceCheckResult(
        record_id=record_id,
        source_url=source_url,
        host=host,
        official=official,
        issues=tuple(sorted(issues)),
    )


def verify_official_sources(
    records: Iterable[Mapping[str, Any]],
    *,
    extra_domains: Iterable[str] | None = None,
) -> list[SourceCheckResult]:
    """Check that every record cites an allowlisted official source with a capture time."""
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError("records must be an iterable of record mappings")
    allowlist = OFFICIAL_DOMAINS
    if extra_domains is not None:
        allowlist = tuple(sorted(set(OFFICIAL_DOMAINS) | set(_normalize_domains(extra_domains))))
    return [_check_record(index, record, allowlist) for index, record in enumerate(records)]
