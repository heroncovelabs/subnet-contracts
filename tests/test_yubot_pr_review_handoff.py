"""Deterministic tests for Yubot PR delivery handoff notes."""

import copy

import pytest

from subnet_contracts.yubot_pr_review_handoff import build_pr_review_handoff

HASH_A = "a1" * 32
HASH_B = "b2" * 32
HASH_C = "c3" * 32


def run(command, passed=0, failed=0, skipped=0, **extra):
    return {
        "command": command,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        **extra,
    }


def receipt(status, sha256, **extra):
    return {"status": status, "sha256": sha256, **extra}


def build(**overrides):
    kwargs = {
        "job_id": "job_123",
        "visibility": "public",
        "changed_paths": ["src/pkg/mod.py", "tests/test_mod.py"],
        "test_runs": [run("pytest -q tests/test_mod.py", passed=4, skipped=1)],
        "receipts": [receipt("accepted", HASH_A)],
    }
    kwargs.update(overrides)
    return build_pr_review_handoff(**kwargs)


# --- happy paths ------------------------------------------------------------


def test_full_note_layout():
    note = build(
        changed_paths=["tests/test_mod.py", "src/pkg/mod.py"],
        test_runs=[
            run("pytest -q tests/test_smoke.py", passed=1),
            run("pytest -q tests/test_mod.py", passed=4, skipped=1),
        ],
        receipts=[receipt("accepted", HASH_B), receipt("accepted", HASH_A)],
    )
    assert note == (
        "## Graded PR delivery handoff: job_123\n"
        "\n"
        "Repository: public repo\n"
        "\n"
        "### Changed paths (2)\n"
        "- `src/pkg/mod.py`\n"
        "- `tests/test_mod.py`\n"
        "\n"
        "### Test summary\n"
        "- `pytest -q tests/test_mod.py`: 4 passed, 0 failed, 1 skipped\n"
        "- `pytest -q tests/test_smoke.py`: 1 passed, 0 failed, 0 skipped\n"
        "Total: 5 passed, 0 failed, 1 skipped (passing)\n"
        "\n"
        "### Accepted receipt hashes (2)\n"
        f"- `sha256:{HASH_A}`\n"
        f"- `sha256:{HASH_B}`\n"
        "\n"
        "The Ormas team\n"
    )


def test_private_repo_label():
    assert "Repository: private repo\n" in build(visibility="private")


def test_failures_mark_total_failing():
    note = build(test_runs=[run("pytest -q", passed=2, failed=1)])
    assert "Total: 2 passed, 1 failed, 0 skipped (failing)\n" in note


def test_only_accepted_receipts_listed():
    note = build(
        receipts=[
            receipt("rejected", HASH_B),
            receipt(" Accepted ", HASH_A),
            receipt("pending", HASH_C),
        ]
    )
    assert "### Accepted receipt hashes (1)\n" in note
    assert HASH_A in note
    assert HASH_B not in note
    assert HASH_C not in note


def test_no_accepted_receipts_renders_none():
    note = build(receipts=[receipt("rejected", HASH_A)])
    assert "### Accepted receipt hashes (0)\n- none\n" in note
    assert build(receipts=[]) == note


def test_hashes_normalized_and_deduplicated():
    note = build(
        receipts=[
            receipt("accepted", HASH_A.upper()),
            receipt("accepted", "sha256:" + HASH_A),
            receipt("accepted", " SHA256:" + HASH_A + " "),
        ]
    )
    assert "### Accepted receipt hashes (1)\n" in note
    assert note.count(HASH_A) == 1


def test_duplicate_paths_dropped():
    note = build(changed_paths=["a.py", "a.py", "b/c.py"])
    assert "### Changed paths (2)\n- `a.py`\n- `b/c.py`\n" in note


def test_extra_keys_never_copied():
    note = build(
        test_runs=[run("pytest -q", passed=1, runner="hidden-runner-x")],
        receipts=[receipt("accepted", HASH_A, engine="hidden-engine-x", cost="9.99")],
    )
    assert "hidden-runner-x" not in note
    assert "hidden-engine-x" not in note
    assert "9.99" not in note


def test_output_independent_of_input_order():
    paths = ["z.py", "a/b.py", "m.py"]
    runs = [run("b", passed=1), run("a", failed=2), run("c", skipped=3)]
    receipts = [receipt("accepted", HASH_C), receipt("accepted", HASH_A)]
    expected = build(changed_paths=paths, test_runs=runs, receipts=receipts)
    assert (
        build(
            changed_paths=list(reversed(paths)),
            test_runs=list(reversed(runs)),
            receipts=list(reversed(receipts)),
        )
        == expected
    )


def test_accepts_generators():
    note = build(
        changed_paths=(p for p in ["x.py"]),
        test_runs=(r for r in [run("pytest", passed=1)]),
        receipts=(r for r in [receipt("accepted", HASH_A)]),
        forbidden_terms=(t for t in ["blocked-term"]),
    )
    assert "- `x.py`\n" in note


def test_inputs_not_mutated():
    paths = ["b.py", "a.py"]
    runs = [run("pytest", passed=1)]
    receipts = [receipt("accepted", HASH_A.upper())]
    snapshot = copy.deepcopy((paths, runs, receipts))
    build(changed_paths=paths, test_runs=runs, receipts=receipts)
    assert (paths, runs, receipts) == snapshot


