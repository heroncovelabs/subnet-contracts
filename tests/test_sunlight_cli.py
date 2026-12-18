"""Deterministic tests for the Sunlight on Government command-line interface."""
import json

import pytest

from subnet_contracts.sunlight.cli import PILOTS, main


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def agenda(items, **overrides):
    values = {"body_id": "council-district-1", "meeting_date": "2026-03-01", "items": items}
    values.update(overrides)
    return values


def rules_file(tmp_path, rules):
    return write_json(tmp_path / "rules.json", {"rules": rules})


RULES = [
    {"rule_id": "r-2", "published": "2026-01-01", "comment_close": "2026-01-15"},
    {"rule_id": "r-1", "published": "2026-02-01", "comment_close": "2026-03-15"},
    {"rule_id": "r-3", "published": "2026-04-01", "comment_close": "2026-05-15"},
]


# list-pilots


def test_list_pilots_json_is_sorted_builtin_registry(capsys):
    code, out, _ = run(capsys, "list-pilots", "--json")
    assert code == 0
    data = json.loads(out)
    assert data["count"] == len(PILOTS)
    ids = [pilot["pilot_id"] for pilot in data["pilots"]]
    assert ids == sorted(ids)


def test_list_pilots_text(capsys):
    code, out, _ = run(capsys, "list-pilots")
    assert code == 0
    lines = out.splitlines()
    assert lines[-1] == f"{len(PILOTS)} pilot(s)"
    assert lines[0].split("\t")[0] == "county-board-minutes"


def test_list_pilots_kind_filter(capsys):
    code, out, _ = run(capsys, "list-pilots", "--kind", "state", "--json")
    assert code == 0
    assert [p["pilot_id"] for p in json.loads(out)["pilots"]] == ["state-rulemaking-notices"]


def test_list_pilots_no_match_exits_one(capsys):
    code, out, _ = run(capsys, "list-pilots", "--kind", "federal", "--json")
    assert code == 1
    assert json.loads(out) == {"count": 0, "pilots": []}


def test_list_pilots_custom_registry(tmp_path, capsys):
    pilot = {"pilot_id": "school-board-budgets", "jurisdiction_kind": "district",
             "record_type": "budget", "description": "Adopted school district budgets"}
    path = write_json(tmp_path / "registry.json", {"pilots": [pilot]})
    code, out, _ = run(capsys, "list-pilots", "--registry", path, "--json")
    assert code == 0
    assert json.loads(out)["pilots"] == [pilot]


def test_list_pilots_empty_registry_exits_one(tmp_path, capsys):
    path = write_json(tmp_path / "registry.json", {"pilots": []})
    assert run(capsys, "list-pilots", "--registry", path)[0] == 1


@pytest.mark.parametrize("registry", [
    {"pilots": [{"pilot_id": "a"}]},
    {"pilots": [{"pilot_id": "a", "jurisdiction_kind": "", "record_type": "x",
                 "description": "x"}]},
    {"pilots": "nope"},
    {"other": []},
    [],
])
def test_list_pilots_invalid_registry_exits_two(tmp_path, capsys, registry):
    path = write_json(tmp_path / "registry.json", registry)
    code, out, err = run(capsys, "list-pilots", "--registry", path)
    assert code == 2
    assert out == ""
    assert err.startswith("sunlight: error:")


def test_list_pilots_duplicate_ids_exit_two(tmp_path, capsys):
    pilot = dict(PILOTS[0])
    path = write_json(tmp_path / "registry.json", {"pilots": [pilot, pilot]})
    code, _, err = run(capsys, "list-pilots", "--registry", path)
    assert code == 2
    assert "duplicate pilot_id" in err


# diff-agenda


@pytest.fixture
def agendas(tmp_path):
    before = write_json(tmp_path / "before.json", agenda([
        {"item_id": "1", "title": "Budget hearing"},
        {"item_id": "2", "title": "Zoning variance"},
        {"item_id": "3", "title": "Consent calendar"},
    ]))
    after = write_json(tmp_path / "after.json", agenda([
        {"item_id": "1", "title": "Budget hearing", "attachment": "budget.pdf"},
        {"item_id": "3", "title": "Consent calendar"},
        {"item_id": "4", "title": "Public comment"},
    ], meeting_date="2026-03-08"))
    return before, after


def test_diff_agenda_json_reports_changes(agendas, capsys):
    code, out, _ = run(capsys, "diff-agenda", *agendas, "--json")
    assert code == 1
    assert json.loads(out) == {
        "body_id": "council-district-1",
        "before_date": "2026-03-01",
        "after_date": "2026-03-08",
        "added": ["4"],
        "removed": ["2"],
        "changed": [{"item_id": "1", "fields": ["attachment"]}],
        "unchanged_count": 1,
    }


