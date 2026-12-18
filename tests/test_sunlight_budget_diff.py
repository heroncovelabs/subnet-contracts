"""Deterministic tests for proposed-vs-adopted public budget line diffs."""
import copy
from decimal import Decimal

import pytest

import subnet_contracts.sunlight.budget_diff as budget_diff
from subnet_contracts.sunlight.budget_diff import (
    diff_budget_lines,
    summarize_budget_diff,
)

PROPOSED_URL = "https://records.example.gov/fy2027-proposed.pdf"
ADOPTED_URL = "https://records.example.gov/fy2027-adopted.pdf"


def _line(line_id, amount, **extra):
    line = {"line_id": line_id, "amount": amount}
    line.update(extra)
    return line


def _snapshot(lines, url, title, retrieved_at="2026-05-01T00:00:00Z"):
    return {
        "source_url": url,
        "source_title": title,
        "retrieved_at": retrieved_at,
        "lines": lines,
    }


def _by_id(result):
    return {line["line_id"]: line for line in result["lines"]}


# --- public API -----------------------------------------------------------


def test_public_api_exports():
    assert budget_diff.__all__ == [
        "diff_budget_lines",
        "summarize_budget_diff",
    ]


# --- diff_budget_lines: normal and mixed changes --------------------------


def test_mixed_changes_are_sorted_with_exact_amounts():
    proposed = [
        _line("public-works", "500.00"),
        _line("police", "1000.00"),
        _line("library", "200.00"),
    ]
    adopted = [
        _line("parks", "300.00"),
        _line("police", "1100.00"),
        _line("public-works", "500.00"),
    ]
    result = diff_budget_lines(proposed, adopted)

    assert [line["line_id"] for line in result["lines"]] == [
        "library",
        "parks",
        "police",
        "public-works",
    ]
    lines = _by_id(result)
    assert lines["police"] == {
        "line_id": "police",
        "status": "changed",
        "proposed": Decimal("1000.00"),
        "adopted": Decimal("1100.00"),
        "delta": Decimal("100.00"),
        "percentage": Decimal("10"),
        "proposed_source": None,
        "adopted_source": None,
    }
    assert lines["public-works"]["status"] == "unchanged"
    assert lines["public-works"]["delta"] == Decimal("0.00")
    assert lines["public-works"]["percentage"] == Decimal("0.00")
    assert lines["library"]["status"] == "removed"
    assert lines["library"]["proposed"] == Decimal("200.00")
    assert lines["library"]["adopted"] == Decimal("0")
    assert lines["library"]["delta"] == Decimal("-200.00")
    assert lines["library"]["percentage"] == Decimal("-100")
    assert lines["parks"]["status"] == "new"
    assert lines["parks"]["proposed"] == Decimal("0")
    assert lines["parks"]["adopted"] == Decimal("300.00")
    assert lines["parks"]["delta"] == Decimal("300.00")
    assert lines["parks"]["percentage"] is None

    assert result["totals"] == {
        "proposed": Decimal("1700.00"),
        "adopted": Decimal("1900.00"),
        "delta": Decimal("200.00"),
        "percentage": (Decimal("200.00") / Decimal("1700.00")) * Decimal(100),
    }


def test_identical_budgets_are_unchanged():
    lines = [_line("b", "2.50"), _line("a", "1.25")]
    result = diff_budget_lines(lines, copy.deepcopy(lines))
    assert [line["status"] for line in result["lines"]] == [
        "unchanged",
        "unchanged",
    ]
    assert all(line["delta"] == 0 for line in result["lines"])
    assert all(line["percentage"] == 0 for line in result["lines"])
    assert result["totals"]["delta"] == 0
    assert result["totals"]["percentage"] == 0


