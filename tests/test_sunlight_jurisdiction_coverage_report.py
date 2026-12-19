import dataclasses
from html.parser import HTMLParser

import pytest

from subnet_contracts.sunlight.jurisdiction_coverage_report import (
    DIMENSION_LABELS,
    DIMENSIONS,
    STATUSES,
    JurisdictionCoverage,
    build_coverage_matrix,
)
from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS

ROSTER_IDS = [j.jurisdiction_id for j in PILOT_JURISDICTIONS]
FULL = {name: "covered" for name in DIMENSIONS}


def _all_covered():
    return [JurisdictionCoverage(jid, **FULL) for jid in ROSTER_IDS]


def test_roster_has_twenty_locked_jurisdictions():
    assert len(ROSTER_IDS) == 20


def test_full_coverage_happy_path():
    matrix = build_coverage_matrix(_all_covered())
    assert [row.jurisdiction_id for row in matrix.rows] == ROSTER_IDS
    assert all(row.reported and row.complete and row.gaps == () for row in matrix.rows)
    assert matrix.complete is True
    for name in DIMENSIONS:
        assert matrix.totals[name] == {"covered": 20, "partial": 0, "missing": 0, "not_applicable": 0}
    assert "Jurisdictions: 20; reported: 20; fully covered: 20." in matrix.markdown


def test_rows_follow_roster_order_regardless_of_input_order():
    matrix = build_coverage_matrix(reversed(_all_covered()))
    assert [row.jurisdiction_id for row in matrix.rows] == ROSTER_IDS
    assert [row.name for row in matrix.rows] == [j.name for j in PILOT_JURISDICTIONS]
    assert [row.tier for row in matrix.rows] == [j.tier for j in PILOT_JURISDICTIONS]


def test_empty_records_reports_every_jurisdiction_missing():
    matrix = build_coverage_matrix([])
    assert len(matrix.rows) == 20
    assert all(not row.reported for row in matrix.rows)
    assert all(row.statuses == ("missing",) * len(DIMENSIONS) for row in matrix.rows)
    assert all(row.gaps == DIMENSIONS for row in matrix.rows)
    assert matrix.complete is False
    for name in DIMENSIONS:
        assert matrix.totals[name]["missing"] == 20
    assert "reported: 0; fully covered: 0." in matrix.markdown


def test_partial_input_mixes_reported_and_unreported():
    records = [
        JurisdictionCoverage(
            "ny-town-tuxedo",
            calendar_feed="covered",
            agenda_minutes_archive="partial",
            roll_call_votes="missing",
            public_comment_windows="covered",
            freshness_sla="covered",
            official_source_verified="covered",
        ),
        JurisdictionCoverage(
            "fed-ruleclock",
            calendar_feed="not_applicable",
            agenda_minutes_archive="not_applicable",
            roll_call_votes="not_applicable",
            public_comment_windows="covered",
            freshness_sla="covered",
            official_source_verified="covered",
        ),
    ]
    matrix = build_coverage_matrix(records)
    rows = {row.jurisdiction_id: row for row in matrix.rows}
    tuxedo = rows["ny-town-tuxedo"]
    assert tuxedo.reported and not tuxedo.complete
    assert tuxedo.gaps == ("agenda_minutes_archive", "roll_call_votes")
    ruleclock = rows["fed-ruleclock"]
    assert ruleclock.gaps == () and ruleclock.complete
    assert not rows["state-ny"].reported
    assert matrix.totals["calendar_feed"] == {
        "covered": 1,
        "partial": 0,
        "missing": 18,
        "not_applicable": 1,
    }
    assert matrix.totals["agenda_minutes_archive"]["partial"] == 1
    for name in DIMENSIONS:
        assert sum(matrix.totals[name].values()) == 20


def test_record_defaults_to_missing():
    record = JurisdictionCoverage("state-fl")
    assert record.statuses() == ("missing",) * len(DIMENSIONS)


def test_record_is_frozen():
    record = JurisdictionCoverage("state-fl")
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.calendar_feed = "covered"


def test_unknown_jurisdiction_rejected():
    with pytest.raises(KeyError):
        JurisdictionCoverage("xx-nowhere")


def test_non_string_jurisdiction_rejected():
    with pytest.raises(TypeError):
        JurisdictionCoverage(7)


@pytest.mark.parametrize("bad", ["yes", "Covered", ""])
def test_invalid_status_rejected(bad):
    with pytest.raises(ValueError):
        JurisdictionCoverage("state-ny", freshness_sla=bad)


