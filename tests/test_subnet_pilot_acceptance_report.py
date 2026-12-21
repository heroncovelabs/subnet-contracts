"""Deterministic tests for neighbor-subnet pilot completion reports."""

import copy
import math

import pytest

from subnet_contracts.subnet_pilot_acceptance_report import (
    SIGNATURE,
    build_pilot_acceptance_report,
    render_pilot_acceptance_report,
)


def receipt(
    receipt_id, status="accepted", repo="public repo", passed=10, total=10, wall=30.0, **extra
):
    return {
        "receipt_id": receipt_id,
        "status": status,
        "repo": repo,
        "tests_passed": passed,
        "tests_total": total,
        "wall_time_s": wall,
        **extra,
    }


RECEIPTS = [
    receipt("r1", passed=10, total=10, wall=30.0),
    receipt("r2", repo="private repo", passed=8, total=10, wall=50),
    receipt("r3", passed=5, total=6, wall=10.5),
    receipt("r4", status="rejected", repo="private repo", passed=0, total=10, wall=999),
    receipt("r5", repo="private repo", passed=4, total=4, wall=70),
]


# --- happy paths ------------------------------------------------------------


def test_aggregates_accepted_receipts():
    report = build_pilot_acceptance_report("neighbor-subnet", RECEIPTS)
    assert report == {
        "subnet": "neighbor-subnet",
        "receipt_count": 5,
        "accepted_count": 4,
        "tests_passed": 27,
        "tests_total": 30,
        "median_wall_time_s": 40.0,
        "by_repo": {
            "public repo": {
                "receipt_count": 2,
                "accepted_count": 2,
                "tests_passed": 15,
                "tests_total": 16,
                "median_wall_time_s": 20.25,
            },
            "private repo": {
                "receipt_count": 3,
                "accepted_count": 2,
                "tests_passed": 12,
                "tests_total": 14,
                "median_wall_time_s": 60.0,
            },
        },
        "signed_by": "The Ormas team",
    }


def test_odd_count_median_is_middle_value():
    report = build_pilot_acceptance_report(
        "s", [receipt("a", wall=3), receipt("b", wall=1), receipt("c", wall=2)]
    )
    assert report["median_wall_time_s"] == 2.0
    assert isinstance(report["median_wall_time_s"], float)


def test_empty_receipts():
    report = build_pilot_acceptance_report("s", [])
    assert report["receipt_count"] == 0
    assert report["accepted_count"] == 0
    assert report["median_wall_time_s"] is None
    assert report["by_repo"]["private repo"]["median_wall_time_s"] is None


def test_non_accepted_receipts_skip_test_and_wall_fields():
    report = build_pilot_acceptance_report(
        "s", [{"receipt_id": "x", "status": "rejected", "repo": "private repo"}]
    )
    assert report["receipt_count"] == 1
    assert report["accepted_count"] == 0
    assert report["tests_total"] == 0


def test_normalizes_status_repo_and_subnet():
    report = build_pilot_acceptance_report(
        "  s1  ", [receipt("a", status=" Accepted ", repo=" Public Repo ")]
    )
    assert report["subnet"] == "s1"
    assert report["by_repo"]["public repo"]["accepted_count"] == 1


def test_order_independent_and_inputs_not_mutated():
    original = copy.deepcopy(RECEIPTS)
    forward = build_pilot_acceptance_report("s", RECEIPTS)
    backward = build_pilot_acceptance_report("s", list(reversed(RECEIPTS)))
    assert forward == backward
    assert RECEIPTS == original


def test_extra_keys_not_copied():
    report = build_pilot_acceptance_report("s", [receipt("a", note="private detail")])
    assert "private detail" not in repr(report)


def test_accepts_generator():
    report = build_pilot_acceptance_report("s", (r for r in RECEIPTS))
    assert report["receipt_count"] == 5


# --- rendering --------------------------------------------------------------


def test_render_markdown():
    report = build_pilot_acceptance_report("neighbor-subnet", RECEIPTS)
    text = render_pilot_acceptance_report(report)
    assert text == (
        "# Graded pilot completion report: neighbor-subnet\n"
        "\n"
        "- Receipts: 5 (accepted: 4)\n"
        "- Tests passed: 27/30\n"
        "- Median wall time (s): 40.00\n"
        "\n"
        "| Repo | Receipts | Accepted | Tests passed | Median wall time (s) |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| public repo | 2 | 2 | 15/16 | 20.25 |\n"
        "| private repo | 3 | 2 | 12/14 | 60.00 |\n"
        "\n"
        "Signed: The Ormas team\n"
    )


def test_render_empty_uses_placeholder_and_signature():
    text = render_pilot_acceptance_report(build_pilot_acceptance_report("s", []))
    assert "- Median wall time (s): n/a" in text
    assert text.endswith(f"Signed: {SIGNATURE}\n")


# --- invalid input ----------------------------------------------------------


@pytest.mark.parametrize("subnet, exc", [(None, TypeError), (7, TypeError), ("  ", ValueError)])
def test_invalid_subnet(subnet, exc):
    with pytest.raises(exc, match="subnet"):
        build_pilot_acceptance_report(subnet, [])


@pytest.mark.parametrize("receipts", [None, "abc", b"abc", {"receipt_id": "a"}, 5])
def test_invalid_receipts_container(receipts):
    with pytest.raises(TypeError, match="receipts"):
        build_pilot_acceptance_report("s", receipts)


def test_receipt_must_be_mapping():
    with pytest.raises(TypeError, match=r"receipts\[0\]"):
        build_pilot_acceptance_report("s", [["r1"]])


@pytest.mark.parametrize("key", ["receipt_id", "status", "repo"])
def test_missing_required_key(key):
    data = receipt("a")
    del data[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        build_pilot_acceptance_report("s", [data])


@pytest.mark.parametrize("key", ["tests_passed", "tests_total", "wall_time_s"])
def test_accepted_receipt_requires_metrics(key):
    data = receipt("a")
    del data[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        build_pilot_acceptance_report("s", [data])


def test_duplicate_receipt_id():
    with pytest.raises(ValueError, match="duplicate"):
        build_pilot_acceptance_report("s", [receipt("a"), receipt(" a ")])


def test_unknown_repo_kind():
    with pytest.raises(ValueError, match=r"receipts\[0\]\.repo"):
        build_pilot_acceptance_report("s", [receipt("a", repo="shared repo")])


@pytest.mark.parametrize(
    "field, value, exc",
    [
        ("receipt_id", 1, TypeError),
        ("receipt_id", "", ValueError),
        ("status", None, TypeError),
        ("status", " ", ValueError),
        ("tests_passed", True, TypeError),
        ("tests_passed", 1.0, TypeError),
        ("tests_passed", -1, ValueError),
        ("tests_total", "10", TypeError),
        ("wall_time_s", "30", TypeError),
        ("wall_time_s", False, TypeError),
        ("wall_time_s", -0.5, ValueError),
        ("wall_time_s", math.inf, ValueError),
        ("wall_time_s", math.nan, ValueError),
    ],
)
def test_invalid_field_values(field, value, exc):
    data = receipt("a")
    data[field] = value
    with pytest.raises(exc, match=field):
        build_pilot_acceptance_report("s", [data])


def test_passed_cannot_exceed_total():
    with pytest.raises(ValueError, match="tests_passed: must be <= tests_total"):
        build_pilot_acceptance_report("s", [receipt("a", passed=11, total=10)])
