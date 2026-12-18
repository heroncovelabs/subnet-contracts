import copy

import pytest

from subnet_contracts.capability_diff import diff_capability_sets


def test_identical_sets_have_no_changes():
    caps = {"generate": "1.2.3", "embed": "0.4.0"}
    result = diff_capability_sets(caps, dict(caps))
    assert result == {
        "added": [],
        "removed": [],
        "upgraded": [],
        "downgraded": [],
        "unchanged": ["embed", "generate"],
        "breaking": False,
        "breaking_changes": [],
    }


def test_empty_sets():
    result = diff_capability_sets({}, {})
    assert result["unchanged"] == []
    assert result["breaking"] is False


def test_added_capability_is_not_breaking():
    result = diff_capability_sets({}, {"rerank": "1.0.0"})
    assert result["added"] == [{"name": "rerank", "version": "1.0.0"}]
    assert result["breaking"] is False
    assert result["breaking_changes"] == []


def test_removed_capability_is_breaking():
    result = diff_capability_sets({"embed": "0.3.1"}, {})
    assert result["removed"] == [{"name": "embed", "version": "0.3.1"}]
    assert result["breaking"] is True
    assert result["breaking_changes"] == ["embed"]


@pytest.mark.parametrize(
    ("before", "after", "level", "breaking"),
    [
        ("1.2.3", "1.2.4", "patch", False),
        ("1.2.3", "1.3.0", "minor", False),
        ("1.2.3", "2.0.0", "major", True),
        ("0.2.3", "0.2.4", "patch", False),
        ("0.2.3", "0.3.0", "minor", True),
        ("0.0.3", "0.0.4", "patch", True),
        ("0.0.3", "1.0.0", "major", True),
    ],
)
def test_upgrade_levels_and_caret_breaking_rule(before, after, level, breaking):
    result = diff_capability_sets({"cap": before}, {"cap": after})
    assert result["upgraded"] == [
        {"name": "cap", "before": before, "after": after, "level": level, "breaking": breaking}
    ]
    assert result["downgraded"] == []
    assert result["breaking"] is breaking
    assert result["breaking_changes"] == (["cap"] if breaking else [])


@pytest.mark.parametrize(
    ("before", "after", "level"),
    [
        ("1.2.4", "1.2.3", "patch"),
        ("1.3.0", "1.2.9", "minor"),
        ("2.0.0", "1.9.9", "major"),
    ],
)
def test_downgrade_is_always_breaking(before, after, level):
    result = diff_capability_sets({"cap": before}, {"cap": after})
    assert result["downgraded"] == [
        {"name": "cap", "before": before, "after": after, "level": level, "breaking": True}
    ]
    assert result["upgraded"] == []
    assert result["breaking"] is True
    assert result["breaking_changes"] == ["cap"]


def test_versions_compare_numerically_not_lexically():
    result = diff_capability_sets({"cap": "1.9.0"}, {"cap": "1.10.0"})
    assert [entry["name"] for entry in result["upgraded"]] == ["cap"]
    assert result["downgraded"] == []


def test_mixed_diff_is_sorted_by_name():
    before = {"zeta": "1.0.0", "embed": "0.3.1", "generate": "1.4.0", "search": "2.0.0", "alpha": "1.1.0"}
    after = {"zeta": "1.0.1", "generate": "2.0.0", "search": "2.0.0", "rerank": "1.0.0", "alpha": "1.0.0", "beta": "0.1.0"}
    result = diff_capability_sets(before, after)
    assert [entry["name"] for entry in result["added"]] == ["beta", "rerank"]
    assert [entry["name"] for entry in result["removed"]] == ["embed"]
    assert [entry["name"] for entry in result["upgraded"]] == ["generate", "zeta"]
    assert [entry["name"] for entry in result["downgraded"]] == ["alpha"]
    assert result["unchanged"] == ["search"]
    assert result["breaking"] is True
    assert result["breaking_changes"] == ["alpha", "embed", "generate"]


def test_result_is_independent_of_input_order():
    before = {"a": "1.0.0", "b": "1.0.0", "c": "1.0.0"}
    after = {"d": "1.0.0", "c": "2.0.0", "a": "1.1.0"}
    reordered_before = dict(reversed(list(before.items())))
    reordered_after = dict(reversed(list(after.items())))
    assert diff_capability_sets(before, after) == diff_capability_sets(reordered_before, reordered_after)


def test_inputs_are_not_mutated():
    before = {"a": "1.0.0", "b": "1.0.0"}
    after = {"a": "2.0.0", "c": "1.0.0"}
    snapshot = (copy.deepcopy(before), copy.deepcopy(after))
    diff_capability_sets(before, after)
    assert (before, after) == snapshot


@pytest.mark.parametrize("bad", [None, ["generate"], "generate", 3])
def test_non_mapping_input_raises_type_error(bad):
    with pytest.raises(TypeError, match="before_caps"):
        diff_capability_sets(bad, {})
    with pytest.raises(TypeError, match="after_caps"):
        diff_capability_sets({}, bad)


@pytest.mark.parametrize("bad_version", ["1.0", "v1.0.0", "01.0.0", "1.0.0-rc1", "", None, 1])
def test_invalid_version_raises_value_error(bad_version):
    with pytest.raises(ValueError, match=r"after_caps\.cap: must be a MAJOR.MINOR.PATCH"):
        diff_capability_sets({}, {"cap": bad_version})


@pytest.mark.parametrize("bad_name", ["", 7, None])
def test_invalid_name_raises_value_error(bad_name):
    with pytest.raises(ValueError, match="before_caps: capability names"):
        diff_capability_sets({bad_name: "1.0.0"}, {})


def test_error_message_does_not_echo_value():
    with pytest.raises(ValueError) as excinfo:
        diff_capability_sets({"cap": "hunter2"}, {})
    assert "hunter2" not in str(excinfo.value)
