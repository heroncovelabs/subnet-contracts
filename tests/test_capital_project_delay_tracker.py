"""Deterministic tests for the capital project delay tracker."""

import ast
import copy
import inspect
from pathlib import Path
from dataclasses import FrozenInstanceError
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.capital_project_delay_tracker import (
    MILESTONE_STATUSES,
    STATUS_COMPLETED_LATE,
    STATUS_ON_TIME,
    STATUS_SLIPPED,
    ProjectMilestone,
    render_delay_table,
    track_capital_project_delays,
)

AS_OF = "2026-06-30"


def _milestone(
    project_id="P-1",
    name="Construction start",
    planned_date="2026-06-01",
    actual_date=None,
    **extra,
):
    record = {
        "project_id": project_id,
        "name": name,
        "planned_date": planned_date,
        "actual_date": actual_date,
    }
    record.update(extra)
    return record


SAMPLE = [
    _milestone("P-1", "Design complete", "2026-03-01", "2026-03-01", id="m-1"),
    _milestone("P-1", "Construction start", "2026-05-01", "2026-05-16", id="m-2"),
    _milestone("P-1", "Substantial completion", "2026-06-15", None, id="m-3"),
    _milestone("P-2", "Bond sale", "2026-07-15", None, id="m-4", project_name="Library  HVAC"),
    _milestone("P-2", "Groundbreaking", "2026-04-01", "2026-03-20", id="m-5"),
    _milestone("P-2", "Closeout", "2026-06-30", None, id="m-6"),
]


# --- constants --------------------------------------------------------------


def test_status_constants():
    assert MILESTONE_STATUSES == ("on_time", "slipped", "completed_late")
    assert STATUS_ON_TIME == "on_time"
    assert STATUS_SLIPPED == "slipped"
    assert STATUS_COMPLETED_LATE == "completed_late"


# --- ProjectMilestone -------------------------------------------------------


def test_milestone_accepts_strings_and_dates():
    from_strings = ProjectMilestone("P-1", "Permit issued", "2026-01-15", "2026-01-20")
    from_dates = ProjectMilestone(
        "P-1", "Permit issued", date(2026, 1, 15), date(2026, 1, 20)
    )
    assert from_strings == from_dates
    assert from_strings.planned_date == date(2026, 1, 15)
    assert from_strings.actual_date == date(2026, 1, 20)
    assert from_strings.id is None
    assert from_strings.project_name is None


def test_milestone_is_frozen():
    milestone = ProjectMilestone("P-1", "Permit issued", "2026-01-15")
    with pytest.raises(FrozenInstanceError):
        milestone.name = "Changed"


def test_milestone_normalizes_whitespace():
    milestone = ProjectMilestone(
        "  P-1 ", "  Construction \n start ", " 2026-01-15 ", " 2026-01-16 ", " m-1 "
    )
    assert milestone.project_id == "P-1"
    assert milestone.name == "Construction start"
    assert milestone.actual_date == date(2026, 1, 16)
    assert milestone.id == "m-1"


def test_milestone_planned_date_is_required():
    with pytest.raises(ValueError, match="planned_date: is required"):
        ProjectMilestone("P-1", "Design", None)
    with pytest.raises(ValueError, match="planned_date: must be a YYYY-MM-DD"):
        ProjectMilestone("P-1", "Design", "")


def test_milestone_is_completed_and_days_slipped():
    open_milestone = ProjectMilestone("P-1", "Design", "2026-01-10")
    closed = ProjectMilestone("P-1", "Design", "2026-01-10", "2026-01-25")
    early = ProjectMilestone("P-1", "Design", "2026-01-10", "2026-01-08")
    assert open_milestone.is_completed is False
    assert open_milestone.days_slipped() is None
    assert closed.is_completed is True
    assert closed.days_slipped() == 15
    assert early.days_slipped() == -2


