from __future__ import annotations

import dataclasses
import datetime
import json

import pytest

from subnet_contracts.delivery_branch_cleanup_planner import (
    ACTION_KEEP,
    ACTION_NEEDS_REVIEW,
    ACTION_PRUNE,
    CLEANUP_PLAN_SCHEMA_VERSION,
    CleanupPlan,
    DeliveryRecord,
    plan_delivery_branch_cleanup,
    render_cleanup_plan,
)

SHA_A = "a" * 40
SHA_B = "b" * 40


def _record(ref: str, status: str = "open", **overrides) -> DeliveryRecord:
    fields = {"ref": ref, "status": status}
    fields.update(overrides)
    return DeliveryRecord(**fields)


def _merged(ref: str, **overrides) -> DeliveryRecord:
    """A ``merged`` delivery whose head is contained in the base branch."""

    return _record(ref, "merged", head_sha=SHA_A, base_sha=SHA_A, **overrides)


def test_merged_delivery_is_eligible_for_prune():
    plan = plan_delivery_branch_cleanup(
        [_record("delivery/merged", "merged", head_sha=SHA_A, base_sha=SHA_A)]
    )

    assert plan.prune == ("delivery/merged",)
    assert plan.keep == ()
    assert plan.needs_review == ()
    assert plan.decisions[0]["action"] == ACTION_PRUNE
    assert plan.decisions[0]["reason"] == "merged_into_base"


def test_merged_delivery_without_head_sha_is_kept():
    plan = plan_delivery_branch_cleanup([_record("delivery/merged", "merged")])

    assert plan.prune == ()
    assert plan.keep == ("delivery/merged",)
    assert plan.decisions[0]["reason"] == "merge_not_contained"


def test_rejected_delivery_is_eligible_for_prune():
    plan = plan_delivery_branch_cleanup(
        [
            _record(
                "delivery/rejected",
                "rejected",
                graded_verdict="Rejected: missing client sign-off",
                reviewed_at="2026-01-15",
            )
        ]
    )

    assert plan.prune == ("delivery/rejected",)
    decision = plan.decisions[0]
    assert decision["action"] == ACTION_PRUNE
    assert decision["reason"] == "rejected_delivery"
    assert decision["graded_verdict"] == "Rejected: missing client sign-off"
    assert decision["reviewed_at"] == "2026-01-15"


def test_open_delivery_is_kept():
    plan = plan_delivery_branch_cleanup([_record("delivery/open", "open")])

    assert plan.keep == ("delivery/open",)
    assert plan.prune == ()
    assert plan.decisions[0]["reason"] == "delivery_open"


def test_status_defaults_to_open():
    record = DeliveryRecord(ref="delivery/default")

    assert record.status == "open"
    assert record.plan_action() == (ACTION_KEEP, "delivery_open")


def test_status_is_case_folded_and_trimmed():
    record = DeliveryRecord(ref="delivery/case", status="  MERGED  ")

    assert record.status == "merged"


@pytest.mark.parametrize(
    "overrides",
    [
        {"head_sha": SHA_A, "base_sha": SHA_A},
        {"head_sha": SHA_A},
    ],
)
def test_merged_delivery_is_contained_when_head_matches_or_base_unrecorded(overrides):
    record = _record("delivery/contained", "merged", **overrides)

    assert record.is_contained is True
    assert record.plan_action() == (ACTION_PRUNE, "merged_into_base")


@pytest.mark.parametrize(
    "overrides",
    [
        {"head_sha": SHA_A, "base_sha": SHA_B},
        {"head_sha": None, "base_sha": SHA_A},
        {"head_sha": None, "base_sha": None},
    ],
)
def test_merged_delivery_not_contained_is_kept(overrides):
    record = _record("delivery/not-contained", "merged", **overrides)

    assert record.is_contained is False
    assert record.plan_action() == (ACTION_KEEP, "merge_not_contained")


def test_merged_delivery_without_head_sha_is_not_contained():
    # Containment needs a recorded head to compare against the base branch.
    assert _record("delivery/headless", "merged").is_contained is False
    assert (
        _record("delivery/headless-base", "merged", base_sha=SHA_A).is_contained is False
    )


def test_is_contained_is_false_for_non_merged_status():
    assert _record("delivery/open", "open").is_contained is False
    assert _record("delivery/rejected", "rejected").is_contained is False


