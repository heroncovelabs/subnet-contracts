"""Self-contained HTML and Atom reports for public governance evidence.

The renderers in this module turn deterministic governance diffs (as produced
by :func:`subnet_contracts.governance_diff.diff_snapshots`) and 5-D
Accessibility Index profiles (as produced by
:func:`subnet_contracts.accessibility_index.compute_accessibility_profile`)
into portable reports:

* :func:`render_governance_html` emits a single self-contained HTML document
  with a governance timeline and an accessibility report.  It has no scripts,
  no external stylesheets and no remote assets.  Every piece of untrusted text
  is escaped with :func:`html.escape`; evidence URLs are preserved as links
  only when they are plain HTTP(S) URLs.
* :func:`render_governance_atom` emits an Atom 1.0 feed.  Entry IDs are
  content-addressed and all timestamps are derived from the evidence, so the
  same input always produces byte-identical output.

Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import datetime, timezone
from html import escape
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .accessibility_index import DIMENSIONS, METHODOLOGY_VERSION

__all__ = ["render_governance_html", "render_governance_atom"]

_ATOM_NAMESPACE = "http://www.w3.org/2005/Atom"
_CHANGE_KINDS = frozenset({"added", "removed", "modified", "attachment_changed"})
_DIMENSION_ORDER = {name: index for index, name in enumerate(DIMENSIONS)}
_EPOCH = "1970-01-01T00:00:00Z"

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2rem;line-height:1.45;color:#1f2933;}"
    "h1,h2,h3{line-height:1.2;}h2{margin-top:2rem;}"
    "table{border-collapse:collapse;width:100%;margin:1rem 0;}"
    "th,td{border:1px solid #cbd2d9;padding:.45rem;text-align:left;vertical-align:top;}"
    "thead th{background:#edf2f7;}"
    "pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:.5rem;margin:.25rem 0;}"
    "code{overflow-wrap:anywhere;}"
    ".timeline{list-style:none;padding:0;}"
    ".change{border-left:4px solid #7b8794;padding:.5rem 1rem;margin:1rem 0;}"
    ".change .kind{display:inline-block;font-weight:700;text-transform:uppercase;margin-right:.5rem;}"
    ".change .record{font-weight:700;margin-right:.5rem;}"
    ".change .field{font-family:monospace;margin-right:.5rem;}"
    ".change time{color:#52606d;font-size:.9rem;}"
    ".notice{background:#fff3cd;border:1px solid #e0c36c;padding:.5rem;}"
    ".evidence{margin:0;padding-left:1.2rem;}"
    ".url{overflow-wrap:anywhere;}"
)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return value


def _json_value(value: Any, label: str = "values") -> Any:
    """Copy JSON-compatible values, rejecting cycles and non-finite numbers."""
    active: set[int] = set()

    def copy(node: Any) -> Any:
        if node is None or isinstance(node, (str, bool, int)):
            return node
        if isinstance(node, float):
            if not math.isfinite(node):
                raise ValueError(f"{label}: numbers must be finite")
            return node
        if not isinstance(node, (Mapping, list)):
            raise ValueError(f"{label}: must contain only JSON-compatible values")
        marker = id(node)
        if marker in active:
            raise ValueError(f"{label}: cyclic containers are not supported")
        active.add(marker)
        try:
            if isinstance(node, Mapping):
                if any(not isinstance(key, str) for key in node):
                    raise ValueError(f"{label}: object keys must be strings")
                return {key: copy(node[key]) for key in sorted(node)}
            return [copy(item) for item in node]
        finally:
            active.remove(marker)

    try:
        return copy(value)
    except RecursionError:
        raise ValueError(f"{label}: nesting is too deep") from None


def _canonical(value: Any) -> str:
    return json.dumps(
        _json_value(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _safe_url(value: Any) -> str | None:
    """Return a public HTTP(S) URL without credentials, query or fragment."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        return None
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, "", ""))


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def _format_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    base = (
        f"{value.year:04d}-{value.month:02d}-{value.day:02d}T"
        f"{value.hour:02d}:{value.minute:02d}:{value.second:02d}"
    )
    if value.microsecond:
        fraction = f"{value.microsecond:06d}".rstrip("0")
        return f"{base}.{fraction}Z"
    return f"{base}Z"


