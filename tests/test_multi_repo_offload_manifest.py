import pytest

from subnet_contracts.multi_repo_offload_manifest import (
    normalize_path,
    validate_manifest,
)


def repo(name, vis, *tasks):
    return {
        "repo": name,
        "visibility": vis,
        "tasks": [{"task_id": t, "path": p} for t, p in tasks],
    }


def test_valid_manifest_aggregates():
    r = validate_manifest(
        [
            repo("b", "private repo", ("t2", "x/b.py")),
            repo("a", "public repo", ("t1", "x/a.py"), ("t3", "x/c.py")),
        ]
    )
    assert r["valid"] and r["errors"] == []
    assert r["graded_task_count"] == 3
    assert r["public_repo_count"] == 1 and r["private_repo_count"] == 1
    assert r["tasks_per_repo"] == {"a": 2, "b": 1}
    assert [t["task_id"] for t in r["tasks"]] == ["t1", "t3", "t2"]


def test_duplicate_path_across_repos_normalized():
    r = validate_manifest(
        [
            repo("a", "public repo", ("t1", "src/./A.py")),
            repo("b", "private repo", ("t2", "src\\a.py")),
        ]
    )
    assert not r["valid"]
    assert r["errors"] == ["duplicate path: src/a.py (a and b)"]


def test_duplicate_task_id_and_repo():
    r = validate_manifest(
        [
            repo("a", "public repo", ("t1", "p1")),
            repo("A", "private repo", ("t1", "p2")),
        ]
    )
    assert "duplicate repo: A" in r["errors"]
    assert any(e.startswith("duplicate task_id: t1") for e in r["errors"])


def test_empty_manifest():
    r = validate_manifest([])
    assert r["valid"] and r["graded_task_count"] == 0


def test_deterministic_and_no_mutation():
    m = [repo("a", "public repo", ("t1", "p"))]
    assert validate_manifest(m) == validate_manifest(m)
    assert m == [repo("a", "public repo", ("t1", "p"))]


@pytest.mark.parametrize("bad", ["", "  ", "/abs", "a/../b", "./", "//"])
def test_bad_paths(bad):
    with pytest.raises(ValueError):
        normalize_path(bad)


def test_path_type():
    with pytest.raises(TypeError):
        normalize_path(5)  # type: ignore[arg-type]


def test_invalid_inputs():
    with pytest.raises(TypeError):
        validate_manifest("x")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        validate_manifest([1])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        validate_manifest([repo("a", "secret", ("t", "p"))])
    with pytest.raises(ValueError):
        validate_manifest([repo(" ", "public repo")])
    with pytest.raises(TypeError):
        validate_manifest([{"repo": "a", "visibility": "public repo", "tasks": "x"}])
    with pytest.raises(TypeError):
        validate_manifest(
            [{"repo": "a", "visibility": "public repo", "tasks": [3]}]
        )
    with pytest.raises(ValueError):
        validate_manifest([repo("a", "public repo", ("", "p"))])
