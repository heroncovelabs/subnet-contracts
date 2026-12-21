import pytest

from subnet_contracts.bitts_replay_diff_summarizer import (
    diff_values,
    render_markdown,
    summarize_replay_diff,
)


def test_match():
    s = summarize_replay_diff({"a": {"x": 1}}, {"a": {"x": 1}})
    assert s["status"] == "match"
    assert s["matched_fixtures"] == 1
    assert s["ranked_causes"] == []


def test_diff_values_causes():
    assert diff_values(1, "1") == [{"path": "$", "cause": "type_mismatch"}]
    assert diff_values(True, 1)[0]["cause"] == "type_mismatch"
    assert diff_values([1], [1, 2])[0]["cause"] == "length_mismatch"
    d = diff_values({"a": 1, "b": 2}, {"a": 3, "c": 2})
    assert [(x["path"], x["cause"]) for x in d] == [
        ("$.a", "value_mismatch"),
        ("$.b", "missing_key"),
        ("$.c", "unexpected_key"),
    ]
    assert diff_values([{"k": 1}], [{"k": 2}])[0]["path"] == "$[0].k"


def test_ranking_and_fixtures():
    exp = {"a": {"x": 1, "y": 1}, "b": 1, "gone": 1}
    act = {"a": {"x": 2, "y": 2}, "b": 1, "new": 1}
    s = summarize_replay_diff(exp, act)
    assert s["status"] == "mismatch"
    assert s["total_fixtures"] == 4
    assert s["matched_fixtures"] == 1
    assert [(r["cause"], r["count"]) for r in s["ranked_causes"]] == [
        ("value_mismatch", 2),
        ("missing_fixture", 1),
        ("unexpected_fixture", 1),
    ]
    assert [f["fixture"] for f in s["fixtures"]] == ["a", "gone", "new"]


def test_deterministic_order():
    a = summarize_replay_diff({"b": 1, "a": 1}, {"a": 2, "b": 2})
    b = summarize_replay_diff({"a": 1, "b": 1}, {"b": 2, "a": 2})
    assert a == b


def test_invalid_inputs():
    with pytest.raises(TypeError):
        summarize_replay_diff([], {})
    with pytest.raises(TypeError):
        summarize_replay_diff({}, {1: 2})
    with pytest.raises(TypeError):
        summarize_replay_diff({"": 1}, {})
    with pytest.raises(TypeError):
        summarize_replay_diff({"a": object()}, {"a": 1})


def test_markdown():
    md = render_markdown(summarize_replay_diff({"a": 1}, {"a": 2}))
    assert "1. value_mismatch: 1" in md
    assert "- a $: value_mismatch" in md
    assert md.rstrip().endswith("The Ormas team")
    assert "none" in render_markdown(summarize_replay_diff({}, {}))