def test_milestone_status_classification():
    late = ProjectMilestone("P-1", "Design", "2026-01-10", "2026-01-11")
    exact = ProjectMilestone("P-1", "Design", "2026-01-10", "2026-01-10")
    early = ProjectMilestone("P-1", "Design", "2026-01-10", "2026-01-09")
    overdue = ProjectMilestone("P-1", "Design", "2026-01-10")
    due_today = ProjectMilestone("P-1", "Design", "2026-06-30")
    upcoming = ProjectMilestone("P-1", "Design", "2026-07-01")
    assert late.status(date(2026, 6, 30)) == STATUS_COMPLETED_LATE
    # Completion status does not depend on the reference date.
    assert late.status(date(2026, 1, 1)) == STATUS_COMPLETED_LATE
    assert exact.status(date(2026, 6, 30)) == STATUS_ON_TIME
    assert early.status(date(2026, 6, 30)) == STATUS_ON_TIME
    assert overdue.status(date(2026, 6, 30)) == STATUS_SLIPPED
    assert due_today.status(date(2026, 6, 30)) == STATUS_ON_TIME
    assert upcoming.status(date(2026, 6, 30)) == STATUS_ON_TIME


def test_milestone_status_validates_argument():
    milestone = ProjectMilestone("P-1", "Design", "2026-01-10")
    with pytest.raises(TypeError):
        milestone.status("2026-06-30")
    with pytest.raises(TypeError):
        milestone.status(datetime(2026, 6, 30, 12, 0))


def test_milestone_from_mapping():
    milestone = ProjectMilestone.from_mapping(
        _milestone(
            id="m-1",
            project_name="  Library   HVAC ",
            planned_date=date(2026, 4, 1),
            actual_date=date(2026, 4, 3),
        )
    )
    assert milestone == ProjectMilestone(
        "P-1",
        "Construction start",
        date(2026, 4, 1),
        date(2026, 4, 3),
        "m-1",
        "Library HVAC",
    )
    with pytest.raises(TypeError, match="must be a mapping"):
        ProjectMilestone.from_mapping(["P-1", "Design", "2026-01-10"])


@pytest.mark.parametrize("value", [None, 1, ["2026-01-01"], date(2026, 1, 1).toordinal()])
def test_milestone_rejects_non_string_labels(value):
    with pytest.raises(TypeError, match="project_id"):
        ProjectMilestone(value, "Design", "2026-01-01")
    with pytest.raises(TypeError, match="name"):
        ProjectMilestone("P-1", value, "2026-01-01")
    if value is not None:
        with pytest.raises(TypeError, match="id"):
            ProjectMilestone("P-1", "Design", "2026-01-01", id=value)
    else:
        assert ProjectMilestone("P-1", "Design", "2026-01-01", id=None).id is None


@pytest.mark.parametrize("value", ["", "   ", "\n\t"])
def test_milestone_rejects_blank_labels(value):
    with pytest.raises(ValueError, match="project_id"):
        ProjectMilestone(value, "Design", "2026-01-01")
    with pytest.raises(ValueError, match="name"):
        ProjectMilestone("P-1", value, "2026-01-01")
    with pytest.raises(ValueError, match="project_name"):
        ProjectMilestone("P-1", "Design", "2026-01-01", project_name=value)


@pytest.mark.parametrize(
    "value", ["2026-13-01", "2026-02-30", "06/30/2026", "2026-1-1", "not a date"]
)
def test_milestone_rejects_invalid_date_strings(value):
    with pytest.raises(ValueError, match="planned_date"):
        ProjectMilestone("P-1", "Design", value)
    with pytest.raises(ValueError, match="actual_date"):
        ProjectMilestone("P-1", "Design", "2026-01-01", value)


@pytest.mark.parametrize("value", [20260101, 1.5, datetime(2026, 1, 1, 12, 0)])
def test_milestone_rejects_invalid_date_types(value):
    with pytest.raises(TypeError, match="planned_date"):
        ProjectMilestone("P-1", "Design", value)
    with pytest.raises(TypeError, match="actual_date"):
        ProjectMilestone("P-1", "Design", "2026-01-01", value)


# --- tracking ---------------------------------------------------------------


def test_track_sample_rows_and_counts():
    result = track_capital_project_delays(SAMPLE, as_of=AS_OF)
    assert result["as_of"] == "2026-06-30"
    assert result["milestone_count"] == 6
    assert result["counts"] == {"on_time": 4, "slipped": 1, "completed_late": 1}
    assert [row["id"] for row in result["rows"]] == ["m-1", "m-2", "m-3", "m-5", "m-6", "m-4"]


