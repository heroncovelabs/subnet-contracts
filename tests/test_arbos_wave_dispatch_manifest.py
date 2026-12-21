"""Deterministic tests for the Arbos wave dispatch manifest validator."""

import copy

import pytest

from subnet_contracts.arbos_wave_dispatch_manifest import (
    APPROVAL_INSUFFICIENT,
    APPROVAL_MALFORMED_TOKEN,
    APPROVAL_MISSING,
    APPROVAL_NOT_HUMAN,
    APPROVAL_TOKEN_REUSED,
    APPROVAL_WAVE_MISMATCH,
    BUDGET_CAP_EXCEEDED,
    FILE_SCOPE_OVERLAP,
    GRADED_SCOPE_MISSING,
    WAVE_CAP_ABOVE_CEILING,
    Violation,
    render_report,
    validate_wave_dispatch_manifest,
)

CEILING = 10_000


def _task(task_id, scope, *, repo="public repo", budget=1000, graded=False):
    return {
        "task_id": task_id,
        "repo": repo,
        "budget_cents": budget,
        "file_scope": list(scope),
        "graded": graded,
    }


def _approval(wave_id, *, token="apr-wave-1-0001", by="human", spend=5000):
    return {
        "token_id": token,
        "approved_by": by,
        "wave_id": wave_id,
        "max_spend_cents": spend,
    }


def _manifest():
    return {
        "manifest_id": "arbos-2026-12-21",
        "waves": [
            {
                "wave_id": "wave-1",
                "budget_cap_cents": 5000,
                "approval": _approval("wave-1"),
                "tasks": [
                    _task("task-a", ["src/pkg/", "tests/test_pkg.py"], graded=True),
                    _task("task-b", ["docs/guide.md"], budget=1500),
                    _task("task-c", ["src/pkg/core.py"], repo="private repo"),
                ],
            },
            {
                "wave_id": "wave-2",
                "budget_cap_cents": 3000,
                "approval": _approval(
                    "wave-2", token="apr-wave-2-0001", spend=3000
                ),
                "tasks": [_task("task-d", ["src/pkg/core.py"], budget=3000)],
            },
        ],
    }


def _validate(manifest):
    return validate_wave_dispatch_manifest(
        manifest, max_wave_budget_cents=CEILING
    )


def _codes(report):
    return [violation.code for violation in report.violations]


def test_valid_manifest_passes_with_wave_totals():
    report = _validate(_manifest())
    assert report.ok
    assert report.violations == ()
    assert report.wave_totals == (("wave-1", 3500), ("wave-2", 3000))
    assert report.to_dict() == {
        "manifest_id": "arbos-2026-12-21",
        "ok": True,
        "wave_totals": {"wave-1": 3500, "wave-2": 3000},
        "violations": [],
    }


def test_validation_is_deterministic_and_does_not_mutate_input():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][1]["file_scope"] = ["src/pkg/a.py"]
    manifest["waves"][0]["approval"] = None
    snapshot = copy.deepcopy(manifest)
    first = _validate(manifest)
    second = _validate(manifest)
    assert first == second
    assert manifest == snapshot


# Budget caps -----------------------------------------------------------


def test_task_budgets_over_wave_cap_are_reported():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["budget_cents"] = 2600
    manifest["waves"][0]["approval"]["max_spend_cents"] = 9000
    report = _validate(manifest)
    assert _codes(report) == [BUDGET_CAP_EXCEEDED]
    assert report.violations[0].wave_id == "wave-1"
    assert "5100" in report.violations[0].detail


def test_budget_exactly_at_cap_is_allowed():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["budget_cents"] = 2500
    assert _validate(manifest).ok


def test_wave_cap_above_ceiling_is_reported():
    manifest = _manifest()
    manifest["waves"][1]["budget_cap_cents"] = CEILING + 1
    report = _validate(manifest)
    assert _codes(report) == [WAVE_CAP_ABOVE_CEILING]


@pytest.mark.parametrize("ceiling", [0, -5])
def test_non_positive_ceiling_rejected(ceiling):
    with pytest.raises(ValueError, match="max_wave_budget_cents"):
        validate_wave_dispatch_manifest(_manifest(), max_wave_budget_cents=ceiling)


@pytest.mark.parametrize("ceiling", [True, 1.5, "100"])
def test_non_integer_ceiling_rejected(ceiling):
    with pytest.raises(TypeError, match="max_wave_budget_cents"):
        validate_wave_dispatch_manifest(_manifest(), max_wave_budget_cents=ceiling)


