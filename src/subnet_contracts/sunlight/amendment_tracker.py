"""Deterministic amendment tracking across legislative bill prints (Sunlight on Government).

The tracker compares successive public prints of one bill (for example
``Original -> Print A -> Print B``) and reports objective, line-level and
section-level text changes.  It measures the public record only: it makes no
judgement about the substance of an amendment and attributes nothing to any
individual.

Each version is a :class:`BillVersion` (or a mapping with the same keys)::

    {"label": "Print A",
     "url": "https://legislature.example.gov/bills/2026/S100/print-a",
     "text": "Section 1. Short title.\\nThis act may be cited as ..."}

Official print URLs and section header lines are carried through to the output
exactly as supplied.  Section headers are lines that begin with ``Section``,
``Sec.`` or ``§`` (case-insensitive) followed by a number such as ``1``,
``2-a`` or ``3.1``.  Text before the first header belongs to the
``preamble`` section.  A section number repeated within one print is keyed as
``"<number> (2)"``, ``"<number> (3)"`` and so on, in order of appearance.

Diffs are computed with :mod:`difflib` with ``autojunk`` disabled, so the same
input always yields the same output.  Only the Python standard library is
used and every result is JSON-compatible via ``to_dict()``.
"""
from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "BillVersion",
    "LineChange",
    "SectionChange",
    "VersionDiff",
    "AmendmentHistory",
    "PREAMBLE_ID",
    "diff_bill_versions",
]

PREAMBLE_ID = "preamble"

_SECTION_HEADER = re.compile(
    r"^\s*(?:section|sec\.|§)\s*(\d+(?:[.\-]?[a-z0-9]+)*)", re.IGNORECASE
)


@dataclass(frozen=True)
class BillVersion:
    """One official print of a bill."""

    label: str
    url: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "url": self.url, "text": self.text}


@dataclass(frozen=True)
class LineChange:
    """One non-equal :mod:`difflib` opcode between two prints.

    Spans are 0-based, half-open line ranges into each print's lines.
    """

    op: str
    before_span: tuple[int, int]
    after_span: tuple[int, int]
    before_lines: tuple[str, ...]
    after_lines: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op,
            "before_span": list(self.before_span),
            "after_span": list(self.after_span),
            "before_lines": list(self.before_lines),
            "after_lines": list(self.after_lines),
        }


@dataclass(frozen=True)
class SectionChange:
    """A section that was added, removed or modified between two prints."""

    section_id: str
    status: str
    header_before: str | None
    header_after: str | None
    lines_added: int
    lines_removed: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "status": self.status,
            "header_before": self.header_before,
            "header_after": self.header_after,
            "lines_added": self.lines_added,
            "lines_removed": self.lines_removed,
        }


@dataclass(frozen=True)
class VersionDiff:
    """Changes from one print of a bill to another."""

    from_label: str
    to_label: str
    from_url: str
    to_url: str
    line_changes: tuple[LineChange, ...]
    section_changes: tuple[SectionChange, ...]
    unified_diff: tuple[str, ...]
    lines_added: int
    lines_removed: int

    @property
    def unchanged(self) -> bool:
        return not self.line_changes

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_label": self.from_label,
            "to_label": self.to_label,
            "from_url": self.from_url,
            "to_url": self.to_url,
            "lines_added": self.lines_added,
            "lines_removed": self.lines_removed,
            "line_changes": [change.to_dict() for change in self.line_changes],
            "section_changes": [
                change.to_dict() for change in self.section_changes
            ],
            "unified_diff": list(self.unified_diff),
        }


@dataclass(frozen=True)
class AmendmentHistory:
    """Successive diffs across an ordered series of bill prints.

    ``diffs`` holds one entry per adjacent pair of prints; ``cumulative``
    compares the first print with the last when more than two are supplied.
    """

    bill_id: str | None
    versions: tuple[BillVersion, ...]
    diffs: tuple[VersionDiff, ...]
    cumulative: VersionDiff | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "bill_id": self.bill_id,
            "versions": [
                {"label": version.label, "url": version.url}
                for version in self.versions
            ],
            "diffs": [diff.to_dict() for diff in self.diffs],
            "cumulative": (
                None if self.cumulative is None else self.cumulative.to_dict()
            ),
        }


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    return value


