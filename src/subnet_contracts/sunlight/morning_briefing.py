"""Plain-English morning briefing for Sunlight on Government pilot residents.

:func:`render_citizen_briefing` turns one *pilot bundle* (the overnight
changes collected for the pilot jurisdictions) into a short, scannable text
update.  A pilot bundle is a mapping with these keys::

    generated_at              ISO 8601 timestamp with a UTC offset; the
                              briefing clock (the wall clock is never read)
    jurisdictions             list of jurisdiction mappings, see below
    federal_comment_windows   optional list of federal comment windows

Each jurisdiction mapping has::

    id                  non-empty string, e.g. "tuxedo-ny"
    name                non-empty string, e.g. "Town of Tuxedo, NY"
    agenda_items        optional list of {"body", "meeting_date" (ISO date),
                        "title", "source_url"}
    replaced_exhibits   optional list of {"title", "filename",
                        "replaced_at" (ISO timestamp), "source_url"}
    budget_deltas       optional list of {"kind" ("budget" or "tax_levy"),
                        "fund", "fiscal_year", "before", "after" (numbers,
                        US dollars), "source_url"}

Each federal comment window has ``document_id``, ``title``, ``agency``,
``closes_at`` (ISO timestamp with offset) and ``comment_url``.  Only windows
that are still open and close within :data:`CLOSING_SOON_HOURS` of
``generated_at`` are listed.  Federal windows concern every resident, so they
are shown whatever ``jurisdiction_ids`` selects.

Every listed item carries its exact source link.  Items are sorted, unknown
keys are ignored and malformed input raises :class:`ValueError`, so the same
bundle always renders the same text.  Only the Python standard library is
used.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Any

__all__ = ["CLOSING_SOON_HOURS", "render_citizen_briefing"]

CLOSING_SOON_HOURS = 72

_DELTA_KINDS = {"budget": "Budget", "tax_levy": "Tax levy"}


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _url(value: Any, label: str) -> str:
    url = _text(value, label)
    scheme, _, rest = url.partition("://")
    if scheme.lower() not in ("http", "https") or not rest or " " in url:
        raise ValueError(f"{label}: must be an http(s) URL")
    return url


def _instant(value: Any, label: str) -> datetime:
    text = _text(value, label)
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def _date(value: Any, label: str) -> date:
    try:
        return date.fromisoformat(_text(value, label))
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _amount(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label}: must be a number")
    if not math.isfinite(value):
        raise ValueError(f"{label}: must be finite")
    return value


def _records(container: Mapping[str, Any], key: str, label: str) -> list[Mapping[str, Any]]:
    value = container.get(key)
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list")
    records = list(value)
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"{label}[{index}]: must be an object")
    return records


def _format_instant(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _format_dollars(amount: float) -> str:
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    if float(amount).is_integer():
        return f"{sign}${int(amount):,}"
    return f"{sign}${amount:,.2f}"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _format_remaining(remaining: timedelta) -> str:
    hours = int(remaining.total_seconds() // 3600)
    if hours < 1:
        return "less than 1 hour"
    days, hours = divmod(hours, 24)
    parts = []
    if days:
        parts.append(_plural(days, "day"))
    if hours:
        parts.append(_plural(hours, "hour"))
    return " ".join(parts)


def _agenda_lines(records: list[Mapping[str, Any]], label: str) -> list[tuple[tuple, list[str]]]:
    entries = []
    for index, record in enumerate(records):
        where = f"{label}[{index}]"
        body = _text(record.get("body"), f"{where}.body")
        meeting = _date(record.get("meeting_date"), f"{where}.meeting_date")
        title = _text(record.get("title"), f"{where}.title")
        url = _url(record.get("source_url"), f"{where}.source_url")
        entries.append(
            (
                (meeting, body, title, url),
                [f"  - {body}, meeting {meeting.isoformat()}: {title}", f"    Source: {url}"],
            )
        )
    return entries


def _exhibit_lines(records: list[Mapping[str, Any]], label: str) -> list[tuple[tuple, list[str]]]:
    entries = []
    for index, record in enumerate(records):
        where = f"{label}[{index}]"
        title = _text(record.get("title"), f"{where}.title")
        filename = _text(record.get("filename"), f"{where}.filename")
        replaced = _instant(record.get("replaced_at"), f"{where}.replaced_at")
        url = _url(record.get("source_url"), f"{where}.source_url")
        entries.append(
            (
                (replaced, title, url),
                [
                    f"  - {title} ({filename}) was replaced on {_format_instant(replaced)}",
                    f"    Source: {url}",
                ],
            )
        )
    return entries


def _delta_lines(records: list[Mapping[str, Any]], label: str) -> list[tuple[tuple, list[str]]]:
    entries = []
    for index, record in enumerate(records):
        where = f"{label}[{index}]"
        kind = record.get("kind")
        if kind not in _DELTA_KINDS:
            raise ValueError(f"{where}.kind: must be one of {sorted(_DELTA_KINDS)}")
        fund = _text(record.get("fund"), f"{where}.fund")
        year = _text(record.get("fiscal_year"), f"{where}.fiscal_year")
        before = _amount(record.get("before"), f"{where}.before")
        after = _amount(record.get("after"), f"{where}.after")
        url = _url(record.get("source_url"), f"{where}.source_url")
        delta = after - before
        if delta == 0:
            change = "unchanged"
        else:
            change = f"{'up' if delta > 0 else 'down'} {_format_dollars(abs(delta))}"
            if before != 0:
                change += f", {delta / abs(before):+.1%}"
        entries.append(
            (
                (kind, year, fund, url),
                [
                    f"  - {_DELTA_KINDS[kind]}, {fund}, FY {year}: "
                    f"{_format_dollars(before)} -> {_format_dollars(after)} ({change})",
                    f"    Source: {url}",
                ],
            )
        )
    return entries


def _section(heading: str, entries: list[tuple[tuple, list[str]]]) -> list[str]:
    if not entries:
        return []
    lines = [f"{heading} ({len(entries)})"]
    for _, entry_lines in sorted(entries, key=lambda entry: entry[0]):
        lines.extend(entry_lines)
    return lines


def _jurisdiction_block(record: Mapping[str, Any], label: str) -> list[str]:
    name = _text(record.get("name"), f"{label}.name")
    sections = [
        _section(
            "New agenda items",
            _agenda_lines(_records(record, "agenda_items", f"{label}.agenda_items"), f"{label}.agenda_items"),
        ),
        _section(
            "Replaced PDF exhibits",
            _exhibit_lines(
                _records(record, "replaced_exhibits", f"{label}.replaced_exhibits"),
                f"{label}.replaced_exhibits",
            ),
        ),
        _section(
            "Budget and tax levy changes",
            _delta_lines(_records(record, "budget_deltas", f"{label}.budget_deltas"), f"{label}.budget_deltas"),
        ),
    ]
    lines = [f"== {name} =="]
    sections = [section for section in sections if section]
    if not sections:
        return lines + ["No new activity."]
    for position, section in enumerate(sections):
        if position:
            lines.append("")
        lines.extend(section)
    return lines


def _federal_block(records: list[Mapping[str, Any]], now: datetime) -> list[str]:
    horizon = now + timedelta(hours=CLOSING_SOON_HOURS)
    entries = []
    for index, record in enumerate(records):
        where = f"federal_comment_windows[{index}]"
        document_id = _text(record.get("document_id"), f"{where}.document_id")
        title = _text(record.get("title"), f"{where}.title")
        agency = _text(record.get("agency"), f"{where}.agency")
        closes = _instant(record.get("closes_at"), f"{where}.closes_at")
        url = _url(record.get("comment_url"), f"{where}.comment_url")
        if not now < closes <= horizon:
            continue
        entries.append(
            (
                (closes, document_id),
                [
                    f"  - {agency}: {title} ({document_id})",
                    f"    Closes {_format_instant(closes)}, in {_format_remaining(closes - now)}",
                    f"    Comment: {url}",
                ],
            )
        )
    heading = f"== Federal comment deadlines closing within {CLOSING_SOON_HOURS} hours =="
    if not entries:
        return [heading, "No federal comment deadlines are closing soon."]
    return [heading] + _section("Closing soon", entries)


def render_citizen_briefing(
    pilot_bundle: Mapping[str, Any], *, jurisdiction_ids: Sequence[str] | None = None
) -> str:
    """Render ``pilot_bundle`` as a plain-English morning briefing.

    ``jurisdiction_ids`` restricts the local sections to those jurisdictions,
    in the order given; ``None`` keeps every jurisdiction in bundle order.
    Unknown or duplicate IDs raise :class:`ValueError`.
    """
    if not isinstance(pilot_bundle, Mapping):
        raise ValueError("pilot_bundle: must be an object")
    now = _instant(pilot_bundle.get("generated_at"), "generated_at")

    jurisdictions: dict[str, tuple[Mapping[str, Any], str]] = {}
    for index, record in enumerate(_records(pilot_bundle, "jurisdictions", "jurisdictions")):
        label = f"jurisdictions[{index}]"
        jurisdiction_id = _text(record.get("id"), f"{label}.id")
        if jurisdiction_id in jurisdictions:
            raise ValueError(f"{label}.id: duplicate jurisdiction {jurisdiction_id!r}")
        jurisdictions[jurisdiction_id] = (record, label)

    if jurisdiction_ids is None:
        selected = list(jurisdictions)
    else:
        if isinstance(jurisdiction_ids, str):
            raise ValueError("jurisdiction_ids: must be a list of IDs, not a string")
        selected = [_text(value, "jurisdiction_ids") for value in jurisdiction_ids]
        if len(set(selected)) != len(selected):
            raise ValueError("jurisdiction_ids: must not repeat an ID")
        unknown = sorted(set(selected) - set(jurisdictions))
        if unknown:
            raise ValueError(f"jurisdiction_ids: unknown jurisdictions {unknown}")

    lines = [
        "Sunlight on Government - Morning Briefing",
        f"As of {_format_instant(now)}",
    ]
    for jurisdiction_id in selected:
        record, label = jurisdictions[jurisdiction_id]
        lines.append("")
        lines.extend(_jurisdiction_block(record, label))
    lines.append("")
    lines.extend(
        _federal_block(
            _records(pilot_bundle, "federal_comment_windows", "federal_comment_windows"), now
        )
    )
    return "\n".join(lines) + "\n"
