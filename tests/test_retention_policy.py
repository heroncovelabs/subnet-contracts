"""Deterministic tests for the snapshot retention planning contract."""

import copy
import itertools
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from subnet_contracts.retention_policy import plan_snapshot_retention

NOW = datetime(2026, 5, 20, 12, 0, 0, tzinfo=timezone.utc)
OLD = "2020-01-01T00:00:00Z"
FUTURE = "2026-05-21T00:00:00Z"
EMPTY = {"keep": [], "prune": [], "reasons": {}}


def plan(snapshots, *, now_utc=NOW, **overrides):
    return plan_snapshot_retention(snapshots, now_utc=now_utc, **overrides)


def snap(snapshot_id, timestamp, **extra):
    record = {"id": snapshot_id, "timestamp_utc": timestamp}
    record.update(extra)
    return record


# --- empty and basic selection ------------------------------------------


def test_empty_input():
    assert plan([]) == EMPTY


def test_single_recent_snapshot_gets_all_default_tier_reasons():
    result = plan([snap("solo", "2026-05-20T08:00:00Z")], pinned_ids=None)
    assert result == {
        "keep": ["solo"],
        "prune": [],
        "reasons": {"solo": ["daily", "weekly", "monthly"]},
    }


def test_old_snapshot_outside_all_default_windows_is_pruned():
    result = plan([snap("old", OLD)])
    assert result == {
        "keep": [],
        "prune": ["old"],
        "reasons": {"old": ["outside_retention"]},
    }


# --- calendar window boundaries -----------------------------------------


