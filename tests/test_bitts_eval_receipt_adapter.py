"""Deterministic tests for the Bitts browser-verification receipt adapter."""

from __future__ import annotations

import copy
import hashlib
import json

import pytest

from subnet_contracts.bitts_eval_receipt_adapter import (
    DEFAULT_NETUID,
    EVAL_RECEIPT_SCHEMA_VERSION,
    REPO_SCOPES,
    BrowserCheckOutcome,
    GradedReceipt,
    pair_eval_receipts,
    render_eval_receipts_json,
)

DIGEST = hashlib.sha256(b"graded-eval-public-repo-landing").hexdigest()
OTHER_DIGEST = hashlib.sha256(b"graded-eval-private-repo-dashboard").hexdigest()

PAIR_KEYS = {"check_id", "repo_scope", "browser", "passed", "receipt_id", "settled", "digest"}
REPORT_KEYS = {
    "schema_version",
    "netuid",
    "pair_count",
    "settled_count",
    "unsettled_count",
    "pairs",
}


def outcome(check_id, repo_scope="public repo", passed=True, browser=None, **extra):
    data = {"check_id": check_id, "repo_scope": repo_scope, "passed": passed}
    if browser is not None:
        data["browser"] = browser
    data.update(extra)
    return data


def receipt(receipt_id, check_id, settled=True, digest=None, **extra):
    data = {"receipt_id": receipt_id, "check_id": check_id, "settled": settled}
    if digest is not None:
        data["digest"] = digest
    data.update(extra)
    return data


def sample():
    outcomes = [
        outcome("public-repo-landing-page", "public repo", True, "firefox"),
        outcome("private-repo-dashboard", "private repo", False),
    ]
    receipts = [
        receipt("graded-receipt-0001", "public-repo-landing-page", True, DIGEST),
        receipt("graded-receipt-0002", "private-repo-dashboard", False),
    ]
    return outcomes, receipts


# --- happy paths ------------------------------------------------------------


def test_pairs_outcomes_with_settled_receipts():
    outcomes, receipts = sample()

    report = pair_eval_receipts(outcomes, receipts)

    assert set(report) == REPORT_KEYS
    assert report["schema_version"] == EVAL_RECEIPT_SCHEMA_VERSION
    assert report["netuid"] == DEFAULT_NETUID == 114
    assert report["pair_count"] == 2
    assert report["settled_count"] == 1
    assert report["unsettled_count"] == 1
    assert report["pairs"] == [
        {
            "check_id": "public-repo-landing-page",
            "repo_scope": "public repo",
            "browser": "firefox",
            "passed": True,
            "receipt_id": "graded-receipt-0001",
            "settled": True,
            "digest": DIGEST,
        },
        {
            "check_id": "private-repo-dashboard",
            "repo_scope": "private repo",
            "browser": None,
            "passed": False,
            "receipt_id": "graded-receipt-0002",
            "settled": False,
            "digest": None,
        },
    ]
    for pair in report["pairs"]:
        assert set(pair) == PAIR_KEYS


def test_repo_scopes_are_the_documented_vocabulary():
    assert REPO_SCOPES == ("public repo", "private repo")


def test_schema_version_constant():
    assert EVAL_RECEIPT_SCHEMA_VERSION == "subnet.bitts-eval-receipt-adapter.v1"


def test_pairs_keep_receipt_digest_for_settled_and_unsettled_receipts():
    outcomes = [outcome("c1"), outcome("c2")]
    receipts = [
        receipt("r1", "c1", True, DIGEST),
        receipt("r2", "c2", False, OTHER_DIGEST),
    ]

    report = pair_eval_receipts(outcomes, receipts)

    assert report["settled_count"] == 1
    assert report["unsettled_count"] == 1
    assert report["pairs"][0]["digest"] == DIGEST
    assert report["pairs"][1]["digest"] == OTHER_DIGEST
    assert report["pairs"][1]["settled"] is False


