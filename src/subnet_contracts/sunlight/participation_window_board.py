"""'Open for Public Participation' panel of hearings and comment windows.

:func:`build_participation_board` takes participation opportunities and a
reference instant and returns a JSON-ready board of everything currently open,
soonest closing first. Each opportunity is a mapping with:

- ``kind``: ``"public_hearing"`` or ``"comment_window"``;
- ``id`` and ``title``: non-empty strings;
- ``jurisdiction``: ``"US"`` for federal items or a USPS state code;
- ``closes_at``: ISO 8601 timestamp with UTC offset (for a hearing, the last
  moment to take part, such as the hearing start or testimony deadline);
- optional ``opens_at`` (same format), ``body`` (agency or committee),
  ``location`` and ``submission_url`` (the official ``https://`` page where the
  public comments, registers or submits testimony).

An item is open while ``opens_at <= reference < closes_at``. Identical
repeated items collapse to one entry; repeated keys with conflicting content
raise ``ValueError``. :func:`render_board_json` and :func:`render_board_html`
render a board deterministically: the HTML is a self-contained fragment with
every value escaped and no scripts or remote assets.
"""
from __future__ import annotations

import html
import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "PANEL_TITLE",
    "build_participation_board",
    "render_board_html",
    "render_board_json",
]

PANEL_TITLE = "Open for Public Participation"

_KINDS = {"public_hearing": "Public hearing", "comment_window": "Comment window"}
_ACTIONS = {"public_hearing": "Register to testify", "comment_window": "Submit a comment"}

_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS "
    "MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI "
    "WY".split()
)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    url = _text(value, label)
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        raise ValueError(f"{label}: must be an https:// URL")
    return url


def _parse_instant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = _text(value, label)
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc).replace(microsecond=0)


def _format_instant(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _normalize(item: Any) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise ValueError("item: must be an object")
    kind = _text(item.get("kind"), "kind")
    if kind not in _KINDS:
        raise ValueError(f"kind: must be one of {sorted(_KINDS)}")
    jurisdiction = _text(item.get("jurisdiction"), "jurisdiction").upper()
    if jurisdiction != "US" and jurisdiction not in _STATE_CODES:
        raise ValueError(f"jurisdiction: unknown code {item.get('jurisdiction')!r}")
    opens = item.get("opens_at")
    closes = _parse_instant(item.get("closes_at"), "closes_at")
    opens = None if opens is None else _parse_instant(opens, "opens_at")
    if opens is not None and opens >= closes:
        raise ValueError("opens_at: must be before closes_at")
    return {
        "kind": kind,
        "id": _text(item.get("id"), "id"),
        "title": _text(item.get("title"), "title"),
        "jurisdiction": jurisdiction,
        "level": "federal" if jurisdiction == "US" else "state",
        "body": _optional_text(item.get("body"), "body"),
        "location": _optional_text(item.get("location"), "location"),
        "opens": opens,
        "closes": closes,
        "submission_url": _https_url(item.get("submission_url"), "submission_url"),
    }


def build_participation_board(
    items: Iterable[Mapping[str, Any]], reference_utc: datetime | str
) -> dict[str, Any]:
    """Return the board of opportunities open at ``reference_utc``.

    Entries are sorted by closing instant, then kind, jurisdiction and id.
    Items not yet open or already closed are counted under ``excluded``.
    """
    if isinstance(items, (str, bytes, Mapping)):
        raise ValueError("items: must be an iterable of item objects")
    reference = _parse_instant(reference_utc, "reference_utc")

    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in items:
        normalized = _normalize(item)
        key = (normalized["kind"], normalized["jurisdiction"], normalized["id"])
        if key in unique and unique[key] != normalized:
            raise ValueError(f"conflicting items for {':'.join(key)}")
        unique[key] = normalized

    excluded = {"closed": 0, "not_yet_open": 0}
    entries = []
    for normalized in unique.values():
        opens = normalized.pop("opens")
        closes = normalized.pop("closes")
        if closes <= reference:
            excluded["closed"] += 1
            continue
        if opens is not None and opens > reference:
            excluded["not_yet_open"] += 1
            continue
        remaining = int((closes - reference).total_seconds())
        normalized["closes_utc"] = _format_instant(closes)
        normalized["seconds_remaining"] = remaining
        normalized["days_remaining"] = remaining // 86_400
        entries.append(normalized)
    entries.sort(key=lambda e: (e["seconds_remaining"], e["kind"], e["jurisdiction"], e["id"]))

    return {
        "title": PANEL_TITLE,
        "reference_utc": _format_instant(reference),
        "entry_count": len(entries),
        "by_kind": {kind: sum(e["kind"] == kind for e in entries) for kind in _KINDS},
        "by_level": {
            level: sum(e["level"] == level for e in entries) for level in ("federal", "state")
        },
        "missing_submission_url": sum(e["submission_url"] is None for e in entries),
        "excluded": excluded,
        "entries": entries,
    }


def render_board_json(board: Mapping[str, Any]) -> str:
    """Serialize ``board`` as stable, key-sorted JSON ending in a newline."""
    return json.dumps(board, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _remaining_text(days: int) -> str:
    if days == 0:
        return "closes within 24 hours"
    return f"{days} day{'s' if days != 1 else ''} left"


def _render_entry(entry: Mapping[str, Any]) -> str:
    details = [_KINDS[entry["kind"]], entry["jurisdiction"]]
    details += [entry[field] for field in ("body", "location") if entry[field] is not None]
    if entry["submission_url"] is None:
        action = '<span class="no-link">No official submission link published</span>'
    else:
        action = (
            f'<a href="{_escape(entry["submission_url"])}" rel="noopener noreferrer">'
            f"{_escape(_ACTIONS[entry['kind']])}</a>"
        )
    return (
        f'<li class="{_escape(entry["kind"])}">'
        f'<strong>{_escape(entry["title"])}</strong> '
        f'<span class="details">{" &middot; ".join(_escape(d) for d in details)}</span> '
        f'<time datetime="{_escape(entry["closes_utc"])}">Closes {_escape(entry["closes_utc"])}'
        f"</time> ({_escape(_remaining_text(entry['days_remaining']))}) {action}</li>"
    )


def render_board_html(board: Mapping[str, Any]) -> str:
    """Render ``board`` as a self-contained HTML ``<section>`` fragment."""
    heading = f'<h2 id="participation-board-title">{_escape(board["title"])}</h2>'
    as_of = (
        f'<p class="as-of">As of <time datetime="{_escape(board["reference_utc"])}">'
        f'{_escape(board["reference_utc"])}</time></p>'
    )
    if board["entries"]:
        rows = "\n".join(_render_entry(entry) for entry in board["entries"])
        body = f"<ol>\n{rows}\n</ol>"
    else:
        body = '<p class="empty">No public hearings or comment windows are open right now.</p>'
    return (
        '<section class="participation-board" aria-labelledby="participation-board-title">\n'
        f"{heading}\n{as_of}\n{body}\n</section>\n"
    )