@pytest.mark.parametrize(
    "budget, exc", [(0, ValueError), (-1, ValueError), (True, TypeError), (1.0, TypeError)]
)
def test_invalid_task_budget_raises(budget, exc):
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["budget_cents"] = budget
    with pytest.raises(exc, match=r"tasks\[0\]\.budget_cents"):
        _validate(manifest)


def test_invalid_wave_cap_raises():
    manifest = _manifest()
    manifest["waves"][0]["budget_cap_cents"] = 0
    with pytest.raises(ValueError, match="budget_cap_cents"):
        _validate(manifest)


# Disjoint file scopes --------------------------------------------------


@pytest.mark.parametrize(
    "left, right",
    [
        ("src/pkg/", "src/pkg/core.py"),
        ("src/pkg/core.py", "src/pkg/"),
        ("src/a.py", "./src/a.py"),
        ("src/pkg", "src/pkg/"),
        ("src/", "src/pkg/"),
        ("src//a.py", "src/a.py"),
    ],
)
def test_overlapping_scopes_in_same_repo_are_reported(left, right):
    manifest = _manifest()
    tasks = manifest["waves"][0]["tasks"]
    tasks[0]["file_scope"] = [left]
    tasks[1]["file_scope"] = [right]
    report = _validate(manifest)
    assert _codes(report) == [FILE_SCOPE_OVERLAP]
    violation = report.violations[0]
    assert violation.task_id == "task-a"
    assert "task-b" in violation.detail
    assert "public repo" in violation.detail


@pytest.mark.parametrize(
    "left, right",
    [
        ("src/pkg/", "src/pkgx/a.py"),
        ("src/pkg", "src/pkg.py"),
        ("src/a.py", "src/b.py"),
    ],
)
def test_sibling_scopes_do_not_overlap(left, right):
    manifest = _manifest()
    tasks = manifest["waves"][0]["tasks"]
    tasks[0]["file_scope"] = [left]
    tasks[1]["file_scope"] = [right]
    assert _validate(manifest).ok


def test_same_path_in_public_and_private_repo_does_not_conflict():
    manifest = _manifest()
    tasks = manifest["waves"][0]["tasks"]
    tasks[2]["file_scope"] = ["src/pkg/"]
    assert _validate(manifest).ok


def test_same_path_in_different_waves_does_not_conflict():
    # wave-1 task-a and wave-2 task-d both cover src/pkg/core.py.
    assert _validate(_manifest()).ok


def test_graded_task_without_scope_is_reported():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["file_scope"] = []
    report = _validate(manifest)
    assert _codes(report) == [GRADED_SCOPE_MISSING]
    assert report.violations[0].task_id == "task-a"


def test_ungraded_task_without_scope_is_allowed():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][1]["file_scope"] = []
    assert _validate(manifest).ok


@pytest.mark.parametrize(
    "entry, message",
    [
        ("", "must not be empty"),
        ("   ", "must not be empty"),
        ("/etc/passwd", "must be relative"),
        ("src/../secrets", "must not contain '..'"),
        ("src\\a.py", "must be a POSIX path"),
        (".", "inside the repo"),
        ("./", "inside the repo"),
    ],
)
def test_malformed_scope_entries_raise(entry, message):
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["file_scope"] = [entry]
    with pytest.raises(ValueError, match=message):
        _validate(manifest)


def test_non_string_scope_entry_raises():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["file_scope"] = [42]
    with pytest.raises(TypeError, match=r"file_scope\[0\]"):
        _validate(manifest)


def test_scope_must_be_a_list_not_a_string():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["file_scope"] = "src/pkg/"
    with pytest.raises(TypeError, match="file_scope: must be a list"):
        _validate(manifest)


# Human spend-approval tokens ------------------------------------------


def test_missing_approval_is_reported():
    manifest = _manifest()
    del manifest["waves"][1]["approval"]
    report = _validate(manifest)
    assert report.violations == (
        Violation(APPROVAL_MISSING, "wave-2", "", "no human spend-approval token"),
    )


def test_non_human_approval_is_reported():
    manifest = _manifest()
    manifest["waves"][0]["approval"]["approved_by"] = "automation"
    assert _codes(_validate(manifest)) == [APPROVAL_NOT_HUMAN]


def test_approval_bound_to_other_wave_is_reported():
    manifest = _manifest()
    manifest["waves"][0]["approval"]["wave_id"] = "wave-2"
    assert _codes(_validate(manifest)) == [APPROVAL_WAVE_MISMATCH]


def test_approval_below_wave_spend_is_reported():
    manifest = _manifest()
    manifest["waves"][0]["approval"]["max_spend_cents"] = 3499
    report = _validate(manifest)
    assert _codes(report) == [APPROVAL_INSUFFICIENT]
    assert "3499" in report.violations[0].detail


