from decimal import Decimal

import pytest

from subnet_contracts.subnet_demo_evidence_packer import (
    SIGNATURE,
    pack_demo_evidence,
    render_demo_evidence_markdown,
)

PUBLIC_URL = "https://example.org/demo-public"
PRIVATE_URL = "https://example.org/demo-private"

REPOS = [
    {"visibility": "public", "url": PUBLIC_URL},
    {"visibility": "Private", "url": PRIVATE_URL},
]


def _run(receipt_id, repo_url=PUBLIC_URL, status="accepted", wall="10", passed=True):
    return {
        "repo_url": repo_url,
        "receipt_id": receipt_id,
        "status": status,
        "wall_time_s": wall,
        "passed": passed,
    }


RUNS = [
    _run("rcpt-003", wall="12"),
    _run("rcpt-001", wall=Decimal("8.5"), passed=False),
    _run("rcpt-002", status="rejected", wall=20),
    _run("rcpt-010", repo_url=PRIVATE_URL, status=" ACCEPTED ", wall="30"),
]


def test_package_shape_and_values():
    package = pack_demo_evidence("  Graded demo  ", REPOS, RUNS)
    assert package == {
        "title": "Graded demo",
        "repos": [
            {
                "label": "private repo",
                "url": PRIVATE_URL,
                "accepted_receipt_ids": ["rcpt-010"],
                "run_count": 1,
                "accepted_count": 1,
                "passed_count": 1,
                "pass_rate": Decimal("1.0000"),
                "median_wall_time_s": Decimal("30"),
            },
            {
                "label": "public repo",
                "url": PUBLIC_URL,
                "accepted_receipt_ids": ["rcpt-001", "rcpt-003"],
                "run_count": 3,
                "accepted_count": 2,
                "passed_count": 2,
                "pass_rate": Decimal("0.6667"),
                "median_wall_time_s": Decimal("12"),
            },
        ],
        "accepted_receipt_ids": ["rcpt-001", "rcpt-003", "rcpt-010"],
        "totals": {
            "run_count": 4,
            "accepted_count": 3,
            "passed_count": 3,
            "pass_rate": Decimal("0.7500"),
            "median_wall_time_s": Decimal("16"),
        },
        "signature": "The Ormas team",
    }


def test_order_independent_and_inputs_not_mutated():
    runs = [dict(run) for run in RUNS]
    forward = pack_demo_evidence("Demo", REPOS, runs)
    backward = pack_demo_evidence("Demo", list(reversed(REPOS)), list(reversed(runs)))
    assert forward == backward
    assert runs == RUNS


def test_even_median_averages_middle_values():
    runs = [_run("a", wall="1"), _run("b", wall="4")]
    package = pack_demo_evidence("Demo", REPOS, runs)
    assert package["totals"]["median_wall_time_s"] == Decimal("2.5")


def test_repo_without_runs_and_no_runs_at_all():
    package = pack_demo_evidence("Demo", REPOS, [])
    assert package["accepted_receipt_ids"] == []
    for stats in [package["totals"], *package["repos"]]:
        assert stats["run_count"] == 0
        assert stats["pass_rate"] is None
        assert stats["median_wall_time_s"] is None


def test_extra_keys_are_not_copied():
    run = {**_run("a"), "settlement_note": "internal", "operator": "x"}
    package = pack_demo_evidence("Demo", REPOS, [run])
    text = repr(package) + render_demo_evidence_markdown(package)
    assert "settlement_note" not in text
    assert "internal" not in text


def test_markdown_rendering():
    package = pack_demo_evidence("Graded demo", REPOS, RUNS)
    text = render_demo_evidence_markdown(package)
    assert text == "\n".join(
        [
            "# Partner demo evidence: Graded demo",
            "",
            "## Graded results",
            "",
            "| Repo | Link | Runs | Accepted | Pass rate | Median wall time |",
            "| --- | --- | --- | --- | --- | --- |",
            f"| private repo | {PRIVATE_URL} | 1 | 1 | 100.00% | 30s |",
            f"| public repo | {PUBLIC_URL} | 3 | 2 | 66.67% | 12s |",
            "| All repos | - | 4 | 3 | 75.00% | 16s |",
            "",
            "## Accepted receipts",
            "",
            "- `rcpt-001`",
            "- `rcpt-003`",
            "- `rcpt-010`",
            "",
            "Signed, The Ormas team",
            "",
        ]
    )
    assert text == render_demo_evidence_markdown(package)


def test_markdown_rendering_without_runs():
    text = render_demo_evidence_markdown(pack_demo_evidence("Demo", REPOS, []))
    assert "| All repos | - | 0 | 0 | n/a | n/a |" in text
    assert "## Accepted receipts\n\n- none\n" in text
    assert text.endswith(f"Signed, {SIGNATURE}\n")


@pytest.mark.parametrize(
    "title, repos, runs, error",
    [
        (None, REPOS, [], TypeError),
        ("   ", REPOS, [], ValueError),
        ("Demo", "repos", [], TypeError),
        ("Demo", {"url": PUBLIC_URL}, [], TypeError),
        ("Demo", [], [], ValueError),
        ("Demo", ["repo"], [], TypeError),
        ("Demo", [{"url": PUBLIC_URL}], [], ValueError),
        ("Demo", [{"visibility": "internal", "url": PUBLIC_URL}], [], ValueError),
        ("Demo", [{"visibility": "public", "url": "http://example.org"}], [], ValueError),
        ("Demo", [{"visibility": "public", "url": "https://"}], [], ValueError),
        ("Demo", [{"visibility": "public", "url": "https://a b"}], [], ValueError),
        ("Demo", [{"visibility": "public", "url": 7}], [], TypeError),
        ("Demo", REPOS + [{"visibility": "private", "url": PUBLIC_URL}], [], ValueError),
        ("Demo", REPOS, None, TypeError),
        ("Demo", REPOS, [None], TypeError),
        ("Demo", REPOS, [{"receipt_id": "a"}], ValueError),
        ("Demo", REPOS, [_run("a", repo_url="https://example.org/other")], ValueError),
        ("Demo", REPOS, [_run("a"), _run("a")], ValueError),
        ("Demo", REPOS, [_run(" ")], ValueError),
        ("Demo", REPOS, [_run("a", status="")], ValueError),
        ("Demo", REPOS, [_run("a", passed=1)], TypeError),
        ("Demo", REPOS, [_run("a", wall=1.5)], TypeError),
        ("Demo", REPOS, [_run("a", wall=True)], TypeError),
        ("Demo", REPOS, [_run("a", wall="fast")], ValueError),
        ("Demo", REPOS, [_run("a", wall="NaN")], ValueError),
        ("Demo", REPOS, [_run("a", wall="Infinity")], ValueError),
        ("Demo", REPOS, [_run("a", wall="-1")], ValueError),
    ],
)
def test_invalid_inputs(title, repos, runs, error):
    with pytest.raises(error):
        pack_demo_evidence(title, repos, runs)


def test_negative_zero_wall_time_is_folded():
    package = pack_demo_evidence("Demo", REPOS, [_run("a", wall="-0.0")])
    median = package["totals"]["median_wall_time_s"]
    assert median == 0 and not median.is_signed()