def test_diff_agenda_text(agendas, capsys):
    code, out, _ = run(capsys, "diff-agenda", *agendas)
    assert code == 1
    assert out.splitlines() == [
        "body council-district-1: 2026-03-01 -> 2026-03-08",
        "added\t4",
        "removed\t2",
        "changed\t1\tattachment",
        "1 added, 1 removed, 1 changed, 1 unchanged",
    ]


def test_diff_agenda_identical_exits_zero(agendas, capsys):
    before, _ = agendas
    code, out, _ = run(capsys, "diff-agenda", before, before, "--json")
    assert code == 0
    data = json.loads(out)
    assert (data["added"], data["removed"], data["changed"]) == ([], [], [])
    assert data["unchanged_count"] == 3


def test_diff_agenda_output_is_deterministic(agendas, capsys):
    first = run(capsys, "diff-agenda", *agendas, "--json")
    second = run(capsys, "diff-agenda", *agendas, "--json")
    assert first == second


def test_diff_agenda_different_bodies_exit_two(tmp_path, agendas, capsys):
    other = write_json(tmp_path / "other.json", agenda([], body_id="planning-commission"))
    code, _, err = run(capsys, "diff-agenda", agendas[0], other)
    assert code == 2
    assert "different bodies" in err


@pytest.mark.parametrize("bad", [
    agenda([], meeting_date="March 1"),
    agenda([{"title": "missing id"}]),
    agenda([{"item_id": "1"}, {"item_id": "1"}]),
    agenda("not a list"),
    {"body_id": "council-district-1"},
])
def test_diff_agenda_invalid_input_exits_two(tmp_path, agendas, capsys, bad):
    path = write_json(tmp_path / "bad.json", bad)
    assert run(capsys, "diff-agenda", agendas[0], path)[0] == 2


def test_diff_agenda_missing_file_and_bad_json_exit_two(tmp_path, agendas, capsys):
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert run(capsys, "diff-agenda", agendas[0], str(tmp_path / "absent.json"))[0] == 2
    code, _, err = run(capsys, "diff-agenda", agendas[0], str(broken))
    assert code == 2
    assert "invalid JSON" in err


# check-ruleclock


def test_check_ruleclock_json(tmp_path, capsys):
    path = rules_file(tmp_path, RULES)
    code, out, _ = run(capsys, "check-ruleclock", path, "--as-of", "2026-03-01", "--json")
    assert code == 1
    data = json.loads(out)
    assert data["as_of"] == "2026-03-01"
    assert data["min_days"] == 30
    assert data["rules"] == [
        {"rule_id": "r-1", "published": "2026-02-01", "comment_close": "2026-03-15",
         "period_days": 42, "days_remaining": 14, "status": "open", "meets_minimum": True},
        {"rule_id": "r-2", "published": "2026-01-01", "comment_close": "2026-01-15",
         "period_days": 14, "days_remaining": 0, "status": "closed", "meets_minimum": False},
        {"rule_id": "r-3", "published": "2026-04-01", "comment_close": "2026-05-15",
         "period_days": 44, "days_remaining": 75, "status": "upcoming",
         "meets_minimum": True},
    ]


def test_check_ruleclock_text(tmp_path, capsys):
    path = rules_file(tmp_path, RULES)
    code, out, _ = run(capsys, "check-ruleclock", path, "--as-of", "2026-03-01")
    assert code == 1
    lines = out.splitlines()
    assert lines[0] == "as of 2026-03-01 (minimum 30 days)"
    assert lines[2] == "r-2\tclosed\t14d period\t0d remaining\tbelow minimum"
    assert lines[-1] == "3 rule(s), 1 below minimum"


def test_check_ruleclock_all_compliant_exits_zero(tmp_path, capsys):
    path = rules_file(tmp_path, RULES)
    assert run(capsys, "check-ruleclock", path, "--as-of", "2026-03-01",
               "--min-days", "14")[0] == 0


def test_check_ruleclock_boundaries(tmp_path, capsys):
    rule = {"rule_id": "r", "published": "2026-01-01", "comment_close": "2026-01-31"}
    path = rules_file(tmp_path, [rule])
    for as_of, status in (("2026-01-01", "open"), ("2026-01-31", "open"),
                          ("2026-02-01", "closed"), ("2025-12-31", "upcoming")):
        code, out, _ = run(capsys, "check-ruleclock", path, "--as-of", as_of, "--json")
        assert code == 0
        assert json.loads(out)["rules"][0]["status"] == status


def test_check_ruleclock_empty_rules_exit_zero(tmp_path, capsys):
    path = rules_file(tmp_path, [])
    code, out, _ = run(capsys, "check-ruleclock", path, "--as-of", "2026-03-01", "--json")
    assert code == 0
    assert json.loads(out)["rules"] == []


