"""Factual diff between sequential prints of one state bill (Sunlight on Government).

Compares two official prints of the same bill (for example ``Print A ->
Print B`` of a New York, South Carolina, Florida or Wyoming bill) and reports
only what changed in the public record:

* statutory paragraphs added or removed,
* sponsors added or removed,
* committee referrals added or removed.

Paragraphs, sponsor names and committee names are compared after collapsing
runs of whitespace; their original text is otherwise carried through
unchanged.  Paragraphs are compared as a multiset, so a paragraph that only
moves position is not reported, while a duplicated paragraph is.  Output order
always follows the order of the input prints, so the same input yields the
same output.

The rendered Markdown and HTML summaries state counts and quoted text only:
they make no judgement about the substance of an amendment.  Only the Python
standard library is used and every result is JSON-compatible via
``to_dict()``.
"""
from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

__all__ = [
    "BillPrint",
    "BillDiff",
    "diff_bill_prints",
    "render_bill_diff_md",
    "render_bill_diff_html",
]

_WHITESPACE = re.compile(r"\s+")
_STATE_CODE = re.compile(r"^[A-Z]{2}$")
_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|~])")


def _normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _clean_items(values: Iterable[str], kind: str) -> tuple[str, ...]:
    if isinstance(values, str):
        raise TypeError(f"{kind} must be a sequence of strings, not a string")
    cleaned = []
    for value in values:
        if not isinstance(value, str):
            raise TypeError(f"{kind} entries must be strings")
        normalized = _normalize(value)
        if normalized:
            cleaned.append(normalized)
    return tuple(cleaned)


def _dedupe(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


@dataclass(frozen=True)
class BillPrint:
    """One official print of a state bill.

    ``state`` is a two-letter postal code (``"NY"``); it is upper-cased.
    Blank paragraphs, sponsors and committees are dropped and whitespace is
    collapsed; sponsors and committees are de-duplicated keeping first
    appearance.
    """

    state: str
    bill_id: str
    print_label: str
    paragraphs: tuple[str, ...] = ()
    sponsors: tuple[str, ...] = ()
    committees: tuple[str, ...] = ()
    url: str = ""

    def __post_init__(self) -> None:
        state = _normalize(str(self.state)).upper()
        if not _STATE_CODE.match(state):
            raise ValueError(f"state must be a two-letter code, got {self.state!r}")
        bill_id = _normalize(str(self.bill_id))
        if not bill_id:
            raise ValueError("bill_id must not be empty")
        print_label = _normalize(str(self.print_label))
        if not print_label:
            raise ValueError("print_label must not be empty")
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "bill_id", bill_id)
        object.__setattr__(self, "print_label", print_label)
        object.__setattr__(
            self, "paragraphs", _clean_items(self.paragraphs, "paragraphs")
        )
        object.__setattr__(
            self, "sponsors", _dedupe(_clean_items(self.sponsors, "sponsors"))
        )
        object.__setattr__(
            self, "committees", _dedupe(_clean_items(self.committees, "committees"))
        )
        object.__setattr__(self, "url", str(self.url).strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "bill_id": self.bill_id,
            "print_label": self.print_label,
            "url": self.url,
            "paragraphs": list(self.paragraphs),
            "sponsors": list(self.sponsors),
            "committees": list(self.committees),
        }


@dataclass(frozen=True)
class BillDiff:
    """Factual changes from ``old_label`` to ``new_label`` of one bill."""

    state: str
    bill_id: str
    old_label: str
    new_label: str
    old_url: str = ""
    new_url: str = ""
    added_paragraphs: tuple[str, ...] = ()
    removed_paragraphs: tuple[str, ...] = ()
    sponsors_added: tuple[str, ...] = ()
    sponsors_removed: tuple[str, ...] = ()
    committees_added: tuple[str, ...] = ()
    committees_removed: tuple[str, ...] = ()

    @property
    def unchanged(self) -> bool:
        return not (
            self.added_paragraphs
            or self.removed_paragraphs
            or self.sponsors_added
            or self.sponsors_removed
            or self.committees_added
            or self.committees_removed
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "bill_id": self.bill_id,
            "old_label": self.old_label,
            "new_label": self.new_label,
            "old_url": self.old_url,
            "new_url": self.new_url,
            "unchanged": self.unchanged,
            "added_paragraphs": list(self.added_paragraphs),
            "removed_paragraphs": list(self.removed_paragraphs),
            "sponsors_added": list(self.sponsors_added),
            "sponsors_removed": list(self.sponsors_removed),
            "committees_added": list(self.committees_added),
            "committees_removed": list(self.committees_removed),
        }