def test_track_row_fields():
    result = track_capital_project_delays(SAMPLE, as_of=AS_OF)
    rows = {row["id"]: row for row in result["rows"]}
    assert rows["m-1"] == {
        "project_id": "P-1",
        "project_name": None,
        "id": "m-1",
        "name": "Design complete",
        "planned_date": date(2026, 3, 1),
        "actual_date": date(2026, 3, 1),
        "slip_days": 0,
        "days_since_planned": (date(2026, 6, 30) - date(2026, 3, 1)).days,
        "status": "on_time",
    }
    assert rows["m-2"]["slip_days"] == 15
    assert rows["m-2"]["status"] == "completed_late"
    assert rows["m-3"]["actual_date"] is None
    assert rows["m-3"]["slip_days"] is None
    assert rows["m-3"]["status"] == "slipped"
    assert rows["m-3"]["days_since_planned"] == 15
    assert rows["m-4"]["project_name"] == "Library HVAC"
    assert rows["m-4"]["status"] == "on_time"
    assert rows["m-4"]["days_since_planned"] == -15
    assert rows["m-5"]["slip_days"] == -12
    assert rows["m-5"]["status"] == "on_time"
    assert rows["m-6"]["status"] == "on_time"


def test_track_accepts_milestone_instances_and_mappings_mixed():
    objects = [
        ProjectMilestone("P-1", "Design complete", "2026-03-01", "2026-03-01", "m-1"),
        ProjectMilestone("P-1", "Construction start", "2026-05-01", "2026-05-16", "m-2"),
    ]
    records = [
        _milestone("P-1", "Substantial completion", "2026-06-15", None, id="m-3"),
        _milestone("P-2", "Bond sale", "2026-07-15", None, id="m-4", project_name="Library  HVAC"),
        _milestone("P-2", "Groundbreaking", "2026-04-01", "2026-03-20", id="m-5"),
        _milestone("P-2", "Closeout", "2026-06-30", None, id="m-6"),
    ]
    assert track_capital_project_delays(objects + records, as_of=AS_OF) == (
        track_capital_project_delays(SAMPLE, as_of=AS_OF)
    )


def test_track_accepts_generator():
    result = track_capital_project_delays((item for item in SAMPLE), as_of=AS_OF)
    assert result == track_capital_project_delays(SAMPLE, as_of=AS_OF)


def test_track_accepts_date_and_string_as_of():
    assert track_capital_project_delays(SAMPLE, as_of=date(2026, 6, 30)) == (
        track_capital_project_delays(SAMPLE, as_of=" 2026-06-30 ")
    )


def test_track_does_not_mutate_input_and_is_order_independent():
    original = copy.deepcopy(SAMPLE)
    first = track_capital_project_delays(SAMPLE, as_of=AS_OF)
    second = track_capital_project_delays(list(reversed(SAMPLE)), as_of=AS_OF)
    assert SAMPLE == original
    assert first == second
    assert all(type(row["planned_date"]) is date for row in first["rows"])


def test_track_is_deterministic_when_all_sort_keys_tie():
    records = [
        _milestone("P-1", "Closeout", "2026-01-10", "2026-01-12", id="m-9"),
        _milestone("P-1", "Closeout", "2026-01-10", None, id="m-8"),
        _milestone("P-1", "Closeout", "2026-01-10", "2026-01-10", id="m-7"),
    ]
    result = track_capital_project_delays(records, as_of=AS_OF)
    assert [row["id"] for row in result["rows"]] == ["m-7", "m-8", "m-9"]
    assert result == track_capital_project_delays(list(reversed(records)), as_of=AS_OF)


def test_track_sorts_by_project_planned_date_name_then_id():
    records = [
        _milestone("P-2", "Closeout", "2026-01-01", id="c"),
        _milestone("P-1", "Groundbreaking", "2026-03-01", id="z"),
        _milestone("P-1", "Groundbreaking", "2026-01-01", id="y"),
        _milestone("P-1", "Bond sale", "2026-03-01", id="x"),
    ]
    result = track_capital_project_delays(records, as_of=AS_OF)
    assert [(row["project_id"], row["planned_date"], row["name"], row["id"]) for row in result["rows"]] == [
        ("P-1", date(2026, 1, 1), "Groundbreaking", "y"),
        ("P-1", date(2026, 3, 1), "Bond sale", "x"),
        ("P-1", date(2026, 3, 1), "Groundbreaking", "z"),
        ("P-2", date(2026, 1, 1), "Closeout", "c"),
    ]