@pytest.mark.parametrize("token", ["apr-x", "APR-wave-1-0001", "wave-1-0001", "apr-wave_1"])
def test_malformed_token_is_reported(token):
    manifest = _manifest()
    manifest["waves"][0]["approval"]["token_id"] = token
    assert _codes(_validate(manifest)) == [APPROVAL_MALFORMED_TOKEN]


def test_reused_token_is_reported_on_later_wave():
    manifest = _manifest()
    manifest["waves"][1]["approval"]["token_id"] = "apr-wave-1-0001"
    report = _validate(manifest)
    assert _codes(report) == [APPROVAL_TOKEN_REUSED]
    assert report.violations[0].wave_id == "wave-2"


def test_approval_missing_key_raises():
    manifest = _manifest()
    del manifest["waves"][0]["approval"]["max_spend_cents"]
    with pytest.raises(ValueError, match="max_spend_cents"):
        _validate(manifest)


def test_approval_must_be_mapping():
    manifest = _manifest()
    manifest["waves"][0]["approval"] = "apr-wave-1-0001"
    with pytest.raises(TypeError, match="approval: must be a mapping"):
        _validate(manifest)


def test_approval_token_must_be_string():
    manifest = _manifest()
    manifest["waves"][0]["approval"]["token_id"] = 7
    with pytest.raises(TypeError, match="token_id"):
        _validate(manifest)


# Manifest structure ----------------------------------------------------


def test_manifest_must_be_mapping():
    with pytest.raises(TypeError, match="manifest: must be a mapping"):
        validate_wave_dispatch_manifest([], max_wave_budget_cents=CEILING)


def test_empty_waves_rejected():
    manifest = _manifest()
    manifest["waves"] = []
    with pytest.raises(ValueError, match="at least one wave"):
        _validate(manifest)


def test_empty_tasks_rejected():
    manifest = _manifest()
    manifest["waves"][0]["tasks"] = []
    with pytest.raises(ValueError, match="at least one task"):
        _validate(manifest)


def test_duplicate_wave_id_rejected():
    manifest = _manifest()
    manifest["waves"][1]["wave_id"] = "wave-1"
    with pytest.raises(ValueError, match="duplicate wave id"):
        _validate(manifest)


def test_duplicate_task_id_across_waves_rejected():
    manifest = _manifest()
    manifest["waves"][1]["tasks"][0]["task_id"] = "task-a"
    with pytest.raises(ValueError, match="duplicate task id"):
        _validate(manifest)


@pytest.mark.parametrize("bad_id", ["", "-lead", "has space", "x" * 65])
def test_invalid_identifier_rejected(bad_id):
    manifest = _manifest()
    manifest["manifest_id"] = bad_id
    with pytest.raises(ValueError, match="manifest_id"):
        _validate(manifest)


def test_unknown_repo_kind_rejected():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["repo"] = "shared repo"
    with pytest.raises(ValueError, match="public repo"):
        _validate(manifest)


def test_graded_flag_must_be_bool():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][0]["graded"] = "yes"
    with pytest.raises(TypeError, match="graded"):
        _validate(manifest)


def test_missing_task_key_reports_location():
    manifest = _manifest()
    del manifest["waves"][1]["tasks"][0]["repo"]
    with pytest.raises(ValueError, match=r"waves\[1\]\.tasks\[0\]: missing required key 'repo'"):
        _validate(manifest)


# Ordering and rendering ------------------------------------------------


def test_violations_are_sorted_stably():
    manifest = _manifest()
    manifest["waves"][1]["approval"] = None
    manifest["waves"][1]["budget_cap_cents"] = 2000
    manifest["waves"][0]["approval"]["approved_by"] = "automation"
    report = _validate(manifest)
    assert [(v.wave_id, v.code) for v in report.violations] == [
        ("wave-1", APPROVAL_NOT_HUMAN),
        ("wave-2", APPROVAL_MISSING),
        ("wave-2", BUDGET_CAP_EXCEEDED),
    ]


def test_render_report_ready():
    text = render_report(_validate(_manifest()))
    assert text == (
        "Arbos wave dispatch manifest arbos-2026-12-21: ready to dispatch\n"
        "- wave-1: 3500 cents\n"
        "- wave-2: 3000 cents\n"
        "\n"
        "The Ormas team"
    )


def test_render_report_blocked_lists_violations():
    manifest = _manifest()
    manifest["waves"][0]["tasks"][1]["file_scope"] = ["src/pkg/a.py"]
    text = render_report(_validate(manifest))
    assert text.splitlines()[0].endswith(": blocked")
    assert "! file_scope_overlap [wave-1/task-a]:" in text
    assert text.endswith("The Ormas team")
