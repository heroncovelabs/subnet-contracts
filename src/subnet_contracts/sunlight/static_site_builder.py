"""Zero-dependency static HTML civic portal for the locked Sunlight pilots.

The public entry points are :func:`normalize_record` and
:func:`build_static_site`.  Given public-record entries for the jurisdictions
on the locked pilot roster (NY, SC, FL, WY and the federal tier), the builder
renders a plain HTML portal that any static host can serve:

* ``index.html`` lists every roster jurisdiction, grouped by tier, with its
  record count and a link to its page;
* ``jurisdictions/<jurisdiction_id>.html`` lists that jurisdiction's records
  with their date, record type, title, source URL and SHA-256 digest;
* ``SHA256SUMS`` holds the ``sha256sum``-format digest of every HTML file.

Pages contain the record fields only: no commentary, ratings or personal data
is added.  Output depends only on the inputs (records are sorted, all text is
HTML-escaped, no clock is read), so the same records always yield
byte-identical files.
"""

from __future__ import annotations

import hashlib
import html
import re
from datetime import date
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS, TIERS, Jurisdiction, get_jurisdiction

__all__ = ["build_static_site", "normalize_record"]

TIER_HEADINGS = {"local": "Local and County", "state": "State", "federal": "Federal"}

_RECORD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{field} must not be empty")
    return text


def _require_source_url(value: Any, field: str) -> str:
    text = _require_text(value, field)
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc or " " in text:
        raise ValueError(f"{field} must be an absolute http(s) URL: {value!r}")
    return text


def _require_date(value: Any, field: str) -> str:
    text = _require_text(value, field)
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD): {value!r}") from None


def normalize_record(record: Mapping[str, Any]) -> dict[str, str]:
    """Validate one public-record entry and return its canonical form.

    Required keys are ``jurisdiction_id`` (a pilot roster id), ``record_id``,
    ``record_type``, ``title``, ``source_url`` (absolute ``http``/``https``
    URL) and ``sha256`` (64 hex digits, normalized to lowercase).  ``date``
    is optional and, when present, must be an ISO ``YYYY-MM-DD`` date; it is
    ``""`` when absent.  Whitespace runs in text fields collapse to one space.
    """
    if not isinstance(record, Mapping):
        raise TypeError("record must be a mapping")
    jurisdiction_id = _require_text(record.get("jurisdiction_id"), "jurisdiction_id")
    get_jurisdiction(jurisdiction_id)
    record_id = _require_text(record.get("record_id"), "record_id")
    if not _RECORD_ID.match(record_id):
        raise ValueError(f"record_id contains unsupported characters: {record_id!r}")
    digest = _require_text(record.get("sha256"), "sha256").lower()
    if not _SHA256.match(digest):
        raise ValueError(f"sha256 must be 64 hex digits: {record.get('sha256')!r}")
    record_date = record.get("date")
    return {
        "date": "" if record_date is None else _require_date(record_date, "date"),
        "jurisdiction_id": jurisdiction_id,
        "record_id": record_id,
        "record_type": _require_text(record.get("record_type"), "record_type"),
        "sha256": digest,
        "source_url": _require_source_url(record.get("source_url"), "source_url"),
        "title": _require_text(record.get("title"), "title"),
    }


