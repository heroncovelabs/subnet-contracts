import re

import pytest

from subnet_contracts.partner_demo_script_generator import (
    DEMO_DURATION_S,
    MAX_LISTED_RECEIPTS,
    SIGNATURE,
    generate_partner_demo_script,
)

URL = "https://example.org/ormas/subnet-contracts"
DIFF = {"files_changed": 3, "insertions": 120, "deletions": 7}
TESTS = {"passed": 42, "failed": 0, "skipped": 1}


def _script(**overrides):
    kwargs = {
        "repo_url": URL,
        "receipt_ids": ["rcpt-002", "rcpt-001"],
        "diff_stats": DIFF,
        "test_outcomes": TESTS,
    }
    kwargs.update(overrides)
    return generate_partner_demo_script(**kwargs)


def test_exact_public_repo_output():
    assert _script() == (
        "Partner demo runbook (60 seconds)\n"
        "\n"
        "[0:00-0:10] Introduction: Walk through Graded work delivered on a public repo.\n"
        "[0:10-0:20] Repository: Open the public repo at "
        "https://example.org/ormas/subnet-contracts.\n"
        "[0:20-0:35] Accepted Graded receipts: 2 accepted receipts: rcpt-001, rcpt-002.\n"
        "[0:35-0:45] Diff stats: 3 files changed, +120 / -7 lines.\n"
        "[0:45-0:55] Test outcomes: 43 tests: 42 passed, 0 failed, 1 skipped "
        "(all passing).\n"
        "[0:55-1:00] Close: Questions and next steps.\n"
        "\n"
        "-- The Ormas team\n"
    )


def test_private_repo_label():
    script = _script(visibility="private")
    assert "private repo" in script
    assert "public repo" not in script


def test_segments_cover_exactly_sixty_seconds():
    spans = re.findall(r"^\[(\d+):(\d{2})-(\d+):(\d{2})\]", _script(), re.MULTILINE)
    assert spans
    previous_end = 0
    for start_m, start_s, end_m, end_s in spans:
        start = int(start_m) * 60 + int(start_s)
        end = int(end_m) * 60 + int(end_s)
        assert start == previous_end
        assert end > start
        previous_end = end
    assert previous_end == DEMO_DURATION_S


def test_signed_by_team():
    assert _script().endswith(f"-- {SIGNATURE}\n")
    assert SIGNATURE == "The Ormas team"


def test_deterministic_and_order_independent():
    first = _script(receipt_ids=["b", "a", "c"])
    second = _script(receipt_ids=iter(["c", "a", "b"]))
    assert first == second
    assert "3 accepted receipts: a, b, c." in first


def test_inputs_not_mutated():
    receipts = ["z", "y"]
    diff = dict(DIFF)
    tests = dict(TESTS)
    _script(receipt_ids=receipts, diff_stats=diff, test_outcomes=tests)
    assert receipts == ["z", "y"]
    assert diff == DIFF
    assert tests == TESTS


def test_long_receipt_list_is_truncated():
    ids = [f"r{index:02d}" for index in range(MAX_LISTED_RECEIPTS + 3)]
    script = _script(receipt_ids=ids)
    assert "8 accepted receipts: r00, r01, r02, r03, r04 (+3 more)." in script
    assert "r05" not in script


def test_singular_forms():
    script = _script(
        receipt_ids=["only"],
        diff_stats={"files_changed": 1, "insertions": 0, "deletions": 0},
        test_outcomes={"passed": 1, "failed": 0, "skipped": 0},
    )
    assert "1 accepted receipt: only." in script
    assert "1 file changed, +0 / -0 lines." in script
    assert "1 test: 1 passed" in script


def test_failing_tests_reported():
    script = _script(test_outcomes={"passed": 5, "failed": 2, "skipped": 0})
    assert "7 tests: 5 passed, 2 failed, 0 skipped (2 failing)." in script


def test_extra_keys_are_ignored():
    diff = dict(DIFF, reserve="hidden-value")
    tests = dict(TESTS, margin="hidden-value")
    script = _script(diff_stats=diff, test_outcomes=tests)
    assert script == _script()
    assert "hidden-value" not in script


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://example.org/ormas/repo",
        "ftp://example.org/ormas/repo",
        "https:///ormas/repo",
        "https://example.org",
        "https://example.org/",
        "https://user:hunter2@example.org/ormas/repo",
        "https://example.org/ormas/repo?ref=main",
        "https://example.org/ormas/repo#readme",
        "https://example.org/ormas/my repo",
    ],
)
def test_invalid_repo_url(url):
    with pytest.raises(ValueError, match="repo_url"):
        _script(repo_url=url)


def test_repo_url_must_be_string():
    with pytest.raises(TypeError, match="repo_url"):
        _script(repo_url=None)


@pytest.mark.parametrize("visibility", ["Public", "internal", ""])
def test_invalid_visibility(visibility):
    with pytest.raises(ValueError, match="visibility"):
        _script(visibility=visibility)


def test_visibility_must_be_string():
    with pytest.raises(TypeError, match="visibility"):
        _script(visibility=1)


@pytest.mark.parametrize("receipt_ids", ["rcpt-001", b"rcpt", {"a": 1}, 5, None])
def test_receipt_ids_must_be_iterable_of_strings(receipt_ids):
    with pytest.raises(TypeError, match="receipt_ids"):
        _script(receipt_ids=receipt_ids)


def test_receipt_id_entries_must_be_strings():
    with pytest.raises(TypeError, match=r"receipt_ids\[1\]"):
        _script(receipt_ids=["a", 2])


@pytest.mark.parametrize(
    "receipt_ids, match",
    [
        ([], "at least one"),
        ([""], r"receipt_ids\[0\]"),
        (["ok", "has space"], r"receipt_ids\[1\]"),
        (["ok", "bad\n"], r"receipt_ids\[1\]"),
        (["a", "b", "a"], "duplicate"),
    ],
)
def test_invalid_receipt_ids(receipt_ids, match):
    with pytest.raises(ValueError, match=match):
        _script(receipt_ids=receipt_ids)


@pytest.mark.parametrize("name, base", [("diff_stats", DIFF), ("test_outcomes", TESTS)])
def test_count_mapping_validation(name, base):
    with pytest.raises(TypeError, match=name):
        _script(**{name: [1, 2, 3]})
    for field in base:
        missing = {key: value for key, value in base.items() if key != field}
        with pytest.raises(ValueError, match=f"{name}.{field}: missing"):
            _script(**{name: missing})
        with pytest.raises(ValueError, match=f"{name}.{field}: must be >= 0"):
            _script(**{name: dict(base, **{field: -1})})
        for bad in (True, 1.0, "3", None):
            with pytest.raises(TypeError, match=f"{name}.{field}: must be an int"):
                _script(**{name: dict(base, **{field: bad})})


def test_zero_tests_rejected():
    with pytest.raises(ValueError, match="at least one test"):
        _script(test_outcomes={"passed": 0, "failed": 0, "skipped": 0})


def test_output_has_no_internal_terms():
    script = _script(visibility="private").lower()
    for term in ("reserve", "margin"):
        assert term not in script
