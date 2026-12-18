"""Deterministic URL permanence measurement for public document links.

The public entry point is :func:`evaluate_url_permanence`.  It reads a
longitudinal capture log -- repeated HTTP checks of the same document URLs --
and reports, per URL and in aggregate, how stable each link has been.  The
results feed the ``url_stability`` dimension of the 5-D Accessibility Index.
Only the recorded captures are measured; no judgement about the publishing
body is made.

Captures
--------
Each capture is a mapping with:

* ``url`` (required, non-empty str): the document URL that was requested;
* ``captured_at`` (required): timezone-aware :class:`datetime.datetime` or
  ISO-8601 string with an explicit offset (a trailing ``Z`` is accepted);
* ``status`` (required): the final HTTP status code (int in ``100..599``) or
  ``None`` when the request failed without a response (DNS, timeout, TLS);
* ``final_url`` (optional str): the URL reached after following redirects;
* ``sha256`` (optional str): hex SHA-256 digest of the response body.

A capture is *available* when its status is 2xx.  It is *redirected* when it
is available but ``final_url`` differs from ``url``, or when the final status
is itself 3xx.  Any other capture (4xx, 5xx, 1xx or no response) is *broken*.
Available and redirected captures are both *reachable*.  Content digests are
compared only between consecutive reachable captures that recorded one.

Per-URL classification
----------------------
Captures of one URL are ordered by ``captured_at``.  The URL is classified by
its latest capture and its history, in this order:

* ``"never_available"``: no capture was ever reachable;
* ``"rotted"``: the latest capture is broken after an earlier reachable one;
* ``"intermittent"``: the latest capture works but an earlier one was broken;
* ``"redirected"``: the latest capture works only through a redirect;
* ``"content_changed"``: always reachable at the original URL, but the body
  digest changed between captures;
* ``"stable"``: always reachable at the original URL with unchanged content
  (or no digest recorded).

Rates are fractions of all evaluated URLs rounded to six decimals, or ``None``
when the log is empty.  ``link_rot_rate`` counts URLs whose latest capture is
broken (``"rotted"`` plus ``"never_available"``).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

__all__ = ["evaluate_url_permanence"]

CAPTURE_AVAILABLE = "available"
CAPTURE_REDIRECTED = "redirected"
CAPTURE_BROKEN = "broken"

URL_STABLE = "stable"
URL_CONTENT_CHANGED = "content_changed"
URL_REDIRECTED = "redirected"
URL_INTERMITTENT = "intermittent"
URL_ROTTED = "rotted"
URL_NEVER_AVAILABLE = "never_available"
URL_STATUSES = (
    URL_STABLE,
    URL_CONTENT_CHANGED,
    URL_REDIRECTED,
    URL_INTERMITTENT,
    URL_ROTTED,
    URL_NEVER_AVAILABLE,
)

_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _parse_timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{field} is not a valid ISO-8601 timestamp: {value!r}") from None
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise TypeError(f"{field} must be a datetime or ISO-8601 string, got {type(value).__name__}")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset: {value!r}")
    return parsed.astimezone(timezone.utc)


def _format_utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _require_url(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _validate_status(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int or None")
    if not 100 <= value <= 599:
        raise ValueError(f"{field} must be between 100 and 599: {value}")
    return value


def _validate_sha256(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a hex string or None")
    digest = value.strip().lower()
    if not _SHA256_RE.fullmatch(digest):
        raise ValueError(f"{field} must be a 64-character hex SHA-256 digest")
    return digest


def _classify_capture(url: str, status: int | None, final_url: str | None) -> str:
    if status is None:
        return CAPTURE_BROKEN
    if 300 <= status <= 399:
        return CAPTURE_REDIRECTED
    if not 200 <= status <= 299:
        return CAPTURE_BROKEN
    if final_url is not None and final_url != url:
        return CAPTURE_REDIRECTED
    return CAPTURE_AVAILABLE


def _normalize_capture(index: int, capture: Any) -> dict[str, Any]:
    if not isinstance(capture, Mapping):
        raise TypeError(f"capture {index} must be a mapping")
    for key in ("url", "captured_at", "status"):
        if key not in capture:
            raise ValueError(f"capture {index} is missing {key!r}")
    url = _require_url(capture["url"], f"capture {index} url")
    final_url = capture.get("final_url")
    if final_url is not None:
        final_url = _require_url(final_url, f"capture {index} final_url")
    status = _validate_status(capture["status"], f"capture {index} status")
    return {
        "url": url,
        "captured_at": _parse_timestamp(capture["captured_at"], f"capture {index} captured_at"),
        "status": status,
        "final_url": final_url,
        "sha256": _validate_sha256(capture.get("sha256"), f"capture {index} sha256"),
        "outcome": _classify_capture(url, status, final_url),
    }


def _rate(count: int, total: int) -> float | None:
    return round(count / total, 6) if total else None


def _evaluate_url(url: str, captures: list[dict[str, Any]]) -> dict[str, Any]:
    outcomes = [capture["outcome"] for capture in captures]
    reachable = [outcome != CAPTURE_BROKEN for outcome in outcomes]

    digests = [
        capture["sha256"]
        for capture in captures
        if capture["sha256"] is not None and capture["outcome"] != CAPTURE_BROKEN
    ]
    content_changes = sum(1 for previous, current in zip(digests, digests[1:]) if previous != current)

    if not any(reachable):
        status = URL_NEVER_AVAILABLE
    elif not reachable[-1]:
        status = URL_ROTTED
    elif not all(reachable):
        status = URL_INTERMITTENT
    elif outcomes[-1] == CAPTURE_REDIRECTED:
        status = URL_REDIRECTED
    elif content_changes:
        status = URL_CONTENT_CHANGED
    else:
        status = URL_STABLE

    latest = captures[-1]
    return {
        "url": url,
        "status": status,
        "capture_count": len(captures),
        "reachable_count": sum(reachable),
        "reachability_rate": _rate(sum(reachable), len(captures)),
        "redirected_count": outcomes.count(CAPTURE_REDIRECTED),
        "broken_count": outcomes.count(CAPTURE_BROKEN),
        "content_changes": content_changes,
        "first_captured_at": _format_utc(captures[0]["captured_at"]),
        "last_captured_at": _format_utc(latest["captured_at"]),
        "latest_http_status": latest["status"],
        "latest_final_url": latest["final_url"] or url,
    }


def evaluate_url_permanence(captures: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Evaluate a capture log and report URL stability and link-rot rates.

    Returns a dictionary with ``url_count``, ``capture_count``, the observation
    window (``window_start``/``window_end``, ``None`` when empty),
    ``status_counts`` for every URL status, ``url_stability_rate`` (share of
    ``"stable"`` URLs), ``link_rot_rate`` and ``urls`` (per-URL results sorted
    by URL).  Two captures of the same URL at the same instant are rejected.
    """
    if isinstance(captures, Mapping) or isinstance(captures, (str, bytes, bytearray)):
        raise TypeError("captures must be an iterable of mappings")

    by_url: dict[str, list[dict[str, Any]]] = {}
    for index, capture in enumerate(captures):
        normalized = _normalize_capture(index, capture)
        by_url.setdefault(normalized["url"], []).append(normalized)

    results = []
    for url in sorted(by_url):
        ordered = sorted(by_url[url], key=lambda capture: capture["captured_at"])
        for previous, current in zip(ordered, ordered[1:]):
            if previous["captured_at"] == current["captured_at"]:
                raise ValueError(f"duplicate capture of {url!r} at {_format_utc(current['captured_at'])}")
        results.append(_evaluate_url(url, ordered))

    status_counts = {status: 0 for status in URL_STATUSES}
    for result in results:
        status_counts[result["status"]] += 1

    moments = [capture["captured_at"] for group in by_url.values() for capture in group]
    url_count = len(results)
    return {
        "url_count": url_count,
        "capture_count": len(moments),
        "window_start": _format_utc(min(moments)) if moments else None,
        "window_end": _format_utc(max(moments)) if moments else None,
        "status_counts": status_counts,
        "url_stability_rate": _rate(status_counts[URL_STABLE], url_count),
        "link_rot_rate": _rate(status_counts[URL_ROTTED] + status_counts[URL_NEVER_AVAILABLE], url_count),
        "urls": results,
    }