def test_accepts_dataclass_instances():
    outcomes = [BrowserCheckOutcome("c1", "public repo", True, "firefox")]
    receipts = [GradedReceipt("r1", "c1", True, DIGEST)]

    report = pair_eval_receipts(outcomes, receipts)

    assert report["pairs"] == [
        {
            "check_id": "c1",
            "repo_scope": "public repo",
            "browser": "firefox",
            "passed": True,
            "receipt_id": "r1",
            "settled": True,
            "digest": DIGEST,
        }
    ]


def test_accepts_mixed_mappings_and_dataclasses():
    outcomes = [BrowserCheckOutcome("c1", "private repo", False), outcome("c2")]
    receipts = [receipt("r1", "c1", settled=False), GradedReceipt("r2", "c2", True, DIGEST)]

    report = pair_eval_receipts(outcomes, receipts)

    assert [pair["receipt_id"] for pair in report["pairs"]] == ["r1", "r2"]
    assert [pair["settled"] for pair in report["pairs"]] == [False, True]
    assert report["pairs"][0]["repo_scope"] == "private repo"
    assert report["pairs"][0]["passed"] is False


def test_outcome_and_receipt_to_dict_round_trip():
    browser_outcome = BrowserCheckOutcome("c1", "public repo", True, "firefox")
    graded_receipt = GradedReceipt("r1", "c1", True, DIGEST)

    assert browser_outcome.to_dict() == outcome("c1", "public repo", True, "firefox")
    assert graded_receipt.to_dict() == receipt("r1", "c1", True, DIGEST)
    assert BrowserCheckOutcome("c2", "private repo", False).to_dict() == {
        "check_id": "c2",
        "repo_scope": "private repo",
        "passed": False,
        "browser": None,
    }


def test_field_aliases_are_accepted():
    outcomes = [{"id": "c1", "repo": "public repo", "ok": True}]
    receipts = [{"id": "r1", "check_id": "c1", "settled": True, "sha256": DIGEST}]

    report = pair_eval_receipts(outcomes, receipts)

    assert report["pairs"][0]["check_id"] == "c1"
    assert report["pairs"][0]["repo_scope"] == "public repo"
    assert report["pairs"][0]["passed"] is True
    assert report["pairs"][0]["receipt_id"] == "r1"
    assert report["pairs"][0]["digest"] == DIGEST


def test_alias_resolution_happens_before_value_validation():
    outcomes = [{"id": "c1", "repo": "private repo", "ok": "yes"}]

    with pytest.raises(TypeError, match=r"outcomes\[0\]\.passed: must be a bool"):
        pair_eval_receipts(outcomes, [])

    outcomes = [{"id": "c1", "repo": "both repos", "ok": True}]
    with pytest.raises(ValueError, match=r"outcomes\[0\]\.repo_scope"):
        pair_eval_receipts(outcomes, [])


def test_digest_is_normalized_to_lowercase():
    outcomes = [outcome("c1")]
    receipts = [receipt("r1", "c1", True, " " + DIGEST.upper() + " ")]

    report = pair_eval_receipts(outcomes, receipts)

    assert report["pairs"][0]["digest"] == DIGEST
    assert report["pairs"][0]["digest"] == report["pairs"][0]["digest"].lower()


def test_identifiers_are_stripped_and_digest_stripped():
    outcomes = [outcome("  c1  ", "  public repo  ", True, "  firefox  ")]
    receipts = [receipt(" r1 ", " c1 ", True, f"  {DIGEST.upper()}  ")]

    report = pair_eval_receipts(outcomes, receipts)

    assert report["pairs"][0]["check_id"] == "c1"
    assert report["pairs"][0]["repo_scope"] == "public repo"
    assert report["pairs"][0]["browser"] == "firefox"
    assert report["pairs"][0]["receipt_id"] == "r1"
    assert report["pairs"][0]["digest"] == DIGEST


def test_explicit_none_browser_and_digest_are_omitted_from_pair():
    outcomes = [outcome("c1", browser=None)]
    receipts = [receipt("r1", "c1", True, digest=None)]

    report = pair_eval_receipts(outcomes, receipts)

    assert report["pairs"][0]["browser"] is None
    assert report["pairs"][0]["digest"] is None
    assert report["settled_count"] == 1