def test_status_boundaries_against_as_of():
    records = [
        _milestone(id="past", planned_date="2026-06-29"),
        _milestone(id="today", planned_date="2026-06-30"),
        _milestone(id="future", planned_date="2026-07-01"),
        _milestone(id="done-today", planned_date="2026-06-20", actual_date="2026-06-30"),
        _milestone(id="done-late", planned_date="2026-06-20", actual_date="2026-06-21"),
        _milestone(id="done-outstanding", planned_date="2026-06-20", actual_date="2026-06-20"),
    ]
    result = track_capital_project_delays(records, as_of=AS_OF)
    statuses = {row["id"]: row["status"] for row in result["rows"]}
    assert statuses == {
        "past": "slipped",
        "today": "on_time",
        "future": "on_time",
        "done-today": "completed_late",
        "done-late": "completed_late",
        "done-outstanding": "on_time",
    }


def test_actual_date_equal_to_as_of_is_allowed_and_later_is_rejected():
    record = _milestone(planned_date="2026-06-01", actual_date=AS_OF)
    result = track_capital_project_delays([record], as_of=AS_OF)
    assert result["rows"][0]["status"] == "completed_late"
    with pytest.raises(ValueError, match="later than as_of"):
        track_capital_project_delays(
            [_milestone(planned_date="2026-06-01", actual_date="2026-07-01")], as_of=AS_OF
        )


def test_slipped_status_over_one_year():
    record = _milestone(planned_date="2024-02-29")
    result = track_capital_project_delays([record], as_of=AS_OF)
    assert result["rows"][0]["status"] == "slipped"
    assert result["rows"][0]["days_since_planned"] == (date(2026, 6, 30) - date(2024, 2, 29)).days


def test_duplicate_ids_are_rejected_and_missing_ids_are_allowed():
    with pytest.raises(ValueError, match="duplicate id"):
        track_capital_project_delays(
            [_milestone(id="A"), _milestone("P-2", id=" A ")], as_of=AS_OF
        )
    result = track_capital_project_delays(
        [_milestone("P-1"), _milestone("P-2"), _milestone("P-1", "Other")], as_of=AS_OF
    )
    assert result["milestone_count"] == 3
    assert all(row["id"] is None for row in result["rows"])


def test_empty_input():
    result = track_capital_project_delays([], as_of=AS_OF)
    assert result["milestone_count"] == 0
    assert result["rows"] == []
    assert result["counts"] == {"on_time": 0, "slipped": 0, "completed_late": 0}
    assert result["table"] == (
        "PROJECT_ID  MILESTONE  PLANNED_DATE  ACTUAL_DATE  SLIP_DAYS  STATUS"
    )
    assert result["table"] == render_delay_table([])


# --- table rendering --------------------------------------------------------


def test_table_columns_and_alignment():
    result = track_capital_project_delays(SAMPLE, as_of=AS_OF)
    lines = result["table"].splitlines()
    assert lines[0].split() == [
        "PROJECT_ID",
        "MILESTONE",
        "PLANNED_DATE",
        "ACTUAL_DATE",
        "SLIP_DAYS",
        "STATUS",
    ]
    assert len(lines) == 7
    # Every row starts with its project id and contains its ISO planned date.
    for line, row in zip(lines[1:], result["rows"]):
        assert line.startswith(row["project_id"])
        assert row["planned_date"].isoformat() in line
        assert line.endswith(row["status"])
    assert result["table"] == render_delay_table(result["rows"])
    # Columns are padded to the widest cell with two spaces between them and
    # each line is right-trimmed.
    assert all(line == line.rstrip() for line in lines)
    cells = [
        ("PROJECT_ID", "MILESTONE", "PLANNED_DATE", "ACTUAL_DATE", "SLIP_DAYS", "STATUS"),
        *(
            (
                row["project_id"],
                row["name"],
                row["planned_date"].isoformat(),
                "-" if row["actual_date"] is None else row["actual_date"].isoformat(),
                "-" if row["slip_days"] is None else str(row["slip_days"]),
                row["status"],
            )
            for row in result["rows"]
        ),
    ]
    widths = [max(len(line[column]) for line in cells) for column in range(6)]
    assert result["table"] == "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip()
        for line in cells
    )


def test_table_exact_text_matches_source_order():
    records = [
        _milestone("P-1", "Design", "2026-03-01", "2026-03-11"),
        _milestone("P-2", "Bid", "2026-05-01"),
    ]
    result = track_capital_project_delays(records, as_of=AS_OF)
    assert result["table"] == "\n".join(
        [
            "PROJECT_ID  MILESTONE  PLANNED_DATE  ACTUAL_DATE  SLIP_DAYS  STATUS",
            "P-1         Design     2026-03-01    2026-03-11   10         completed_late",
            "P-2         Bid        2026-05-01    -            -          slipped",
        ]
    )