@pytest.mark.parametrize("rules", [
    [{"rule_id": "r", "published": "2026-02-01", "comment_close": "2026-01-01"}],
    [{"rule_id": "r", "published": "2026-02-01"}],
    [{"rule_id": "r", "published": "soon", "comment_close": "2026-03-01"}],
    [RULES[0], RULES[0]],
    "nope",
])
def test_check_ruleclock_invalid_rules_exit_two(tmp_path, capsys, rules):
    path = rules_file(tmp_path, rules)
    assert run(capsys, "check-ruleclock", path, "--as-of", "2026-03-01")[0] == 2


def test_check_ruleclock_invalid_arguments_exit_two(tmp_path, capsys):
    path = rules_file(tmp_path, RULES)
    assert run(capsys, "check-ruleclock", path)[0] == 2
    assert run(capsys, "check-ruleclock", path, "--as-of", "yesterday")[0] == 2
    assert run(capsys, "check-ruleclock", path, "--as-of", "2026-03-01",
               "--min-days", "-1")[0] == 2


# render-digest


@pytest.fixture
def digest_inputs(tmp_path, agendas, capsys):
    _, agenda_out, _ = run(capsys, "diff-agenda", *agendas, "--json")
    _, clock_out, _ = run(capsys, "check-ruleclock", rules_file(tmp_path, RULES),
                          "--as-of", "2026-03-01", "--json")
    agenda_path = tmp_path / "agenda-diff.json"
    clock_path = tmp_path / "ruleclock.json"
    agenda_path.write_text(agenda_out, encoding="utf-8")
    clock_path.write_text(clock_out, encoding="utf-8")
    return str(agenda_path), str(clock_path)


def test_render_digest_text(digest_inputs, capsys):
    agenda_path, clock_path = digest_inputs
    code, out, _ = run(capsys, "render-digest", "--agenda", agenda_path,
                       "--ruleclock", clock_path)
    assert code == 0
    assert out.splitlines() == [
        "Sunlight digest",
        "Agenda council-district-1 (2026-03-01 -> 2026-03-08): "
        "1 added, 1 removed, 1 changed, 1 unchanged",
        "Rule clock as of 2026-03-01 (minimum 30 days): "
        "3 rules, 1 open, 1 closed, 1 upcoming, 1 below minimum",
    ]


def test_render_digest_json(digest_inputs, capsys):
    agenda_path, clock_path = digest_inputs
    code, out, _ = run(capsys, "render-digest", "--agenda", agenda_path,
                       "--ruleclock", clock_path, "--json")
    assert code == 0
    assert json.loads(out) == {
        "agenda": {"body_id": "council-district-1", "before_date": "2026-03-01",
                   "after_date": "2026-03-08", "added": 1, "removed": 1, "changed": 1,
                   "unchanged": 1},
        "ruleclock": {"as_of": "2026-03-01", "min_days": 30, "rules": 3, "open": 1,
                      "closed": 1, "upcoming": 1, "below_minimum": 1},
    }


def test_render_digest_single_input(digest_inputs, capsys):
    code, out, _ = run(capsys, "render-digest", "--ruleclock", digest_inputs[1], "--json")
    assert code == 0
    assert json.loads(out)["agenda"] is None


def test_render_digest_requires_an_input(capsys):
    code, _, err = run(capsys, "render-digest")
    assert code == 2
    assert "--agenda" in err


def test_render_digest_rejects_malformed_inputs(tmp_path, capsys):
    clock = write_json(tmp_path / "clock.json", {
        "as_of": "2026-03-01", "min_days": 30,
        "rules": [{"status": "pending", "meets_minimum": True}]})
    agenda_diff = write_json(tmp_path / "agenda.json", {"body_id": "council-district-1"})
    assert run(capsys, "render-digest", "--ruleclock", clock)[0] == 2
    assert run(capsys, "render-digest", "--agenda", agenda_diff)[0] == 2


def test_digest_text_is_neutral(digest_inputs, capsys):
    _, out, _ = run(capsys, "render-digest", "--agenda", digest_inputs[0],
                    "--ruleclock", digest_inputs[1])
    lowered = out.lower()
    for word in ("democrat", "republican", "liberal", "conservative", "corrupt"):
        assert word not in lowered


# usage


def test_usage_errors_exit_two(capsys):
    assert run(capsys)[0] == 2
    assert run(capsys, "unknown-command")[0] == 2
    assert run(capsys, "diff-agenda", "only-one.json")[0] == 2


def test_help_exits_zero(capsys):
    code, out, _ = run(capsys, "--help")
    assert code == 0
    assert "list-pilots" in out
