"""Deterministic tests for year-over-year budget line diff tables."""
import copy
import csv
import io
from decimal import Decimal, localcontext

import pytest

import subnet_contracts.sunlight.budget_line_diff_table as diff_table
from subnet_contracts.sunlight.budget_line_diff_table import (
    build_diff_table,
    render_csv,
    render_html,
    render_markdown,
)

PRIOR = [
    {"line_id": "1100", "description": "Police", "amount": "1000000.00", "page": 42},
    {"line_id": "1200", "description": "Parks", "amount": 50000, "page": "B-7"},
    {"line_id": "1300", "description": "Library", "amount": "300", "page": 9},
]
CURRENT = [
    {"line_id": "1100", "description": "Police", "amount": "1033333.335", "page": 44},
    {"line_id": "1200", "amount": Decimal("50000"), "page": "B-8"},
    {"line_id": "1400", "description": "Snow removal", "amount": "-12.5"},
]


def _table():
    return build_diff_table(
        PRIOR, CURRENT, prior_label="FY2026", current_label="FY2027"
    )


def _rows(table):
    return {row["line_id"]: row for row in table["rows"]}


def _line(line_id, amount, **extra):
    return {"line_id": line_id, "amount": amount, **extra}


# --- public API -------------------------------------------------------------


def test_public_api_exports():
    assert diff_table.__all__ == [
        "build_diff_table",
        "render_csv",
        "render_html",
        "render_markdown",
    ]


# --- build_diff_table -------------------------------------------------------


def test_rows_sorted_with_statuses_deltas_and_pages():
    table = _table()
    assert [row["line_id"] for row in table["rows"]] == ["1100", "1200", "1300", "1400"]
    rows = _rows(table)

    assert rows["1100"] == {
        "line_id": "1100",
        "description": "Police",
        "status": "changed",
        "prior": Decimal("1000000.00"),
        "current": Decimal("1033333.335"),
        "delta": Decimal("33333.335"),
        "percent": Decimal("3.33"),
        "prior_page": "42",
        "current_page": "44",
    }
    assert rows["1200"]["status"] == "unchanged"
    assert rows["1200"]["delta"] == 0
    assert rows["1200"]["percent"] == Decimal("0.00")
    assert rows["1200"]["description"] == "Parks"  # falls back to prior year

    assert rows["1300"]["status"] == "removed"
    assert rows["1300"]["current"] == 0
    assert rows["1300"]["delta"] == Decimal("-300")
    assert rows["1300"]["percent"] == Decimal("-100.00")
    assert rows["1300"]["current_page"] is None

    assert rows["1400"]["status"] == "new"
    assert rows["1400"]["prior"] == 0
    assert rows["1400"]["delta"] == Decimal("-12.5")
    assert rows["1400"]["percent"] is None
    assert rows["1400"]["prior_page"] is None
    assert rows["1400"]["current_page"] is None


def test_totals_are_exact():
    totals = _table()["totals"]
    assert totals == {
        "prior": Decimal("1050300.00"),
        "current": Decimal("1083320.835"),
        "delta": Decimal("33020.835"),
        "percent": Decimal("3.14"),
    }


def test_labels_are_carried():
    table = _table()
    assert table["prior_label"] == "FY2026"
    assert table["current_label"] == "FY2027"
    default = build_diff_table([], [])
    assert default["prior_label"] == "Prior year"
    assert default["current_label"] == "Current year"


def test_empty_sides():
    table = build_diff_table([], [])
    assert table["rows"] == []
    assert table["totals"] == {
        "prior": 0,
        "current": 0,
        "delta": 0,
        "percent": None,
    }


def test_large_amounts_are_exact_regardless_of_context():
    big = "123456789012345678901234567890.01"
    with localcontext() as ctx:
        ctx.prec = 5
        table = build_diff_table([_line("A", big)], [_line("A", "0.02")])
    row = table["rows"][0]
    assert str(row["delta"]) == "-123456789012345678901234567889.99"
    assert row["percent"] == Decimal("-100.00")


