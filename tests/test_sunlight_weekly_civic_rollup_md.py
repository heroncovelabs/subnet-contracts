from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS
from subnet_contracts.sunlight.weekly_civic_rollup_md import (
    TIER_LABELS,
    WeeklyRollup,
    render_weekly_rollup,
)

WEEK = "2026-12-14"


def _update(jurisdiction_id="ny-town-tuxedo", record_id="TB-1", updated_on="2026-12-15", **extra):
    record = {"jurisdiction_id": jurisdiction_id, "record_id": record_id, "updated_on": updated_on}
    record.update(extra)
    return record


def _sample():
    return [
        _update(official_url="https://records.example.gov/tb-1"),
        _update(record_id="TB-0", updated_on="2026-12-14", official_url="https://records.example.gov/tb-0"),
        _update("state-fl", "HB-12", "2026-12-20"),
        _update("fed-ruleclock", "EPA-2026-0001", "2026-12-16", official_url="https://www.federalregister.gov/d/1"),
        _update("state-ny", "S-100", "2026-12-21"),
        _update("cd-ny-01", "H-9", "2026-12-13"),
    ]


def test_happy_path_counts_dates_and_links():
    rollup = render_weekly_rollup(_sample(), WEEK)
    assert isinstance(rollup, WeeklyRollup)
    assert rollup.title == "Sunlight weekly rollup: 2026-12-14 to 2026-12-20"
    summary = (
        "4 public-record updates across 3 of 20 pilot jurisdictions; "
        "17 with no updates; 2 outside this week."
    )
    md = rollup.markdown
    assert md.startswith(f"# {rollup.title}\n\n{summary}\n")
    assert "| Town of Tuxedo | 2 | 2026-12-15 |" in md
    assert "| State of Florida | 1 | 2026-12-20 |" in md
    assert "| State of New York | 0 | none |" in md
    assert "| Congressional District NY-01 | 0 | none |" in md
    assert "- 2026-12-14: [TB-0](https://records.example.gov/tb-0)" in md
    assert "- 2026-12-20: HB-12 (link not published)" in md
    assert md.index("TB-0](") < md.index("TB-1](")
    assert "S-100" not in md and "H-9" not in md

    page = rollup.html
    assert page.startswith("<!DOCTYPE html>\n")
    assert f"<p>{summary}</p>" in page
    assert '<a href="https://www.federalregister.gov/d/1">EPA-2026-0001</a>' in page
    assert "<td>Town of Tuxedo</td><td>2</td><td>2026-12-15</td>" in page
    assert "2026-12-20: HB-12</td>" in page


def test_every_roster_jurisdiction_listed_in_tier_order():
    rollup = render_weekly_rollup([], WEEK)
    assert len(PILOT_JURISDICTIONS) == 20
    for jurisdiction in PILOT_JURISDICTIONS:
        assert f"<td>{jurisdiction.name}</td><td>0</td><td>none</td><td>none</td>" in rollup.html
    headings = [rollup.markdown.index(f"## {label}\n") for label in TIER_LABELS.values()]
    assert headings == sorted(headings)
    assert "0 public-record updates across 0 of 20 pilot jurisdictions; 20 with no updates" in rollup.markdown
    assert "###" not in rollup.markdown


def test_deterministic_regardless_of_input_order():
    forward = render_weekly_rollup(_sample(), WEEK)
    backward = render_weekly_rollup(list(reversed(_sample())), date(2026, 12, 14))
    assert forward == backward


def test_week_boundaries_are_inclusive():
    updates = [
        _update(record_id="A", updated_on="2026-12-13"),
        _update(record_id="B", updated_on="2026-12-14"),
        _update(record_id="C", updated_on="2026-12-20"),
        _update(record_id="D", updated_on="2026-12-21"),
    ]
    md = render_weekly_rollup(updates, WEEK).markdown
    assert "2 public-record updates" in md and "2 outside this week" in md
    assert "- 2026-12-14: B" in md and "- 2026-12-20: C" in md


def test_identical_duplicates_collapse_and_extra_fields_ignored():
    updates = [_update(title="Opinionated summary"), _update(notes="ignore me")]
    rollup = render_weekly_rollup(updates, WEEK)
    assert "1 public-record update across 1 of 20 pilot jurisdictions" in rollup.markdown
    assert "Opinionated" not in rollup.markdown + rollup.html
    assert "ignore me" not in rollup.markdown + rollup.html


def test_conflicting_duplicates_raise():
    updates = [_update(official_url="https://a.example.gov/x"), _update(official_url="https://b.example.gov/x")]
    with pytest.raises(ValueError, match="conflicting"):
        render_weekly_rollup(updates, WEEK)


def test_markdown_and_html_are_escaped():
    updates = [_update(record_id="<b>*x*|[y]</b>", official_url="https://e.example.gov/a_(b)?q=1&r=2")]
    rollup = render_weekly_rollup(updates, WEEK)
    assert "[\\<b\\>\\*x\\*\\|\\[y\\]\\</b\\>](https://e.example.gov/a_%28b%29?q=1&r=2)" in rollup.markdown
    assert '<a href="https://e.example.gov/a_(b)?q=1&amp;r=2">&lt;b&gt;*x*|[y]&lt;/b&gt;</a>' in rollup.html
    assert "<b>" not in rollup.html


@pytest.mark.parametrize(
    "record, message",
    [
        (_update("ny-unknown"), "not a pilot jurisdiction"),
        (_update(jurisdiction_id=None), "jurisdiction_id"),
        (_update(record_id="  "), "record_id"),
        (_update(record_id="a\nb"), "control characters"),
        (_update(updated_on="12/15/2026"), "ISO 8601"),
        (_update(updated_on=datetime(2026, 12, 15, 9)), "not a datetime"),
        (_update(official_url="http://insecure.example.gov"), "https://"),
        (_update(official_url="https://"), "https://"),
        (_update(official_url='https://x.example.gov/"onload'), "https://"),
        ("not-a-mapping", "must be an object"),
    ],
)
def test_invalid_updates_raise(record, message):
    with pytest.raises(ValueError, match=message):
        render_weekly_rollup([record], WEEK)


@pytest.mark.parametrize("updates", [None, "text", {"a": 1}, 42])
def test_updates_must_be_iterable_of_objects(updates):
    with pytest.raises(ValueError, match="updates"):
        render_weekly_rollup(updates, WEEK)


@pytest.mark.parametrize("week_start", [None, "", "2026-13-01", datetime(2026, 12, 14)])
def test_invalid_week_start_raises(week_start):
    with pytest.raises(ValueError, match="week_start"):
        render_weekly_rollup([], week_start)


def test_accepts_date_objects_and_generators():
    updates = (_update(updated_on=date(2026, 12, 15)) for _ in range(1))
    rollup = render_weekly_rollup(updates, date(2026, 12, 14))
    assert "| Town of Tuxedo | 1 | 2026-12-15 |" in rollup.markdown
