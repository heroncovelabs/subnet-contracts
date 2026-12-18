"""Roll-ups of multi-epoch GovernanceDiff results.

Each diff is a result of
:func:`subnet_contracts.governance_diff.diff_snapshots`; the sequence of diffs
is treated as a timeline in the order given, one epoch per diff. Changes are
assigned a severity from their kind:

- ``high``: ``removed`` (public evidence disappeared);
- ``medium``: ``modified`` and ``attachment_changed``;
- ``low``: ``added``.

All output is JSON-compatible and ordered deterministically, so the same
input always produces identical results. Only the standard library is used.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["SEVERITIES", "summarize_governance_timeline", "group_changes_by_severity"]

SEVERITIES = ("high", "medium", "low")
_SEVERITY_BY_KIND = {
    "removed": "high",
    "modified": "medium",
    "attachment_changed": "medium",
    "added": "low",
}
_KINDS = tuple(sorted(_SEVERITY_BY_KIND))
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def _epochs(diffs: Any) -> list[tuple[dict, list[dict]]]:
    """Validate the timeline and return each diff with its changes."""
    if isinstance(diffs, (str, bytes)) or not isinstance(diffs, Sequence):
        raise TypeError("diffs: must be a sequence of GovernanceDiff results")
    epochs = []
    for index, diff in enumerate(diffs):
        label = f"diffs[{index}]"
        if not isinstance(diff, Mapping):
            raise ValueError(f"{label}: must be an object")
        changes = diff.get("changes")
        if not isinstance(changes, list):
            raise ValueError(f"{label}.changes: must be a list")
        for change in changes:
            if not isinstance(change, Mapping):
                raise ValueError(f"{label}.changes: entries must be objects")
            if change.get("kind") not in _SEVERITY_BY_KIND:
                raise ValueError(f"{label}.changes: unsupported change kind")
            for field in ("record_id", "field"):
                if not isinstance(change.get(field), str):
                    raise ValueError(f"{label}.changes.{field}: must be a string")
        epochs.append((diff, changes))
    return epochs


def _observed_at(diff: Mapping) -> str | None:
    after = diff.get("after")
    if isinstance(after, Mapping) and isinstance(after.get("retrieved_at"), str):
        return after["retrieved_at"]
    return None


def _severity_counts(changes: list[dict]) -> dict[str, int]:
    counts = dict.fromkeys(SEVERITIES, 0)
    for change in changes:
        counts[_SEVERITY_BY_KIND[change["kind"]]] += 1
    return counts


def _cell(value: Any) -> str:
    """Escape untrusted text for a single-line markdown table cell."""
    text = " ".join(str(value).split())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def _markdown(summary: dict) -> str:
    severity = summary["counts_by_severity"]
    lines = [
        "# Governance timeline summary",
        "",
        f"- Epochs: {summary['epochs']}"
        f" ({summary['incomplete_epochs']} with incomplete fetches)",
        f"- Total changes: {summary['total_changes']}",
        "- Severity: " + ", ".join(f"{name} {severity[name]}" for name in SEVERITIES),
        "",
    ]
    if not summary["total_changes"]:
        lines.append("No governance changes observed.")
        return "\n".join(lines) + "\n"
    lines += [
        "## Churn hotspots",
        "",
        "| Record | Changes | Epochs | High | Medium | Low |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for spot in summary["hotspots"]:
        counts = spot["counts_by_severity"]
        lines.append(
            f"| {_cell(spot['record_id'])} | {spot['changes']} | {spot['epochs']}"
            f" | {counts['high']} | {counts['medium']} | {counts['low']} |"
        )
    lines += [
        "",
        "## Timeline",
        "",
        "| Epoch | Observed at | Changes | High | Medium | Low |",
        "| ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for epoch in summary["timeline"]:
        counts = epoch["counts_by_severity"]
        observed = "unknown" if epoch["observed_at"] is None else epoch["observed_at"]
        marker = " (incomplete)" if epoch["incomplete_fetch"] else ""
        lines.append(
            f"| {epoch['epoch']} | {_cell(observed)}{marker} | {epoch['changes']}"
            f" | {counts['high']} | {counts['medium']} | {counts['low']} |"
        )
    return "\n".join(lines) + "\n"


def group_changes_by_severity(diffs: Any) -> dict[str, list[dict]]:
    """Return every change keyed by severity, tagged with its epoch index.

    Within each severity, changes are ordered by epoch, record ID, field and
    kind. The input changes are copied, never mutated.
    """
    groups: dict[str, list[dict]] = {name: [] for name in SEVERITIES}
    for index, (_, changes) in enumerate(_epochs(diffs)):
        for change in changes:
            entry = {**change, "epoch": index}
            groups[_SEVERITY_BY_KIND[change["kind"]]].append(entry)
    for entries in groups.values():
        entries.sort(key=lambda c: (c["epoch"], c["record_id"], c["field"], c["kind"]))
    return groups


def summarize_governance_timeline(diffs: Any, *, hotspot_limit: int = 5) -> dict:
    """Return deterministic counts, churn hotspots and a markdown summary.

    Hotspots are the records with the most changes, ranked by change count,
    then by the number of epochs in which they changed, then by record ID.
    At most ``hotspot_limit`` hotspots are reported.
    """
    if isinstance(hotspot_limit, bool) or not isinstance(hotspot_limit, int):
        raise TypeError("hotspot_limit: must be an integer")
    if hotspot_limit < 0:
        raise ValueError("hotspot_limit: must be non-negative")
    epochs = _epochs(diffs)

    by_kind = dict.fromkeys(_KINDS, 0)
    timeline = []
    records: dict[str, dict] = {}
    for index, (diff, changes) in enumerate(epochs):
        for change in changes:
            by_kind[change["kind"]] += 1
            record = records.setdefault(
                change["record_id"], {"changes": [], "epochs": set()}
            )
            record["changes"].append(change)
            record["epochs"].add(index)
        timeline.append({
            "epoch": index,
            "observed_at": _observed_at(diff),
            "incomplete_fetch": diff.get("incomplete_fetch") is True,
            "changes": len(changes),
            "counts_by_severity": _severity_counts(changes),
        })

    hotspots = sorted(
        (
            {
                "record_id": record_id,
                "changes": len(record["changes"]),
                "epochs": len(record["epochs"]),
                "counts_by_severity": _severity_counts(record["changes"]),
            }
            for record_id, record in records.items()
        ),
        key=lambda spot: (-spot["changes"], -spot["epochs"], spot["record_id"]),
    )[:hotspot_limit]

    all_changes = [change for _, changes in epochs for change in changes]
    summary = {
        "epochs": len(epochs),
        "incomplete_epochs": sum(epoch["incomplete_fetch"] for epoch in timeline),
        "total_changes": len(all_changes),
        "changed_records": len(records),
        "counts_by_kind": by_kind,
        "counts_by_severity": _severity_counts(all_changes),
        "hotspots": hotspots,
        "timeline": timeline,
    }
    summary["markdown"] = _markdown(summary)
    return summary
