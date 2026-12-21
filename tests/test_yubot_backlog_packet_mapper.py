import copy

import pytest

from subnet_contracts.yubot_backlog_packet_mapper import (
    SIGNATURE,
    map_backlog_to_packets,
)


def _item(issue_id, files, **overrides):
    item = {
        "id": issue_id,
        "title": f"Fix {issue_id}",
        "files": list(files),
        "acceptance": [f"{issue_id} behaves as described"],
    }
    item.update(overrides)
    return item


def test_single_item_maps_to_full_packet():
    item = _item(
        "YB-1",
        ["src/b.py", "src/a.py", "src/a.py"],
        summary="  Handle empty input.  ",
        acceptance=["Empty input returns []", "Tests pass"],
        priority=3,
    )
    result = map_backlog_to_packets([item])

    assert result["skipped"] == []
    [packet] = result["packets"]
    assert list(packet) == [
        "packet_id",
        "issue_id",
        "title",
        "repo",
        "intent",
        "allowed_paths",
        "acceptance_criteria",
        "priority",
        "signed_by",
    ]
    assert packet["packet_id"].startswith("graded-")
    assert len(packet["packet_id"]) == len("graded-") + 16
    assert packet["issue_id"] == "YB-1"
    assert packet["repo"] == "public repo"
    assert packet["allowed_paths"] == ["src/a.py", "src/b.py"]
    assert packet["acceptance_criteria"] == [
        {"id": "C1", "statement": "Empty input returns []"},
        {"id": "C2", "statement": "Tests pass"},
    ]
    assert packet["priority"] == 3
    assert packet["signed_by"] == SIGNATURE == "The Ormas team"
    assert packet["intent"] == (
        "Resolve backlog issue YB-1 in the public repo: Fix YB-1. "
        "Handle empty input. "
        "Change only the allowed paths and meet every acceptance criterion."
    )


def test_output_is_deterministic_and_order_independent():
    backlog = [
        _item("YB-2", ["src/two.py"]),
        _item("YB-1", ["src/one.py"]),
        _item("YB-3", ["src/three.py"], priority=5),
    ]
    first = map_backlog_to_packets(backlog)
    second = map_backlog_to_packets(list(reversed(backlog)))

    assert first == second
    assert [p["issue_id"] for p in first["packets"]] == ["YB-3", "YB-1", "YB-2"]


def test_input_is_not_mutated():
    backlog = [_item("YB-1", ["src/x.py"], summary=" s ")]
    snapshot = copy.deepcopy(backlog)
    map_backlog_to_packets(backlog)
    assert backlog == snapshot


def test_packet_id_changes_with_content():
    base = map_backlog_to_packets([_item("YB-1", ["src/x.py"])])
    other = map_backlog_to_packets([_item("YB-1", ["src/y.py"])])
    assert base["packets"][0]["packet_id"] != other["packets"][0]["packet_id"]


def test_private_repo_items_are_skipped():
    result = map_backlog_to_packets(
        [_item("YB-1", ["src/x.py"], repo="private"), _item("YB-2", ["src/x.py"])]
    )
    assert [p["issue_id"] for p in result["packets"]] == ["YB-2"]
    assert result["skipped"] == [{"issue_id": "YB-1", "reason": "private_repo"}]


def test_file_scopes_are_disjoint():
    backlog = [
        _item("YB-1", ["src/pkg/mod.py"], priority=2),
        _item("YB-2", ["src/pkg/mod.py", "src/other.py"]),
        _item("YB-3", ["src/pkg"]),
        _item("YB-4", ["src/pkg/mod.py/extra"]),
        _item("YB-5", ["src/pkg/mod.pyc", "src/other.py"]),
    ]
    result = map_backlog_to_packets(backlog)

    assert [p["issue_id"] for p in result["packets"]] == ["YB-1", "YB-5"]
    assert result["skipped"] == [
        {"issue_id": "YB-2", "reason": "file_scope_conflict"},
        {"issue_id": "YB-3", "reason": "file_scope_conflict"},
        {"issue_id": "YB-4", "reason": "file_scope_conflict"},
    ]
    claimed = [p for packet in result["packets"] for p in packet["allowed_paths"]]
    assert len(claimed) == len(set(claimed))