def _multiset_minus(
    items: tuple[str, ...], other: tuple[str, ...]
) -> tuple[str, ...]:
    """Items of ``items`` not matched in ``other``, in ``items`` order."""
    remaining = Counter(other)
    result = []
    for item in items:
        if remaining[item]:
            remaining[item] -= 1
        else:
            result.append(item)
    return tuple(result)


def diff_bill_prints(old_print: BillPrint, new_print: BillPrint) -> BillDiff:
    """Compare two prints of the same bill.

    Raises :class:`TypeError` for non-:class:`BillPrint` inputs and
    :class:`ValueError` when the prints belong to different bills or share a
    print label.
    """
    if not isinstance(old_print, BillPrint) or not isinstance(new_print, BillPrint):
        raise TypeError("diff_bill_prints expects two BillPrint instances")
    if (old_print.state, old_print.bill_id) != (new_print.state, new_print.bill_id):
        raise ValueError(
            "prints belong to different bills: "
            f"{old_print.state} {old_print.bill_id} vs "
            f"{new_print.state} {new_print.bill_id}"
        )
    if old_print.print_label == new_print.print_label:
        raise ValueError(f"both prints are labelled {old_print.print_label!r}")
    return BillDiff(
        state=old_print.state,
        bill_id=old_print.bill_id,
        old_label=old_print.print_label,
        new_label=new_print.print_label,
        old_url=old_print.url,
        new_url=new_print.url,
        added_paragraphs=_multiset_minus(new_print.paragraphs, old_print.paragraphs),
        removed_paragraphs=_multiset_minus(old_print.paragraphs, new_print.paragraphs),
        sponsors_added=_multiset_minus(new_print.sponsors, old_print.sponsors),
        sponsors_removed=_multiset_minus(old_print.sponsors, new_print.sponsors),
        committees_added=_multiset_minus(new_print.committees, old_print.committees),
        committees_removed=_multiset_minus(
            old_print.committees, new_print.committees
        ),
    )


def _md(text: str) -> str:
    return _MD_SPECIAL.sub(r"\\\1", text)


def _sections(diff: BillDiff) -> list[tuple[str, tuple[str, ...]]]:
    return [
        ("Paragraphs added", diff.added_paragraphs),
        ("Paragraphs removed", diff.removed_paragraphs),
        ("Sponsors added", diff.sponsors_added),
        ("Sponsors removed", diff.sponsors_removed),
        ("Committee referrals added", diff.committees_added),
        ("Committee referrals removed", diff.committees_removed),
    ]


def render_bill_diff_md(diff: BillDiff) -> str:
    """Render ``diff`` as a deterministic, escaped Markdown summary."""
    title = f"{diff.state} {diff.bill_id}: {diff.old_label} → {diff.new_label}"
    lines = [f"# {_md(title)}", ""]
    for label, url in (("Old print", diff.old_url), ("New print", diff.new_url)):
        if url:
            lines.append(f"- {label}: <{url.replace('>', '%3E')}>")
    if diff.old_url or diff.new_url:
        lines.append("")
    if diff.unchanged:
        lines.append("No changes between these prints.")
        return "\n".join(lines) + "\n"
    for heading, items in _sections(diff):
        lines.append(f"## {heading} ({len(items)})")
        lines.append("")
        if items:
            lines.extend(f"- {_md(item)}" for item in items)
        else:
            lines.append("None.")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def render_bill_diff_html(diff: BillDiff) -> str:
    """Render ``diff`` as an escaped HTML ``<section>`` fragment."""
    esc = html.escape
    title = f"{diff.state} {diff.bill_id}: {diff.old_label} → {diff.new_label}"
    lines = ['<section class="bill-diff">', f"<h1>{esc(title)}</h1>"]
    links = [
        f'<li>{label}: <a href="{esc(url)}">{esc(url)}</a></li>'
        for label, url in (("Old print", diff.old_url), ("New print", diff.new_url))
        if url
    ]
    if links:
        lines.extend(["<ul>", *links, "</ul>"])
    if diff.unchanged:
        lines.append("<p>No changes between these prints.</p>")
    else:
        for heading, items in _sections(diff):
            lines.append(f"<h2>{esc(heading)} ({len(items)})</h2>")
            if items:
                lines.append("<ul>")
                lines.extend(f"<li>{esc(item)}</li>" for item in items)
                lines.append("</ul>")
            else:
                lines.append("<p>None.</p>")
    lines.append("</section>")
    return "\n".join(lines) + "\n"