def test_table_wide_cells_pad_every_column():
    records = [
        _milestone("PROJECT-0001", "Environmental review", "2026-03-01", "2026-03-11"),
        _milestone("P-2", "Bid", "2026-07-01"),
    ]
    result = track_capital_project_delays(records, as_of=AS_OF)
    lines = result["table"].splitlines()
    # "PROJECT-0001" (12 chars) is wider than the "PROJECT_ID" header,
    # "Environmental review" (20) wider than "MILESTONE" (9); the remaining
    # columns keep their header widths.
    assert lines == [
        "PROJECT_ID    MILESTONE             PLANNED_DATE  ACTUAL_DATE  SLIP_DAYS  STATUS",
        "P-2           Bid                   2026-07-01    -            -          on_time",
        "PROJECT-0001  Environmental review  2026-03-01    2026-03-11   10         completed_late",
    ]


def test_render_delay_table_accepts_strings_and_dates():
    rows = [
        {
            "project_id": "P-1",
            "name": "Design",
            "planned_date": "2026-03-01",
            "actual_date": "2026-03-11",
            "slip_days": 10,
            "status": "completed_late",
        },
        {
            "project_id": "P-2",
            "name": "Bid",
            "planned_date": date(2026, 5, 1),
            "actual_date": None,
            "slip_days": None,
            "status": "slipped",
        },
    ]
    assert render_delay_table(rows) == "\n".join(
        [
            "PROJECT_ID  MILESTONE  PLANNED_DATE  ACTUAL_DATE  SLIP_DAYS  STATUS",
            "P-1         Design     2026-03-01    2026-03-11   10         completed_late",
            "P-2         Bid        2026-05-01    -            -          slipped",
        ]
    )


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("projects", [{"project_id": "P-1"}, "projects", b"projects", bytearray(b"x")])
def test_rejects_non_iterable_projects(projects):
    with pytest.raises(TypeError, match="projects"):
        track_capital_project_delays(projects, as_of=AS_OF)


def test_rejects_non_milestone_entries():
    with pytest.raises(TypeError, match="milestone 0"):
        track_capital_project_delays([("P-1", "Design", "2026-03-01")], as_of=AS_OF)
    with pytest.raises(TypeError, match="milestone 1"):
        track_capital_project_delays(
            [_milestone(id="m-1"), "not a milestone"], as_of=AS_OF
        )


@pytest.mark.parametrize("key", ["project_id", "name", "planned_date"])
def test_rejects_missing_required_fields(key):
    record = _milestone()
    del record[key]
    with pytest.raises(ValueError, match=key):
        track_capital_project_delays([record], as_of=AS_OF)


def test_rejects_blank_optional_fields_only_when_given():
    assert track_capital_project_delays(
        [_milestone(project_name=None, id=None)], as_of=AS_OF
    )["milestone_count"] == 1
    with pytest.raises(ValueError, match="project_name"):
        track_capital_project_delays([_milestone(project_name="  ")], as_of=AS_OF)
    with pytest.raises(ValueError, match="id"):
        track_capital_project_delays([_milestone(id=" ")], as_of=AS_OF)


@pytest.mark.parametrize(
    "as_of, error",
    [
        (None, ValueError),
        ("", ValueError),
        ("not a date", ValueError),
        ("2026-02-30", ValueError),
        (20260630, TypeError),
        (datetime(2026, 6, 30, 0, 0), TypeError),
        (1.5, TypeError),
    ],
)
def test_as_of_is_required_and_validated(as_of, error):
    with pytest.raises(error, match="as_of"):
        track_capital_project_delays([], as_of=as_of)


def test_as_of_is_keyword_only():
    signature = inspect.signature(track_capital_project_delays)
    assert list(signature.parameters) == ["projects", "as_of"]
    assert signature.parameters["as_of"].kind is inspect.Parameter.KEYWORD_ONLY
    with pytest.raises(TypeError):
        track_capital_project_delays([], AS_OF)  # type: ignore[misc]


def test_module_uses_only_standard_library_imports():
    source_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "subnet_contracts"
        / "sunlight"
        / "capital_project_delay_tracker.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            roots.add(node.module.split(".")[0])
    assert roots <= {
        "__future__",
        "collections",
        "dataclasses",
        "datetime",
        "typing",
    }
