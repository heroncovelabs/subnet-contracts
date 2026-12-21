import dataclasses
import re

import pytest

from subnet_contracts.gamma_emission_slice_proposal import (
    SIGNATURE,
    MonthlyOffloadVolume,
    PublicReferenceRange,
    format_gamma_emission_slice_proposal,
)


def _volumes():
    return [
        MonthlyOffloadVolume("2026-11", 1_500, 1_200),
        MonthlyOffloadVolume("2026-10", 1_000, 750),
    ]


def _ranges():
    return [
        PublicReferenceRange("Tasks per validator", 40, 65.5, "tasks/day"),
        PublicReferenceRange("Graded pass rate", 70, 92.25, "percent"),
    ]


EXPECTED = """\
# Gamma emission-slice proposal: subnet 7

Requested Gamma emission slice: 2.50% (250 bps).
Reporting period: 2026-10 to 2026-11 (2 months).

## Monthly offload task volume

| Month | Offloaded tasks | Graded tasks | Graded share |
| --- | ---: | ---: | ---: |
| 2026-10 | 1,000 | 750 | 75.00% |
| 2026-11 | 1,500 | 1,200 | 80.00% |
| Total | 2,500 | 1,950 | 78.00% |

Average monthly offloaded tasks: 1,250.00.

## Public reference ranges

| Reference | Low | High | Unit |
| --- | ---: | ---: | --- |
| Graded pass rate | 70.00 | 92.25 | percent |
| Tasks per validator | 40.00 | 65.50 | tasks/day |

Reference ranges are published in the public repo. Graded task records \
remain in the private repo and are summarized here by count only.

— The Ormas team
"""


def test_formats_full_proposal():
    text = format_gamma_emission_slice_proposal(7, 250, _volumes(), _ranges())
    assert text == EXPECTED


def test_output_is_independent_of_input_order():
    forward = format_gamma_emission_slice_proposal(7, 250, _volumes(), _ranges())
    reverse = format_gamma_emission_slice_proposal(
        7, 250, list(reversed(_volumes())), list(reversed(_ranges()))
    )
    assert forward == reverse


def test_accepts_tuples_and_generators():
    text = format_gamma_emission_slice_proposal(
        7, 250, tuple(_volumes()), (item for item in _ranges())
    )
    assert text == EXPECTED


def test_signed_as_team_with_required_terminology():
    text = format_gamma_emission_slice_proposal(7, 250, _volumes(), _ranges())
    assert SIGNATURE == "The Ormas team"
    assert text.rstrip().endswith("— The Ormas team")
    assert "public repo" in text
    assert "private repo" in text
    assert "Graded" in text
    assert not re.search(r"reserve|margin", text, re.IGNORECASE)


def test_single_month_and_zero_volume():
    text = format_gamma_emission_slice_proposal(
        0, 10_000, [MonthlyOffloadVolume("2026-01", 0, 0)], _ranges()
    )
    assert "Requested Gamma emission slice: 100.00% (10000 bps)." in text
    assert "Reporting period: 2026-01 to 2026-01 (1 month)." in text
    assert "| 2026-01 | 0 | 0 | n/a |" in text
    assert "| Total | 0 | 0 | n/a |" in text
    assert "Average monthly offloaded tasks: 0.00." in text


def test_reference_names_are_stripped():
    text = format_gamma_emission_slice_proposal(
        7, 1, _volumes(), [PublicReferenceRange("  Latency  ", 0, 0, " ms ")]
    )
    assert "| Latency | 0.00 | 0.00 | ms |" in text
    assert "Requested Gamma emission slice: 0.01% (1 bps)." in text


def test_dataclasses_are_frozen():
    volume = MonthlyOffloadVolume("2026-10", 1, 1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        volume.offloaded_tasks = 2  # type: ignore[misc]


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "26-10", "2026-1", "", None])
def test_rejects_invalid_month(month):
    with pytest.raises(ValueError, match="month"):
        MonthlyOffloadVolume(month, 1, 0)


@pytest.mark.parametrize(
    ("offloaded", "graded"),
    [(-1, 0), (1.5, 0), (True, 0), (10, -1), (10, 11), (10, "5")],
)
def test_rejects_invalid_task_counts(offloaded, graded):
    with pytest.raises(ValueError, match="tasks"):
        MonthlyOffloadVolume("2026-10", offloaded, graded)


@pytest.mark.parametrize(
    ("low", "high", "message"),
    [
        (-1, 5, "low"),
        (1, float("inf"), "high"),
        (float("nan"), 5, "low"),
        (True, 5, "low"),
        ("1", 5, "low"),
        (6, 5, "must not exceed"),
    ],
)
def test_rejects_invalid_reference_bounds(low, high, message):
    with pytest.raises(ValueError, match=message):
        PublicReferenceRange("Latency", low, high, "ms")


@pytest.mark.parametrize(
    ("name", "unit"),
    [
        ("", "ms"),
        ("   ", "ms"),
        (None, "ms"),
        ("Latency", ""),
        ("a|b", "ms"),
        ("line\nbreak", "ms"),
        ("Operator reserve", "ms"),
        ("Latency", "MARGIN pct"),
    ],
)
def test_rejects_invalid_or_private_reference_text(name, unit):
    with pytest.raises(ValueError):
        PublicReferenceRange(name, 1, 2, unit)


@pytest.mark.parametrize(
    ("netuid", "slice_bps", "label"),
    [
        (-1, 250, "netuid"),
        (65_536, 250, "netuid"),
        (True, 250, "netuid"),
        ("7", 250, "netuid"),
        (7, 0, "slice_bps"),
        (7, 10_001, "slice_bps"),
        (7, 2.5, "slice_bps"),
    ],
)
def test_rejects_invalid_netuid_and_slice(netuid, slice_bps, label):
    with pytest.raises(ValueError, match=label):
        format_gamma_emission_slice_proposal(netuid, slice_bps, _volumes(), _ranges())


def test_rejects_empty_inputs():
    with pytest.raises(ValueError, match="volumes"):
        format_gamma_emission_slice_proposal(7, 250, [], _ranges())
    with pytest.raises(ValueError, match="reference_ranges"):
        format_gamma_emission_slice_proposal(7, 250, _volumes(), [])


def test_rejects_duplicates():
    duplicate_month = _volumes() + [MonthlyOffloadVolume("2026-10", 5, 5)]
    with pytest.raises(ValueError, match="duplicate month"):
        format_gamma_emission_slice_proposal(7, 250, duplicate_month, _ranges())
    duplicate_name = _ranges() + [PublicReferenceRange(" Graded pass rate ", 1, 2, "percent")]
    with pytest.raises(ValueError, match="duplicate name"):
        format_gamma_emission_slice_proposal(7, 250, _volumes(), duplicate_name)


def test_rejects_wrong_entry_types():
    with pytest.raises(TypeError, match="volumes"):
        format_gamma_emission_slice_proposal(
            7, 250, [{"month": "2026-10", "offloaded_tasks": 1, "graded_tasks": 0}], _ranges()
        )
    with pytest.raises(TypeError, match="reference_ranges"):
        format_gamma_emission_slice_proposal(7, 250, _volumes(), [("Latency", 1, 2, "ms")])