def _get(source: Any, name: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def _normalize_diff(diff_result: Any) -> dict:
    if not isinstance(diff_result, Mapping):
        raise ValueError("diff_result: must be an object")
    changes = diff_result.get("changes")
    if not isinstance(changes, list):
        raise ValueError("diff_result.changes: must be a list")
    incomplete_fetch = diff_result.get("incomplete_fetch", False)
    if not isinstance(incomplete_fetch, bool):
        raise ValueError("diff_result.incomplete_fetch: must be a boolean")

    normalized_changes: list[dict] = []
    required = (
        "kind",
        "record_id",
        "field",
        "before",
        "after",
        "source_url",
        "observed_at",
    )
    for change in changes:
        if not isinstance(change, Mapping) or any(
            field not in change for field in required
        ):
            raise ValueError("diff_result.changes: malformed change")
        kind = change["kind"]
        if not isinstance(kind, str) or kind not in _CHANGE_KINDS:
            raise ValueError("diff_result.changes: unsupported change kind")
        field = change["field"]
        if not isinstance(field, str):
            raise ValueError("diff_result.changes.field: must be a string")
        normalized_changes.append(
            {
                "kind": kind,
                "record_id": _text(
                    change["record_id"], "diff_result.changes.record_id"
                ),
                "field": field,
                "before": _json_value(
                    change["before"], "diff_result.changes.before"
                ),
                "after": _json_value(
                    change["after"], "diff_result.changes.after"
                ),
                "source_url": _text(
                    change["source_url"], "diff_result.changes.source_url"
                ),
                "observed_at": _text(
                    change["observed_at"], "diff_result.changes.observed_at"
                ),
            }
        )

    metadata: dict[str, dict | None] = {}
    for label in ("before", "after"):
        value = diff_result.get(label)
        if value is None:
            metadata[label] = None
            continue
        if not isinstance(value, Mapping):
            raise ValueError("diff_result: snapshot metadata must be objects")
        meta: dict[str, str] = {}
        for field in ("source_url", "retrieved_at", "record_id", "body_sha256"):
            if field in value:
                meta[field] = _text(value[field], f"diff_result.{label}.{field}")
        metadata[label] = meta

    return {
        "before": metadata["before"],
        "after": metadata["after"],
        "incomplete_fetch": incomplete_fetch,
        "changes": normalized_changes,
    }


def _normalize_profile(profile: Any) -> dict | None:
    if profile is None:
        return None
    jurisdiction_id = _get(profile, "jurisdiction_id")
    jurisdiction_kind = _get(profile, "jurisdiction_kind")
    if not isinstance(jurisdiction_id, str) or not jurisdiction_id.strip():
        raise ValueError("profile.jurisdiction_id: must be a non-empty string")
    if not isinstance(jurisdiction_kind, str) or not jurisdiction_kind.strip():
        raise ValueError("profile.jurisdiction_kind: must be a non-empty string")

    raw_dimensions = _get(profile, "dimensions")
    if not isinstance(raw_dimensions, (list, tuple)):
        raise ValueError("profile.dimensions: must be a sequence")
    dimensions: list[dict] = []
    for raw in raw_dimensions:
        name = _get(raw, "name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("profile.dimensions.name: must be a non-empty string")
        numerator = _get(raw, "numerator")
        denominator = _get(raw, "denominator")
        for label, number in (
            ("numerator", numerator),
            ("denominator", denominator),
        ):
            if (
                isinstance(number, bool)
                or not isinstance(number, int)
                or number < 0
            ):
                raise ValueError(
                    f"profile.dimensions.{label}: must be a non-negative integer"
                )
        ratio = _get(raw, "ratio")
        if ratio is not None:
            if (
                isinstance(ratio, bool)
                or not isinstance(ratio, (int, float))
                or not math.isfinite(ratio)
            ):
                raise ValueError(
                    "profile.dimensions.ratio: must be a finite number or None"
                )
            ratio = float(ratio)
        status = _get(raw, "status")
        if status not in ("measured", "unknown"):
            raise ValueError(
                "profile.dimensions.status: must be 'measured' or 'unknown'"
            )
        window_start = _get(raw, "window_start")
        window_end = _get(raw, "window_end")
        for label, value in (
            ("window_start", window_start),
            ("window_end", window_end),
        ):
            if value is not None and not isinstance(value, str):
                raise ValueError(
                    f"profile.dimensions.{label}: must be a string or None"
                )
        evidence_urls = _get(raw, "evidence_urls", ())
        if isinstance(evidence_urls, (str, bytes)) or not isinstance(
            evidence_urls, (list, tuple)
        ):
            raise ValueError("profile.dimensions.evidence_urls: must be a sequence")
        urls: list[str] = []
        for url in evidence_urls:
            if not isinstance(url, str):
                raise ValueError(
                    "profile.dimensions.evidence_urls: entries must be strings"
                )
            urls.append(url)
        methodology = _get(raw, "methodology_version", METHODOLOGY_VERSION)
        if not isinstance(methodology, str) or not methodology.strip():
            raise ValueError(
                "profile.dimensions.methodology_version: must be a non-empty string"
            )
        dimensions.append(
            {
                "name": name,
                "numerator": numerator,
                "denominator": denominator,
                "ratio": ratio,
                "status": status,
                "window_start": window_start,
                "window_end": window_end,
                "evidence_urls": tuple(sorted(set(urls))),
                "methodology_version": methodology,
            }
        )

    dimensions.sort(
        key=lambda dimension: (
            _DIMENSION_ORDER.get(dimension["name"], len(_DIMENSION_ORDER)),
            dimension["name"],
        )
    )

    counts: dict[str, int] = {}
    for field in (
        "change_history_source_provided",
        "change_history_crawler_reconstructed",
    ):
        value = _get(profile, field, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"profile.{field}: must be a non-negative integer")
        counts[field] = value
    methodology = _get(profile, "methodology_version", METHODOLOGY_VERSION)
    if not isinstance(methodology, str) or not methodology.strip():
        raise ValueError("profile.methodology_version: must be a non-empty string")

    return {
        "jurisdiction_id": jurisdiction_id,
        "jurisdiction_kind": jurisdiction_kind,
        "dimensions": dimensions,
        "change_history_source_provided": counts[
            "change_history_source_provided"
        ],
        "change_history_crawler_reconstructed": counts[
            "change_history_crawler_reconstructed"
        ],
        "methodology_version": methodology,
    }


def _change_sort_key(change: Mapping[str, Any]) -> tuple:
    parsed = _parse_timestamp(change["observed_at"])
    stamp = parsed if parsed is not None else datetime.max.replace(tzinfo=timezone.utc)
    return (
        stamp,
        change["observed_at"],
        change["record_id"],
        change["field"],
        change["kind"],
        _canonical({"before": change["before"], "after": change["after"]}),
    )


def _render_url_text(value: str) -> str:
    """Render a provenance URL as inert text, never as an active link."""
    safe = _safe_url(value)
    if safe is None:
        return '<span class="url">[unsafe URL omitted]</span>'
    return f'<span class="url">{escape(safe, quote=True)}</span>'


def _render_url(value: str) -> str:
    """Render a sanitized evidence URL as a clickable link."""
    safe = _safe_url(value)
    if safe is None:
        return '<span class="url">[unsafe URL omitted]</span>'
    escaped = escape(safe, quote=True)
    return (
        f'<a href="{escaped}" rel="noopener noreferrer">{escaped}</a>'
    )


def _render_snapshot(label: str, metadata: Mapping[str, str] | None) -> str:
    if not metadata:
        return ""
    parts = [
        f"<section><h3>{escape(label.title(), quote=True)} snapshot</h3>",
        "<table><tbody>",
    ]
    for field in ("source_url", "retrieved_at", "record_id", "body_sha256"):
        if field not in metadata:
            continue
        value = metadata[field]
        parts.append(
            f'<tr><th scope="row">{escape(field, quote=True)}</th><td>'
        )
        if field == "source_url":
            parts.append(_render_url_text(value))
        else:
            parts.append(escape(value, quote=True))
        parts.append("</td></tr>")
    parts.append("</tbody></table></section>")
    return "".join(parts)


def _render_timeline(diff: Mapping[str, Any]) -> str:
    parts = ['<section id="timeline"><h2>Governance timeline</h2>']
    if diff["incomplete_fetch"]:
        parts.append(
            '<p class="notice">Incomplete fetch: removal alerts are suppressed.</p>'
        )
    changes = sorted(diff["changes"], key=_change_sort_key)
    if not changes:
        parts.append("<p>No semantic changes.</p></section>")
        return "".join(parts)

    parts.append('<ol class="timeline">')
    for change in changes:
        digest = hashlib.sha256(
            _canonical(change).encode("utf-8")
        ).hexdigest()[:16]
        field = change["field"] if change["field"] else "(record)"
        parts.append(
            f'<li class="change kind-{escape(change["kind"], quote=True)}" '
            f'id="change-{digest}">'
        )
        parts.append(
            f'<span class="kind">{escape(change["kind"], quote=True)}</span>'
        )
        parts.append(
            f'<span class="record">{escape(change["record_id"], quote=True)}</span>'
        )
        parts.append(f'<span class="field">{escape(field, quote=True)}</span>')
        observed_at = escape(change["observed_at"], quote=True)
        parts.append(f'<time datetime="{observed_at}">{observed_at}</time>')
        parts.append(
            "<div><h4>Before</h4><pre>"
            + escape(_canonical(change["before"]), quote=True)
            + "</pre></div>"
        )
        parts.append(
            "<div><h4>After</h4><pre>"
            + escape(_canonical(change["after"]), quote=True)
            + "</pre></div>"
        )
        parts.append(
            '<p class="source">Source: '
            + _render_url_text(change["source_url"])
            + "</p>"
        )
        parts.append("</li>")
    parts.append("</ol></section>")
    return "".join(parts)


def _format_ratio(ratio: float | None) -> str:
    if ratio is None:
        return "unknown"
    return f"{ratio:.4f} ({ratio * 100:.1f}%)"


def _render_window(start: str | None, end: str | None) -> str:
    if start is None and end is None:
        return "unknown"
    pieces: list[str] = []
    if start is None:
        pieces.append("unknown")
    else:
        escaped = escape(start, quote=True)
        pieces.append(f'<time datetime="{escaped}">{escaped}</time>')
    pieces.append(" &ndash; ")
    if end is None:
        pieces.append("unknown")
    else:
        escaped = escape(end, quote=True)
        pieces.append(f'<time datetime="{escaped}">{escaped}</time>')
    return "".join(pieces)


def _render_evidence(urls: tuple[str, ...]) -> str:
    if not urls:
        return "None"
    items: list[str] = []
    for url in urls:
        safe = _safe_url(url)
        if safe is None:
            items.append('<span class="url">[unsafe URL omitted]</span>')
            continue
        escaped = escape(safe, quote=True)
        items.append(
            f'<a href="{escaped}" rel="noopener noreferrer">{escaped}</a>'
        )
    return '<ul class="evidence"><li>' + "</li><li>".join(items) + "</li></ul>"


def _render_accessibility(profile: Mapping[str, Any]) -> str:
    parts = [
        '<section id="accessibility"><h2>5-D Accessibility Index</h2>',
        '<p class="jurisdiction">Jurisdiction: <code>'
        + escape(profile["jurisdiction_id"], quote=True)
        + "</code> ("
        + escape(profile["jurisdiction_kind"], quote=True)
        + ")</p>",
        '<p class="methodology">Methodology: '
        + escape(profile["methodology_version"], quote=True)
        + "</p>",
        '<p class="history">Source-provided change history: '
        + str(profile["change_history_source_provided"])
        + "; crawler-reconstructed: "
        + str(profile["change_history_crawler_reconstructed"])
        + ".</p>",
    ]
    if not profile["dimensions"]:
        parts.append("<p>No accessibility dimensions.</p></section>")
        return "".join(parts)

    parts.append(
        "<table><caption>Accessibility dimensions</caption><thead><tr>"
        "<th>Dimension</th><th>Status</th><th>Score</th><th>Ratio</th>"
        "<th>Window</th><th>Evidence</th>"
        "</tr></thead><tbody>"
    )
    for dimension in profile["dimensions"]:
        name = escape(dimension["name"], quote=True)
        label = dimension["name"].replace("_", " ").capitalize()
        parts.append(f'<tr data-dimension="{name}">')
        parts.append(
            f'<th scope="row">{escape(label, quote=True)}<br>'
            f"<code>{name}</code></th>"
        )
        parts.append(
            "<td>" + escape(dimension["status"], quote=True) + "</td>"
        )
        parts.append(
            f'<td>{dimension["numerator"]}/{dimension["denominator"]}</td>'
        )
        parts.append(
            "<td>"
            + escape(_format_ratio(dimension["ratio"]), quote=True)
            + "</td>"
        )
        parts.append(
            "<td>"
            + _render_window(dimension["window_start"], dimension["window_end"])
            + "</td>"
        )
        parts.append(
            "<td>" + _render_evidence(dimension["evidence_urls"]) + "</td>"
        )
        parts.append("</tr>")
    parts.append("</tbody></table></section>")
    return "".join(parts)


def _resolve_profile(
    profile: Any, accessibility_profile: Any, accessibility: Any
) -> Any:
    provided = [
        value
        for value in (profile, accessibility_profile, accessibility)
        if value is not None
    ]
    if len(provided) > 1:
        raise TypeError(
            "pass only one of profile, accessibility_profile and accessibility"
        )
    return provided[0] if provided else None


def render_governance_html(
    diff_result: Any,
    profile: Any = None,
    title: str = "Governance report",
    *,
    accessibility_profile: Any = None,
    accessibility: Any = None,
) -> str:
    """Render a governance diff and optional accessibility profile as HTML.

    The returned document is self-contained: it uses one static inline style
    block and no scripts or remote assets.  Untrusted values are escaped and
    only sanitized HTTP(S) evidence URLs become hyperlinks.
    """
    profile = _resolve_profile(profile, accessibility_profile, accessibility)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    diff = _normalize_diff(diff_result)
    accessibility_report = _normalize_profile(profile)

    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{escape(title, quote=True)}</title>",
        f"<style>{_STYLE}</style></head><body>",
        f"<h1>{escape(title, quote=True)}</h1>",
    ]
    if diff["before"] or diff["after"]:
        parts.append('<section id="snapshots"><h2>Snapshots</h2>')
        parts.append(_render_snapshot("before", diff["before"]))
        parts.append(_render_snapshot("after", diff["after"]))
        parts.append("</section>")
    parts.append(_render_timeline(diff))
    if accessibility_report is not None:
        parts.append(_render_accessibility(accessibility_report))
    parts.append("</body></html>")
    return "".join(parts)


def _entry_id(change: Mapping[str, Any]) -> str:
    """Identify a semantic change independently of when it was observed."""
    identity = {
        field: change[field]
        for field in ("kind", "record_id", "field", "before", "after")
    }
    digest = hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()
    return f"urn:subnet-contracts:governance:change:{digest}"


def _feed_id(diff: Mapping[str, Any]) -> str:
    payload = {"before": diff["before"], "after": diff["after"]}
    digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    return f"urn:subnet-contracts:governance:{digest}"


def _feed_updated(diff: Mapping[str, Any], changes: list[dict]) -> str:
    timestamps = [
        parsed
        for parsed in (_parse_timestamp(change["observed_at"]) for change in changes)
        if parsed is not None
    ]
    if timestamps:
        return _format_timestamp(max(timestamps)) or _EPOCH
    for label in ("after", "before"):
        metadata = diff[label]
        if metadata and "retrieved_at" in metadata:
            parsed = _parse_timestamp(metadata["retrieved_at"])
            if parsed is not None:
                return _format_timestamp(parsed) or _EPOCH
    return _EPOCH


def _entry_title(change: Mapping[str, Any]) -> str:
    title = f'{change["kind"]}: {change["record_id"]}'
    if change["field"]:
        title += f' [{change["field"]}]'
    return title


def _feed_change(change: Mapping[str, Any]) -> dict:
    """Return the public view of a change used in feed entry content."""
    safe = _safe_url(change["source_url"])
    return {
        "kind": change["kind"],
        "record_id": change["record_id"],
        "field": change["field"],
        "before": change["before"],
        "after": change["after"],
        "source_url": safe if safe is not None else "[unsafe URL omitted]",
        "observed_at": change["observed_at"],
    }


def _accessibility_summary(profile: Mapping[str, Any]) -> str:
    dimensions = ", ".join(
        f'{dimension["name"]}={_format_ratio(dimension["ratio"])}'
        f' ({dimension["status"]})'
        for dimension in profile["dimensions"]
    )
    return (
        f'Accessibility Index for {profile["jurisdiction_id"]}'
        f' ({profile["jurisdiction_kind"]}); methodology '
        f'{profile["methodology_version"]}; {dimensions}'
    )


def render_governance_atom(
    diff_result: Any,
    profile: Any = None,
    title: str = "Governance timeline",
    *,
    accessibility_profile: Any = None,
    accessibility: Any = None,
) -> str:
    """Render a governance diff as a deterministic Atom 1.0 feed.

    Entry identifiers are derived from the canonical change content and all
    timestamps come from the evidence itself, never from the wall clock.
    """
    profile = _resolve_profile(profile, accessibility_profile, accessibility)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    diff = _normalize_diff(diff_result)
    accessibility_report = _normalize_profile(profile)
    changes = sorted(diff["changes"], key=_change_sort_key)
    feed_updated = _feed_updated(diff, changes)

    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<feed xmlns="{_ATOM_NAMESPACE}">',
        f"<id>{_feed_id(diff)}</id>",
        f"<title>{escape(title, quote=True)}</title>",
        f"<updated>{feed_updated}</updated>",
        "<author><name>subnet-contracts</name></author>",
        "<generator>subnet-contracts</generator>",
    ]
    if accessibility_report is not None:
        parts.append(
            "<subtitle>"
            + escape(_accessibility_summary(accessibility_report), quote=True)
            + "</subtitle>"
        )
        for dimension in accessibility_report["dimensions"]:
            parts.append(
                f'<category term="{escape(dimension["name"], quote=True)}" '
                f'label="{escape(_format_ratio(dimension["ratio"]), quote=True)}"/>'
            )
        evidence_urls = sorted(
            {
                url
                for dimension in accessibility_report["dimensions"]
                for url in dimension["evidence_urls"]
            }
        )
        for url in evidence_urls:
            safe = _safe_url(url)
            if safe is not None:
                parts.append(
                    f'<link rel="related" href="{escape(safe, quote=True)}"/>'
                )

    seen: dict[str, int] = {}
    for change in changes:
        entry_id = _entry_id(change)
        if entry_id in seen:
            seen[entry_id] += 1
            entry_id = f"{entry_id}:{seen[entry_id]}"
        else:
            seen[entry_id] = 0
        updated = _format_timestamp(_parse_timestamp(change["observed_at"]))
        if updated is None:
            updated = feed_updated
        summary = _canonical(_feed_change(change))
        parts.append("<entry>")
        parts.append(f"<id>{entry_id}</id>")
        parts.append(
            f"<title>{escape(_entry_title(change), quote=True)}</title>"
        )
        parts.append(f"<updated>{updated}</updated>")
        parts.append(
            f'<summary type="text">{escape(summary, quote=True)}</summary>'
        )
        parts.append(
            f'<content type="text">{escape(summary, quote=True)}</content>'
        )
        safe = _safe_url(change["source_url"])
        if safe is not None:
            parts.append(
                f'<link rel="alternate" type="text/html" '
                f'href="{escape(safe, quote=True)}"/>'
            )
        parts.append("</entry>")
    parts.append("</feed>")
    return "".join(parts)