def test_empty_budgets():
    result = diff_budget_lines([], [])
    assert result == {
        "proposed_source": None,
        "adopted_source": None,
        "lines": [],
        "totals": {
            "proposed": Decimal("0"),
            "adopted": Decimal("0"),
            "delta": Decimal("0"),
            "percentage": None,
        },
    }
    assert summarize_budget_diff(result) == {
        "counts": {"changed": 0, "unchanged": 0, "new": 0, "removed": 0},
        "proposed_total": Decimal("0"),
        "adopted_total": Decimal("0"),
        "delta": Decimal("0"),
        "percentage": None,
    }


def test_all_new_budget_uses_zero_baseline_policy():
    result = diff_budget_lines([], [_line("b", "2"), _line("a", "1")])
    assert [line["line_id"] for line in result["lines"]] == ["a", "b"]
    assert [line["status"] for line in result["lines"]] == ["new", "new"]
    assert all(line["proposed"] == 0 for line in result["lines"])
    assert all(line["percentage"] is None for line in result["lines"])
    assert result["totals"]["proposed"] == 0
    assert result["totals"]["adopted"] == Decimal("3")
    assert result["totals"]["delta"] == Decimal("3")
    assert result["totals"]["percentage"] is None


def test_all_removed_budget():
    result = diff_budget_lines([_line("b", "2"), _line("a", "1")], [])
    assert [line["status"] for line in result["lines"]] == [
        "removed",
        "removed",
    ]
    assert all(line["adopted"] == 0 for line in result["lines"])
    assert [line["percentage"] for line in result["lines"]] == [
        Decimal("-100"),
        Decimal("-100"),
    ]
    assert result["totals"]["proposed"] == Decimal("3")
    assert result["totals"]["adopted"] == 0
    assert result["totals"]["delta"] == Decimal("-3")
    assert result["totals"]["percentage"] == Decimal("-100")


# --- percentages ----------------------------------------------------------


def test_repeating_percentage_is_exact_decimal():
    result = diff_budget_lines([_line("a", "3")], [_line("a", "1")])
    percentage = result["lines"][0]["percentage"]
    assert percentage == (Decimal(-2) / Decimal(3)) * Decimal(100)
    assert str(percentage) == "-66.66666666666666666666666667"

    result = diff_budget_lines([_line("a", "3")], [_line("a", "4")])
    assert result["lines"][0]["percentage"] == (
        Decimal(1) / Decimal(3)
    ) * Decimal(100)


def test_zero_baseline_percentage_is_none():
    for proposed, adopted in (("0", "0"), ("0", "25"), ("0.00", "-5")):
        line = diff_budget_lines(
            [_line("a", proposed)], [_line("a", adopted)]
        )["lines"][0]
        assert line["percentage"] is None


def test_negative_baselines_keep_signed_delta_direction():
    cases = [
        ("-100", "-150", "-50", "-50"),
        ("-100", "-50", "50", "50"),
        ("-100", "100", "200", "200"),
        ("-2.50", "-1.25", "1.25", "50"),
    ]
    for proposed, adopted, delta, percentage in cases:
        line = diff_budget_lines(
            [_line("a", proposed)], [_line("a", adopted)]
        )["lines"][0]
        assert line["delta"] == Decimal(delta)
        assert line["percentage"] == Decimal(percentage)


def test_negative_and_zero_amounts_are_supported():
    result = diff_budget_lines(
        [_line("revenue-offset", "-500.00"), _line("reserve", "0")],
        [_line("revenue-offset", "-450.00"), _line("reserve", "0")],
    )
    lines = _by_id(result)
    assert lines["revenue-offset"]["delta"] == Decimal("50.00")
    assert lines["revenue-offset"]["percentage"] == Decimal("10")
    assert lines["reserve"]["status"] == "unchanged"
    assert lines["reserve"]["percentage"] is None


# --- identity, mappings, and input preservation ---------------------------


def test_id_aliases_and_mapping_keyed_lines():
    proposed = {
        "b": {"amount": "2"},
        "a": {"id": "a", "amount": 1},
    }
    adopted = [
        {"account_code": "a", "amount": "1.00"},
        {"line_id": "b", "amount": "3"},
    ]
    result = diff_budget_lines(proposed, adopted)
    assert [line["line_id"] for line in result["lines"]] == ["a", "b"]
    lines = _by_id(result)
    assert lines["a"]["status"] == "unchanged"
    assert lines["b"]["status"] == "changed"
    assert lines["b"]["percentage"] == Decimal("50")