def test_bounds_skip_oversized_items():
    backlog = [
        _item("YB-1", ["a.py", "b.py", "c.py"]),
        _item("YB-2", ["d.py"], acceptance=["one", "two", "three"]),
        _item("YB-3", ["a.py", "b.py"], acceptance=["one", "two"]),
    ]
    result = map_backlog_to_packets(backlog, max_files=2, max_criteria=2)

    assert [p["issue_id"] for p in result["packets"]] == ["YB-3"]
    assert result["skipped"] == [
        {"issue_id": "YB-1", "reason": "too_many_files"},
        {"issue_id": "YB-2", "reason": "too_many_criteria"},
    ]


def test_packet_limit():
    backlog = [_item(f"YB-{n}", [f"src/f{n}.py"]) for n in range(1, 4)]
    result = map_backlog_to_packets(backlog, max_packets=2)

    assert [p["issue_id"] for p in result["packets"]] == ["YB-1", "YB-2"]
    assert result["skipped"] == [
        {"issue_id": "YB-3", "reason": "packet_limit_reached"}
    ]


def test_empty_backlog():
    assert map_backlog_to_packets([]) == {"packets": [], "skipped": []}


def test_conflicting_item_does_not_claim_paths():
    backlog = [
        _item("YB-1", ["a.py"], priority=2),
        _item("YB-2", ["a.py", "b.py"], priority=1),
        _item("YB-3", ["b.py"]),
    ]
    result = map_backlog_to_packets(backlog)
    assert [p["issue_id"] for p in result["packets"]] == ["YB-1", "YB-3"]


@pytest.mark.parametrize(
    "backlog, error, message",
    [
        ("YB-1", TypeError, "backlog: must be a list"),
        ({"id": "YB-1"}, TypeError, "backlog: must be a list"),
        (["YB-1"], TypeError, r"backlog\[0\]: must be a mapping"),
        ([_item(1, ["a.py"])], TypeError, r"backlog\[0\].id: must be a string"),
        ([_item("  ", ["a.py"])], ValueError, r"backlog\[0\].id: must not be empty"),
        ([_item("YB-1", ["a.py"], title="")], ValueError, r"\.title: must not be empty"),
        ([_item("YB-1", [])], ValueError, r"\.files: must not be empty"),
        ([{**_item("YB-1", []), "files": "a.py"}], TypeError, r"\.files: must be a list"),
        ([_item("YB-1", ["/etc/x"])], ValueError, r"\.files\[0\]: must be a relative"),
        ([_item("YB-1", ["a\\b.py"])], ValueError, r"\.files\[0\]: must use '/'"),
        ([_item("YB-1", ["ok.py", "a/../b"])], ValueError, r"\.files\[1\]: must not"),
        ([_item("YB-1", ["a//b"])], ValueError, r"\.files\[0\]: must not"),
        ([_item("YB-1", ["./a"])], ValueError, r"\.files\[0\]: must not"),
        ([_item("YB-1", [3])], TypeError, r"\.files\[0\]: must be a string"),
        ([_item("YB-1", ["a.py"], acceptance=[])], ValueError, r"\.acceptance: must not"),
        ([_item("YB-1", ["a.py"], acceptance=[" "])], ValueError, r"\.acceptance\[0\]"),
        ([_item("YB-1", ["a.py"], repo="internal")], ValueError, r"\.repo: must be"),
        ([_item("YB-1", ["a.py"], summary=5)], TypeError, r"\.summary: must be"),
        ([_item("YB-1", ["a.py"], priority=True)], TypeError, r"\.priority: must be"),
        ([_item("YB-1", ["a.py"], priority=1.5)], TypeError, r"\.priority: must be"),
        (
            [_item("YB-1", ["a.py"]), _item(" YB-1 ", ["b.py"])],
            ValueError,
            r"backlog\[1\].id: duplicate id 'YB-1'",
        ),
    ],
)
def test_invalid_backlog_raises(backlog, error, message):
    with pytest.raises(error, match=message):
        map_backlog_to_packets(backlog)


@pytest.mark.parametrize("name", ["max_files", "max_criteria", "max_packets"])
@pytest.mark.parametrize(
    "value, error", [(0, ValueError), (-1, ValueError), (True, TypeError), ("2", TypeError)]
)
def test_invalid_limits_raise(name, value, error):
    with pytest.raises(error, match=name):
        map_backlog_to_packets([], **{name: value})


def test_output_uses_only_approved_terminology():
    backlog = [_item("YB-1", ["src/x.py"]), _item("YB-2", ["y.py"], repo="private")]
    text = repr(map_backlog_to_packets(backlog)).lower()
    assert "public repo" in text
    for banned in ("reserve", "margin"):
        assert banned not in text