def test_percent_rounds_half_even():
    # 1/800 is 0.125% (rounds down to even); 3/800 is 0.375% (rounds up).
    table = build_diff_table([_line("A", 800)], [_line("A", "801")])
    assert table["rows"][0]["percent"] == Decimal("0.12")
    table = build_diff_table([_line("A", 800)], [_line("A", "803")])
    assert table["rows"][0]["percent"] == Decimal("0.38")


def test_percent_uses_absolute_prior_baseline():
    table = build_diff_table([_line("A", -100)], [_line("A", -150)])
    row = table["rows"][0]
    assert row["delta"] == Decimal(-50)
    assert row["percent"] == Decimal("-50.00")


def test_zero_prior_has_no_percent():
    table = build_diff_table([_line("A", "0.00")], [_line("A", 10)])
    assert table["rows"][0]["status"] == "changed"
    assert table["rows"][0]["percent"] is None


def test_signed_zero_is_canonical():
    table = build_diff_table([_line("A", "-0.00")], [_line("A", "0")])
    row = table["rows"][0]
    assert row["status"] == "unchanged"
    assert str(row["prior"]) == "0"
    assert "-$" not in render_markdown(table)


def test_integer_ids_and_whitespace_normalized():
    table = build_diff_table(
        [_line(7, "1", description="  Fire \n  Dept ", page=" 3 ")],
        [_line(" 7 ", "2")],
    )
    row = table["rows"][0]
    assert row["line_id"] == "7"
    assert row["description"] == "Fire Dept"
    assert row["prior_page"] == "3"


def test_inputs_not_mutated_and_output_deterministic():
    prior = copy.deepcopy(PRIOR)
    current = copy.deepcopy(CURRENT)
    first = build_diff_table(prior, current)
    second = build_diff_table(list(reversed(prior)), list(reversed(current)))
    assert prior == PRIOR
    assert current == CURRENT
    assert first == second
    assert render_csv(first) == render_csv(second)


@pytest.mark.parametrize(
    "prior, error",
    [
        ("not lines", TypeError),
        ({"line_id": "A", "amount": 1}, TypeError),
        ([["A", 1]], TypeError),
        ([{"amount": 1}], ValueError),
        ([_line("  ", 1)], ValueError),
        ([_line(True, 1)], TypeError),
        ([{"line_id": "A"}], ValueError),
        ([_line("A", 1.5)], TypeError),
        ([_line("A", True)], TypeError),
        ([_line("A", "abc")], ValueError),
        ([_line("A", "")], ValueError),
        ([_line("A", "NaN")], ValueError),
        ([_line("A", "Infinity")], ValueError),
        ([_line("A", 1), _line("A", 2)], ValueError),
        ([_line("A", 1, page=0)], ValueError),
        ([_line("A", 1, page="  ")], ValueError),
        ([_line("A", 1, page=1.0)], TypeError),
        ([_line("A", 1, page=True)], TypeError),
        ([_line("A", 1, description=5)], TypeError),
    ],
)
def test_invalid_input_rejected(prior, error):
    with pytest.raises(error):
        build_diff_table(prior, [])


@pytest.mark.parametrize("label, error", [("", ValueError), (" ", ValueError), (2026, TypeError)])
def test_invalid_labels_rejected(label, error):
    with pytest.raises(error):
        build_diff_table([], [], prior_label=label)


# --- renderers --------------------------------------------------------------


def test_markdown_exact_output():
    assert render_markdown(_table()) == (
        "| Line | Description | Status | FY2026 | FY2027 | Change ($) | Change (%) "
        "| FY2026 page | FY2027 page |\n"
        "| --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |\n"
        "| 1100 | Police | changed | $1,000,000.00 | $1,033,333.335 | +$33,333.335 "
        "| +3.33% | p. 42 | p. 44 |\n"
        "| 1200 | Parks | unchanged | $50,000.00 | $50,000.00 | $0.00 | 0.00% "
        "| p. B-7 | p. B-8 |\n"
        "| 1300 | Library | removed | $300.00 | $0.00 | -$300.00 | -100.00% "
        "| p. 9 |  |\n"
        "| 1400 | Snow removal | new | $0.00 | -$12.50 | -$12.50 | n/a |  |  |\n"
        "| Total |  |  | $1,050,300.00 | $1,083,320.835 | +$33,020.835 | +3.14% |  |  |\n"
    )