def test_mapping_key_must_match_line_identity():
    with pytest.raises(ValueError, match="does not match"):
        diff_budget_lines({"a": {"line_id": "b", "amount": "1"}}, [])


def test_inputs_are_not_mutated():
    proposed = _snapshot(
        [_line("b", "2"), _line("a", "1", source_title="Line A")],
        PROPOSED_URL,
        "Proposed Budget",
    )
    adopted = _snapshot(
        [_line("a", "3"), _line("c", "4")], ADOPTED_URL, "Adopted Budget"
    )
    proposed_copy = copy.deepcopy(proposed)
    adopted_copy = copy.deepcopy(adopted)

    result = diff_budget_lines(proposed, adopted)
    summarize_budget_diff(result)

    assert proposed == proposed_copy
    assert adopted == adopted_copy


def test_repeated_calls_are_deterministic():
    proposed = _snapshot(
        [_line("b", "2"), _line("a", "1")], PROPOSED_URL, "Proposed"
    )
    adopted = _snapshot(
        [_line("a", "3"), _line("c", "4")], ADOPTED_URL, "Adopted"
    )
    assert diff_budget_lines(proposed, adopted) == diff_budget_lines(
        copy.deepcopy(proposed), copy.deepcopy(adopted)
    )
    assert summarize_budget_diff(
        diff_budget_lines(proposed, adopted)
    ) == summarize_budget_diff(diff_budget_lines(proposed, adopted))


# --- source citations -----------------------------------------------------


def test_citations_and_line_source_precedence():
    proposed = _snapshot(
        [_line("police", "100"), _line("library", "50")],
        PROPOSED_URL,
        "FY2027 Proposed Budget",
    )
    adopted = {
        "source": {
            "url": ADOPTED_URL,
            "title": "FY2027 Adopted Budget",
            "retrieved_at": "2026-06-01T00:00:00Z",
        },
        "lines": [
            _line(
                "police",
                "120",
                source_url="https://records.example.gov/police-adopted.pdf",
            ),
            _line("parks", "30"),
        ],
    }
    result = diff_budget_lines(proposed, adopted)
    assert result["proposed_source"] == {
        "source_url": PROPOSED_URL,
        "title": "FY2027 Proposed Budget",
        "retrieved_at": "2026-05-01T00:00:00Z",
    }
    assert result["adopted_source"] == {
        "source_url": ADOPTED_URL,
        "title": "FY2027 Adopted Budget",
        "retrieved_at": "2026-06-01T00:00:00Z",
    }

    lines = _by_id(result)
    assert lines["police"]["proposed_source"] == result["proposed_source"]
    assert lines["police"]["adopted_source"] == {
        "source_url": "https://records.example.gov/police-adopted.pdf",
        "title": "FY2027 Adopted Budget",
        "retrieved_at": "2026-06-01T00:00:00Z",
    }
    assert lines["library"]["proposed_source"] == result["proposed_source"]
    assert lines["library"]["adopted_source"] is None
    assert lines["parks"]["proposed_source"] is None
    assert lines["parks"]["adopted_source"] == result["adopted_source"]


def test_flat_source_fields_override_nested_source():
    snapshot = {
        "source": {
            "url": "https://records.example.gov/nested.pdf",
            "title": "Nested Title",
            "retrieved_at": "2026-01-01T00:00:00Z",
        },
        "source_url": "https://records.example.gov/flat.pdf",
        "source_title": "Flat Title",
        "lines": [_line("a", "1")],
    }
    result = diff_budget_lines(snapshot, [])
    assert result["proposed_source"] == {
        "source_url": "https://records.example.gov/flat.pdf",
        "title": "Flat Title",
        "retrieved_at": "2026-01-01T00:00:00Z",
    }


