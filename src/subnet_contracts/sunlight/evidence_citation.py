"""Verifiable public-record citation cards.

:func:`build_citation_card` records where a public record was fetched from
(``official_url``), when (``retrieved_at_utc``), what was received
(``content_sha256``), which period the record describes
(``observation_window``) and how the fetch went (``fetch_status_badge``).
Each card carries a ``citation_id`` derived from its canonical JSON form, so
a reader holding the same record bytes can re-derive and check every field.

:func:`render_citation_markdown` and :func:`render_citation_html` render a
card deterministically: the same card always produces byte-identical output.
Cards only describe how a record was observed; they carry no commentary.

Only the Python standard library is used.  No wall-clock time or network
access is consulted: every timestamp is supplied by the caller.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = ["build_citation_card", "render_citation_markdown", "render_citation_html"]

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~])")
_CARD_KEYS = frozenset(
    {
        "citation_id",
        "title",
        "official_url",
        "retrieved_at_utc",
        "content_sha256",
        "observation_window",
        "http_status",
        "fetch_status_badge",
    }
)


def _fetch_status_badge(http_status: int | None) -> str:
    """Map an HTTP status code (``None`` when no response) to a badge label."""
    if http_status is None:
        return "unreachable"
    if 200 <= http_status <= 299:
        return "ok"
    if 300 <= http_status <= 399:
        return "redirect"
    if http_status in (404, 410):
        return "not-found"
    if 400 <= http_status <= 499:
        return "client-error"
    if 500 <= http_status <= 599:
        return "server-error"
    return "informational"


def _check_url(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("official_url: must be a non-empty string")
    if any(char.isspace() or char in '<>"' or ord(char) < 0x20 for char in value):
        raise ValueError("official_url: must not contain whitespace, quotes or angle brackets")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("official_url: must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("official_url: must not embed credentials")
    return value


def _utc(value: Any, label: str) -> datetime:
    """Parse an aware datetime or ISO 8601 string and convert it to UTC."""
    if isinstance(value, str):
        text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: not an ISO 8601 timestamp: {value!r}") from None
    if not isinstance(value, datetime):
        raise ValueError(f"{label}: must be a datetime or ISO 8601 string")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label}: timestamp must include a UTC offset")
    return value.astimezone(timezone.utc)


def _utc_text(value: datetime) -> str:
    timespec = "seconds" if value.microsecond == 0 else "microseconds"
    return value.replace(tzinfo=None).isoformat(timespec=timespec) + "Z"


def _window(value: Any) -> tuple[datetime, datetime]:
    if isinstance(value, Mapping):
        if set(value) != {"start_utc", "end_utc"}:
            raise ValueError("observation_window: expected keys 'start_utc' and 'end_utc'")
        start, end = value["start_utc"], value["end_utc"]
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and len(value) == 2:
        start, end = value
    else:
        raise ValueError("observation_window: expected a (start, end) pair or mapping")
    start_utc = _utc(start, "observation_window.start_utc")
    end_utc = _utc(end, "observation_window.end_utc")
    if start_utc > end_utc:
        raise ValueError("observation_window: start_utc must not be after end_utc")
    return start_utc, end_utc


def _digest(content: bytes | None, content_sha256: str | None) -> str:
    if content is not None and not isinstance(content, (bytes, bytearray)):
        raise ValueError("content: must be bytes")
    if content_sha256 is not None and (
        not isinstance(content_sha256, str) or not _SHA256_HEX.fullmatch(content_sha256)
    ):
        raise ValueError("content_sha256: must be 64 lowercase hex characters")
    if content is None and content_sha256 is None:
        raise ValueError("one of content or content_sha256 is required")
    if content is None:
        return content_sha256
    computed = hashlib.sha256(content).hexdigest()
    if content_sha256 is not None and content_sha256 != computed:
        raise ValueError("content_sha256: does not match the supplied content")
    return computed


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def build_citation_card(
    official_url: str,
    retrieved_at_utc: datetime | str,
    observation_window: Sequence[Any] | Mapping[str, Any],
    *,
    content: bytes | None = None,
    content_sha256: str | None = None,
    http_status: int | None = 200,
    title: str | None = None,
) -> dict[str, Any]:
    """Build a JSON-compatible citation card for one fetched public record.

    Supply the fetched bytes as ``content``, or their digest as
    ``content_sha256`` (both may be given; they must agree).  The
    ``observation_window`` is a ``(start, end)`` pair or a mapping with
    ``start_utc``/``end_utc``; timestamps must carry a UTC offset and are
    normalised to ``YYYY-MM-DDTHH:MM:SSZ``.  The record cannot be retrieved
    before its window opens.  ``http_status`` is ``None`` when no response
    was received.  Raises :class:`ValueError` on any invalid input.
    """
    url = _check_url(official_url)
    retrieved = _utc(retrieved_at_utc, "retrieved_at_utc")
    start, end = _window(observation_window)
    if retrieved < start:
        raise ValueError("retrieved_at_utc: must not precede observation_window.start_utc")
    if http_status is not None and (
        isinstance(http_status, bool)
        or not isinstance(http_status, int)
        or not 100 <= http_status <= 599
    ):
        raise ValueError("http_status: must be an integer in 100..599 or None")
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise ValueError("title: must be a non-empty string or None")

    card: dict[str, Any] = {
        "title": title.strip() if title is not None else None,
        "official_url": url,
        "retrieved_at_utc": _utc_text(retrieved),
        "content_sha256": _digest(content, content_sha256),
        "observation_window": {"start_utc": _utc_text(start), "end_utc": _utc_text(end)},
        "http_status": http_status,
        "fetch_status_badge": _fetch_status_badge(http_status),
    }
    card["citation_id"] = "sha256:" + hashlib.sha256(_canonical(card).encode()).hexdigest()
    return card


def _verified(card: Mapping[str, Any]) -> Mapping[str, Any]:
    """Rebuild ``card`` from its fields and reject it unless identical."""
    if not isinstance(card, Mapping) or set(card) != _CARD_KEYS:
        raise ValueError("card: not a citation card")
    rebuilt = build_citation_card(
        card["official_url"],
        card["retrieved_at_utc"],
        card["observation_window"],
        content_sha256=card["content_sha256"],
        http_status=card["http_status"],
        title=card["title"],
    )
    if rebuilt != dict(card):
        raise ValueError("card: fields do not match citation_id")
    return rebuilt


def _markdown_text(value: str) -> str:
    return _MARKDOWN_SPECIAL.sub(r"\\\1", " ".join(value.split()))


def render_citation_markdown(card: Mapping[str, Any]) -> str:
    """Render a verified citation card as a deterministic Markdown block."""
    card = _verified(card)
    window = card["observation_window"]
    status = card["http_status"]
    lines = [
        f"### {_markdown_text(card['title'] or 'Public record citation')}",
        "",
        f"- Official URL: <{card['official_url']}>",
        f"- Retrieved (UTC): `{card['retrieved_at_utc']}`",
        f"- Content SHA-256: `{card['content_sha256']}`",
        f"- Observation window (UTC): `{window['start_utc']}` to `{window['end_utc']}`",
        f"- Fetch status: `{card['fetch_status_badge']}`"
        + (f" (HTTP {status})" if status is not None else " (no response)"),
        f"- Citation ID: `{card['citation_id']}`",
    ]
    return "\n".join(lines) + "\n"


def render_citation_html(card: Mapping[str, Any]) -> str:
    """Render a verified citation card as a deterministic HTML fragment."""
    card = _verified(card)
    window = card["observation_window"]
    status = card["http_status"]
    esc = html.escape
    badge = card["fetch_status_badge"]
    status_text = f"HTTP {status}" if status is not None else "no response"
    rows = [
        ("Official URL", f'<a href="{esc(card["official_url"])}" rel="noopener noreferrer">'
         f'{esc(card["official_url"])}</a>'),
        ("Retrieved (UTC)", f'<time datetime="{card["retrieved_at_utc"]}">'
         f'{card["retrieved_at_utc"]}</time>'),
        ("Content SHA-256", f"<code>{card['content_sha256']}</code>"),
        ("Observation window (UTC)",
         f'<time datetime="{window["start_utc"]}">{window["start_utc"]}</time> to '
         f'<time datetime="{window["end_utc"]}">{window["end_utc"]}</time>'),
        ("Fetch status", f'<span class="fetch-status fetch-status-{badge}">{badge}</span> '
         f"({status_text})"),
        ("Citation ID", f"<code>{card['citation_id']}</code>"),
    ]
    parts = [
        f'<article class="citation-card" id="{esc(card["citation_id"].replace(":", "-"))}">',
        f"<h3>{esc(card['title'] or 'Public record citation')}</h3>",
        "<dl>",
        *(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows),
        "</dl>",
        "</article>",
    ]
    return "\n".join(parts) + "\n"
