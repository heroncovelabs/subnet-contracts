"""Change alerts between consecutive official meeting agenda snapshots.

Compares two snapshots of the *same* meeting's published agenda and reports
only what the records themselves show:

- ``added``: items present only in the current snapshot;
- ``removed``: items present only in the previous snapshot;
- ``tabled``: items whose status changed to tabled, deferred, postponed,
  withdrawn, or continued;
- ``moved``: items whose hearing time and/or location changed;
- ``new_packets``: packet PDFs attached in the current snapshot that were not
  attached in the previous one (on the agenda itself or on an item).

A snapshot is a mapping such as::

    {
        "meeting_id": "council-2026-03-10",
        "source_url": "https://city.example.gov/agendas/2026-03-10",
        "packets": ["https://city.example.gov/packets/full.pdf"],
        "items": [
            {"item_id": "4.a", "title": "Zoning hearing",
             "status": "scheduled", "hearing_time": "2026-03-10T18:00",
             "location": "Council Chambers",
             "attachments": [{"title": "Staff report",
                              "url": "https://city.example.gov/4a.pdf"}],
             "source_url": "https://city.example.gov/agendas/2026-03-10#4a"},
        ],
    }

Every change carries an official ``http(s)`` source URL: the item's own
``source_url`` when present, otherwise the snapshot's ``source_url`` (the
previous snapshot for removals, the current snapshot for everything else).
Summaries state facts only; they contain no commentary or speculation.

Only the Python standard library is used and all output is deterministic.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "AgendaChange",
    "AgendaChangeDiff",
    "diff_meeting_agendas",
    "format_agenda_diff_md",
]

TABLED_STATUSES = frozenset(
    {"tabled", "deferred", "postponed", "withdrawn", "continued"}
)


@dataclass(frozen=True)
class AgendaChange:
    """One factual change between two agenda snapshots."""

    kind: str
    item_id: str | None
    title: str
    source_url: str
    before: str | None = None
    after: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "item_id": self.item_id,
            "title": self.title,
            "source_url": self.source_url,
            "before": self.before,
            "after": self.after,
        }


@dataclass(frozen=True)
class AgendaChangeDiff:
    """All changes between a previous and current agenda snapshot."""

    meeting_id: str
    prev_source_url: str
    curr_source_url: str
    added: tuple[AgendaChange, ...] = ()
    removed: tuple[AgendaChange, ...] = ()
    tabled: tuple[AgendaChange, ...] = ()
    moved: tuple[AgendaChange, ...] = ()
    new_packets: tuple[AgendaChange, ...] = ()

    @property
    def has_changes(self) -> bool:
        return bool(
            self.added or self.removed or self.tabled or self.moved or self.new_packets
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "meeting_id": self.meeting_id,
            "prev_source_url": self.prev_source_url,
            "curr_source_url": self.curr_source_url,
            "added": [c.to_dict() for c in self.added],
            "removed": [c.to_dict() for c in self.removed],
            "tabled": [c.to_dict() for c in self.tabled],
            "moved": [c.to_dict() for c in self.moved],
            "new_packets": [c.to_dict() for c in self.new_packets],
        }


def _text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _require_url(value: Any, what: str) -> str:
    url = _text(value)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{what} must be an http(s) URL, got {value!r}")
    return url


def _is_pdf(url: str) -> bool:
    return urlsplit(url).path.lower().endswith(".pdf")


def _packet_urls(attachments: Any, what: str) -> dict[str, str]:
    """Map PDF attachment URL -> title, skipping non-PDF attachments."""
    if attachments is None:
        return {}
    if isinstance(attachments, (str, Mapping)):
        attachments = [attachments]
    packets: dict[str, str] = {}
    for attachment in attachments:
        if isinstance(attachment, Mapping):
            url = _require_url(attachment.get("url"), f"{what} attachment url")
            title = _text(attachment.get("title"))
        else:
            url = _require_url(attachment, f"{what} attachment url")
            title = ""
        if _is_pdf(url):
            packets[url] = title
    return packets


def _index_items(agenda: Mapping[str, Any], label: str) -> dict[str, Mapping[str, Any]]:
    items: dict[str, Mapping[str, Any]] = {}
    for item in agenda.get("items") or ():
        if not isinstance(item, Mapping):
            raise TypeError(f"{label} agenda items must be mappings")
        item_id = _text(item.get("item_id"))
        if not item_id:
            raise ValueError(f"{label} agenda item is missing item_id")
        if item_id in items:
            raise ValueError(f"{label} agenda has duplicate item_id {item_id!r}")
        items[item_id] = item
    return items


def _item_source(item: Mapping[str, Any], fallback: str, item_id: str) -> str:
    if item.get("source_url"):
        return _require_url(item["source_url"], f"item {item_id!r} source_url")
    return fallback


def _hearing(item: Mapping[str, Any]) -> tuple[str, str]:
    return _text(item.get("hearing_time")), _text(item.get("location"))


def _is_tabled(item: Mapping[str, Any]) -> bool:
    return _text(item.get("status")).lower() in TABLED_STATUSES


def _new_packet_changes(
    prev_attachments: Any,
    curr_attachments: Any,
    item_id: str | None,
    title: str,
    what: str,
) -> list[AgendaChange]:
    before = _packet_urls(prev_attachments, what)
    after = _packet_urls(curr_attachments, what)
    return [
        AgendaChange(
            kind="new_packet",
            item_id=item_id,
            title=after[url] or title,
            source_url=url,
        )
        for url in sorted(after)
        if url not in before
    ]


def diff_meeting_agendas(
    prev_agenda: Mapping[str, Any], curr_agenda: Mapping[str, Any]
) -> AgendaChangeDiff:
    """Diff two consecutive snapshots of the same meeting's agenda.

    Raises ``ValueError`` when the snapshots describe different meetings, a
    source URL is not ``http(s)``, or item IDs are missing or duplicated.
    """
    if not isinstance(prev_agenda, Mapping) or not isinstance(curr_agenda, Mapping):
        raise TypeError("agenda snapshots must be mappings")
    meeting_id = _text(curr_agenda.get("meeting_id"))
    if not meeting_id:
        raise ValueError("current agenda is missing meeting_id")
    if _text(prev_agenda.get("meeting_id")) != meeting_id:
        raise ValueError("agenda snapshots describe different meetings")
    prev_url = _require_url(prev_agenda.get("source_url"), "previous agenda source_url")
    curr_url = _require_url(curr_agenda.get("source_url"), "current agenda source_url")

    prev_items = _index_items(prev_agenda, "previous")
    curr_items = _index_items(curr_agenda, "current")

    added: list[AgendaChange] = []
    removed: list[AgendaChange] = []
    tabled: list[AgendaChange] = []
    moved: list[AgendaChange] = []
    new_packets = _new_packet_changes(
        prev_agenda.get("packets"), curr_agenda.get("packets"), None, "", "agenda"
    )

    for item_id in sorted(prev_items.keys() - curr_items.keys()):
        item = prev_items[item_id]
        removed.append(
            AgendaChange(
                kind="removed",
                item_id=item_id,
                title=_text(item.get("title")),
                source_url=_item_source(item, prev_url, item_id),
            )
        )

    for item_id in sorted(curr_items):
        item = curr_items[item_id]
        title = _text(item.get("title"))
        source = _item_source(item, curr_url, item_id)
        prev = prev_items.get(item_id)
        if prev is None:
            added.append(
                AgendaChange(kind="added", item_id=item_id, title=title, source_url=source)
            )
            prev_attachments = None
        else:
            if _is_tabled(item) and not _is_tabled(prev):
                tabled.append(
                    AgendaChange(
                        kind="tabled",
                        item_id=item_id,
                        title=title,
                        source_url=source,
                        before=_text(prev.get("status")) or None,
                        after=_text(item.get("status")),
                    )
                )
            for kind, old, new in zip(
                ("time", "location"), _hearing(prev), _hearing(item)
            ):
                if old != new:
                    moved.append(
                        AgendaChange(
                            kind=f"moved_{kind}",
                            item_id=item_id,
                            title=title,
                            source_url=source,
                            before=old or None,
                            after=new or None,
                        )
                    )
            prev_attachments = prev.get("attachments")
        new_packets.extend(
            _new_packet_changes(
                prev_attachments,
                item.get("attachments"),
                item_id,
                title,
                f"item {item_id!r}",
            )
        )

    return AgendaChangeDiff(
        meeting_id=meeting_id,
        prev_source_url=prev_url,
        curr_source_url=curr_url,
        added=tuple(added),
        removed=tuple(removed),
        tabled=tuple(tabled),
        moved=tuple(moved),
        new_packets=tuple(new_packets),
    )


def _label(change: AgendaChange) -> str:
    label = f"Item {change.item_id}" if change.item_id else "Agenda"
    return f"{label}: {change.title}" if change.title else label


def _value(value: str | None) -> str:
    return value if value else "(not listed)"


def _line(change: AgendaChange) -> str:
    if change.kind == "added":
        fact = "added to the agenda"
    elif change.kind == "removed":
        fact = "no longer listed on the agenda"
    elif change.kind == "tabled":
        fact = f"status changed from {_value(change.before)} to {change.after}"
    elif change.kind == "moved_time":
        fact = f"hearing time changed from {_value(change.before)} to {_value(change.after)}"
    elif change.kind == "moved_location":
        fact = (
            f"hearing location changed from {_value(change.before)} "
            f"to {_value(change.after)}"
        )
    else:
        fact = "packet PDF attached"
    return f"- {_label(change)} - {fact}. Source: <{change.source_url}>"


def format_agenda_diff_md(diff: AgendaChangeDiff) -> str:
    """Render a factual Markdown change alert for ``diff``."""
    lines = [
        f"# Agenda changes: {diff.meeting_id}",
        "",
        f"Previous snapshot: <{diff.prev_source_url}>",
        f"Current snapshot: <{diff.curr_source_url}>",
    ]
    sections = (
        ("Added items", diff.added),
        ("Removed items", diff.removed),
        ("Tabled items", diff.tabled),
        ("Moved hearings", diff.moved),
        ("New packet PDFs", diff.new_packets),
    )
    if not diff.has_changes:
        lines += ["", "No changes between snapshots."]
    for heading, changes in sections:
        if changes:
            lines += ["", f"## {heading}", ""]
            lines += [_line(change) for change in changes]
    return "\n".join(lines) + "\n"