def test_line_source_without_url_inherits_snapshot_url():
    snapshot = _snapshot(
        [_line("a", "1", source_title="Line-specific citation")],
        PROPOSED_URL,
        "Proposed Budget",
    )
    result = diff_budget_lines(snapshot, [])
    assert result["lines"][0]["proposed_source"] == {
        "source_url": PROPOSED_URL,
        "title": "Line-specific citation",
        "retrieved_at": "2026-05-01T00:00:00Z",
    }


# --- malformed inputs -----------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        True,
        False,
        1.5,
        float("nan"),
        float("inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        "abc",
        "",
        "1,000.00",
        None,
        object(),
    ],
)
def test_invalid_amounts_are_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        diff_budget_lines([_line("a", value)], [])


@pytest.mark.parametrize(
    "line",
    [
        {"amount": "1"},
        {"line_id": "", "amount": "1"},
        {"line_id": "   ", "amount": "1"},
        {"line_id": True, "amount": "1"},
        {"line_id": 1.5, "amount": "1"},
        {"line_id": "a"},
        {"line_id": "a", "amount": "1", "source": "not-a-mapping"},
    ],
)
def test_invalid_lines_are_rejected(line):
    with pytest.raises((TypeError, ValueError)):
        diff_budget_lines([line], [])


def test_duplicate_ids_are_rejected_across_aliases():
    with pytest.raises(ValueError, match="duplicate"):
        diff_budget_lines(
            [_line("a", "1"), {"id": "a", "amount": "2"}], []
        )


@pytest.mark.parametrize(
    "metadata",
    [
        {"source_url": ""},
        {"source_url": "ftp://records.example.gov/budget.pdf"},
        {"source_url": "records.example.gov/budget.pdf"},
        {"source_url": "https://"},
        {"source_url": 123},
        {"source_url": "https://user:pass@records.example.gov/budget.pdf"},
        {"source_url": PROPOSED_URL, "source_title": ""},
        {"source_url": PROPOSED_URL, "source_title": 7},
        {"source_url": PROPOSED_URL, "retrieved_at": 7},
        {"source_title": "No URL"},
        {"source": ["https://records.example.gov/budget.pdf"]},
        {"source": {"publisher": "Example"}},
        {"source": {"url": "https://exa mple.gov/budget.pdf"}},
    ],
)
def test_invalid_source_metadata_is_rejected(metadata):
    snapshot = {"lines": []}
    snapshot.update(metadata)
    with pytest.raises((TypeError, ValueError)):
        diff_budget_lines(snapshot, [])


def test_invalid_line_source_is_rejected():
    with pytest.raises(ValueError):
        diff_budget_lines(
            [_line("a", "1", source_url="ftp://records.example.gov/a.pdf")],
            [],
        )


def test_non_sequence_line_collections_are_rejected():
    for value in ("abc", b"abc", 5, None):
        with pytest.raises(TypeError):
            diff_budget_lines(value, [])


# --- summarize_budget_diff ------------------------------------------------


def test_summary_reconciles_totals_and_counts():
    result = diff_budget_lines(
        [
            _line("public-works", "500.00"),
            _line("police", "1000.00"),
            _line("library", "200.00"),
        ],
        [
            _line("parks", "300.00"),
            _line("police", "1100.00"),
            _line("public-works", "500.00"),
        ],
    )
    summary = summarize_budget_diff(result)
    assert summary == {
        "counts": {"changed": 1, "unchanged": 1, "new": 1, "removed": 1},
        "proposed_total": Decimal("1700.00"),
        "adopted_total": Decimal("1900.00"),
        "delta": Decimal("200.00"),
        "percentage": (Decimal("200.00") / Decimal("1700.00")) * Decimal(100),
    }
    assert summary["proposed_total"] == result["totals"]["proposed"]
    assert summary["adopted_total"] == result["totals"]["adopted"]
    assert summary["delta"] == result["totals"]["delta"]
    assert summary["percentage"] == result["totals"]["percentage"]


