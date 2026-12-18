"""Static digests, feeds and push payloads for verified civic diff events.

Sunlight on Government publishes changes to public records.  This module turns
*verified civic diff events* into four deterministic, portable outputs:

* :func:`render_civic_html` emits a single responsive, self-contained HTML
  digest.  It has no scripts, no external stylesheets and no remote assets;
  every piece of text passes through :func:`html.escape`.
* :func:`render_civic_atom` emits an RFC 4287 Atom feed.
* :func:`render_civic_rss` emits an RSS 2.0 feed.
* :func:`build_push_notifications` emits JSON payloads for PWA web-push
  notifications (``ServiceWorkerRegistration.showNotification`` options).

A civic diff event is a mapping with these keys::

    jurisdiction   non-empty string, e.g. "Springfield"
    body           non-empty string, the public body, e.g. "City Council"
    record_type    non-empty string, e.g. "ordinance"
    record_id      non-empty string, e.g. "ORD-2026-014"
    change_kind    "added", "removed" or "modified"
    field          optional string naming the changed field
    before, after  optional int, float, string or None
    observed_at    ISO 8601 timestamp with a UTC offset
    source_url     HTTP(S) URL of the public record
    verification   {"status": "verified", "content_sha256": <64 hex chars>}

Events whose verification status is not ``"verified"`` are left out.  The
outputs measure records objectively: free-text ``before``/``after`` values are
never reproduced (they may contain personal names or commentary); only their
character lengths are reported, and numeric values are reported with their
delta.  Unknown keys are ignored.

Identical events appear once.  Entry IDs are content hashes and feed dates are
derived from the evidence, so the same input always yields byte-identical
output.  Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as _xml_escape

__all__ = [
    "render_civic_html",
    "render_civic_atom",
    "render_civic_rss",
    "build_push_notifications",
]

CHANGE_KINDS = ("added", "removed", "modified")
PUSH_PAYLOAD_MAX_BYTES = 4096
_ID_PREFIX = "urn:sha256:"
_GENERATOR = "Sunlight on Government civic feed builder"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_TEXT_KEYS = ("jurisdiction", "body", "record_type", "record_id")
_PUSH_TITLE_MAX = 100
_PUSH_BODY_MAX = 240

_STYLE = (
    "*{box-sizing:border-box;}"
    "body{font-family:system-ui,sans-serif;margin:0 auto;padding:1rem;"
    "max-width:60rem;line-height:1.45;color:#1f2933;background:#fff;}"
    "h1{font-size:1.6rem;}h2{font-size:1.2rem;margin-top:2rem;}"
    "table{border-collapse:collapse;width:100%;}"
    "th,td{border:1px solid #cbd2d9;padding:.4rem;text-align:left;}"
    ".events{list-style:none;padding:0;}"
    ".event{border-left:4px solid #7b8794;padding:.5rem 1rem;margin:1rem 0;"
    "overflow-wrap:anywhere;}"
    ".kind{font-weight:700;text-transform:uppercase;margin-right:.5rem;}"
    "time,.hash{color:#52606d;font-size:.9rem;}"
    ".hash{font-family:monospace;}"
    "@media (max-width:40rem){body{padding:.5rem;}th,td{padding:.25rem;}}"
)
_CSP = "default-src 'none'; style-src 'unsafe-inline'"


# --------------------------------------------------------------------------
# Normalisation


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


def _value(value: Any, label: str) -> int | float | str | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label}: must be a number, a string or None")
    if not math.isfinite(value):
        raise ValueError(f"{label}: must be finite")
    return value


def _is_verified(event: Mapping[str, Any], label: str) -> bool:
    verification = event.get("verification")
    if not isinstance(verification, Mapping):
        return False
    if verification.get("status") != "verified":
        return False
    digest = verification.get("content_sha256")
    if not (
        isinstance(digest, str)
        and len(digest) == 64
        and all(char in "0123456789abcdef" for char in digest)
    ):
        raise ValueError(
            f"{label}.verification.content_sha256: must be 64 lowercase hex characters"
        )
    return True


def _normalize_event(event: Any, label: str) -> dict[str, Any] | None:
    """Validate ``event``; return its public form, or None if unverified."""
    if not isinstance(event, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    if not _is_verified(event, label):
        return None
    normalized: dict[str, Any] = {
        key: _required_text(event.get(key), f"{label}.{key}") for key in _TEXT_KEYS
    }
    kind = event.get("change_kind")
    if kind not in CHANGE_KINDS:
        raise ValueError(f"{label}.change_kind: must be one of {', '.join(CHANGE_KINDS)}")
    field = event.get("field", "")
    if field is None:
        field = ""
    if not isinstance(field, str):
        raise ValueError(f"{label}.field: must be a string")
    normalized.update(
        change_kind=kind,
        field=field.strip(),
        before=_value(event.get("before"), f"{label}.before"),
        after=_value(event.get("after"), f"{label}.after"),
        observed_at=_iso(_timestamp(event.get("observed_at"), f"{label}.observed_at")),
        source_url=_http_url(event.get("source_url"), f"{label}.source_url"),
        content_sha256=event["verification"]["content_sha256"],
    )
    canonical = json.dumps(
        normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    normalized["event_id"] = (
        _ID_PREFIX + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    )
    return normalized


def _prepare(events: Any) -> tuple[list[dict[str, Any]], int]:
    """Return verified, de-duplicated, ordered events and the excluded count."""
    if isinstance(events, (str, bytes, bytearray)) or not isinstance(events, Sequence):
        raise TypeError("events: must be a sequence of civic diff events")
    unique: dict[str, dict[str, Any]] = {}
    excluded = 0
    for index, event in enumerate(events):
        normalized = _normalize_event(event, f"events[{index}]")
        if normalized is None:
            excluded += 1
        else:
            unique.setdefault(normalized["event_id"], normalized)
    ordered = sorted(
        unique.values(), key=lambda item: (item["observed_at"], item["event_id"])
    )
    return ordered, excluded


def _latest(events: list[dict[str, Any]]) -> datetime:
    if not events:
        return _EPOCH
    return _timestamp(events[-1]["observed_at"], "observed_at")


# --------------------------------------------------------------------------
# Objective wording


def _number(value: int | float) -> str:
    return str(value) if isinstance(value, int) else format(value, ".12g")


def _describe(value: int | float | str | None) -> str:
    if value is None:
        return "absent"
    if isinstance(value, str):
        return f"{len(value)} characters"
    return _number(value)


def _measurement(event: Mapping[str, Any]) -> str:
    """Describe the change by measurable quantities only."""
    before, after = event["before"], event["after"]
    text = f"{_describe(before)} → {_describe(after)}"
    if isinstance(before, (int, float)) and isinstance(after, (int, float)):
        delta = after - before
        text += f" (change {'+' if delta > 0 else ''}{_number(delta)})"
    elif isinstance(before, str) and isinstance(after, str):
        delta = len(after) - len(before)
        text += f" (change {'+' if delta > 0 else ''}{delta} characters)"
    return text


def _title(event: Mapping[str, Any]) -> str:
    title = (
        f'{event["jurisdiction"]} · {event["body"]}: '
        f'{event["record_type"]} {event["record_id"]} {event["change_kind"]}'
    )
    if event["field"]:
        title += f' [{event["field"]}]'
    return title


def _summary(event: Mapping[str, Any]) -> str:
    return (
        f'{_title(event)}. Value: {_measurement(event)}. '
        f'Observed {event["observed_at"]}. '
        f'Verified content SHA-256 {event["content_sha256"]}.'
    )


# --------------------------------------------------------------------------
# HTML


def _html_event(event: Mapping[str, Any]) -> str:
    e = html.escape
    return (
        f'<li class="event" id="{e(event["event_id"])}">'
        f'<span class="kind">{e(event["change_kind"])}</span>'
        f'<strong>{e(event["record_type"])} {e(event["record_id"])}</strong>'
        + (f' <code>{e(event["field"])}</code>' if event["field"] else "")
        + f'<p>{e(event["jurisdiction"])} · {e(event["body"])}</p>'
        f'<p>Value: {e(_measurement(event))}</p>'
        f'<p><time datetime="{e(event["observed_at"])}">{e(event["observed_at"])}</time>'
        f' · <a href="{e(event["source_url"])}" rel="noopener noreferrer">Public record</a></p>'
        f'<p class="hash">SHA-256 {e(event["content_sha256"])}</p>'
        "</li>"
    )


def _html_counts(caption: str, counts: Counter) -> str:
    e = html.escape
    rows = "".join(
        f"<tr><td>{e(name)}</td><td>{count}</td></tr>"
        for name, count in sorted(counts.items())
    )
    return (
        f"<table><caption>{e(caption)}</caption>"
        f"<thead><tr><th scope=\"col\">{e(caption)}</th><th scope=\"col\">Events</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def render_civic_html(events: Sequence[Mapping[str, Any]], *, title: str) -> str:
    """Render verified civic diff events as a self-contained HTML digest."""
    title = _required_text(title, "title")
    ordered, excluded = _prepare(events)
    e = html.escape
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta http-equiv="Content-Security-Policy" content="{e(_CSP)}">',
        f'<meta name="generator" content="{e(_GENERATOR)}">',
        f"<title>{e(title)}</title><style>{_STYLE}</style></head>",
        f"<body><main><h1>{e(title)}</h1>",
        f"<p>{len(ordered)} verified events; {excluded} unverified events excluded.</p>",
    ]
    if ordered:
        parts.append(f'<p>Latest observation: {e(ordered[-1]["observed_at"])}</p>')
        parts.append("<h2>Summary</h2>")
        parts.append(
            _html_counts("Change kind", Counter(ev["change_kind"] for ev in ordered))
        )
        parts.append(
            _html_counts("Jurisdiction", Counter(ev["jurisdiction"] for ev in ordered))
        )
        parts.append('<h2>Events</h2><ol class="events">')
        parts.extend(_html_event(event) for event in ordered)
        parts.append("</ol>")
    else:
        parts.append("<p>No verified events.</p>")
    parts.append("</main></body></html>")
    return "".join(parts)


# --------------------------------------------------------------------------
# XML feeds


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


def render_civic_atom(
    events: Sequence[Mapping[str, Any]], *, feed_title: str, feed_link: str
) -> str:
    """Render verified civic diff events as an RFC 4287 Atom feed.

    ``feed_link`` (an HTTP(S) URL) is also the feed ID.  The feed's
    ``updated`` date is the latest observation, or the Unix epoch when empty.
    """
    feed_title = _required_text(feed_title, "feed_title")
    feed_link = _http_url(feed_link, "feed_link")
    ordered, _ = _prepare(events)
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        _element("title", feed_title),
        _element("id", feed_link),
        f'<link rel="self" href="{_xml(feed_link)}"/>',
        _element("updated", _iso(_latest(ordered))),
        f"<author>{_element('name', 'Sunlight on Government')}</author>",
        _element("generator", _GENERATOR),
    ]
    for event in reversed(ordered):
        parts.extend(
            [
                "<entry>",
                _element("id", event["event_id"]),
                _element("title", _title(event)),
                _element("updated", event["observed_at"]),
                f'<link rel="alternate" href="{_xml(event["source_url"])}"/>',
                f'<category term="{_xml(event["change_kind"])}"/>',
                f'<summary type="text">{_xml(_summary(event))}</summary>',
                "</entry>",
            ]
        )
    parts.append("</feed>")
    return "".join(parts)


def render_civic_rss(
    events: Sequence[Mapping[str, Any]],
    *,
    channel_title: str,
    channel_link: str,
    description: str,
) -> str:
    """Render verified civic diff events as an RSS 2.0 feed."""
    channel_title = _required_text(channel_title, "channel_title")
    channel_link = _http_url(channel_link, "channel_link")
    description = _required_text(description, "description")
    ordered, _ = _prepare(events)
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0"><channel>',
        _element("title", channel_title),
        _element("link", channel_link),
        _element("description", description),
        _element("lastBuildDate", format_datetime(_latest(ordered), usegmt=True)),
        _element("generator", _GENERATOR),
    ]
    for event in reversed(ordered):
        observed = _timestamp(event["observed_at"], "observed_at")
        parts.extend(
            [
                "<item>",
                _element("title", _title(event)),
                _element("link", event["source_url"]),
                _element("description", _summary(event)),
                _element("category", event["change_kind"]),
                f'<guid isPermaLink="false">{_xml(event["event_id"])}</guid>',
                _element("pubDate", format_datetime(observed, usegmt=True)),
                "</item>",
            ]
        )
    parts.append("</channel></rss>")
    return "".join(parts)


# --------------------------------------------------------------------------
# Web push


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_push_notifications(events: Sequence[Mapping[str, Any]]) -> list[str]:
    """Build one web-push JSON payload per verified event, oldest first.

    Each payload holds Notification options (``title``, ``body``, ``tag``,
    ``timestamp`` in milliseconds, ``lang``) plus a ``data`` object with the
    record URL and hashes.  Payloads are canonical JSON; a ValueError is
    raised if one would exceed :data:`PUSH_PAYLOAD_MAX_BYTES`.
    """
    ordered, _ = _prepare(events)
    payloads = []
    for event in ordered:
        observed = _timestamp(event["observed_at"], "observed_at")
        payload = {
            "title": _clip(_title(event), _PUSH_TITLE_MAX),
            "body": _clip(f"Value: {_measurement(event)}", _PUSH_BODY_MAX),
            "tag": event["event_id"],
            "timestamp": int(observed.timestamp()) * 1000,
            "lang": "en",
            "data": {
                "url": event["source_url"],
                "event_id": event["event_id"],
                "change_kind": event["change_kind"],
                "content_sha256": event["content_sha256"],
            },
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        if len(encoded.encode("utf-8")) > PUSH_PAYLOAD_MAX_BYTES:
            raise ValueError(
                f"push payload for {event['event_id']} exceeds "
                f"{PUSH_PAYLOAD_MAX_BYTES} bytes"
            )
        payloads.append(encoded)
    return payloads
