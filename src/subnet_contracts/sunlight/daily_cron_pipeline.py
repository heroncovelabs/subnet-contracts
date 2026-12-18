"""End-to-end daily static-site build for public-record snapshots.

A daily cron job calls :func:`build_daily_site` with yesterday's and today's
snapshots of public records.  The pipeline chains three deterministic steps:

1. **Snapshots** are validated and normalised.
2. **Diffs** between the two snapshots are computed field by field
   (:func:`diff_snapshots`).
3. **Static outputs** are rendered: ``index.html`` (self-contained, no
   scripts or remote assets), ``feed.xml`` (RSS 2.0), ``calendar.ics``
   (RFC 5545) and ``manifest.json`` listing every other file with its size and
   SHA-256 digest.

:func:`write_daily_site` writes a build to a directory.

A snapshot is a mapping::

    captured_at    ISO 8601 timestamp with a UTC offset ("Z" accepted)
    records        sequence of records

and a record is a mapping::

    jurisdiction   non-empty string
    record_type    non-empty string, e.g. "ordinance"
    record_id      non-empty string, unique per jurisdiction and record_type
    source_url     HTTP(S) URL of the public record
    fields         mapping of field name to None, bool, int, finite float or str

Diffs compare ``fields`` only; ``source_url`` locates the record and is
taken from the newer snapshot.  A record whose ``fields`` hold a
``scheduled_at`` timestamp (same format as ``captured_at``) appears in the
calendar.

The outputs contain recorded values only, with no commentary.  Nothing reads
the wall clock: every date comes from the snapshots, so identical input always
yields byte-identical files.  Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as _xml_escape

__all__ = [
    "CHANGE_KINDS",
    "DailyBuild",
    "build_daily_site",
    "diff_snapshots",
    "write_daily_site",
]

CHANGE_KINDS = ("added", "removed", "modified")
SCHEDULE_FIELD = "scheduled_at"
_KEY_FIELDS = ("jurisdiction", "record_type", "record_id")
_MEDIA_TYPES = {
    "calendar.ics": "text/calendar; charset=utf-8",
    "feed.xml": "application/rss+xml; charset=utf-8",
    "index.html": "text/html; charset=utf-8",
}
_PRODID = "-//Sunlight on Government//Daily cron pipeline//EN"
_CSP = "default-src 'none'; style-src 'unsafe-inline'"
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:0 auto;padding:1rem;max-width:72rem;}"
    "table{border-collapse:collapse;width:100%;}"
    "th,td{border:1px solid #cbd2d9;padding:.3rem;text-align:left;overflow-wrap:anywhere;}"
)


@dataclass(frozen=True)
class DailyBuild:
    """Result of one pipeline run.

    ``files`` maps relative output paths to their exact bytes, including
    ``manifest.json``; ``manifest`` is the decoded manifest.
    """

    run_date: str
    changes: tuple[dict[str, Any], ...]
    files: Mapping[str, bytes]
    manifest: dict[str, Any]


# --------------------------------------------------------------------------
# Validation


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    if not value.strip():
        raise ValueError(f"{label}: must not be empty")
    return value.strip()


def _http_url(value: Any, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{label}: must be an HTTP(S) URL")
    if any(char.isspace() or ord(char) < 0x20 for char in url):
        raise ValueError(f"{label}: must not contain whitespace or control characters")
    return url


def _timestamp(value: Any, label: str) -> datetime:
    text = _text(value, label)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _field_value(value: Any, label: str) -> None | bool | int | float | str:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label}: must be finite")
        return value
    raise TypeError(f"{label}: must be None, bool, int, float or str")


def _record(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    record = {key: _text(value.get(key), f"{label}.{key}") for key in _KEY_FIELDS}
    record["source_url"] = _http_url(value.get("source_url"), f"{label}.source_url")
    fields = value.get("fields", {})
    if not isinstance(fields, Mapping):
        raise TypeError(f"{label}.fields: must be a mapping")
    normalized = {}
    for name in sorted(fields, key=str):
        name_text = _text(name, f"{label}.fields key")
        normalized[name_text] = _field_value(fields[name], f"{label}.fields.{name_text}")
    if SCHEDULE_FIELD in normalized:
        _timestamp(normalized[SCHEDULE_FIELD], f"{label}.fields.{SCHEDULE_FIELD}")
    record["fields"] = normalized
    return record


def _snapshot(value: Any, label: str) -> tuple[datetime, dict[tuple[str, ...], dict[str, Any]]]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{label}: must be a mapping")
    captured_at = _timestamp(value.get("captured_at"), f"{label}.captured_at")
    records = value.get("records")
    if isinstance(records, (str, bytes, bytearray)) or not isinstance(records, Sequence):
        raise TypeError(f"{label}.records: must be a sequence of records")
    by_key: dict[tuple[str, ...], dict[str, Any]] = {}
    for index, item in enumerate(records):
        record = _record(item, f"{label}.records[{index}]")
        key = tuple(record[name] for name in _KEY_FIELDS)
        if key in by_key:
            raise ValueError(f"{label}.records[{index}]: duplicate record {'/'.join(key)}")
        by_key[key] = record
    return captured_at, by_key


# --------------------------------------------------------------------------
# Diff


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _change(
    kind: str, record: Mapping[str, Any], field: str | None, before: Any, after: Any
) -> dict[str, Any]:
    change = {key: record[key] for key in _KEY_FIELDS}
    change.update(
        kind=kind,
        field=field,
        before=before,
        after=after,
        source_url=record["source_url"],
    )
    digest = hashlib.sha256(_canonical(change).encode("utf-8")).hexdigest()
    change["change_id"] = "sha256:" + digest
    return change


def _diff(
    previous: Mapping[tuple[str, ...], Mapping[str, Any]],
    current: Mapping[tuple[str, ...], Mapping[str, Any]],
) -> tuple[dict[str, Any], ...]:
    changes = []
    for key in sorted(previous.keys() | current.keys()):
        old, new = previous.get(key), current.get(key)
        if old is None:
            changes.append(_change("added", new, None, None, new["fields"]))
        elif new is None:
            changes.append(_change("removed", old, None, old["fields"], None))
        else:
            for name in sorted(old["fields"].keys() | new["fields"].keys()):
                before = old["fields"].get(name)
                after = new["fields"].get(name)
                if _canonical(before) != _canonical(after):
                    changes.append(_change("modified", new, name, before, after))
    return tuple(changes)


def diff_snapshots(
    previous: Mapping[str, Any] | None, current: Mapping[str, Any]
) -> tuple[dict[str, Any], ...]:
    """Return field-level changes from ``previous`` to ``current``.

    ``previous`` may be None for the first run, in which case every record is
    ``added``.  Added and removed records yield one change each whose
    ``before``/``after`` holds the record's fields; each differing field of a
    kept record yields one ``modified`` change.  A field missing on one side
    is reported as None.  Changes are ordered by record key, then field.
    """
    old = _snapshot(previous, "previous")[1] if previous is not None else {}
    return _diff(old, _snapshot(current, "current")[1])


# --------------------------------------------------------------------------
# Rendering


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return _canonical(value)


def _label(change: Mapping[str, Any]) -> str:
    label = (
        f'{change["jurisdiction"]} {change["record_type"]} {change["record_id"]}: '
        f'{change["kind"]}'
    )
    return label + (f' {change["field"]}' if change["field"] else "")


def _render_html(
    changes: Sequence[Mapping[str, Any]], title: str, window: str, counts: Mapping[str, int]
) -> str:
    e = html.escape
    count_rows = "".join(
        f"<tr><td>{kind}</td><td>{counts[kind]}</td></tr>" for kind in CHANGE_KINDS
    )
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta http-equiv="Content-Security-Policy" content="{e(_CSP)}">',
        f"<title>{e(title)}</title><style>{_STYLE}</style></head>",
        f"<body><main><h1>{e(title)}</h1>",
        f"<p>{e(window)}</p>",
        '<table><thead><tr><th scope="col">Change</th><th scope="col">Count</th>'
        f"</tr></thead><tbody>{count_rows}</tbody></table>",
    ]
    if changes:
        headers = ("Jurisdiction", "Record type", "Record ID", "Change", "Field",
                   "Before", "After", "Source")
        parts.append("<table><thead><tr>")
        parts.extend(f'<th scope="col">{name}</th>' for name in headers)
        parts.append("</tr></thead><tbody>")
        for change in changes:
            cells = [change[key] for key in _KEY_FIELDS] + [
                change["kind"],
                change["field"] or "",
                _display(change["before"]),
                _display(change["after"]),
            ]
            parts.append(f'<tr id="{e(change["change_id"])}">')
            parts.extend(f"<td>{e(cell)}</td>" for cell in cells)
            parts.append(
                f'<td><a href="{e(change["source_url"])}">{e(change["source_url"])}</a></td></tr>'
            )
        parts.append("</tbody></table>")
    else:
        parts.append("<p>0 changes.</p>")
    parts.append("</main></body></html>")
    return "".join(parts)


def _xml(text: str) -> str:
    cleaned = "".join(
        char if char in "\t\n\r" or ord(char) >= 0x20 else "\N{REPLACEMENT CHARACTER}"
        for char in text
    )
    return _xml_escape(cleaned, {'"': "&quot;"})


def _element(tag: str, text: str) -> str:
    return f"<{tag}>{_xml(text)}</{tag}>"


def _render_rss(
    changes: Sequence[Mapping[str, Any]],
    title: str,
    site_url: str,
    window: str,
    captured_at: datetime,
) -> str:
    published = format_datetime(captured_at, usegmt=True)
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0"><channel>',
        _element("title", title),
        _element("link", site_url),
        _element("description", window),
        _element("lastBuildDate", published),
    ]
    for change in changes:
        parts.extend(
            [
                "<item>",
                _element("title", _label(change)),
                _element("link", change["source_url"]),
                _element(
                    "description",
                    f'before: {_display(change["before"])}\nafter: {_display(change["after"])}',
                ),
                _element("category", change["kind"]),
                f'<guid isPermaLink="false">{_xml(change["change_id"])}</guid>',
                _element("pubDate", published),
                "</item>",
            ]
        )
    parts.append("</channel></rss>")
    return "".join(parts)


def _ics_text(text: str) -> str:
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    text = text.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
    return "".join(char for char in text if ord(char) >= 0x20)


def _fold(line: str) -> list[str]:
    """Fold a content line at 75 octets without splitting UTF-8 characters."""
    lines, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            lines.append(current)
            current, size = " ", 1
        current += char
        size += width
    lines.append(current)
    return lines


def _ics_stamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%dT%H%M%SZ")


def _render_ics(
    records: Mapping[tuple[str, ...], Mapping[str, Any]], captured_at: datetime, host: str
) -> tuple[str, int]:
    events = []
    for key, record in records.items():
        if SCHEDULE_FIELD not in record["fields"]:
            continue
        start = _timestamp(record["fields"][SCHEDULE_FIELD], SCHEDULE_FIELD)
        uid = hashlib.sha256(_canonical(list(key)).encode("utf-8")).hexdigest()
        events.append((start, uid, record))
    events.sort(key=lambda item: (item[0], item[1]))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{_PRODID}", "CALSCALE:GREGORIAN"]
    for start, uid, record in events:
        summary = " ".join(record[key] for key in _KEY_FIELDS)
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}@{host}",
                f"DTSTAMP:{_ics_stamp(captured_at)}",
                f"DTSTART:{_ics_stamp(start)}",
                f"SUMMARY:{_ics_text(summary)}",
                f"URL:{record['source_url']}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    folded = [part for line in lines for part in _fold(line)]
    return "\r\n".join(folded) + "\r\n", len(events)


# --------------------------------------------------------------------------
# Pipeline


def build_daily_site(
    previous: Mapping[str, Any] | None,
    current: Mapping[str, Any],
    *,
    site_title: str,
    site_url: str,
) -> DailyBuild:
    """Diff two snapshots and render the static site for ``current``.

    ``previous`` may be None for the first run.  ``current.captured_at`` must
    be strictly later than ``previous.captured_at``.  The run date is the UTC
    date of ``current.captured_at``.
    """
    site_title = _text(site_title, "site_title")
    site_url = _http_url(site_url, "site_url")
    captured_at, records = _snapshot(current, "current")
    previous_at, previous_records = None, {}
    if previous is not None:
        previous_at, previous_records = _snapshot(previous, "previous")
        if previous_at >= captured_at:
            raise ValueError(
                "current.captured_at: must be later than previous.captured_at"
            )
    changes = _diff(previous_records, records)
    counts = {kind: sum(c["kind"] == kind for c in changes) for kind in CHANGE_KINDS}
    window = (
        f"Snapshot {_iso(captured_at)}"
        if previous_at is None
        else f"Snapshots {_iso(previous_at)} to {_iso(captured_at)}"
    ) + f"; {len(changes)} changes."

    calendar, event_count = _render_ics(
        records, captured_at, urlsplit(site_url).hostname or "localhost"
    )
    files = {
        "calendar.ics": calendar.encode("utf-8"),
        "feed.xml": _render_rss(changes, site_title, site_url, window, captured_at).encode("utf-8"),
        "index.html": _render_html(changes, site_title, window, counts).encode("utf-8"),
    }
    run_date = captured_at.date().isoformat()
    manifest = {
        "run_date": run_date,
        "site_url": site_url,
        "previous_captured_at": _iso(previous_at) if previous_at else None,
        "current_captured_at": _iso(captured_at),
        "counts": {**counts, "records": len(records), "calendar_events": event_count},
        "files": [
            {
                "path": path,
                "media_type": _MEDIA_TYPES[path],
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            for path, data in sorted(files.items())
        ],
    }
    files["manifest.json"] = (
        json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    return DailyBuild(
        run_date=run_date,
        changes=changes,
        files=dict(sorted(files.items())),
        manifest=manifest,
    )


def write_daily_site(build: DailyBuild, directory: str | os.PathLike[str]) -> list[Path]:
    """Write every file of ``build`` into ``directory`` and return the paths.

    The directory is created if needed; existing files are overwritten.
    """
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    written = []
    for name, data in sorted(build.files.items()):
        path = root / name
        path.write_bytes(data)
        written.append(path)
    return written