def test_summary_accepts_external_diff_without_totals_and_string_amounts():
    summary = summarize_budget_diff(
        {
            "lines": [
                {
                    "line_id": "a",
                    "status": "changed",
                    "proposed": "1.00",
                    "adopted": "2.00",
                },
                {
                    "line_id": "b",
                    "status": "new",
                    "proposed": "0",
                    "adopted": "3",
                },
            ]
        }
    )
    assert summary == {
        "counts": {"changed": 1, "unchanged": 0, "new": 1, "removed": 0},
        "proposed_total": Decimal("1.00"),
        "adopted_total": Decimal("5.00"),
        "delta": Decimal("4.00"),
        "percentage": Decimal("400"),
    }


def test_summary_ignores_extra_line_fields():
    summary = summarize_budget_diff(
        {
            "lines": [
                {
                    "line_id": "a",
                    "status": "unchanged",
                    "proposed": "1",
                    "adopted": "1",
                    "delta": "0",
                    "percentage": "0",
                    "proposed_source": None,
                    "adopted_source": None,
                }
            ]
        }
    )
    assert summary["counts"]["unchanged"] == 1


@pytest.mark.parametrize(
    "diff_result,error",
    [
        (None, TypeError),
        ([], TypeError),
        ({}, ValueError),
        ({"lines": None}, TypeError),
        ({"lines": {}}, TypeError),
        ({"lines": "abc"}, TypeError),
        ({"lines": [None]}, TypeError),
        ({"lines": [{"status": "new", "proposed": "0", "adopted": "1"}]}, ValueError),
        (
            {
                "lines": [
                    {
                        "line_id": " ",
                        "status": "new",
                        "proposed": "0",
                        "adopted": "1",
                    }
                ]
            },
            ValueError,
        ),
        (
            {
                "lines": [
                    {
                        "line_id": "a",
                        "status": "bogus",
                        "proposed": "0",
                        "adopted": "1",
                    }
                ]
            },
            ValueError,
        ),
        ({"lines": [{"line_id": "a", "status": "new", "adopted": "1"}]}, ValueError),
        ({"lines": [{"line_id": "a", "status": "new", "proposed": "0"}]}, ValueError),
        (
            {
                "lines": [
                    {
                        "line_id": "a",
                        "status": "new",
                        "proposed": "bad",
                        "adopted": "1",
                    }
                ]
            },
            ValueError,
        ),
        (
            {
                "lines": [
                    {
                        "line_id": "a",
                        "status": "new",
                        "proposed": True,
                        "adopted": "1",
                    }
                ]
            },
            TypeError,
        ),
        (
            {
                "lines": [
                    {
                        "line_id": "a",
                        "status": "new",
                        "proposed": "0",
                        "adopted": "1",
                    },
                    {
                        "line_id": "a",
                        "status": "removed",
                        "proposed": "2",
                        "adopted": "0",
                    },
                ]
            },
            ValueError,
        ),
        ({"lines": [], "totals": []}, TypeError),
        (
            {
                "lines": [],
                "totals": {"proposed": "1", "adopted": "0", "delta": "-1"},
            },
            ValueError,
        ),
        (
            {
                "lines": [],
                "totals": {
                    "proposed": "0",
                    "adopted": "0",
                    "delta": "0",
                    "percentage": "5",
                },
            },
            ValueError,
        ),
    ],
)
def test_summary_rejects_malformed_inputs(diff_result, error):
    with pytest.raises(error):
        summarize_budget_diff(diff_result)


def test_summary_rejects_tampered_totals():
    result = diff_budget_lines([_line("a", "1")], [_line("a", "2")])
    result["totals"]["proposed"] = Decimal("999")
    with pytest.raises(ValueError, match="reconcile"):
        summarize_budget_diff(result)


def test_summary_rejects_non_finite_amounts():
    with pytest.raises(ValueError):
        summarize_budget_diff(
            {
                "lines": [
                    {
                        "line_id": "a",
                        "status": "changed",
                        "proposed": "1",
                        "adopted": "NaN",
                    }
                ]
            }
        )