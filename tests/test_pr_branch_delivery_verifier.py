"""Deterministic tests for the PR branch delivery verifier."""

import copy

import pytest

from subnet_contracts.pr_branch_delivery_verifier import (
    is_ancestor,
    normalize_path,
    path_matches,
    verify_pr_branch_delivery,
)

BASE = "a" * 40
MID = "b" * 40
HEAD = "c" * 40
ALLOWED = ["src/mod.py", "tests/test_mod.py"]
IMMUTABLE = ["pyproject.toml"]


def meta():
    return {
        "base_commit": BASE,
        "head_commit": HEAD,
        "commits": [
            {"sha": HEAD, "parents": [MID]},
            {"sha": MID, "parents": [BASE]},
            {"sha": BASE, "parents": []},
        ],
        "changed_paths": ["src/mod.py", "tests/test_mod.py"],
        "verdict": {"status": "accepted", "head_commit": HEAD},
    }


def run(m, **kw):
    kw.setdefault("allowed_paths", ALLOWED)
    kw.setdefault("immutable_paths", IMMUTABLE)
    return verify_pr_branch_delivery(m, BASE, **kw)


def test_valid_delivery():
    r = run(meta())
    assert r.ok and r.base_ancestry_ok and r.paths_ok and r.verdict_ok
    assert r.errors == ()
    assert r.to_dict()["ok"] is True


def test_deterministic():
    assert run(meta()) == run(meta())


def test_input_not_mutated():
    m = meta()
    before = copy.deepcopy(m)
    run(m)
    assert m == before


def test_non_mapping():
    assert not run([]).ok


def test_base_mismatch():
    m = meta()
    m["base_commit"] = MID
    r = run(m)
    assert not r.ok and not r.base_ancestry_ok


def test_not_ancestor():
    m = meta()
    m["commits"] = [{"sha": HEAD, "parents": [MID]}, {"sha": MID, "parents": []}]
    r = run(m)
    assert not r.base_ancestry_ok
    assert any("ancestor" in e for e in r.errors)


def test_missing_heads():
    m = meta()
    del m["head_commit"]
    assert not run(m).ok
    m = meta()
    del m["base_commit"]
    assert not run(m).ok


def test_bad_commit_graph():
    for bad in ("x", [{"parents": []}], [{"sha": HEAD, "parents": "p"}]):
        m = meta()
        m["commits"] = bad
        assert not run(m).base_ancestry_ok


def test_merge_commit_ancestry():
    graph = {"m": ("x", "y"), "y": (BASE,), "x": ()}
    assert is_ancestor(graph, BASE, "m")
    assert is_ancestor(graph, "m", "m")
    assert not is_ancestor(graph, "m", "x")


def test_cycle_terminates():
    assert not is_ancestor({"a": ("b",), "b": ("a",)}, "z", "a")


def test_path_outside_allowed():
    m = meta()
    m["changed_paths"].append("README.md")
    r = run(m)
    assert not r.paths_ok and r.violating_paths == ("README.md",)


def test_immutable_path_rejected_even_when_unrestricted():
    m = meta()
    m["changed_paths"] = ["pyproject.toml"]
    assert not run(m, allowed_paths=[]).paths_ok


def test_empty_allowed_means_unrestricted():
    m = meta()
    m["changed_paths"] = ["anything/else.txt"]
    assert run(m, allowed_paths=[]).paths_ok


def test_directory_rule_and_prefix_boundary():
    assert path_matches("src/a/b.py", "src")
    assert not path_matches("src2/a.py", "src")
    m = meta()
    m["changed_paths"] = ["src/a/b.py"]
    assert run(m, allowed_paths=["src"]).paths_ok


def test_traversal_and_absolute_paths():
    for bad in ("../x", "/etc/passwd", "a/../b", "", 5):
        m = meta()
        m["changed_paths"] = [bad]
        assert not run(m).paths_ok


def test_normalize_path():
    assert normalize_path("./src//mod.py") == "src/mod.py"
    assert normalize_path("src\\mod.py") == "src/mod.py"
    with pytest.raises(ValueError):
        normalize_path("..")


def test_changed_paths_not_list():
    m = meta()
    m["changed_paths"] = "src/mod.py"
    assert not run(m).paths_ok


def test_invalid_rule():
    assert not run(meta(), allowed_paths=["../x"]).ok


@pytest.mark.parametrize("status", ["rejected", "failed", "error", "pending", "bogus"])
def test_bad_verdict_status(status):
    m = meta()
    m["verdict"]["status"] = status
    r = run(m)
    assert not r.verdict_ok and not r.ok


def test_verdict_status_case_insensitive():
    m = meta()
    m["verdict"]["status"] = " Accepted "
    assert run(m).verdict_ok


def test_verdict_missing_or_wrong_head():
    m = meta()
    del m["verdict"]
    assert not run(m).verdict_ok
    m = meta()
    m["verdict"]["head_commit"] = MID
    assert not run(m).verdict_ok
    m = meta()
    del m["verdict"]["status"]
    assert not run(m).verdict_ok


def test_required_status_override():
    m = meta()
    m["verdict"]["status"] = "graded"
    assert not run(m).verdict_ok
    assert run(m, required_status="Graded").verdict_ok


def test_multiple_failures_reported():
    m = meta()
    m["base_commit"] = MID
    m["changed_paths"] = ["README.md"]
    m["verdict"]["status"] = "rejected"
    assert len(run(m).errors) == 3