def test_non_string_status_rejected():
    with pytest.raises(TypeError):
        JurisdictionCoverage("state-ny", roll_call_votes=True)


def test_duplicate_records_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        build_coverage_matrix([JurisdictionCoverage("state-ny"), JurisdictionCoverage("state-ny")])


@pytest.mark.parametrize("records", [None, "state-ny", b"state-ny"])
def test_non_iterable_records_rejected(records):
    with pytest.raises(TypeError):
        build_coverage_matrix(records)


def test_non_record_entry_rejected():
    with pytest.raises(TypeError):
        build_coverage_matrix([{"jurisdiction_id": "state-ny"}])


def test_generator_input_accepted():
    matrix = build_coverage_matrix(r for r in _all_covered())
    assert matrix.complete


def test_output_is_deterministic():
    first = build_coverage_matrix(_all_covered()[:5])
    second = build_coverage_matrix(list(reversed(_all_covered()[:5])))
    assert first.markdown == second.markdown
    assert first.html == second.html
    assert first == second


def test_markdown_table_shape():
    matrix = build_coverage_matrix([JurisdictionCoverage("cd-wy-al", **FULL)])
    lines = matrix.markdown.splitlines()
    assert lines[0] == "# Sunlight Pilot Jurisdiction Coverage"
    header_index = next(i for i, line in enumerate(lines) if line.startswith("| Jurisdiction |"))
    header = lines[header_index]
    for name in DIMENSIONS:
        assert DIMENSION_LABELS[name] in header
    matrix_rows = lines[header_index + 2 : header_index + 22]
    assert [row.split(" | ")[1] for row in matrix_rows] == ROSTER_IDS
    assert all(row.count("|") == header.count("|") for row in matrix_rows)
    assert lines[header_index + 22] == ""
    assert (
        "| Congressional District WY-AL (At-Large) | cd-wy-al | federal | yes | "
        + " | ".join(["covered"] * len(DIMENSIONS))
        + " |"
    ) in lines
    assert "| Calendar feed | 1 | 0 | 19 | 0 |" in lines
    assert matrix.markdown.endswith("\n")


def test_markdown_renders_not_applicable_as_na():
    matrix = build_coverage_matrix([JurisdictionCoverage("fed-contracttrail", roll_call_votes="not_applicable")])
    row = next(line for line in matrix.markdown.splitlines() if "fed-contracttrail" in line)
    assert "| n/a |" in row
    assert "not_applicable" not in matrix.markdown


class _TableCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._row.append("".join(self._cell))
            self._cell = None
        elif tag == "tr":
            self.tables[-1].append(self._row)

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def test_html_matrix_structure():
    matrix = build_coverage_matrix([JurisdictionCoverage("sc-town-bluffton", **FULL)])
    assert matrix.html.startswith("<!DOCTYPE html>")
    parser = _TableCollector()
    parser.feed(matrix.html)
    coverage, totals = parser.tables
    assert coverage[0] == ["Jurisdiction", "ID", "Tier", "Reported"] + [
        DIMENSION_LABELS[name] for name in DIMENSIONS
    ]
    assert len(coverage) == 21
    assert [row[1] for row in coverage[1:]] == ROSTER_IDS
    bluffton = coverage[1 + ROSTER_IDS.index("sc-town-bluffton")]
    assert bluffton[2:] == ["local", "yes"] + ["covered"] * len(DIMENSIONS)
    assert totals[0] == ["Capability", "covered", "partial", "missing", "n/a"]
    assert totals[1] == ["Calendar feed", "1", "0", "19", "0"]
    assert len(totals) == 1 + len(DIMENSIONS)


def test_html_lists_roster_names_and_marks_status_classes():
    matrix = build_coverage_matrix([JurisdictionCoverage("state-ny", calendar_feed="partial")])
    assert "Montauk / Town of East Hampton" in matrix.html
    assert '<td class="status-partial">partial</td>' in matrix.html
    assert '<td class="status-missing">missing</td>' in matrix.html


def test_renderings_are_neutral():
    matrix = build_coverage_matrix(_all_covered())
    for text in (matrix.markdown.lower(), matrix.html.lower()):
        for word in ("democrat", "republican", "score", "grade", "rank"):
            assert word not in text


def test_statuses_constant():
    assert STATUSES == ("covered", "partial", "missing", "not_applicable")
    assert len(DIMENSIONS) == 6
