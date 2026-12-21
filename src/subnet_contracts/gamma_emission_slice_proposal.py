"""Gamma emission-slice proposal formatter for subnet owners.

Builds a deterministic Markdown proposal that requests a Gamma emission slice
for a subnet. The proposal summarizes monthly offload task volume (tasks
offloaded to the subnet and how many of them were Graded) and the public
reference ranges published in the public repo that back the request.

Graded task records stay in the private repo and appear only as counts. Free
text is rejected if it mentions reserve or margin figures, so private
internals cannot leak into the external text. The proposal is signed as
"The Ormas team".
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "MonthlyOffloadVolume",
    "PublicReferenceRange",
    "SIGNATURE",
    "format_gamma_emission_slice_proposal",
]

SIGNATURE = "The Ormas team"

_U16_MAX = 0xFFFF
_BPS_MAX = 10_000
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_PRIVATE_TERMS = re.compile(r"reserve|margin", re.IGNORECASE)


def _integer(value: object, label: str, minimum: int = 0, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label}: must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        bound = f">= {minimum}" if maximum is None else f"between {minimum} and {maximum}"
        raise ValueError(f"{label}: must be {bound}")
    return value


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label}: must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{label}: must be finite and non-negative")
    return float(value)


def _public_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    if "|" in value or "\n" in value:
        raise ValueError(f"{label}: must be a single line without '|'")
    if _PRIVATE_TERMS.search(value):
        raise ValueError(f"{label}: must not reference private reserve or margin figures")
    return value.strip()


@dataclass(frozen=True)
class MonthlyOffloadVolume:
    """Tasks offloaded to the subnet in one calendar month (``YYYY-MM``)."""

    month: str
    offloaded_tasks: int
    graded_tasks: int

    def __post_init__(self) -> None:
        if not isinstance(self.month, str) or not _MONTH.match(self.month):
            raise ValueError("month: must be formatted as YYYY-MM")
        _integer(self.offloaded_tasks, f"{self.month}.offloaded_tasks")
        _integer(
            self.graded_tasks,
            f"{self.month}.graded_tasks",
            maximum=self.offloaded_tasks,
        )


@dataclass(frozen=True)
class PublicReferenceRange:
    """A reference range published in the public repo."""

    name: str
    low: float
    high: float
    unit: str

    def __post_init__(self) -> None:
        _public_text(self.name, "reference.name")
        label = self.name.strip()
        low = _number(self.low, f"{label}.low")
        high = _number(self.high, f"{label}.high")
        if low > high:
            raise ValueError(f"{label}: low must not exceed high")
        _public_text(self.unit, f"{label}.unit")


def _share(graded: int, offloaded: int) -> str:
    return "n/a" if offloaded == 0 else f"{graded / offloaded:.2%}"


def _volume_section(volumes: Sequence[MonthlyOffloadVolume]) -> list[str]:
    lines = [
        "## Monthly offload task volume",
        "",
        "| Month | Offloaded tasks | Graded tasks | Graded share |",
        "| --- | ---: | ---: | ---: |",
    ]
    for volume in sorted(volumes, key=lambda item: item.month):
        lines.append(
            f"| {volume.month} | {volume.offloaded_tasks:,} | {volume.graded_tasks:,} "
            f"| {_share(volume.graded_tasks, volume.offloaded_tasks)} |"
        )
    offloaded = sum(volume.offloaded_tasks for volume in volumes)
    graded = sum(volume.graded_tasks for volume in volumes)
    lines.append(f"| Total | {offloaded:,} | {graded:,} | {_share(graded, offloaded)} |")
    lines.append("")
    lines.append(f"Average monthly offloaded tasks: {offloaded / len(volumes):,.2f}.")
    return lines


def _reference_section(ranges: Sequence[PublicReferenceRange]) -> list[str]:
    lines = [
        "## Public reference ranges",
        "",
        "| Reference | Low | High | Unit |",
        "| --- | ---: | ---: | --- |",
    ]
    for item in sorted(ranges, key=lambda entry: entry.name.strip()):
        lines.append(
            f"| {item.name.strip()} | {float(item.low):,.2f} | {float(item.high):,.2f} "
            f"| {item.unit.strip()} |"
        )
    return lines


def format_gamma_emission_slice_proposal(
    netuid: int,
    slice_bps: int,
    volumes: Sequence[MonthlyOffloadVolume],
    reference_ranges: Sequence[PublicReferenceRange],
) -> str:
    """Return the Markdown proposal for a Gamma emission slice of ``slice_bps``.

    Months and reference names must be unique; output ordering is sorted so
    the result does not depend on input order.
    """
    _integer(netuid, "netuid", maximum=_U16_MAX)
    _integer(slice_bps, "slice_bps", minimum=1, maximum=_BPS_MAX)
    volumes = list(volumes)
    reference_ranges = list(reference_ranges)
    if not volumes:
        raise ValueError("volumes: at least one month is required")
    if not all(isinstance(volume, MonthlyOffloadVolume) for volume in volumes):
        raise TypeError("volumes: entries must be MonthlyOffloadVolume")
    if len({volume.month for volume in volumes}) != len(volumes):
        raise ValueError("volumes: duplicate month")
    if not reference_ranges:
        raise ValueError("reference_ranges: at least one range is required")
    if not all(isinstance(item, PublicReferenceRange) for item in reference_ranges):
        raise TypeError("reference_ranges: entries must be PublicReferenceRange")
    if len({item.name.strip() for item in reference_ranges}) != len(reference_ranges):
        raise ValueError("reference_ranges: duplicate name")

    months = sorted(volume.month for volume in volumes)
    month_count = f"{len(months)} month" + ("" if len(months) == 1 else "s")
    lines = [
        f"# Gamma emission-slice proposal: subnet {netuid}",
        "",
        f"Requested Gamma emission slice: {slice_bps / 100:.2f}% ({slice_bps} bps).",
        f"Reporting period: {months[0]} to {months[-1]} ({month_count}).",
        "",
        *_volume_section(volumes),
        "",
        *_reference_section(reference_ranges),
        "",
        "Reference ranges are published in the public repo. Graded task records "
        "remain in the private repo and are summarized here by count only.",
        "",
        f"— {SIGNATURE}",
    ]
    return "\n".join(lines) + "\n"
