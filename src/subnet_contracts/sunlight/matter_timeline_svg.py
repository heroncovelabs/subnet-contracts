"""Chronological SVG milestone timeline for a tracked civic matter.

Each milestone is a :class:`MatterMilestone` naming one recorded step of a
matter (ordinance, resolution, bill) through its legislative body:

- ``stage``: one of :data:`MATTER_STAGES` (introduced, committee referral,
  public hearing, amended, roll-call vote, enacted or tabled);
- ``date_iso``: the date the step happened, as ``YYYY-MM-DD``;
- ``detail``: optional factual note, e.g. ``"Referred to Finance Committee"``;
- ``document_title`` / ``document_url``: optional official document marker
  (agenda, minutes, amended text); both or neither must be given, and the URL
  must be ``https://``.

:func:`render_matter_timeline_svg` restates the supplied facts only, sorted by
date then stage order, and escapes every string so the SVG is well-formed XML.
The output is deterministic for the same input.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape, quoteattr

__all__ = ["MATTER_STAGES", "MatterMilestone", "render_matter_timeline_svg"]

# Display labels, in the order milestones of the same date are listed.
MATTER_STAGES: dict[str, str] = {
    "introduced": "Introduced",
    "committee_referral": "Committee referral",
    "public_hearing": "Public hearing",
    "amended": "Amended",
    "roll_call_vote": "Roll-call vote",
    "enacted": "Enacted",
    "tabled": "Tabled",
}

_STAGE_ORDER = {stage: index for index, stage in enumerate(MATTER_STAGES)}
_TERMINAL_STAGES = frozenset({"enacted", "tabled"})

_WIDTH = 720
_HEADER_HEIGHT = 64
_ROW_HEIGHT = 72
_AXIS_X = 140
_TEXT_X = 164


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    text = " ".join(value.split())
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF) for char in text):
        raise ValueError(f"{label}: contains characters not allowed in XML")
    return text


def _parse_date(value: Any, label: str) -> date:
    text = _text(value, label)
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO date (YYYY-MM-DD), got {value!r}") from None


def _https_url(value: Any, label: str) -> str:
    url = _text(value, label)
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError(f"{label}: must be an https:// URL")
    return url


@dataclass(frozen=True)
class MatterMilestone:
    """One recorded step of a civic matter, optionally with its official document."""

    stage: str
    date_iso: str
    detail: str | None = None
    document_title: str | None = None
    document_url: str | None = None

    def __post_init__(self) -> None:
        if self.stage not in MATTER_STAGES:
            raise ValueError(f"stage: must be one of {sorted(MATTER_STAGES)}, got {self.stage!r}")
        object.__setattr__(self, "date_iso", _parse_date(self.date_iso, "date_iso").isoformat())
        if self.detail is not None:
            object.__setattr__(self, "detail", _text(self.detail, "detail"))
        if (self.document_title is None) != (self.document_url is None):
            raise ValueError("document_title and document_url must be given together")
        if self.document_title is not None:
            object.__setattr__(self, "document_title", _text(self.document_title, "document_title"))
            object.__setattr__(self, "document_url", _https_url(self.document_url, "document_url"))


def _sorted_milestones(milestones: Iterable[MatterMilestone]) -> list[MatterMilestone]:
    items = list(milestones)
    if not items:
        raise ValueError("milestones: at least one milestone is required")
    for index, milestone in enumerate(items):
        if not isinstance(milestone, MatterMilestone):
            raise TypeError(f"milestones[{index}]: expected MatterMilestone, got {type(milestone).__name__}")
    ordered = sorted(items, key=lambda m: (m.date_iso, _STAGE_ORDER[m.stage]))

    if sum(m.stage == "introduced" for m in ordered) > 1:
        raise ValueError("milestones: a matter can only be introduced once")
    if ordered[0].stage != "introduced" and any(m.stage == "introduced" for m in ordered):
        raise ValueError("milestones: no milestone may precede introduction")
    terminal = [m for m in ordered if m.stage in _TERMINAL_STAGES]
    if len(terminal) > 1:
        raise ValueError("milestones: at most one enacted or tabled milestone is allowed")
    if terminal and ordered[-1] is not terminal[0]:
        raise ValueError(f"milestones: no milestone may follow {terminal[0].stage}")
    return ordered


def _row(milestone: MatterMilestone, index: int) -> list[str]:
    y = _HEADER_HEIGHT + index * _ROW_HEIGHT + 24
    stage_class = "terminal" if milestone.stage in _TERMINAL_STAGES else "step"
    lines = [
        f'<g class="milestone" data-stage="{milestone.stage}" data-date="{milestone.date_iso}">',
        f'<circle class="marker {stage_class}" cx="{_AXIS_X}" cy="{y}" r="7"/>',
        f'<text class="date" x="{_AXIS_X - 16}" y="{y + 5}" text-anchor="end">{milestone.date_iso}</text>',
        f'<text class="stage" x="{_TEXT_X}" y="{y + 5}">{escape(MATTER_STAGES[milestone.stage])}</text>',
    ]
    if milestone.detail is not None:
        lines.append(f'<text class="detail" x="{_TEXT_X}" y="{y + 24}">{escape(milestone.detail)}</text>')
    if milestone.document_url is not None:
        doc_y = y + (44 if milestone.detail is not None else 24)
        lines.extend(
            [
                f'<a class="document" href={quoteattr(milestone.document_url)}>',
                f'<rect class="doc-marker" x="{_TEXT_X}" y="{doc_y - 9}" width="8" height="10"/>',
                f'<text class="doc-title" x="{_TEXT_X + 14}" y="{doc_y}">{escape(milestone.document_title)}</text>',
                "</a>",
            ]
        )
    lines.append("</g>")
    return lines


def render_matter_timeline_svg(title: str, milestones: Iterable[MatterMilestone]) -> str:
    """Render ``milestones`` as a vertical, chronological SVG timeline headed by ``title``."""
    heading = escape(_text(title, "title"))
    ordered = _sorted_milestones(milestones)
    height = _HEADER_HEIGHT + len(ordered) * _ROW_HEIGHT
    axis_top = _HEADER_HEIGHT + 24
    axis_bottom = _HEADER_HEIGHT + (len(ordered) - 1) * _ROW_HEIGHT + 24
    span = f"{ordered[0].date_iso} to {ordered[-1].date_iso}"
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{_WIDTH}" height="{height}" '
        f'viewBox="0 0 {_WIDTH} {height}" role="img" aria-labelledby="timeline-title timeline-desc">',
        f'<title id="timeline-title">{heading}</title>',
        f'<desc id="timeline-desc">{len(ordered)} milestone{"" if len(ordered) == 1 else "s"}, {span}</desc>',
        "<style>"
        "text{font-family:sans-serif;fill:#1a1a1a}"
        ".heading{font-size:20px;font-weight:bold}"
        ".date{font-size:13px;fill:#444}"
        ".stage{font-size:15px;font-weight:bold}"
        ".detail,.doc-title{font-size:13px}"
        ".doc-title{fill:#0645ad;text-decoration:underline}"
        ".axis{stroke:#888;stroke-width:2}"
        ".marker{stroke:#1a1a1a;stroke-width:2;fill:#fff}"
        ".marker.terminal{fill:#1a1a1a}"
        ".doc-marker{fill:#0645ad}"
        "</style>",
        f'<rect width="{_WIDTH}" height="{height}" fill="#fff"/>',
        f'<text class="heading" x="24" y="36">{heading}</text>',
        f'<line class="axis" x1="{_AXIS_X}" y1="{axis_top}" x2="{_AXIS_X}" y2="{axis_bottom}"/>',
    ]
    for index, milestone in enumerate(ordered):
        lines.extend(_row(milestone, index))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