def test_terminology_and_signature():
    note = build()
    assert note.startswith("## Graded ")
    assert note.endswith("\nThe Ormas team\n")


# --- forbidden terms ----------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"changed_paths": ["src/Blocked-Term/mod.py"]},
        {"test_runs": [run("pytest --engine=BLOCKED-TERM", passed=1)]},
        {"job_id": "job_blocked-term"},
    ],
)
def test_forbidden_term_rejected(overrides):
    with pytest.raises(ValueError, match="forbidden term"):
        build(forbidden_terms=["blocked-term"], **overrides)


def test_forbidden_term_absent_passes():
    assert build(forbidden_terms=["blocked-term"]) == build()


@pytest.mark.parametrize("terms", ["blocked-term", {"blocked-term": 1}, 5])
def test_forbidden_terms_must_be_iterable(terms):
    with pytest.raises(TypeError, match="forbidden_terms"):
        build(forbidden_terms=terms)


@pytest.mark.parametrize("term", ["", "   ", None])
def test_forbidden_term_invalid(term):
    with pytest.raises((TypeError, ValueError), match=r"forbidden_terms\[0\]"):
        build(forbidden_terms=[term])


# --- invalid inputs -----------------------------------------------------------


@pytest.mark.parametrize("job_id", ["", "job 1", "job/1", "jöb"])
def test_invalid_job_id(job_id):
    with pytest.raises(ValueError, match="job_id"):
        build(job_id=job_id)


def test_job_id_must_be_string():
    with pytest.raises(TypeError, match="job_id"):
        build(job_id=123)


@pytest.mark.parametrize("visibility", ["Public", "internal", "", None])
def test_invalid_visibility(visibility):
    with pytest.raises(ValueError, match="visibility"):
        build(visibility=visibility)


@pytest.mark.parametrize(
    "path",
    [
        "",
        " a.py",
        "/abs.py",
        "a//b.py",
        "a/./b.py",
        "../a.py",
        "a/",
        "a\\b.py",
        "a`b.py",
        "a\nb.py",
    ],
)
def test_invalid_paths(path):
    with pytest.raises(ValueError, match=r"changed_paths\[0\]"):
        build(changed_paths=[path])


def test_path_must_be_string():
    with pytest.raises(TypeError, match=r"changed_paths\[1\]"):
        build(changed_paths=["a.py", 7])


def test_empty_changed_paths():
    with pytest.raises(ValueError, match="at least one path"):
        build(changed_paths=[])


@pytest.mark.parametrize("arg", ["changed_paths", "test_runs", "receipts"])
@pytest.mark.parametrize("value", ["a.py", b"a.py", {"a": 1}, None])
def test_collections_must_be_iterables(arg, value):
    with pytest.raises(TypeError, match=arg):
        build(**{arg: value})


def test_empty_test_runs():
    with pytest.raises(ValueError, match="at least one run"):
        build(test_runs=[])


def test_test_run_must_be_mapping():
    with pytest.raises(TypeError, match=r"test_runs\[0\]"):
        build(test_runs=[("pytest", 1, 0, 0)])


@pytest.mark.parametrize("key", ["command", "passed", "failed", "skipped"])
def test_test_run_missing_key(key):
    bad = run("pytest", passed=1)
    del bad[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        build(test_runs=[bad])


@pytest.mark.parametrize(
    "value, error", [(True, TypeError), (1.0, TypeError), ("1", TypeError), (-1, ValueError)]
)
def test_invalid_counts(value, error):
    with pytest.raises(error, match=r"test_runs\[0\]\.failed"):
        build(test_runs=[run("pytest", failed=value)])


@pytest.mark.parametrize("command", ["", "  ", "py`test", "pytest\n-q"])
def test_invalid_command(command):
    with pytest.raises(ValueError, match=r"test_runs\[0\]\.command"):
        build(test_runs=[run(command)])


def test_duplicate_command_rejected():
    with pytest.raises(ValueError, match="duplicate command"):
        build(test_runs=[run("pytest", passed=1), run(" pytest ", failed=1)])


def test_receipt_must_be_mapping():
    with pytest.raises(TypeError, match=r"receipts\[0\]"):
        build(receipts=[HASH_A])


@pytest.mark.parametrize("key", ["status", "sha256"])
def test_receipt_missing_key(key):
    bad = receipt("accepted", HASH_A)
    del bad[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        build(receipts=[bad])


@pytest.mark.parametrize("digest", ["", "abc", "g" * 64, "a1" * 33, "md5:" + HASH_A])
def test_invalid_hash(digest):
    with pytest.raises(ValueError, match=r"receipts\[0\]\.sha256"):
        build(receipts=[receipt("accepted", digest)])


def test_invalid_hash_rejected_even_when_not_accepted():
    with pytest.raises(ValueError, match=r"receipts\[0\]\.sha256"):
        build(receipts=[receipt("rejected", "abc")])


def test_hash_must_be_string():
    with pytest.raises(TypeError, match=r"receipts\[0\]\.sha256"):
        build(receipts=[receipt("accepted", 123)])


@pytest.mark.parametrize("status, error", [("", ValueError), (None, TypeError)])
def test_invalid_status(status, error):
    with pytest.raises(error, match=r"receipts\[0\]\.status"):
        build(receipts=[receipt(status, HASH_A)])