def test_accepts_generator_inputs():
    outcomes = (o for o in [outcome("c1"), outcome("c2")])
    receipts = (r for r in [receipt("r1", "c1"), receipt("r2", "c2")])

    report = pair_eval_receipts(outcomes, receipts)

    assert report["pair_count"] == 2


def test_custom_netuid_is_recorded():
    outcomes, receipts = sample()

    report = pair_eval_receipts(outcomes, receipts, netuid=0)

    assert report["netuid"] == 0


def test_empty_inputs_pair_to_empty_report():
    report = pair_eval_receipts([], [])

    assert report == {
        "schema_version": EVAL_RECEIPT_SCHEMA_VERSION,
        "netuid": 114,
        "pair_count": 0,
        "settled_count": 0,
        "unsettled_count": 0,
        "pairs": [],
    }


# --- ordering and determinism -----------------------------------------------


def test_pairs_follow_outcome_order():
    outcomes = [outcome("zeta"), outcome("alpha"), outcome("mid")]
    receipts = [receipt("r-z", "zeta"), receipt("r-a", "alpha"), receipt("r-m", "mid")]

    report = pair_eval_receipts(outcomes, receipts)

    assert [pair["check_id"] for pair in report["pairs"]] == ["zeta", "alpha", "mid"]


def test_result_is_independent_of_receipt_order():
    outcomes, receipts = sample()

    forward = pair_eval_receipts(outcomes, receipts)
    backward = pair_eval_receipts(outcomes, list(reversed(receipts)))

    assert forward == backward


def test_result_is_deterministic_across_calls():
    outcomes, receipts = sample()

    first = pair_eval_receipts(outcomes, receipts)
    second = pair_eval_receipts(copy.deepcopy(outcomes), copy.deepcopy(receipts))

    assert first == second
    assert render_eval_receipts_json(first) == render_eval_receipts_json(second)


def test_does_not_mutate_inputs():
    outcomes = [outcome("c1", "  public repo ", True, "firefox")]
    receipts = [receipt(" r1 ", "c1", True, DIGEST.upper())]
    outcomes_snapshot = copy.deepcopy(outcomes)
    receipts_snapshot = copy.deepcopy(receipts)

    pair_eval_receipts(outcomes, receipts)

    assert outcomes == outcomes_snapshot
    assert receipts == receipts_snapshot


def test_dataclass_inputs_are_not_modified():
    browser_outcome = BrowserCheckOutcome("c1", "public repo", True, "firefox")
    graded_receipt = GradedReceipt("r1", "c1", True, DIGEST.upper())

    report = pair_eval_receipts([browser_outcome], [graded_receipt])

    assert browser_outcome == BrowserCheckOutcome("c1", "public repo", True, "firefox")
    assert graded_receipt.digest == DIGEST.upper()
    assert report["pairs"][0]["digest"] == DIGEST


# --- JSON rendering ----------------------------------------------------------