def test_protected_branch_is_kept_for_any_status():
    records = [
        _record("delivery/protected-merged", "merged", protected=True),
        _record("delivery/protected-rejected", "rejected", protected=True),
        _record("delivery/protected-open", "open", protected=True),
    ]
    plan = plan_delivery_branch_cleanup(records)

    assert plan.prune == ()
    assert plan.keep == (
        "delivery/protected-merged",
        "delivery/protected-open",
        "delivery/protected-rejected",
    )
    assert [d["reason"] for d in plan.decisions] == [
        "branch_protected",
        "delivery_open",
        "branch_protected",
    ]


def test_open_delivery_takes_precedence_over_protected_reason():
    record = _record("delivery/open-protected", "open", protected=True)

    assert record.plan_action() == (ACTION_KEEP, "delivery_open")


def test_rejected_delivery_with_unchanged_tip_is_pruned():
    record = _record(
        "delivery/rejected-same-tip",
        "rejected",
        head_sha=SHA_A,
        tip_sha=SHA_A,
    )

    assert record.plan_action() == (ACTION_PRUNE, "rejected_delivery")


def test_rejected_delivery_with_changed_tip_needs_review():
    record = _record(
        "delivery/rejected-moved",
        "rejected",
        head_sha=SHA_A,
        tip_sha=SHA_B,
    )

    assert record.plan_action() == (ACTION_NEEDS_REVIEW, "rejected_tip_changed")


@pytest.mark.parametrize(
    "overrides",
    [
        {"head_sha": SHA_A},
        {"tip_sha": SHA_B},
        {"head_sha": None, "tip_sha": SHA_B},
    ],
)
def test_rejected_delivery_without_a_comparable_pair_is_pruned(overrides):
    record = _record("delivery/rejected-partial", "rejected", **overrides)

    assert record.plan_action() == (ACTION_PRUNE, "rejected_delivery")


def test_protected_branch_outranks_tip_change():
    record = _record(
        "delivery/protected-moved",
        "rejected",
        head_sha=SHA_A,
        tip_sha=SHA_B,
        protected=True,
    )

    assert record.plan_action() == (ACTION_KEEP, "branch_protected")


def test_merged_delivery_ignores_tip_sha():
    record = _record(
        "delivery/merged-moved",
        "merged",
        head_sha=SHA_A,
        base_sha=SHA_A,
        tip_sha=SHA_B,
    )

    assert record.plan_action() == (ACTION_PRUNE, "merged_into_base")