def _coerce_version(value: Any, index: int) -> BillVersion:
    where = f"versions[{index}]"
    if isinstance(value, BillVersion):
        label, url, text = value.label, value.url, value.text
    elif isinstance(value, Mapping):
        missing = [key for key in ("label", "url", "text") if key not in value]
        if missing:
            raise ValueError(f"{where}: missing {', '.join(missing)}")
        label, url, text = value["label"], value["url"], value["text"]
    else:
        raise TypeError(f"{where}: must be a BillVersion or a mapping")
    label = _require_text(label, f"{where}.label")
    url = _require_text(url, f"{where}.url")
    text = _require_text(text, f"{where}.text")
    if not label.strip():
        raise ValueError(f"{where}.label: must not be blank")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{where}.url: must be an absolute http(s) URL")
    return BillVersion(label=label, url=url, text=text)


def _split_sections(lines: list[str]) -> dict[str, tuple[str | None, list[str]]]:
    """Map section keys to ``(exact header line, body lines)`` in order."""
    sections: dict[str, tuple[str | None, list[str]]] = {}
    seen: dict[str, int] = {}
    current = PREAMBLE_ID
    for line in lines:
        match = _SECTION_HEADER.match(line)
        if match:
            number = match.group(1).casefold()
            seen[number] = seen.get(number, 0) + 1
            current = number if seen[number] == 1 else f"{number} ({seen[number]})"
            sections[current] = (line, [])
            continue
        if current not in sections:
            sections[current] = (None, [])
        sections[current][1].append(line)
    return sections


def _count_changes(before: list[str], after: list[str]) -> tuple[int, int]:
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op != "equal":
            removed += i2 - i1
            added += j2 - j1
    return added, removed


def _section_changes(
    before: list[str], after: list[str]
) -> tuple[SectionChange, ...]:
    old = _split_sections(before)
    new = _split_sections(after)
    order = list(old) + [key for key in new if key not in old]
    changes: list[SectionChange] = []
    for key in order:
        old_header, old_body = old.get(key, (None, []))
        new_header, new_body = new.get(key, (None, []))
        old_lines = ([old_header] if old_header is not None else []) + old_body
        new_lines = ([new_header] if new_header is not None else []) + new_body
        if key not in new:
            status = "removed"
        elif key not in old:
            status = "added"
        elif old_lines != new_lines:
            status = "modified"
        else:
            continue
        added, removed = _count_changes(old_lines, new_lines)
        changes.append(
            SectionChange(
                section_id=key,
                status=status,
                header_before=old_header,
                header_after=new_header,
                lines_added=added,
                lines_removed=removed,
            )
        )
    return tuple(changes)


def _diff_pair(before: BillVersion, after: BillVersion) -> VersionDiff:
    old_lines = before.text.splitlines()
    new_lines = after.text.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    line_changes = tuple(
        LineChange(
            op=op,
            before_span=(i1, i2),
            after_span=(j1, j2),
            before_lines=tuple(old_lines[i1:i2]),
            after_lines=tuple(new_lines[j1:j2]),
        )
        for op, i1, i2, j1, j2 in matcher.get_opcodes()
        if op != "equal"
    )
    unified = tuple(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=before.label,
            tofile=after.label,
            lineterm="",
        )
    )
    return VersionDiff(
        from_label=before.label,
        to_label=after.label,
        from_url=before.url,
        to_url=after.url,
        line_changes=line_changes,
        section_changes=_section_changes(old_lines, new_lines),
        unified_diff=unified,
        lines_added=sum(len(change.after_lines) for change in line_changes),
        lines_removed=sum(len(change.before_lines) for change in line_changes),
    )


def diff_bill_versions(
    versions: Iterable[BillVersion | Mapping[str, Any]],
    *,
    bill_id: str | None = None,
) -> AmendmentHistory:
    """Diff an ordered series of bill prints, oldest first.

    Raises ``ValueError`` for an empty series, duplicate labels, blank labels
    or non-http(s) URLs, and ``TypeError`` for malformed entries.
    """
    if isinstance(versions, (str, bytes, Mapping)):
        raise TypeError("versions: must be a sequence of bill versions")
    if bill_id is not None:
        _require_text(bill_id, "bill_id")
    coerced = tuple(
        _coerce_version(value, index) for index, value in enumerate(versions)
    )
    if not coerced:
        raise ValueError("versions: at least one bill version is required")
    labels = [version.label for version in coerced]
    duplicates = sorted({label for label in labels if labels.count(label) > 1})
    if duplicates:
        raise ValueError(f"versions: duplicate labels {duplicates}")
    diffs = tuple(
        _diff_pair(before, after) for before, after in zip(coerced, coerced[1:])
    )
    cumulative = _diff_pair(coerced[0], coerced[-1]) if len(coerced) > 2 else None
    return AmendmentHistory(
        bill_id=bill_id, versions=coerced, diffs=diffs, cumulative=cumulative
    )