def _order_records(records: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Newest first, undated (``""``) last; equal dates keep ``record_id`` order."""
    ordered = sorted(records, key=lambda record: record["record_id"])
    ordered.sort(key=lambda record: record["date"], reverse=True)
    return ordered


def _page(title: str, body: list[str], generated_at: str | None) -> str:
    footer = [f"<p>Generated {html.escape(generated_at)}.</p>"] if generated_at else []
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html.escape(title)}</title>",
        "</head>",
        "<body>",
        "<main>",
        f"<h1>{html.escape(title)}</h1>",
        *body,
        "</main>",
        *(["<footer>", *footer, "</footer>"] if footer else []),
        "</body>",
        "</html>",
    ]
    return "\n".join(lines) + "\n"


def _jurisdiction_label(jurisdiction: Jurisdiction) -> str:
    return f"{jurisdiction.name} ({jurisdiction.state})" if jurisdiction.state else jurisdiction.name


def _render_index(
    site_title: str, counts: Mapping[str, int], generated_at: str | None
) -> str:
    body: list[str] = []
    for tier in TIERS:
        body.append(f"<h2>{TIER_HEADINGS[tier]}</h2>")
        body.append("<ul>")
        for jurisdiction in PILOT_JURISDICTIONS:
            if jurisdiction.tier != tier:
                continue
            count = counts.get(jurisdiction.jurisdiction_id, 0)
            noun = "record" if count == 1 else "records"
            href = html.escape(f"jurisdictions/{jurisdiction.jurisdiction_id}.html")
            label = html.escape(_jurisdiction_label(jurisdiction))
            body.append(f'<li><a href="{href}">{label}</a> ({count} {noun})</li>')
        body.append("</ul>")
    return _page(site_title, body, generated_at)


def _render_jurisdiction(
    jurisdiction: Jurisdiction, records: list[dict[str, str]], generated_at: str | None
) -> str:
    body = ['<p><a href="../index.html">All jurisdictions</a></p>']
    if not records:
        body.append("<p>No records.</p>")
        return _page(_jurisdiction_label(jurisdiction), body, generated_at)
    body += [
        "<table>",
        "<thead>",
        "<tr><th>Date</th><th>Type</th><th>Title</th><th>Source</th><th>SHA-256</th></tr>",
        "</thead>",
        "<tbody>",
    ]
    for record in records:
        url = html.escape(record["source_url"])
        cells = [
            html.escape(record["date"]),
            html.escape(record["record_type"]),
            html.escape(record["title"]),
            f'<a href="{url}">{url}</a>',
            f"<code>{record['sha256']}</code>",
        ]
        body.append(f'<tr id="{html.escape(record["record_id"])}">' + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    body += ["</tbody>", "</table>"]
    return _page(_jurisdiction_label(jurisdiction), body, generated_at)


def build_static_site(
    records: Iterable[Mapping[str, Any]],
    *,
    site_title: str = "Sunlight on Government: Public Records",
    generated_at: str | None = None,
) -> dict[str, str]:
    """Render the civic portal and return site-relative path -> file text.

    Every record is checked with :func:`normalize_record`; a repeated
    ``(jurisdiction_id, record_id)`` pair raises ``ValueError``.  A page is
    rendered for every roster jurisdiction, including those without records.
    Records are listed newest first, undated last, ties broken by
    ``record_id``.  ``generated_at`` is an optional caller-supplied ISO date
    shown in each page footer; no clock is read.  Paths are returned sorted.
    """
    if isinstance(records, (str, bytes, Mapping)) or not isinstance(records, Iterable):
        raise TypeError("records must be an iterable of mappings")
    title = _require_text(site_title, "site_title")
    stamp = None if generated_at is None else _require_date(generated_at, "generated_at")

    by_jurisdiction: dict[str, dict[str, dict[str, str]]] = {}
    for record in records:
        normalized = normalize_record(record)
        bucket = by_jurisdiction.setdefault(normalized["jurisdiction_id"], {})
        if normalized["record_id"] in bucket:
            raise ValueError(
                f"duplicate record_id {normalized['record_id']!r} for {normalized['jurisdiction_id']!r}"
            )
        bucket[normalized["record_id"]] = normalized

    files = {
        "index.html": _render_index(
            title, {code: len(bucket) for code, bucket in by_jurisdiction.items()}, stamp
        )
    }
    for jurisdiction in PILOT_JURISDICTIONS:
        listed = _order_records(by_jurisdiction.get(jurisdiction.jurisdiction_id, {}).values())
        files[f"jurisdictions/{jurisdiction.jurisdiction_id}.html"] = _render_jurisdiction(
            jurisdiction, listed, stamp
        )
    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(files[path].encode('utf-8')).hexdigest()}  {path}\n" for path in sorted(files)
    )
    return {path: files[path] for path in sorted(files)}