def test_plan_actions_are_partitioned_and_ordered_by_ref():
    records = [
        _record("delivery/zeta", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/alpha", "open"),
        _record("delivery/beta", "rejected"),
        _record("delivery/gamma", "merged", head_sha=SHA_A, base_sha=SHA_B),
        _record("delivery/delta", "rejected", head_sha=SHA_A, tip_sha=SHA_B),
        _record("delivery/epsilon", "rejected", protected=True),
    ]
    plan = plan_delivery_branch_cleanup(records)

    assert plan.prune == ("delivery/beta", "delivery/zeta")
    assert plan.keep == ("delivery/alpha", "delivery/epsilon", "delivery/gamma")
    assert plan.needs_review == ("delivery/delta",)
    assert [d["ref"] for d in plan.decisions] == [
        "delivery/alpha",
        "delivery/beta",
        "delivery/delta",
        "delivery/epsilon",
        "delivery/gamma",
        "delivery/zeta",
    ]
    assert plan.counts == {
        ACTION_PRUNE: 2,
        ACTION_KEEP: 3,
        ACTION_NEEDS_REVIEW: 1,
    }
    assert sum(plan.counts.values()) == len(plan.decisions)


def test_every_ref_appears_in_exactly_one_action_bucket():
    records = [
        _record("delivery/a", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/b", "rejected"),
        _record("delivery/c", "open"),
    ]
    plan = plan_delivery_branch_cleanup(records)
    buckets = (
        set(plan.prune),
        set(plan.keep),
        set(plan.needs_review),
    )

    assert sum(len(bucket) for bucket in buckets) == len(records)
    assert set().union(*buckets) == {r.ref for r in records}
    assert not (buckets[0] & buckets[1])
    assert not (buckets[0] & buckets[2])
    assert not (buckets[1] & buckets[2])


def test_empty_input_yields_empty_plan():
    plan = plan_delivery_branch_cleanup([])

    assert plan.decisions == ()
    assert plan.prune == ()
    assert plan.keep == ()
    assert plan.needs_review == ()
    assert plan.counts == {
        ACTION_PRUNE: 0,
        ACTION_KEEP: 0,
        ACTION_NEEDS_REVIEW: 0,
    }
    assert plan.to_dict() == {
        "schema_version": CLEANUP_PLAN_SCHEMA_VERSION,
        "informational_only": True,
        "ref_count": 0,
        "counts": {ACTION_PRUNE: 0, ACTION_KEEP: 0, ACTION_NEEDS_REVIEW: 0},
        "prune": [],
        "keep": [],
        "needs_review": [],
        "decisions": [],
    }


def test_plan_accepts_any_iterable_and_is_deterministic():
    records = [
        _record("delivery/b", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/a", "rejected"),
        _record("delivery/c", "open"),
    ]
    first = plan_delivery_branch_cleanup(records)
    second = plan_delivery_branch_cleanup(iter(records))
    third = plan_delivery_branch_cleanup(tuple(records))

    assert first == second == third
    assert render_cleanup_plan(first) == render_cleanup_plan(second)


def test_records_are_not_mutated():
    records = [
        _record("delivery/alpha", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/beta", "open"),
    ]
    snapshot = [dataclasses.replace(record) for record in records]

    plan_delivery_branch_cleanup(records)

    assert records == snapshot


def test_plan_object_is_frozen_and_tuples_are_immutable():
    plan = plan_delivery_branch_cleanup([_merged("delivery/a")])

    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.prune = ()  # type: ignore[misc]
    assert isinstance(plan.prune, tuple)
    assert isinstance(plan.decisions, tuple)


def test_to_dict_returns_fresh_copies():
    plan = plan_delivery_branch_cleanup([_merged("delivery/a")])
    first = plan.to_dict()
    first["prune"].append("delivery/tampered")
    first["decisions"][0]["action"] = "tampered"
    first["counts"][ACTION_PRUNE] = 99

    second = plan.to_dict()

    assert second["prune"] == ["delivery/a"]
    assert second["decisions"][0]["action"] == ACTION_PRUNE
    assert second["counts"][ACTION_PRUNE] == 1


def test_render_round_trips_through_json():
    records = [
        _record(
            "delivery/alpha",
            "merged",
            head_sha=SHA_A,
            base_sha=SHA_A,
            graded_verdict="Merged into the public repo",
            reviewed_at=datetime.date(2026, 2, 1),
        ),
        _record("delivery/beta", "rejected", graded_verdict="Graded rejected: stale diff"),
        _record("delivery/gamma", "open"),
    ]
    plan = plan_delivery_branch_cleanup(records)
    text = render_cleanup_plan(plan)

    assert isinstance(text, str)
    assert text.endswith("\n")
    assert "\n" not in text[:-1]
    decoded = json.loads(text)
    assert decoded == plan.to_dict()
    assert json.dumps(decoded, sort_keys=True, ensure_ascii=False) + "\n" == text


def test_render_is_byte_identical_across_runs():
    records = [
        _record("delivery/b", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/a", "rejected", head_sha=SHA_A, tip_sha=SHA_B),
    ]

    assert render_cleanup_plan(plan_delivery_branch_cleanup(records)) == render_cleanup_plan(
        plan_delivery_branch_cleanup(records)
    )


def test_render_uses_sorted_keys_and_utf8_text():
    plan = plan_delivery_branch_cleanup(
        [_merged("delivery/café", graded_verdict="café — ok")]
    )
    text = render_cleanup_plan(plan)
    decoded = json.loads(text)

    assert decoded["decisions"][0]["ref"] == "delivery/café"
    assert decoded["decisions"][0]["graded_verdict"] == "café — ok"
    assert "café" in text
    top_keys = list(json.loads(text).keys())
    assert top_keys == sorted(top_keys)


def test_render_requires_a_cleanup_plan():
    with pytest.raises(TypeError, match="plan must be a CleanupPlan"):
        render_cleanup_plan({"prune": []})  # type: ignore[arg-type]


def test_record_accepts_mapping_with_aliases():
    plan = plan_delivery_branch_cleanup(
        [
            {
                "branch": "delivery/from-branch",
                "status": "merged",
                "head_sha": SHA_A,
                "base_sha": SHA_A,
            },
            {"name": "delivery/from-name", "status": "rejected"},
            {"ref": "delivery/from-ref", "status": "open"},
        ]
    )

    assert plan.prune == ("delivery/from-branch", "delivery/from-name")
    assert plan.keep == ("delivery/from-ref",)


def test_mapping_defaults_status_to_open():
    plan = plan_delivery_branch_cleanup([{"ref": "delivery/default"}])

    assert plan.keep == ("delivery/default",)


def test_record_normalizes_refs_heads_prefix_and_trims_edges():
    record = DeliveryRecord(ref="  refs/heads/delivery/alpha  ", status="merged")

    assert record.ref == "delivery/alpha"


def test_refs_heads_prefix_and_bare_name_are_the_same_ref():
    with pytest.raises(ValueError, match="duplicate delivery ref"):
        plan_delivery_branch_cleanup(
            [
                DeliveryRecord(ref="delivery/alpha"),
                DeliveryRecord(ref="refs/heads/delivery/alpha"),
            ]
        )


def test_record_ref_keeps_delivery_prefix_required():
    with pytest.raises(ValueError, match="delivery/"):
        DeliveryRecord(ref="feature/alpha")


@pytest.mark.parametrize(
    "bad_ref",
    [
        "delivery/",
        "delivery//alpha",
        "delivery/alpha/",
        "delivery/alpha.lock",
        "delivery/alpha.",
        "delivery/alpha..beta",
        "delivery/.hidden",
        "delivery/alpha~1",
        "delivery/alpha^1",
        "delivery/alpha:1",
        "delivery/alpha?1",
        "delivery/alpha*",
        "delivery/[alpha]",
        "delivery/alpha\\beta",
        "delivery/alpha@{0}",
    ],
)
def test_invalid_refs_raise_value_error(bad_ref):
    with pytest.raises(ValueError):
        DeliveryRecord(ref=bad_ref)


@pytest.mark.parametrize("bad_ref", [None, 5, ["delivery/a"]])
def test_non_string_ref_raises_type_error(bad_ref):
    with pytest.raises(TypeError, match="must be a string"):
        DeliveryRecord(ref=bad_ref)


@pytest.mark.parametrize(
    "bad_ref",
    ["", "   ", "delivery/a\x00b", "delivery/a\x7fb", "delivery/a\nb", "delivery/ a"],
)
def test_blank_or_control_ref_raises_value_error(bad_ref):
    with pytest.raises(ValueError):
        DeliveryRecord(ref=bad_ref)


def test_overlong_ref_raises_value_error():
    with pytest.raises(ValueError, match="at most"):
        DeliveryRecord(ref="delivery/" + "a" * 250)


@pytest.mark.parametrize("bad_status", ["closed", "approved", "", "merged "])
def test_invalid_status_raises_value_error(bad_status):
    if bad_status == "merged ":
        assert DeliveryRecord(ref="delivery/a", status=bad_status).status == "merged"
        return
    with pytest.raises(ValueError, match="status must be one of"):
        DeliveryRecord(ref="delivery/a", status=bad_status)


@pytest.mark.parametrize("bad_status", [None, 1, ["merged"]])
def test_non_string_status_raises_type_error(bad_status):
    with pytest.raises(TypeError, match="status must be a string"):
        DeliveryRecord(ref="delivery/a", status=bad_status)


@pytest.mark.parametrize("bad_sha", ["", "abc", "g" * 8, "a" * 65, "not-a-sha"])
def test_invalid_sha_raises_value_error(bad_sha):
    with pytest.raises(ValueError, match="hexadecimal"):
        DeliveryRecord(ref="delivery/a", head_sha=bad_sha)


@pytest.mark.parametrize("bad_sha", [123, True, ["a" * 8]])
def test_non_string_sha_raises_type_error(bad_sha):
    with pytest.raises(TypeError, match="hexadecimal string"):
        DeliveryRecord(ref="delivery/a", base_sha=bad_sha)


def test_sha_is_lowercased_and_trimmed():
    record = DeliveryRecord(
        ref="delivery/a", status="rejected", head_sha="  ABCDEF12  ", tip_sha="abcdef12"
    )

    assert record.head_sha == "abcdef12"
    assert record.tip_sha == "abcdef12"
    assert record.plan_action() == (ACTION_PRUNE, "rejected_delivery")


@pytest.mark.parametrize("bad_flag", [1, "true", None, ["x"]])
def test_non_bool_protected_raises_type_error(bad_flag):
    with pytest.raises(TypeError, match="must be a boolean"):
        DeliveryRecord(ref="delivery/a", protected=bad_flag)


@pytest.mark.parametrize("bad_text", [5, ["rejected"], True])
def test_non_string_verdict_raises_type_error(bad_text):
    with pytest.raises(TypeError, match="must be a string"):
        DeliveryRecord(ref="delivery/a", graded_verdict=bad_text)


@pytest.mark.parametrize("bad_text", ["", "   ", "bad\x00text"])
def test_blank_or_control_verdict_raises_value_error(bad_text):
    with pytest.raises(ValueError):
        DeliveryRecord(ref="delivery/a", graded_verdict=bad_text)


def test_verdict_whitespace_is_collapsed():
    record = DeliveryRecord(
        ref="delivery/a", graded_verdict="  Graded  rejected \t this  delivery "
    )

    assert record.graded_verdict == "Graded rejected this delivery"


def test_reviewed_at_accepts_date_and_iso_string():
    from_date = DeliveryRecord(ref="delivery/a", reviewed_at=datetime.date(2026, 3, 4))
    from_text = DeliveryRecord(ref="delivery/a", reviewed_at="2026-03-04")

    assert from_date.reviewed_at.isoformat() == "2026-03-04"
    assert from_text.reviewed_at == datetime.date(2026, 3, 4)


@pytest.mark.parametrize("bad_date", ["2026-13-01", "2026-02-30", "04/03/2026", ""])
def test_invalid_reviewed_at_string_raises_value_error(bad_date):
    with pytest.raises(ValueError, match="ISO date"):
        DeliveryRecord(ref="delivery/a", reviewed_at=bad_date)


@pytest.mark.parametrize("bad_date", [123, ["2026-01-01"], datetime.datetime(2026, 1, 1)])
def test_invalid_reviewed_at_type_raises_type_error(bad_date):
    with pytest.raises(TypeError):
        DeliveryRecord(ref="delivery/a", reviewed_at=bad_date)


@pytest.mark.parametrize("bad", [None, 5, {"ref": "delivery/a"}, "delivery/a", b"x"])
def test_non_iterable_input_raises_type_error(bad):
    with pytest.raises(TypeError, match="must be an iterable"):
        plan_delivery_branch_cleanup(bad)


def test_non_record_item_raises_type_error():
    with pytest.raises(TypeError, match=r"records\[0\]"):
        plan_delivery_branch_cleanup(["delivery/a"])


def test_mapping_with_non_string_key_raises_type_error():
    with pytest.raises(TypeError, match="keys must be strings"):
        plan_delivery_branch_cleanup([{1: "x", "ref": "delivery/a"}])


def test_mapping_with_unknown_field_raises_value_error():
    with pytest.raises(ValueError, match="unknown field"):
        plan_delivery_branch_cleanup([{"ref": "delivery/a", "colour": "blue"}])


def test_mapping_without_ref_raises_value_error():
    with pytest.raises(ValueError, match="must include a ref field"):
        plan_delivery_branch_cleanup([{"status": "merged"}])


def test_mapping_with_conflicting_ref_aliases_raises_value_error():
    with pytest.raises(ValueError, match="more than one of"):
        plan_delivery_branch_cleanup(
            [{"ref": "delivery/a", "branch": "delivery/b"}]
        )


def test_duplicate_refs_raise_value_error():
    with pytest.raises(ValueError, match="duplicate delivery ref"):
        plan_delivery_branch_cleanup(
            [
                _record("delivery/same", "merged", head_sha=SHA_A, base_sha=SHA_A),
                _record("delivery/same", "open"),
            ]
        )


def test_duplicate_across_normalizations_raise_value_error():
    with pytest.raises(ValueError, match="duplicate delivery ref"):
        plan_delivery_branch_cleanup(
            [
                _record("delivery/same", "merged", head_sha=SHA_A, base_sha=SHA_A),
                {"branch": "refs/heads/delivery/same", "status": "merged"},
            ]
        )


def test_duplicate_refs_in_mapping_input_raise_value_error():
    with pytest.raises(ValueError, match="duplicate delivery ref"):
        plan_delivery_branch_cleanup(
            [
                {"ref": "delivery/same"},
                {"name": "delivery/same"},
            ]
        )


def test_single_record_decision_has_all_documented_keys():
    plan = plan_delivery_branch_cleanup([_merged("delivery/a")])

    assert set(plan.decisions[0]) == {
        "ref",
        "status",
        "action",
        "reason",
        "head_sha",
        "base_sha",
        "graded_verdict",
        "reviewed_at",
        "protected",
        "tip_sha",
    }


def test_plan_counts_match_decision_actions():
    records = [
        _record("delivery/a", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/b", "rejected", head_sha=SHA_A, tip_sha=SHA_B),
        _record("delivery/c", "open"),
        _record("delivery/d", "merged", head_sha=SHA_A, base_sha=SHA_B),
    ]
    plan = plan_delivery_branch_cleanup(records)
    actions = [d["action"] for d in plan.decisions]

    assert plan.counts[ACTION_PRUNE] == actions.count(ACTION_PRUNE)
    assert plan.counts[ACTION_KEEP] == actions.count(ACTION_KEEP)
    assert plan.counts[ACTION_NEEDS_REVIEW] == actions.count(ACTION_NEEDS_REVIEW)
    assert len(plan.prune) == actions.count(ACTION_PRUNE)
    assert len(plan.keep) == actions.count(ACTION_KEEP)
    assert len(plan.needs_review) == actions.count(ACTION_NEEDS_REVIEW)


def test_plan_ref_count_and_schema_version():
    plan = plan_delivery_branch_cleanup([_merged("delivery/a")])
    payload = plan.to_dict()

    assert payload["schema_version"] == CLEANUP_PLAN_SCHEMA_VERSION == 1
    assert payload["ref_count"] == 1
    assert payload["informational_only"] is True


def test_plan_type_error_message_for_mapping_input():
    with pytest.raises(TypeError, match="must be an iterable"):
        plan_delivery_branch_cleanup({"ref": "delivery/a"})


def test_cleanup_plan_hashable_and_equality():
    first = plan_delivery_branch_cleanup([_merged("delivery/a")])
    second = plan_delivery_branch_cleanup([_merged("delivery/a")])

    assert first == second
    assert isinstance(first, CleanupPlan)
    assert first.decisions == second.decisions
    assert first.prune == second.prune


def test_every_action_reason_pair_is_covered():
    records = [
        _record("delivery/open", "open"),
        _record("delivery/protected", "rejected", protected=True),
        _record("delivery/merged", "merged", head_sha=SHA_A, base_sha=SHA_A),
        _record("delivery/unmerged", "merged", head_sha=SHA_A, base_sha=SHA_B),
        _record("delivery/rejected", "rejected"),
        _record("delivery/moved", "rejected", head_sha=SHA_A, tip_sha=SHA_B),
    ]
    plan = plan_delivery_branch_cleanup(records)
    reasons = {d["ref"]: (d["action"], d["reason"]) for d in plan.decisions}

    assert reasons == {
        "delivery/open": ("keep", "delivery_open"),
        "delivery/protected": ("keep", "branch_protected"),
        "delivery/merged": ("prune", "merged_into_base"),
        "delivery/unmerged": ("keep", "merge_not_contained"),
        "delivery/rejected": ("prune", "rejected_delivery"),
        "delivery/moved": ("needs_review", "rejected_tip_changed"),
    }


def test_decision_returns_a_fresh_dictionary():
    record = _merged("delivery/a")

    first = record.decision()
    first["action"] = "tampered"
    second = record.decision()

    assert second["action"] == ACTION_PRUNE
    assert second["reason"] == "merged_into_base"
    assert second["reviewed_at"] is None
    assert second["protected"] is False


def test_delivery_record_is_frozen():
    record = _merged("delivery/a")

    with pytest.raises(dataclasses.FrozenInstanceError):
        record.status = "open"  # type: ignore[misc]


def test_reviewed_at_is_rendered_as_iso_string():
    record = _record("delivery/a", "rejected", reviewed_at=datetime.date(2026, 5, 6))

    assert record.decision()["reviewed_at"] == "2026-05-06"
    assert json.loads(render_cleanup_plan(plan_delivery_branch_cleanup([record])))["decisions"][
        0
    ]["reviewed_at"] == "2026-05-06"


def test_render_plan_is_compact_single_line_json():
    plan = plan_delivery_branch_cleanup(
        [_merged("delivery/a"), _record("delivery/b", "open")]
    )
    text = render_cleanup_plan(plan)

    assert text == json.dumps(plan.to_dict(), sort_keys=True, ensure_ascii=False) + "\n"
    assert "  " not in text