def test_render_returns_compact_sorted_json_that_round_trips():
    outcomes, receipts = sample()
    report = pair_eval_receipts(outcomes, receipts)

    text = render_eval_receipts_json(report)

    assert json.loads(text) == report
    assert text == json.dumps(
        report, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    assert "\n" not in text
    assert ", " not in text


def test_render_is_byte_stable_when_mapping_key_order_changes():
    first = {"b": 1, "a": {"y": 2, "x": 1}}
    second = {"a": {"x": 1, "y": 2}, "b": 1}

    assert render_eval_receipts_json(first) == render_eval_receipts_json(second)
    assert render_eval_receipts_json(first) == '{"a":{"x":1,"y":2},"b":1}'


def test_render_supports_tuples_and_non_ascii():
    assert render_eval_receipts_json({"pairs": (1, 2), "note": "caf\u00e9"}) == (
        '{"note":"caf\\u00e9","pairs":[1,2]}'
    )


def test_render_rejects_non_mapping_report():
    with pytest.raises(TypeError, match="report"):
        render_eval_receipts_json([("a", 1)])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_render_rejects_non_finite_numbers(bad):
    with pytest.raises(ValueError, match="non-finite"):
        render_eval_receipts_json({"value": bad})


def test_render_rejects_cycles():
    cycle = {}
    cycle["self"] = cycle

    with pytest.raises(ValueError, match="circular"):
        render_eval_receipts_json(cycle)


def test_render_rejects_unserializable_values():
    with pytest.raises(TypeError, match="not JSON serializable"):
        render_eval_receipts_json({"value": {1, 2}})


def test_render_rejects_non_string_object_keys():
    with pytest.raises(TypeError, match="object keys must be strings"):
        render_eval_receipts_json({"nested": {1: "x"}})


# --- language hygiene --------------------------------------------------------


def test_output_uses_only_the_documented_vocabulary():
    outcomes, receipts = sample()
    report = pair_eval_receipts(outcomes, receipts)

    scopes = {pair["repo_scope"] for pair in report["pairs"]}
    assert scopes == {"public repo", "private repo"}
    text = render_eval_receipts_json(report)
    assert "public repo" in text
    assert "private repo" in text


def test_free_form_metadata_is_not_copied_into_the_report():
    outcomes = [outcome("c1", note="internal scratch note")]
    receipts = [receipt("r1", "c1", True, DIGEST, comment="internal scratch comment")]

    with pytest.raises(ValueError, match="unexpected field"):
        pair_eval_receipts(outcomes, receipts)


def test_report_holds_only_expected_keys():
    outcomes, receipts = sample()
    report = pair_eval_receipts(outcomes, receipts)

    assert set(report) == REPORT_KEYS
    for pair in report["pairs"]:
        assert set(pair) == PAIR_KEYS


# --- outcome validation --------------------------------------------------------


@pytest.mark.parametrize("outcomes", ["c1", b"c1", {"check_id": "c1"}, 42, None])
def test_rejects_non_iterable_outcomes(outcomes):
    with pytest.raises(TypeError, match="outcomes: must be an iterable"):
        pair_eval_receipts(outcomes, [])


@pytest.mark.parametrize("receipts", ["r1", b"r1", {"receipt_id": "r1"}, 42, None])
def test_rejects_non_iterable_receipts(receipts):
    with pytest.raises(TypeError, match="receipts: must be an iterable"):
        pair_eval_receipts([], receipts)


def test_rejects_non_mapping_outcome():
    message = r"outcomes\[1\]: must be a mapping or BrowserCheckOutcome"
    with pytest.raises(TypeError, match=message):
        pair_eval_receipts([outcome("c1"), ["c2"]], [])


def test_rejects_non_mapping_receipt():
    with pytest.raises(TypeError, match=r"receipts\[0\]: must be a mapping or GradedReceipt"):
        pair_eval_receipts([outcome("c1")], [["r1"], receipt("r2", "c1")])


@pytest.mark.parametrize("missing", ["check_id", "repo_scope", "passed"])
def test_rejects_outcome_missing_required_field(missing):
    data = outcome("c1")
    del data[missing]

    with pytest.raises(ValueError, match=rf"outcomes\[0\]: missing {missing}"):
        pair_eval_receipts([data], [])


@pytest.mark.parametrize("missing", ["receipt_id", "check_id", "settled"])
def test_rejects_receipt_missing_required_field(missing):
    data = receipt("r1", "c1")
    del data[missing]

    with pytest.raises(ValueError, match=rf"receipts\[0\]: missing {missing}"):
        pair_eval_receipts([], [data])


def test_rejects_outcome_with_unexpected_field():
    with pytest.raises(ValueError, match=r"outcomes\[0\]: unexpected field 'model'"):
        pair_eval_receipts([outcome("c1", model="hidden")], [])


def test_rejects_receipt_with_unexpected_field():
    with pytest.raises(ValueError, match=r"receipts\[0\]: unexpected field 'provider'"):
        pair_eval_receipts([], [receipt("r1", "c1", provider="hidden")])


def test_rejects_outcome_giving_the_same_field_twice():
    data = outcome("c1")
    data["id"] = "dup"

    with pytest.raises(ValueError, match=r"outcomes\[0\]\.check_id: given more than once"):
        pair_eval_receipts([data], [])


def test_rejects_receipt_giving_the_same_field_twice():
    data = receipt("r1", "c1", True, DIGEST)
    data["sha256"] = DIGEST

    with pytest.raises(ValueError, match=r"receipts\[0\]\.digest: given more than once"):
        pair_eval_receipts([], [data])


@pytest.mark.parametrize("check_id", [None, 1, True, ["c1"]])
def test_rejects_non_string_check_id(check_id):
    with pytest.raises(TypeError, match=r"outcomes\[0\]\.check_id: must be a string"):
        pair_eval_receipts([outcome(check_id)], [])


@pytest.mark.parametrize("check_id", ["", "   "])
def test_rejects_blank_check_id(check_id):
    with pytest.raises(ValueError, match=r"outcomes\[0\]\.check_id: must be non-empty"):
        pair_eval_receipts([outcome(check_id)], [])


def test_rejects_duplicate_check_id():
    with pytest.raises(ValueError, match=r"outcomes\[1\]\.check_id: duplicate check_id 'c1'"):
        pair_eval_receipts([outcome("c1"), outcome("c1")], [])


@pytest.mark.parametrize(
    "repo_scope",
    ["public", "private", "PUBLIC REPO", "private  repo", "open-source", "both"],
)
def test_rejects_unknown_repo_scope(repo_scope):
    with pytest.raises(ValueError, match=r"outcomes\[0\]\.repo_scope"):
        pair_eval_receipts([outcome("c1", repo_scope)], [])


@pytest.mark.parametrize("repo_scope", [None, 1, True])
def test_rejects_non_string_repo_scope(repo_scope):
    with pytest.raises(TypeError, match=r"outcomes\[0\]\.repo_scope: must be a string"):
        pair_eval_receipts([outcome("c1", repo_scope)], [])


@pytest.mark.parametrize("passed", [None, 1, 0, "true", "yes"])
def test_rejects_non_bool_passed(passed):
    with pytest.raises(TypeError, match=r"outcomes\[0\]\.passed: must be a bool"):
        pair_eval_receipts([outcome("c1", "public repo", passed)], [])


@pytest.mark.parametrize("browser", [1, True, ["firefox"]])
def test_rejects_non_string_browser(browser):
    with pytest.raises(TypeError, match=r"outcomes\[0\]\.browser: must be a string"):
        pair_eval_receipts([outcome("c1", "public repo", True, browser)], [])


@pytest.mark.parametrize("browser", ["", "   "])
def test_rejects_blank_browser(browser):
    with pytest.raises(ValueError, match=r"outcomes\[0\]\.browser: must be non-empty"):
        pair_eval_receipts([outcome("c1", "public repo", True, browser)], [])


def test_rejects_invalid_outcome_dataclass():
    bad = BrowserCheckOutcome("c1", "private", True)

    with pytest.raises(ValueError, match=r"outcomes\[0\]\.repo_scope"):
        pair_eval_receipts([bad], [GradedReceipt("r1", "c1", True, DIGEST)])


def test_rejects_invalid_receipt_dataclass():
    bad = GradedReceipt("r1", "c1", "yes")

    with pytest.raises(TypeError, match=r"receipts\[0\]\.settled: must be a bool"):
        pair_eval_receipts([outcome("c1")], [bad])


# --- receipt validation --------------------------------------------------------


@pytest.mark.parametrize("receipt_id", [None, 1, True])
def test_rejects_non_string_receipt_id(receipt_id):
    with pytest.raises(TypeError, match=r"receipts\[0\]\.receipt_id: must be a string"):
        pair_eval_receipts([outcome("c1")], [receipt(receipt_id, "c1")])


@pytest.mark.parametrize("receipt_id", ["", "   "])
def test_rejects_blank_receipt_id(receipt_id):
    with pytest.raises(ValueError, match=r"receipts\[0\]\.receipt_id: must be non-empty"):
        pair_eval_receipts([outcome("c1")], [receipt(receipt_id, "c1")])


def test_rejects_duplicate_receipt_id():
    outcomes = [outcome("c1"), outcome("c2")]
    receipts = [receipt("r1", "c1"), receipt("r1", "c2")]

    with pytest.raises(ValueError, match=r"receipts\[1\]\.receipt_id: duplicate receipt_id 'r1'"):
        pair_eval_receipts(outcomes, receipts)


def test_rejects_duplicate_receipt_for_same_check():
    outcomes = [outcome("c1")]
    receipts = [receipt("r1", "c1"), receipt("r2", "c1")]

    with pytest.raises(
        ValueError, match=r"receipts\[1\]\.check_id: duplicate receipt for check_id 'c1'"
    ):
        pair_eval_receipts(outcomes, receipts)


def test_rejects_receipt_for_unknown_check():
    with pytest.raises(ValueError, match=r"receipts\[0\]\.check_id: unknown check_id 'ghost'"):
        pair_eval_receipts([outcome("c1")], [receipt("r1", "ghost")])


@pytest.mark.parametrize("settled", [None, 1, 0, "true"])
def test_rejects_non_bool_settled(settled):
    with pytest.raises(TypeError, match=r"receipts\[0\]\.settled: must be a bool"):
        pair_eval_receipts([outcome("c1", "private repo", False)], [receipt("r1", "c1", settled)])


@pytest.mark.parametrize("digest", [123, True, ["a" * 64]])
def test_rejects_non_string_digest(digest):
    with pytest.raises(TypeError, match=r"receipts\[0\]\.digest: must be a string or None"):
        pair_eval_receipts([outcome("c1")], [receipt("r1", "c1", True, digest)])


@pytest.mark.parametrize(
    "digest",
    [
        "",
        "abc",
        "g" * 64,
        DIGEST + "0",
        DIGEST[:-1],
        DIGEST[:32] + "-" + DIGEST[33:],
        " " + DIGEST[:63],
    ],
)
def test_rejects_malformed_digest(digest):
    message = r"receipts\[0\]\.digest: must be a 64-character hex digest"
    with pytest.raises(ValueError, match=message):
        pair_eval_receipts([outcome("c1")], [receipt("r1", "c1", True, digest)])


def test_rejects_check_outcome_without_a_receipt():
    outcomes = [outcome("c1"), outcome("c2")]
    receipts = [receipt("r1", "c1")]

    with pytest.raises(ValueError, match=r"outcomes\[1\]\.check_id: no receipt for check_id 'c2'"):
        pair_eval_receipts(outcomes, receipts)


def test_rejects_receipts_with_no_outcomes():
    with pytest.raises(ValueError, match=r"receipts\[0\]\.check_id: unknown check_id 'c1'"):
        pair_eval_receipts([], [receipt("r1", "c1")])


# --- netuid validation --------------------------------------------------------


@pytest.mark.parametrize("netuid", [True, 1.0, "114", None])
def test_rejects_non_integer_netuid(netuid):
    with pytest.raises(TypeError, match="netuid: must be an integer"):
        pair_eval_receipts([], [], netuid=netuid)


@pytest.mark.parametrize("netuid", [-1, 65536])
def test_rejects_out_of_range_netuid(netuid):
    with pytest.raises(ValueError, match="netuid: must be between 0 and 65535"):
        pair_eval_receipts([], [], netuid=netuid)


def test_reports_the_first_invalid_item_in_order():
    outcomes = [outcome("c1"), outcome("c2"), outcome("c3", "nope")]

    with pytest.raises(ValueError, match=r"outcomes\[2\]\.repo_scope"):
        pair_eval_receipts(outcomes, [])

    with pytest.raises(TypeError, match=r"outcomes\[0\]\.passed"):
        pair_eval_receipts(
            [outcome("c1", "public repo", "yes"), outcome("c2")],
            [receipt("r1", "c1", "not-a-bool")],
        )