def test_markdown_escapes_special_characters():
    table = build_diff_table(
        [_line("A|B", 1, description="Parks | *Rec* _x_ <b>")], []
    )
    output = render_markdown(table)
    assert "| A\\|B | Parks \\| \\*Rec\\* \\_x\\_ \\<b\\> |" in output


def test_html_exact_output_for_single_row():
    table = build_diff_table(
        [_line("1100", "1000", description="Police", page=4)],
        [_line("1100", "1250.5", description="Police", page=5)],
        prior_label="FY2026",
        current_label="FY2027",
    )
    assert render_html(table) == "\n".join(
        [
            '<table class="budget-line-diff">',
            "<thead>",
            "<tr>",
            '<th scope="col">Line</th>',
            '<th scope="col">Description</th>',
            '<th scope="col">Status</th>',
            '<th scope="col">FY2026</th>',
            '<th scope="col">FY2027</th>',
            '<th scope="col">Change ($)</th>',
            '<th scope="col">Change (%)</th>',
            '<th scope="col">FY2026 page</th>',
            '<th scope="col">FY2027 page</th>',
            "</tr>",
            "</thead>",
            "<tbody>",
            '<tr class="status-changed">',
            '<th scope="row">1100</th>',
            "<td>Police</td>",
            "<td>changed</td>",
            "<td>$1,000.00</td>",
            "<td>$1,250.50</td>",
            "<td>+$250.50</td>",
            "<td>+25.05%</td>",
            "<td>p. 4</td>",
            "<td>p. 5</td>",
            "</tr>",
            "</tbody>",
            "<tfoot>",
            "<tr>",
            '<th scope="row">Total</th>',
            "<td></td>",
            "<td></td>",
            "<td>$1,000.00</td>",
            "<td>$1,250.50</td>",
            "<td>+$250.50</td>",
            "<td>+25.05%</td>",
            "<td></td>",
            "<td></td>",
            "</tr>",
            "</tfoot>",
            "</table>",
        ]
    ) + "\n"


def test_html_escapes_text_and_labels():
    table = build_diff_table(
        [_line("<x>", 1, description='"Parks" & <script>', page="A&B")],
        [],
        prior_label="FY<26>",
    )
    output = render_html(table)
    assert "<script>" not in output
    assert "&lt;x&gt;" in output
    assert "&quot;Parks&quot; &amp; &lt;script&gt;" in output
    assert "p. A&amp;B" in output
    assert '<th scope="col">FY&lt;26&gt;</th>' in output


def test_csv_exact_output():
    assert render_csv(_table()) == (
        "Line,Description,Status,FY2026,FY2027,Change ($),Change (%),"
        "FY2026 page,FY2027 page\n"
        "1100,Police,changed,1000000.00,1033333.335,33333.335,3.33,42,44\n"
        "1200,Parks,unchanged,50000.00,50000.00,0.00,0.00,B-7,B-8\n"
        "1300,Library,removed,300.00,0.00,-300.00,-100.00,9,\n"
        "1400,Snow removal,new,0.00,-12.50,-12.50,,,\n"
        "Total,,,1050300.00,1083320.835,33020.835,3.14,,\n"
    )


def test_csv_quotes_and_neutralizes_formulas():
    table = build_diff_table(
        [_line("=1+1", "5", description='Parks, "Rec"', page="@A")], []
    )
    parsed = list(csv.reader(io.StringIO(render_csv(table))))
    assert parsed[1][0] == "'=1+1"
    assert parsed[1][1] == 'Parks, "Rec"'
    assert parsed[1][7] == "'@A"
    assert parsed[1][5] == "-5.00"


def test_money_formatting_keeps_exact_precision_and_scientific_input():
    table = build_diff_table([_line("A", "1E+3")], [_line("A", "1000.0001")])
    output = render_markdown(table)
    assert "| $1,000.00 | $1,000.0001 | +$0.0001 | 0.00% |" in output
    assert "1000.00,1000.0001,0.0001,0.00" in render_csv(table)


def test_renderers_are_deterministic():
    table = _table()
    for render in (render_html, render_markdown, render_csv):
        assert render(table) == render(copy.deepcopy(table))
