import pytest

from subnet_contracts.subnet_pilot_scope_validator import validate_pilot_scope


def scope(**kw):
    base = {
        "pilot_id": "gamma-1",
        "repo_visibility": "public repo",
        "license": "MIT",
        "tasks": [
            {"id": "t1", "verification_command": "pytest -q tests/test_a.py"},
            {"id": "t2", "verification_command": "pytest -q tests/test_b.py"},
        ],
    }
    base.update(kw)
    return base


def test_valid():
    r = validate_pilot_scope(scope())
    assert r == {"valid": True, "task_count": 2, "errors": []}


def test_not_mapping():
    assert not validate_pilot_scope([])["valid"]


def test_too_many_and_too_few():
    tasks = [{"id": str(i), "verification_command": "pytest"} for i in range(4)]
    assert "exceeds maximum 3" in validate_pilot_scope(scope(tasks=tasks), max_tasks=3)["errors"][0]
    assert "below minimum" in validate_pilot_scope(scope(tasks=[]))["errors"][0]


@pytest.mark.parametrize("cmd", ["", "  ", "TBD", "manual", None, 5, "a\nb"])
def test_bad_commands(cmd):
    t = [{"id": "t1", "verification_command": cmd}]
    assert not validate_pilot_scope(scope(tasks=t))["valid"]


def test_missing_command_and_duplicate_ids():
    r = validate_pilot_scope(scope(tasks=[{"id": "a"}, {"id": "a", "verification_command": "pytest"}, 3]))
    assert len(r["errors"]) == 3


def test_license_compat():
    assert not validate_pilot_scope(scope(license="GPL-3.0"))["valid"]
    assert not validate_pilot_scope(scope(license="Proprietary"))["valid"]
    assert validate_pilot_scope(scope(license="Proprietary", repo_visibility="private repo"))["valid"]
    assert validate_pilot_scope(scope(license="apache-2.0"))["valid"]
    assert not validate_pilot_scope(scope(license=""))["valid"]


def test_bad_visibility_and_ids():
    r = validate_pilot_scope(scope(repo_visibility="open", pilot_id=" "))
    assert len(r["errors"]) == 2


def test_tasks_not_list():
    assert validate_pilot_scope(scope(tasks="x"))["errors"] == ["tasks must be a list"]


@pytest.mark.parametrize("lo,hi", [(-1, 3), (3, 2), (True, 3), (1, 2.0)])
def test_bad_bounds(lo, hi):
    with pytest.raises(ValueError):
        validate_pilot_scope(scope(), min_tasks=lo, max_tasks=hi)


def test_deterministic():
    assert validate_pilot_scope(scope(license="X")) == validate_pilot_scope(scope(license="X"))
