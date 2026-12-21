"""Unified "My Calendar" view across overlapping jurisdictions.

A resident of, say, the Village of Tuxedo Park also lives inside the Town of
Tuxedo, and a resident of Manhattan Community Board 7 also lives inside New
York City Council district territory.  This module merges the upcoming public
meetings, public hearings and public comment deadlines of *several*
jurisdictions into one deterministic view, rendered both as JSON (for API
consumers) and as a self-contained HTML page (for residents).

Input
-----
``entries`` is an iterable of mappings.  Each entry describes one public
event::

    {
        "jurisdiction_id": "ny-village-tuxedo-park",   # required, pilot roster
        "kind": "meeting",                             # meeting|hearing|comment_deadline
        "title": "Village Board of Trustees",          # required
        "start": "2026-03-03T19:30:00-05:00",          # required, tz-aware
        "end": "2026-03-03T21:00:00-05:00",            # optional
        "location": "Village Hall, 1 Tuxedo Park",     # optional
        "remote_url": "https://zoom.example.gov/j/1",  # optional, http(s)
        "agenda_url": "https://records.example.gov/a", # optional, http(s)
        "agenda_changed": True,                        # optional badge
        "change_summary": "Item 4 added",              # optional badge detail
        "event_id": "2026-03-03-trustees",             # optional stable id
    }

Only public-record facts are rendered: the public body, the event type, its
title, time, location, official links and the agenda-change badge.  No
commentary about officials and no personal data is added.

Behaviour
---------
* ``now`` (timezone-aware datetime or ISO-8601 string) is always an argument,
  so the view is deterministic.  Events that already started are dropped
  unless ``include_past=True``.
* ``horizon_days`` (default 30) bounds the window; ``None`` disables it.
* ``jurisdiction_ids`` optionally restricts the view to a set of roster ids;
  an id that is not on the roster raises :class:`KeyError`.
* Identical duplicate entries collapse; the same ``event_id`` (or the same
  jurisdiction/kind/start/title when no id is given) with conflicting content
  raises :class:`ValueError`.
* Events are grouped by local calendar day (``timezone``, default
  ``America/New_York``) and sorted by start instant, jurisdiction, kind and
  title.  Agenda-change badges are counted per jurisdiction and in total.

Only the Python standard library is used.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any

from subnet_contracts.sunlight.pilot_roster import get_jurisdiction

__all__ = [
    "EVENT_KINDS",
    "KIND_LABELS",
    "DEFAULT_HORIZON_DAYS",
    "DEFAULT_TIMEZONE",
    "build_resident_calendar",
    "render_resident_calendar_html",
    "render_resident_calendar_json",
    "render_resident_calendar",
]

EVENT_KINDS: tuple[str, ...] = ("meeting", "hearing", "comment_deadline")

KIND_LABELS: dict[str, str] = {
    "meeting": "Public meeting",
    "hearing": "Public hearing",
    "comment_deadline": "Comment deadline",
}

DEFAULT_HORIZON_DAYS = 30
DEFAULT_TIMEZONE = "America/New_York"

_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_URL_UNSAFE = re.compile(r"[\x00-\x20\x7f\"<>\\^`{|}]")


# --------------------------------------------------------------------------
# validation helpers
# --------------------------------------------------------------------------
def _parse_instant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: must be an ISO-8601 timestamp") from None
    else:
        raise TypeError(f"{label}: must be a datetime or ISO-8601 string")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a timezone offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_instant(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _text(value: Any, label: str, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{label}: must be a non-empty string")
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = " ".join(value.split())
    if not text:
        if required:
            raise ValueError(f"{label}: must be a non-empty string")
        return None
    if _FORBIDDEN_CONTROL.search(text):
        raise ValueError(f"{label}: must not contain control characters")
    return text


def _url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        return None
    if _URL_UNSAFE.search(text):
        raise ValueError(f"{label}: contains characters not allowed in a URI")
    lowered = text.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        raise ValueError(f"{label}: must be an absolute http(s) URL")
    if len(text.split("://", 1)[1]) == 0:
        raise ValueError(f"{label}: must be an absolute http(s) URL")
    return text


def _flag(value: Any, label: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise TypeError(f"{label}: must be a boolean")
    return value


def _resolve_timezone(name: Any) -> tzinfo:
    if isinstance(name, tzinfo):
        return name
    if not isinstance(name, str) or not name.strip():
        raise ValueError("timezone: must be a non-empty IANA timezone name")
    try:
        from zoneinfo import ZoneInfo
    except ImportError:  # pragma: no cover - stdlib always has zoneinfo on 3.9+
        return timezone.utc
    try:
        return ZoneInfo(name.strip())
    except Exception:
        raise ValueError(f"timezone: unknown IANA timezone {name!r}") from None


# --------------------------------------------------------------------------
# normalization
# --------------------------------------------------------------------------
def _normalize_entry(index: int, entry: Any) -> dict[str, Any]:
    if not isinstance(entry, Mapping):
        raise TypeError(f"entry {index}: must be a mapping")
    for key in ("jurisdiction_id", "kind", "title", "start"):
        if key not in entry:
            raise ValueError(f"entry {index}: missing {key!r}")

    jurisdiction = get_jurisdiction(entry["jurisdiction_id"])
    kind = entry["kind"]
    if not isinstance(kind, str) or kind not in EVENT_KINDS:
        raise ValueError(
            f"entry {index}: kind must be one of {', '.join(EVENT_KINDS)}"
        )
    title = _text(entry["title"], f"entry {index} title")
    start = _parse_instant(entry["start"], f"entry {index} start")
    end = None
    if entry.get("end") is not None:
        end = _parse_instant(entry["end"], f"entry {index} end")
        if end <= start:
            raise ValueError(f"entry {index}: end must be later than start")
    location = _text(entry.get("location"), f"entry {index} location", required=False)
    remote_url = _url(entry.get("remote_url"), f"entry {index} remote_url")
    agenda_url = _url(entry.get("agenda_url"), f"entry {index} agenda_url")
    agenda_changed = _flag(entry.get("agenda_changed"), f"entry {index} agenda_changed")
    change_summary = _text(
        entry.get("change_summary"), f"entry {index} change_summary", required=False
    )
    event_id = _text(entry.get("event_id"), f"entry {index} event_id", required=False)

    if event_id is not None:
        key = f"id\x1f{jurisdiction.jurisdiction_id}\x1f{event_id}"
    else:
        key = "\x1f".join(
            (
                "auto",
                jurisdiction.jurisdiction_id,
                kind,
                _format_instant(start),
                title,
            )
        )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    return {
        "event_key": digest,
        "jurisdiction_id": jurisdiction.jurisdiction_id,
        "jurisdiction_name": jurisdiction.name,
        "jurisdiction_tier": jurisdiction.tier,
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "title": title,
        "start": start,
        "end": end,
        "location": location,
        "remote_url": remote_url,
        "agenda_url": agenda_url,
        "agenda_changed": agenda_changed,
        "change_summary": change_summary,
    }


def _sort_key(event: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        event["start"],
        event["jurisdiction_id"],
        EVENT_KINDS.index(event["kind"]),
        event["title"],
        event["event_key"],
    )


def _comparable(event: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in event.items() if key != "start" and key != "end"}


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------
def build_resident_calendar(
    entries: Iterable[Mapping[str, Any]],
    *,
    now: Any,
    horizon_days: int | None = DEFAULT_HORIZON_DAYS,
    jurisdiction_ids: Iterable[str] | None = None,
    include_past: bool = False,
    timezone_name: Any = DEFAULT_TIMEZONE,
    title: str = "My Calendar",
) -> dict[str, Any]:
    """Merge public events into one deterministic, JSON-compatible view.

    Returns a mapping with ``title``, ``generated_at``, ``window``,
    ``jurisdictions``, ``days``, ``event_count``, ``badge_count``,
    ``badges_by_jurisdiction``, ``excluded`` and ``events``.
    """
    if isinstance(entries, (str, bytes, bytearray, Mapping)):
        raise TypeError("entries: must be an iterable of mappings")
    now_utc = _parse_instant(now, "now")
    if horizon_days is not None:
        if isinstance(horizon_days, bool) or not isinstance(horizon_days, int):
            raise TypeError("horizon_days: must be an integer or None")
        if horizon_days < 0:
            raise ValueError("horizon_days: must not be negative")
    if not isinstance(include_past, bool):
        raise TypeError("include_past: must be a boolean")
    view_title = _text(title, "title")
    tz = _resolve_timezone(timezone_name)

    allowed: set[str] | None = None
    if jurisdiction_ids is not None:
        if isinstance(jurisdiction_ids, (str, bytes, bytearray, Mapping)):
            raise TypeError("jurisdiction_ids: must be an iterable of ids")
        allowed = set()
        for raw in jurisdiction_ids:
            allowed.add(get_jurisdiction(raw).jurisdiction_id)

    horizon_end = None
    if horizon_days is not None:
        horizon_end = now_utc + timedelta(days=horizon_days)

    unique: dict[str, dict[str, Any]] = {}
    excluded = {"past": 0, "beyond_horizon": 0, "not_selected": 0}
    for index, entry in enumerate(entries):
        event = _normalize_entry(index, entry)
        if allowed is not None and event["jurisdiction_id"] not in allowed:
            excluded["not_selected"] += 1
            continue
        if not include_past and event["start"] < now_utc:
            excluded["past"] += 1
            continue
        if horizon_end is not None and event["start"] > horizon_end:
            excluded["beyond_horizon"] += 1
            continue
        key = event["event_key"]
        if key in unique:
            if _comparable(unique[key]) != _comparable(event):
                raise ValueError(
                    f"conflicting entries for event {key} "
                    f"({event['jurisdiction_id']} {event['title']!r})"
                )
            continue
        unique[key] = event

    ordered = sorted(unique.values(), key=_sort_key)

    events: list[dict[str, Any]] = []
    days: list[dict[str, Any]] = []
    current_day: date | None = None
    for event in ordered:
        local_start = event["start"].astimezone(tz)
        local_end = event["end"].astimezone(tz) if event["end"] is not None else None
        day = local_start.date()
        record = {
            "event_key": event["event_key"],
            "jurisdiction_id": event["jurisdiction_id"],
            "jurisdiction_name": event["jurisdiction_name"],
            "jurisdiction_tier": event["jurisdiction_tier"],
            "kind": event["kind"],
            "kind_label": event["kind_label"],
            "title": event["title"],
            "start_utc": _format_instant(event["start"]),
            "end_utc": None if event["end"] is None else _format_instant(event["end"]),
            "local_date": day.isoformat(),
            "local_time": local_start.strftime("%H:%M"),
            "local_end_time": None if local_end is None else local_end.strftime("%H:%M"),
            "timezone": getattr(tz, "key", None) or str(tz),
            "location": event["location"],
            "remote_url": event["remote_url"],
            "agenda_url": event["agenda_url"],
            "agenda_changed": event["agenda_changed"],
            "change_summary": event["change_summary"],
            "badges": _badges(event),
        }
        events.append(record)
        if day != current_day:
            current_day = day
            days.append({"date": day.isoformat(), "weekday": day.strftime("%A"), "events": []})
        days[-1]["events"].append(record)

    jurisdictions: list[dict[str, Any]] = []
    seen_jurisdictions: set[str] = set()
    for event in ordered:
        jid = event["jurisdiction_id"]
        if jid in seen_jurisdictions:
            continue
        seen_jurisdictions.add(jid)
        jurisdictions.append(
            {
                "jurisdiction_id": jid,
                "name": event["jurisdiction_name"],
                "tier": event["jurisdiction_tier"],
            }
        )

    badges_by_jurisdiction = {j["jurisdiction_id"]: 0 for j in jurisdictions}
    badge_count = 0
    for record in events:
        if record["agenda_changed"]:
            badge_count += 1
            badges_by_jurisdiction[record["jurisdiction_id"]] += 1

    return {
        "title": view_title,
        "generated_at": _format_instant(now_utc),
        "window": {
            "start_utc": _format_instant(now_utc),
            "end_utc": None if horizon_end is None else _format_instant(horizon_end),
            "horizon_days": horizon_days,
            "include_past": include_past,
            "timezone": getattr(tz, "key", None) or str(tz),
        },
        "jurisdictions": jurisdictions,
        "days": days,
        "event_count": len(events),
        "badge_count": badge_count,
        "badges_by_jurisdiction": badges_by_jurisdiction,
        "excluded": excluded,
        "events": events,
    }


def _badges(event: Mapping[str, Any]) -> list[str]:
    badges = [event["kind_label"]]
    if event["agenda_changed"]:
        badges.append("Agenda changed")
    if event["remote_url"] is not None:
        badges.append("Remote option")
    return badges


def render_resident_calendar_json(view: Mapping[str, Any]) -> str:
    """Serialize a view from :func:`build_resident_calendar` as stable JSON."""
    if not isinstance(view, Mapping):
        raise TypeError("view: must be a mapping")
    return json.dumps(view, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _render_event(record: Mapping[str, Any]) -> list[str]:
    when = record["local_time"]
    if record["local_end_time"]:
        when = f"{when}&ndash;{record['local_end_time']}"
    lines = [
        f'      <li class="event kind-{_esc(record["kind"])}" '
        f'data-jurisdiction="{_esc(record["jurisdiction_id"])}" '
        f'data-kind="{_esc(record["kind"])}">',
        '        <div class="when">'
        f'<time datetime="{_esc(record["start_utc"])}">{when}</time></div>',
        '        <div class="what">',
        f'          <span class="title">{_esc(record["title"])}</span>',
        f'          <span class="jurisdiction">{_esc(record["jurisdiction_name"])}</span>',
    ]
    badges = []
    for badge in record["badges"]:
        css = "badge"
        if badge == "Agenda changed":
            css = "badge badge-changed"
        elif badge == "Remote option":
            css = "badge badge-remote"
        badges.append(f'<span class="{css}">{_esc(badge)}</span>')
    lines.append(f'          <span class="badges">{"".join(badges)}</span>')
    if record["change_summary"]:
        lines.append(
            f'          <span class="change-summary">{_esc(record["change_summary"])}</span>'
        )
    if record["location"]:
        lines.append(f'          <span class="location">{_esc(record["location"])}</span>')
    links = []
    if record["remote_url"]:
        links.append(
            f'<a class="remote" href="{_esc(record["remote_url"])}" '
            'rel="noopener noreferrer">Join remotely</a>'
        )
    if record["agenda_url"]:
        links.append(
            f'<a class="agenda" href="{_esc(record["agenda_url"])}" '
            'rel="noopener noreferrer">Official agenda</a>'
        )
    if links:
        lines.append(f'          <span class="links">{" ".join(links)}</span>')
    lines += ["        </div>", "      </li>"]
    return lines


def render_resident_calendar_html(view: Mapping[str, Any]) -> str:
    """Render a view from :func:`build_resident_calendar` as a standalone page."""
    if not isinstance(view, Mapping):
        raise TypeError("view: must be a mapping")
    for key in ("title", "generated_at", "days", "events", "jurisdictions"):
        if key not in view:
            raise ValueError(f"view: missing {key!r}")

    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(view['title'])}</title>",
        "<style>",
        "body{font-family:system-ui,sans-serif;margin:0 auto;max-width:52rem;padding:1rem}",
        ".event{list-style:none;display:flex;gap:1rem;padding:.5rem 0;"
        "border-bottom:1px solid #ddd}",
        ".when{min-width:6rem;font-variant-numeric:tabular-nums}",
        ".badge{display:inline-block;margin-right:.35rem;padding:0 .4rem;"
        "border-radius:.5rem;background:#eee;font-size:.8rem}",
        ".badge-changed{background:#ffe0b2}",
        ".badge-remote{background:#c8e6c9}",
        ".jurisdiction,.location,.change-summary{display:block;color:#444;font-size:.9rem}",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>{_esc(view['title'])}</h1>",
        f'<p class="generated">Updated {_esc(view["generated_at"])}</p>',
        f'<p class="summary">{_esc(view.get("event_count", len(view["events"])))} '
        f'upcoming items across {_esc(len(view["jurisdictions"]))} jurisdictions; '
        f'{_esc(view.get("badge_count", 0))} with agenda changes.</p>',
        '<ul class="jurisdictions">',
    ]
    for jurisdiction in view["jurisdictions"]:
        lines.append(
            f'  <li data-jurisdiction="{_esc(jurisdiction["jurisdiction_id"])}">'
            f'{_esc(jurisdiction["name"])}</li>'
        )
    lines.append("</ul>")

    if not view["days"]:
        lines.append('<p class="empty">No upcoming public items in this window.</p>')
    for day in view["days"]:
        lines.append(f'<section class="day" data-date="{_esc(day["date"])}">')
        lines.append(f'  <h2>{_esc(day["weekday"])} {_esc(day["date"])}</h2>')
        lines.append('  <ul class="events">')
        for record in day["events"]:
            lines.extend(_render_event(record))
        lines.append("  </ul>")
        lines.append("</section>")

    lines += ["</body>", "</html>"]
    return "\n".join(lines) + "\n"


def render_resident_calendar(
    entries: Iterable[Mapping[str, Any]],
    *,
    now: Any,
    horizon_days: int | None = DEFAULT_HORIZON_DAYS,
    jurisdiction_ids: Iterable[str] | None = None,
    include_past: bool = False,
    timezone_name: Any = DEFAULT_TIMEZONE,
    title: str = "My Calendar",
) -> dict[str, Any]:
    """Build the view and return it with both rendered forms.

    Returns ``{"view": ..., "json": ..., "html": ...}``.
    """
    view = build_resident_calendar(
        entries,
        now=now,
        horizon_days=horizon_days,
        jurisdiction_ids=jurisdiction_ids,
        include_past=include_past,
        timezone_name=timezone_name,
        title=title,
    )
    return {
        "view": view,
        "json": render_resident_calendar_json(view),
        "html": render_resident_calendar_html(view),
    }
