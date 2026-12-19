"""Deterministic section-level diffs between versions of a local ordinance.

Compares two published drafts of the same municipal ordinance or local law
(for example the introduced text against an amended draft) section by
section.  Only the Python standard library is used, and the output contains
the published text and its changes only: no commentary or characterization
is ever added.

Versions
--------
:class:`OrdinanceVersion` holds one draft: ``ordinance_id`` (for example
``"Local Law 7 of 2026"``), ``version_label`` (for example ``"Introduced"``),
``draft_timestamp`` (the official ISO 8601 draft timestamp, kept verbatim)
and ``sections``, either a mapping or a sequence of ``(number, text)`` pairs.
Section numbers are non-blank strings kept exactly as published (after
trimming surrounding whitespace) and must be unique within a version.
Section order is preserved.

Diffs
-----
:func:`diff_ordinance_versions` returns a JSON-compatible ``dict`` with
``ordinance_id``, ``old`` and ``new`` (each ``{"version_label",
"draft_timestamp"}``) and ``sections``.  Sections follow the new version's
order; a removed section is placed directly after the nearest section that
preceded it in the old version and survives in the new one.  Each section
entry has ``section``, ``status`` (``"added"``, ``"removed"``,
``"modified"`` or ``"unchanged"``), ``old_text`` and ``new_text`` (``None``
for a side without the section), ``unified_diff`` (unified diff lines, empty
when unchanged) and ``rows`` for side-by-side display.  Each row is
``{"tag", "old_line_no", "old_line", "new_line_no", "new_line"}`` where
``tag`` is ``"equal"``, ``"delete"``, ``"insert"`` or ``"replace"`` and a
missing side is ``None``.

:func:`render_ordinance_diff_html` renders such a diff as an HTML fragment
with one two-column table per section; every value is HTML-escaped.
"""

from __future__ import annotations

import difflib
import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

__all__ = ["OrdinanceVersion", "diff_ordinance_versions", "render_ordinance_diff_html"]


