"""Coverage audit matrix for the locked Sunlight pilot jurisdictions.

The public entry points are :class:`JurisdictionCoverage` and
:func:`build_coverage_matrix`.  Each :class:`JurisdictionCoverage` record
states, for one jurisdiction on the locked pilot roster
(:data:`~subnet_contracts.sunlight.pilot_roster.PILOT_JURISDICTIONS`), the
coverage status of six operational capabilities (see :data:`DIMENSIONS`):

``calendar_feed``
    A machine-readable meeting calendar feed.
``agenda_minutes_archive``
    An archive of agendas and minutes.
``roll_call_votes``
    Recorded roll-call votes.
``public_comment_windows``
    Tracked public-comment windows.
``freshness_sla``
    The feed meets its freshness service-level agreement.
``official_source_verified``
    Records are verified against the official government source.

Every status is one of :data:`STATUSES`: ``"covered"``, ``"partial"``,
``"missing"`` or ``"not_applicable"``.

:func:`build_coverage_matrix` always yields one row per roster entry, in
canonical roster order, so all 20 pilot jurisdictions are audited.  A
jurisdiction without a record is reported as ``reported=False`` with every
capability ``"missing"``.  The matrix carries deterministic Markdown and HTML
renderings that describe record coverage only: no personal names, no scores
of people and no partisan labels.  Only the standard library is used.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Iterable, Optional

from subnet_contracts.sunlight.pilot_roster import (
    PILOT_JURISDICTIONS,
    Jurisdiction,
    get_jurisdiction,
)

__all__ = [
    "DIMENSIONS",
    "DIMENSION_LABELS",
    "STATUSES",
    "CoverageMatrix",
    "CoverageRow",
    "JurisdictionCoverage",
    "build_coverage_matrix",
]

STATUS_COVERED = "covered"
STATUS_PARTIAL = "partial"
STATUS_MISSING = "missing"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUSES: tuple[str, ...] = (STATUS_COVERED, STATUS_PARTIAL, STATUS_MISSING, STATUS_NOT_APPLICABLE)

DIMENSIONS: tuple[str, ...] = (
    "calendar_feed",
    "agenda_minutes_archive",
    "roll_call_votes",
    "public_comment_windows",
    "freshness_sla",
    "official_source_verified",
)

DIMENSION_LABELS: dict[str, str] = {
    "calendar_feed": "Calendar feed",
    "agenda_minutes_archive": "Agenda/minutes archive",
    "roll_call_votes": "Roll-call votes",
    "public_comment_windows": "Public-comment windows",
    "freshness_sla": "Freshness SLA",
    "official_source_verified": "Official source verified",
}

_STATUS_LABELS = {
    STATUS_COVERED: "covered",
    STATUS_PARTIAL: "partial",
    STATUS_MISSING: "missing",
    STATUS_NOT_APPLICABLE: "n/a",
}

_TITLE = "Sunlight Pilot Jurisdiction Coverage"


@dataclass(frozen=True)
class JurisdictionCoverage:
    """Coverage status of each capability for one roster jurisdiction.

    Raises :class:`TypeError` for non-string fields, :class:`KeyError` for a
    jurisdiction id not on the roster and :class:`ValueError` for a status
    outside :data:`STATUSES`.
    """

    jurisdiction_id: str
    calendar_feed: str = STATUS_MISSING
    agenda_minutes_archive: str = STATUS_MISSING
    roll_call_votes: str = STATUS_MISSING
    public_comment_windows: str = STATUS_MISSING
    freshness_sla: str = STATUS_MISSING
    official_source_verified: str = STATUS_MISSING

    def __post_init__(self) -> None:
        get_jurisdiction(self.jurisdiction_id)
        for name in DIMENSIONS:
            status = getattr(self, name)
            if not isinstance(status, str):
                raise TypeError(f"{name}: must be a string")
            if status not in STATUSES:
                raise ValueError(f"{name}: must be one of {', '.join(STATUSES)}; got {status!r}")

    def statuses(self) -> tuple[str, ...]:
        """Return the capability statuses in :data:`DIMENSIONS` order."""
        return tuple(getattr(self, name) for name in DIMENSIONS)


@dataclass(frozen=True)
class CoverageRow:
    """One matrix row: a roster jurisdiction and its capability statuses."""

    jurisdiction_id: str
    name: str
    tier: str
    reported: bool
    statuses: tuple[str, ...]

    @property
    def gaps(self) -> tuple[str, ...]:
        """Capabilities that are ``"partial"`` or ``"missing"``."""
        return tuple(
            name
            for name, status in zip(DIMENSIONS, self.statuses)
            if status in (STATUS_PARTIAL, STATUS_MISSING)
        )

    @property
    def complete(self) -> bool:
        return self.reported and not self.gaps


@dataclass(frozen=True)
class CoverageMatrix:
    """The audited matrix with per-capability status totals and renderings.

    ``totals`` maps each capability to a mapping of status to row count.
    """

    rows: tuple[CoverageRow, ...]
    totals: dict[str, dict[str, int]]
    markdown: str
    html: str

    @property
    def complete(self) -> bool:
        return all(row.complete for row in self.rows)


def build_coverage_matrix(records: Iterable[JurisdictionCoverage]) -> CoverageMatrix:
    """Audit ``records`` against every jurisdiction on the locked roster.

    Raises :class:`TypeError` for a non-iterable or a non-record entry and
    :class:`ValueError` for a jurisdiction reported more than once.
    """
    if records is None or isinstance(records, (str, bytes)):
        raise TypeError("records: must be an iterable of JurisdictionCoverage")
    by_id: dict[str, JurisdictionCoverage] = {}
    for record in records:
        if not isinstance(record, JurisdictionCoverage):
            raise TypeError("records: every entry must be a JurisdictionCoverage")
        if record.jurisdiction_id in by_id:
            raise ValueError(f"duplicate jurisdiction_id {record.jurisdiction_id!r}")
        by_id[record.jurisdiction_id] = record

    rows = tuple(
        _row(jurisdiction, by_id.get(jurisdiction.jurisdiction_id))
        for jurisdiction in PILOT_JURISDICTIONS
    )
    totals = {
        name: {status: sum(1 for row in rows if row.statuses[index] == status) for status in STATUSES}
        for index, name in enumerate(DIMENSIONS)
    }
    return CoverageMatrix(
        rows=rows,
        totals=totals,
        markdown=_render_markdown(rows, totals),
        html=_render_html(rows, totals),
    )


def _row(jurisdiction: Jurisdiction, record: Optional[JurisdictionCoverage]) -> CoverageRow:
    if record is None:
        statuses = (STATUS_MISSING,) * len(DIMENSIONS)
    else:
        statuses = record.statuses()
    return CoverageRow(
        jurisdiction_id=jurisdiction.jurisdiction_id,
        name=jurisdiction.name,
        tier=jurisdiction.tier,
        reported=record is not None,
        statuses=statuses,
    )


def _md_cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|")


def _summary_line(rows: tuple[CoverageRow, ...]) -> str:
    reported = sum(1 for row in rows if row.reported)
    complete = sum(1 for row in rows if row.complete)
    return f"Jurisdictions: {len(rows)}; reported: {reported}; fully covered: {complete}."


def _render_markdown(rows: tuple[CoverageRow, ...], totals: dict[str, dict[str, int]]) -> str:
    headers = ["Jurisdiction", "ID", "Tier", "Reported"] + [DIMENSION_LABELS[name] for name in DIMENSIONS]
    lines = [
        f"# {_TITLE}",
        "",
        _summary_line(rows),
        "",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        cells = [row.name, row.jurisdiction_id, row.tier, "yes" if row.reported else "no"]
        cells += [_STATUS_LABELS[status] for status in row.statuses]
        lines.append("| " + " | ".join(_md_cell(cell) for cell in cells) + " |")
    lines += [
        "",
        "## Totals",
        "",
        "| Capability | " + " | ".join(_STATUS_LABELS[status] for status in STATUSES) + " |",
        "| --- | " + " | ".join("---:" for _ in STATUSES) + " |",
    ]
    for name in DIMENSIONS:
        counts = " | ".join(str(totals[name][status]) for status in STATUSES)
        lines.append(f"| {DIMENSION_LABELS[name]} | {counts} |")
    return "\n".join(lines) + "\n"


def _render_html(rows: tuple[CoverageRow, ...], totals: dict[str, dict[str, int]]) -> str:
    esc = html.escape
    headers = ["Jurisdiction", "ID", "Tier", "Reported"] + [DIMENSION_LABELS[name] for name in DIMENSIONS]
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{esc(_TITLE)}</title>",
        "</head>",
        "<body>",
        f"<h1>{esc(_TITLE)}</h1>",
        f"<p>{esc(_summary_line(rows))}</p>",
        '<table class="coverage-matrix">',
        "<thead><tr>" + "".join(f'<th scope="col">{esc(h)}</th>' for h in headers) + "</tr></thead>",
        "<tbody>",
    ]
    for row in rows:
        cells = [
            f'<th scope="row">{esc(row.name)}</th>',
            f"<td>{esc(row.jurisdiction_id)}</td>",
            f"<td>{esc(row.tier)}</td>",
            f"<td>{'yes' if row.reported else 'no'}</td>",
        ]
        cells += [
            f'<td class="status-{esc(status)}">{esc(_STATUS_LABELS[status])}</td>' for status in row.statuses
        ]
        lines.append("<tr>" + "".join(cells) + "</tr>")
    lines += [
        "</tbody>",
        "</table>",
        "<h2>Totals</h2>",
        '<table class="coverage-totals">',
        '<thead><tr><th scope="col">Capability</th>'
        + "".join(f'<th scope="col">{esc(_STATUS_LABELS[status])}</th>' for status in STATUSES)
        + "</tr></thead>",
        "<tbody>",
    ]
    for name in DIMENSIONS:
        counts = "".join(f"<td>{totals[name][status]}</td>" for status in STATUSES)
        lines.append(f'<tr><th scope="row">{esc(DIMENSION_LABELS[name])}</th>{counts}</tr>')
    lines += ["</tbody>", "</table>", "</body>", "</html>"]
    return "\n".join(lines) + "\n"