def test_daily_window_boundaries():
    snapshots = [
        snap("today", "2026-05-20T00:00:00Z"),
        snap("yesterday", "2026-05-19T23:59:59Z"),
        snap("two-days-ago", "2026-05-18T12:00:00Z"),
        snap("three-days-ago", "2026-05-17T23:59:59Z"),
    ]

    result = plan(snapshots, keep_daily=3, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["today", "two-days-ago", "yesterday"]
    assert result["prune"] == ["three-days-ago"]
    assert result["reasons"] == {
        "today": ["daily"],
        "two-days-ago": ["daily"],
        "yesterday": ["daily"],
        "three-days-ago": ["outside_retention"],
    }


def test_weekly_window_boundaries():
    snapshots = [
        snap("current-week", "2026-05-18T00:00:00Z"),
        snap("previous-week", "2026-05-17T23:59:59Z"),
    ]

    result = plan(snapshots, keep_daily=0, keep_weekly=1, keep_monthly=0)
    assert result["keep"] == ["current-week"]
    assert result["prune"] == ["previous-week"]
    assert result["reasons"]["current-week"] == ["weekly"]
    assert result["reasons"]["previous-week"] == ["outside_retention"]

    widened = plan(snapshots, keep_daily=0, keep_weekly=2, keep_monthly=0)
    assert widened["keep"] == ["current-week", "previous-week"]
    assert widened["reasons"]["previous-week"] == ["weekly"]


def test_weekly_window_spans_iso_year_boundary():
    now_utc = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    snapshots = [
        snap("current-week", "2026-01-01T08:00:00Z"),
        snap("previous-week", "2025-12-28T23:59:59Z"),
        snap("two-weeks-back", "2025-12-21T23:59:59Z"),
    ]

    result = plan(
        snapshots, now_utc=now_utc, keep_daily=0, keep_weekly=2, keep_monthly=0
    )

    assert result["keep"] == ["current-week", "previous-week"]
    assert result["prune"] == ["two-weeks-back"]
    assert result["reasons"]["previous-week"] == ["weekly"]


def test_monthly_window_boundaries():
    snapshots = [
        snap("month-start", "2026-05-01T00:00:00Z"),
        snap("previous-month-end", "2026-04-30T23:59:59Z"),
    ]

    result = plan(snapshots, keep_daily=0, keep_weekly=0, keep_monthly=1)
    assert result["keep"] == ["month-start"]
    assert result["prune"] == ["previous-month-end"]
    assert result["reasons"]["month-start"] == ["monthly"]
    assert result["reasons"]["previous-month-end"] == ["outside_retention"]

    widened = plan(snapshots, keep_daily=0, keep_weekly=0, keep_monthly=2)
    assert widened["keep"] == ["month-start", "previous-month-end"]
    assert widened["reasons"]["previous-month-end"] == ["monthly"]


def test_monthly_window_spans_year_boundary():
    now_utc = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    snapshots = [
        snap("january", "2026-01-01T08:00:00Z"),
        snap("december", "2025-12-31T23:59:59Z"),
        snap("november", "2025-11-30T23:59:59Z"),
    ]

    result = plan(
        snapshots, now_utc=now_utc, keep_daily=0, keep_weekly=0, keep_monthly=2
    )

    assert result["keep"] == ["december", "january"]
    assert result["prune"] == ["november"]
    assert result["reasons"]["december"] == ["monthly"]


# --- representatives and tier union -------------------------------------


def test_latest_snapshot_in_bucket_wins():
    snapshots = [
        snap("early", "2026-05-20T08:00:00Z"),
        snap("middle", "2026-05-20T09:00:00Z"),
        snap("late", "2026-05-20T10:00:00Z"),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result == {
        "keep": ["late"],
        "prune": ["early", "middle"],
        "reasons": {
            "late": ["daily"],
            "early": ["outside_retention"],
            "middle": ["outside_retention"],
        },
    }


def test_bucket_ties_use_smallest_id_and_output_is_sorted():
    snapshots = [
        snap("delta", "2026-05-20T09:00:00Z"),
        snap("charlie", "2026-05-20T09:00:00Z"),
        snap("bravo", "2026-05-20T09:00:00Z"),
        snap("alpha", "2026-05-20T09:00:00Z"),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["alpha"]
    assert result["prune"] == ["bravo", "charlie", "delta"]
    assert result["reasons"]["alpha"] == ["daily"]
    for snapshot_id in ("bravo", "charlie", "delta"):
        assert result["reasons"][snapshot_id] == ["outside_retention"]
    assert result["keep"] == sorted(result["keep"])
    assert result["prune"] == sorted(result["prune"])


def test_each_bucket_selects_its_own_representative():
    snapshots = [
        snap("mon-early", "2026-05-19T08:00:00Z"),
        snap("mon-late", "2026-05-19T10:00:00Z"),
        snap("tue-early", "2026-05-20T08:00:00Z"),
        snap("tue-late", "2026-05-20T10:00:00Z"),
    ]

    result = plan(snapshots, keep_daily=2, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["mon-late", "tue-late"]
    assert result["prune"] == ["mon-early", "tue-early"]
    assert result["reasons"]["mon-late"] == ["daily"]
    assert result["reasons"]["tue-late"] == ["daily"]


def test_union_of_daily_weekly_and_monthly_tiers():
    snapshots = [
        snap("today", "2026-05-20T08:00:00Z"),
        snap("last-week", "2026-05-15T08:00:00Z"),
        snap("april", "2026-04-15T08:00:00Z"),
        snap("old", "2026-03-01T08:00:00Z"),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=2, keep_monthly=2)

    assert result["keep"] == ["april", "last-week", "today"]
    assert result["prune"] == ["old"]
    assert result["reasons"] == {
        "today": ["daily", "weekly", "monthly"],
        "last-week": ["weekly"],
        "april": ["monthly"],
        "old": ["outside_retention"],
    }


# --- future and invalid timestamps --------------------------------------


def test_future_snapshot_is_kept_without_tier_reasons():
    result = plan([snap("future", FUTURE)])
    assert result == {
        "keep": ["future"],
        "prune": [],
        "reasons": {"future": ["future"]},
    }


def test_future_snapshot_does_not_displace_and_now_is_eligible():
    snapshots = [
        snap("now", "2026-05-20T12:00:00Z"),
        snap("future", "2026-05-20T12:00:01Z"),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["future", "now"]
    assert result["prune"] == []
    assert result["reasons"] == {
        "now": ["daily"],
        "future": ["future"],
    }


def test_invalid_timestamps_are_kept():
    snapshots = [
        {"id": "missing"},
        {"id": "empty", "timestamp_utc": "   "},
        snap("bad", "not-a-timestamp"),
        snap("ok", "2026-05-20T08:00:00Z"),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["bad", "empty", "missing", "ok"]
    assert result["prune"] == []
    assert result["reasons"] == {
        "bad": ["invalid_timestamp"],
        "empty": ["invalid_timestamp"],
        "missing": ["invalid_timestamp"],
        "ok": ["daily"],
    }


# --- protection ----------------------------------------------------------


def test_pinned_ids_protect_from_pruning():
    snapshots = [snap("old", OLD), snap("recent", NOW)]

    result = plan(
        snapshots,
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
        pinned_ids=["old"],
    )

    assert result == {
        "keep": ["old", "recent"],
        "prune": [],
        "reasons": {"old": ["pinned"], "recent": ["daily"]},
    }


@pytest.mark.parametrize(
    "pinned_ids",
    [
        "old",
        {"old": True},
        ("old",),
        {"old"},
    ],
    ids=["bare-string", "mapping", "tuple", "set"],
)
def test_pinned_ids_container_forms(pinned_ids):
    snapshots = [snap("old", OLD), snap("recent", NOW)]

    result = plan(
        snapshots,
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
        pinned_ids=pinned_ids,
    )

    assert result["keep"] == ["old", "recent"]
    assert result["reasons"]["old"] == ["pinned"]


@pytest.mark.parametrize("flag", ["pinned", "is_pinned", "protected"])
@pytest.mark.parametrize(
    ("value", "expected_reason"),
    [
        (True, "pinned"),
        (1, "pinned"),
        (False, "outside_retention"),
        (None, "outside_retention"),
    ],
)
def test_pinned_flags(flag, value, expected_reason):
    result = plan(
        [snap("old", OLD, **{flag: value})],
        keep_daily=0,
        keep_weekly=0,
        keep_monthly=0,
    )

    if expected_reason == "pinned":
        assert result["keep"] == ["old"]
        assert result["prune"] == []
    else:
        assert result["keep"] == []
        assert result["prune"] == ["old"]
    assert result["reasons"]["old"] == [expected_reason]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("references", ["old"]),
        ("referenced_ids", ["old"]),
        ("parent_id", "old"),
        ("parents", ["old"]),
        ("base_id", "old"),
        ("depends_on", ["old"]),
    ],
)
def test_reference_aliases_protect_referenced_ids(field, value):
    snapshots = [
        snap("current", NOW, **{field: value}),
        snap("old", OLD),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["current", "old"]
    assert result["prune"] == []
    assert result["reasons"]["current"] == ["daily"]
    assert result["reasons"]["old"] == ["referenced"]


def test_transitive_references_are_protected():
    snapshots = [
        snap("a", NOW, references=["b"]),
        snap("b", OLD, parent_id="c"),
        snap("c", OLD),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["a", "b", "c"]
    assert result["prune"] == []
    assert result["reasons"] == {
        "a": ["daily"],
        "b": ["referenced"],
        "c": ["referenced"],
    }


def test_references_from_invalid_snapshots_still_protect():
    snapshots = [
        {"id": "bad", "timestamp_utc": "nope", "references": ["old"]},
        snap("old", OLD),
    ]

    result = plan(snapshots, keep_daily=0, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["bad", "old"]
    assert result["prune"] == []
    assert result["reasons"] == {
        "bad": ["invalid_timestamp"],
        "old": ["referenced"],
    }


def test_protection_ids_not_in_input_do_not_create_entries():
    result = plan(
        [snap("a", NOW, references=["ghost-reference"])],
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
        pinned_ids=["ghost-pinned"],
    )

    assert result == {
        "keep": ["a"],
        "prune": [],
        "reasons": {"a": ["daily"]},
    }


def test_reason_order_for_combined_protections():
    snapshots = [
        snap("current", NOW, references=["old"]),
        snap("old", OLD, pinned=True),
        snap("future", FUTURE, is_pinned=True),
        {"id": "bad", "timestamp_utc": "bad", "protected": True},
    ]

    result = plan(
        snapshots,
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
        pinned_ids=["old"],
    )

    assert result["keep"] == ["bad", "current", "future", "old"]
    assert result["prune"] == []
    assert result["reasons"]["old"] == ["pinned", "referenced"]
    assert result["reasons"]["future"] == ["pinned", "future"]
    assert result["reasons"]["bad"] == ["pinned", "invalid_timestamp"]


# --- duplicate ids -------------------------------------------------------


def test_duplicate_ids_merge_to_latest_timestamp():
    snapshots = [
        {"snapshot_id": "dup", "created_at": "2026-05-19T08:00:00Z"},
        {"name": "dup", "ts": "2026-05-20T08:00:00Z"},
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result == {
        "keep": ["dup"],
        "prune": [],
        "reasons": {"dup": ["daily"]},
    }


def test_duplicate_ids_merge_references_and_pinned_flags():
    snapshots = [
        snap("dup", "2026-05-20T08:00:00Z", references=["x"]),
        snap("dup", "2026-05-19T08:00:00Z", references=["y"], protected=True),
        snap("x", OLD),
        snap("y", OLD),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["dup", "x", "y"]
    assert result["prune"] == []
    assert result["reasons"] == {
        "dup": ["pinned", "daily"],
        "x": ["referenced"],
        "y": ["referenced"],
    }


# --- input forms and aliases --------------------------------------------


@pytest.mark.parametrize("key", ["id", "snapshot_id", "name"])
def test_id_aliases(key):
    result = plan(
        [{key: "alias", "timestamp_utc": NOW}],
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
    )

    assert result["keep"] == ["alias"]
    assert result["reasons"] == {"alias": ["daily"]}


@pytest.mark.parametrize("key", ["timestamp_utc", "created_at", "timestamp", "ts"])
def test_timestamp_aliases(key):
    result = plan(
        [{"id": "a", key: "2026-05-20T08:00:00Z"}],
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
    )

    assert result["keep"] == ["a"]
    assert result["reasons"]["a"] == ["daily"]


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-05-20T08:00:00Z",
        "2026-05-20T08:00:00+00:00",
        "2026-05-20T08:00:00",
        datetime(2026, 5, 20, 8, 0, 0),
        datetime(2026, 5, 20, 8, 0, 0, tzinfo=timezone.utc),
        date(2026, 5, 20),
        int(NOW.timestamp()) - 4 * 3600,
        float(int(NOW.timestamp()) - 4 * 3600),
    ],
    ids=[
        "iso-z",
        "iso-offset",
        "iso-naive",
        "datetime-naive",
        "datetime-aware",
        "date",
        "unix-int",
        "unix-float",
    ],
)
def test_timestamp_value_forms(timestamp):
    result = plan(
        [{"id": "a", "timestamp_utc": timestamp}],
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
    )

    assert result["keep"] == ["a"]
    assert result["reasons"]["a"] == ["daily"]


def test_attribute_based_snapshots():
    snapshots = [
        SimpleNamespace(id="attr", timestamp_utc=NOW),
        SimpleNamespace(snapshot_id="old", created_at=OLD, is_pinned=True),
        SimpleNamespace(name="child", ts=OLD, parent_id="attr"),
    ]

    result = plan(snapshots, keep_daily=1, keep_weekly=0, keep_monthly=0)

    assert result["keep"] == ["attr", "old"]
    assert result["prune"] == ["child"]
    assert result["reasons"] == {
        "attr": ["referenced", "daily"],
        "old": ["pinned"],
        "child": ["outside_retention"],
    }


def test_mapping_input_forms():
    mapping = {
        "alpha": {"timestamp_utc": NOW},
        "beta": {"timestamp_utc": OLD},
    }

    result = plan(mapping, keep_daily=1, keep_weekly=0, keep_monthly=0)
    assert result["keep"] == ["alpha"]
    assert result["prune"] == ["beta"]

    single = plan(
        {"id": "solo", "timestamp_utc": NOW},
        keep_daily=1,
        keep_weekly=0,
        keep_monthly=0,
    )
    assert single == {
        "keep": ["solo"],
        "prune": [],
        "reasons": {"solo": ["daily"]},
    }


# --- zero retention ------------------------------------------------------


def test_zero_retention_prunes_unprotected_valid_snapshots():
    snapshots = [snap("recent", NOW), snap("old", OLD)]

    result = plan(snapshots, keep_daily=0, keep_weekly=0, keep_monthly=0)

    assert result == {
        "keep": [],
        "prune": ["old", "recent"],
        "reasons": {
            "old": ["outside_retention"],
            "recent": ["outside_retention"],
        },
    }


def test_zero_retention_still_keeps_future_invalid_and_protected():
    snapshots = [
        snap("future", FUTURE),
        {"id": "bad", "timestamp_utc": "bad"},
        snap("pinned-flag", OLD, pinned=True),
        snap("pinned-id", OLD),
    ]

    result = plan(
        snapshots,
        keep_daily=0,
        keep_weekly=0,
        keep_monthly=0,
        pinned_ids=["pinned-id"],
    )

    assert result["keep"] == ["bad", "future", "pinned-flag", "pinned-id"]
    assert result["prune"] == []
    assert result["reasons"] == {
        "bad": ["invalid_timestamp"],
        "future": ["future"],
        "pinned-flag": ["pinned"],
        "pinned-id": ["pinned"],
    }


# --- validation ----------------------------------------------------------


@pytest.mark.parametrize("field", ["keep_daily", "keep_weekly", "keep_monthly"])
@pytest.mark.parametrize("bad", [-1, 1.5, "1", None, True, False])
def test_retention_count_validation(field, bad):
    with pytest.raises((TypeError, ValueError)):
        plan([], **{field: bad})

    assert plan([], **{field: 0}) == EMPTY


@pytest.mark.parametrize("bad_now", [None, "", "not-a-timestamp", object()])
def test_invalid_now_utc_is_rejected(bad_now):
    with pytest.raises((TypeError, ValueError)):
        plan([], now_utc=bad_now)


def test_now_utc_accepts_iso_string_and_naive_datetime():
    snapshots = [snap("a", "2026-05-20T08:00:00Z")]
    expected = plan(
        snapshots, now_utc=NOW, keep_daily=1, keep_weekly=0, keep_monthly=0
    )

    assert (
        plan(
            snapshots,
            now_utc="2026-05-20T12:00:00Z",
            keep_daily=1,
            keep_weekly=0,
            keep_monthly=0,
        )
        == expected
    )
    assert (
        plan(
            snapshots,
            now_utc=datetime(2026, 5, 20, 12, 0, 0),
            keep_daily=1,
            keep_weekly=0,
            keep_monthly=0,
        )
        == expected
    )


def test_retention_arguments_are_keyword_only():
    with pytest.raises(TypeError):
        plan_snapshot_retention([], NOW)
    with pytest.raises(TypeError):
        plan_snapshot_retention([])


# --- determinism and no mutation ----------------------------------------


def test_input_is_not_mutated():
    snapshots = [
        {"id": "a", "timestamp_utc": NOW, "references": ["b"], "pinned": True},
        {"id": "a", "timestamp_utc": "2026-05-19T08:00:00Z", "references": ["c"]},
        {"id": "b", "timestamp_utc": OLD},
        {"id": "c", "timestamp_utc": OLD},
    ]
    snapshots_before = copy.deepcopy(snapshots)
    plan(snapshots, pinned_ids=["b"])
    assert snapshots == snapshots_before

    mapping = {
        "a": {"timestamp_utc": NOW, "references": ["b"]},
        "b": {"timestamp_utc": OLD},
    }
    mapping_before = copy.deepcopy(mapping)
    plan(mapping)
    assert mapping == mapping_before


def test_every_distinct_id_appears_exactly_once():
    snapshots = [
        snap("a", NOW),
        snap("a", OLD),
        {"id": "b"},
        {"id": "b", "timestamp_utc": "bad"},
        snap("c", OLD, references=["a"]),
    ]

    result = plan(snapshots)
    combined = result["keep"] + result["prune"]

    assert len(combined) == len(set(combined)) == 3
    assert set(combined) == {"a", "b", "c"}
    assert set(result["reasons"]) == {"a", "b", "c"}
    assert result["keep"] == ["a", "b"]
    assert result["prune"] == ["c"]
    assert result["reasons"] == {
        "a": ["referenced", "daily", "weekly", "monthly"],
        "b": ["invalid_timestamp"],
        "c": ["outside_retention"],
    }


def test_repeated_calls_are_deterministic():
    snapshots = [
        snap("alpha", "2026-05-20T08:00:00Z", references=["old"]),
        snap("beta", "2026-05-19T08:00:00Z"),
        snap("gamma", "2026-04-01T08:00:00Z"),
        snap("old", OLD),
        {"id": "bad", "timestamp_utc": "nope"},
    ]

    first = plan(snapshots)
    for _ in range(10):
        assert plan(snapshots) == first


def test_input_permutations_produce_identical_results():
    snapshots = [
        snap("alpha", "2026-05-20T08:00:00Z", references=["old"]),
        snap("beta", "2026-05-19T08:00:00Z"),
        snap("gamma", "2026-04-01T08:00:00Z"),
        snap("old", OLD),
        {"id": "bad", "timestamp_utc": "nope"},
    ]

    baseline = plan(snapshots)
    for order in itertools.permutations(snapshots):
        assert plan(list(order)) == baseline