def _non_blank(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _timestamp(value: Any) -> str:
    text = _non_blank(value, "draft_timestamp")
    # Python 3.10's fromisoformat() does not accept a trailing "Z".
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        datetime.fromisoformat(candidate)
    except ValueError:
        raise ValueError(f"draft_timestamp: not an ISO 8601 timestamp: {text!r}") from None
    return text


def _sections(value: Any) -> tuple[tuple[str, str], ...]:
    if isinstance(value, Mapping):
        pairs = list(value.items())
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        pairs = list(value)
    else:
        raise TypeError("sections: must be a mapping or a sequence of (number, text) pairs")
    seen: set[str] = set()
    result = []
    for index, pair in enumerate(pairs):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise TypeError(f"sections[{index}]: must be a (number, text) pair")
        number = _non_blank(pair[0], f"sections[{index}] number")
        if number in seen:
            raise ValueError(f"sections: duplicate section number {number!r}")
        if not isinstance(pair[1], str):
            raise TypeError(f"sections[{index}] text: must be a string")
        seen.add(number)
        result.append((number, pair[1]))
    return tuple(result)


@dataclass(frozen=True)
class OrdinanceVersion:
    """One published draft of an ordinance, validated on construction."""

    ordinance_id: str
    version_label: str
    draft_timestamp: str
    sections: Any

    def __post_init__(self) -> None:
        object.__setattr__(self, "ordinance_id", _non_blank(self.ordinance_id, "ordinance_id"))
        object.__setattr__(self, "version_label", _non_blank(self.version_label, "version_label"))
        object.__setattr__(self, "draft_timestamp", _timestamp(self.draft_timestamp))
        object.__setattr__(self, "sections", _sections(self.sections))


def _section_order(old: dict[str, str], new: dict[str, str]) -> list[str]:
    anchored: dict[str | None, list[str]] = {}
    anchor: str | None = None
    for number in old:
        if number in new:
            anchor = number
        else:
            anchored.setdefault(anchor, []).append(number)
    order = list(anchored.get(None, []))
    for number in new:
        order.append(number)
        order.extend(anchored.get(number, []))
    return order


def _side_by_side(old_lines: list[str], new_lines: list[str]) -> list[dict[str, Any]]:
    rows = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        for offset in range(max(i2 - i1, j2 - j1)):
            i, j = i1 + offset, j1 + offset
            rows.append(
                {
                    "tag": tag,
                    "old_line_no": i + 1 if i < i2 else None,
                    "old_line": old_lines[i] if i < i2 else None,
                    "new_line_no": j + 1 if j < j2 else None,
                    "new_line": new_lines[j] if j < j2 else None,
                }
            )
    return rows


def _side_header(version: OrdinanceVersion, number: str) -> str:
    return f"{version.ordinance_id} :: {number} ({version.version_label})"


def diff_ordinance_versions(old_ver: OrdinanceVersion, new_ver: OrdinanceVersion) -> dict[str, Any]:
    """Diff two drafts of the same ordinance section by section."""
    for name, version in (("old_ver", old_ver), ("new_ver", new_ver)):
        if not isinstance(version, OrdinanceVersion):
            raise TypeError(f"{name}: must be an OrdinanceVersion")
    if old_ver.ordinance_id != new_ver.ordinance_id:
        raise ValueError(
            f"ordinance_id mismatch: {old_ver.ordinance_id!r} != {new_ver.ordinance_id!r}"
        )
    old = dict(old_ver.sections)
    new = dict(new_ver.sections)

    sections = []
    for number in _section_order(old, new):
        old_text, new_text = old.get(number), new.get(number)
        if old_text is None:
            status = "added"
        elif new_text is None:
            status = "removed"
        elif old_text == new_text:
            status = "unchanged"
        else:
            status = "modified"
        old_lines = old_text.splitlines() if old_text is not None else []
        new_lines = new_text.splitlines() if new_text is not None else []
        unified = list(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=_side_header(old_ver, number),
                tofile=_side_header(new_ver, number),
                fromfiledate=old_ver.draft_timestamp,
                tofiledate=new_ver.draft_timestamp,
                lineterm="",
            )
        )
        sections.append(
            {
                "section": number,
                "status": status,
                "old_text": old_text,
                "new_text": new_text,
                "unified_diff": unified,
                "rows": _side_by_side(old_lines, new_lines),
            }
        )
    return {
        "ordinance_id": old_ver.ordinance_id,
        "old": {"version_label": old_ver.version_label, "draft_timestamp": old_ver.draft_timestamp},
        "new": {"version_label": new_ver.version_label, "draft_timestamp": new_ver.draft_timestamp},
        "sections": sections,
    }


def _cell(line_no: int | None, line: str | None, side: str) -> str:
    if line is None:
        return f'<td class="{side} empty"></td><td class="{side} empty"></td>'
    return f'<td class="{side} line-no">{line_no}</td><td class="{side} text">{html.escape(line)}</td>'


def _version_header(side: Mapping[str, Any], css: str) -> str:
    label = html.escape(side["version_label"])
    stamp = html.escape(side["draft_timestamp"])
    return f'<th colspan="2" class="{css}">{label} <time datetime="{stamp}">{stamp}</time></th>'


def render_ordinance_diff_html(diff: Mapping[str, Any]) -> str:
    """Render a diff from :func:`diff_ordinance_versions` as an HTML fragment."""
    header = "<tr>" + _version_header(diff["old"], "old") + _version_header(diff["new"], "new") + "</tr>"
    parts = [
        '<div class="ordinance-diff">',
        f"<h2>{html.escape(diff['ordinance_id'])}</h2>",
    ]
    for section in diff["sections"]:
        number = html.escape(section["section"])
        status = html.escape(section["status"])
        parts.append(f'<table class="ordinance-section {status}" data-section="{number}">')
        parts.append(f"<caption>Section {number} ({status})</caption>")
        parts.append(f"<thead>{header}</thead>")
        parts.append("<tbody>")
        for row in section["rows"]:
            parts.append(
                f'<tr class="{html.escape(row["tag"])}">'
                + _cell(row["old_line_no"], row["old_line"], "old")
                + _cell(row["new_line_no"], row["new_line"], "new")
                + "</tr>"
            )
        parts.append("</tbody>")
        parts.append("</table>")
    parts.append("</div>")
    return "\n".join(parts) + "\n"
