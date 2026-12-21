import json

import pytest

from subnet_contracts.multi_repo_client_key_matrix import (
    PRIVATE_REPO,
    PUBLIC_REPO,
    KeyGrant,
    verify_key_matrix,
)

PROJECTS = {"p1": PUBLIC_REPO, "p2": PRIVATE_REPO}
AUTH = {
    "agent-a": {"p1": ["read"], "p2": ["read", "write"]},
    "agent-b": {"p1": {"read", "write"}},
}


def g(agent, key, pid, scope):
    return KeyGrant(agent, key, pid, scope)


def test_clean_matrix():
    rep = verify_key_matrix(
        PROJECTS, AUTH, [g("agent-a", "k1", "p2", "write"), g("agent-b", "k2", "p1", "read")]
    )
    assert rep.ok and rep.grant_count == 2 and rep.violations == ()


def test_empty_held():
    rep = verify_key_matrix(PROJECTS, AUTH, [])
    assert rep.ok and rep.grant_count == 0


def test_excess_scope():
    rep = verify_key_matrix(PROJECTS, AUTH, [g("agent-a", "k1", "p1", "write")])
    assert [v.kind for v in rep.violations] == ["excess_scope"]


def test_unauthorized_project():
    rep = verify_key_matrix(PROJECTS, AUTH, [g("agent-b", "k1", "p2", "read")])
    assert [v.kind for v in rep.violations] == ["unauthorized_project"]


def test_unknown_agent_and_project():
    rep = verify_key_matrix(
        PROJECTS, AUTH, [g("zed", "k1", "p1", "read"), g("agent-a", "k2", "p9", "read")]
    )
    assert sorted(v.kind for v in rep.violations) == ["unknown_agent", "unknown_project"]


def test_write_does_not_imply_read():
    auth = {"agent-a": {"p1": ["write"]}}
    rep = verify_key_matrix(PROJECTS, auth, [g("agent-a", "k1", "p1", "read")])
    assert not rep.ok


def test_deterministic_ordering_and_json():
    held = [g("agent-b", "k3", "p2", "read"), g("agent-a", "k1", "p1", "write")]
    a = verify_key_matrix(PROJECTS, AUTH, held)
    b = verify_key_matrix(PROJECTS, AUTH, list(reversed(held)))
    assert a == b and a.to_json() == b.to_json()
    assert [v.agent for v in a.violations] == ["agent-a", "agent-b"]
    obj = json.loads(a.to_json())
    assert obj["schema_version"] == 1 and obj["ok"] is False and obj["violation_count"] == 2


def test_duplicate_key_rejected():
    with pytest.raises(ValueError):
        verify_key_matrix(PROJECTS, AUTH, [g("agent-a", "k1", "p1", "read")] * 2)


def test_same_key_id_different_agents_ok():
    rep = verify_key_matrix(
        PROJECTS, AUTH, [g("agent-a", "k1", "p1", "read"), g("agent-b", "k1", "p1", "read")]
    )
    assert rep.ok


@pytest.mark.parametrize(
    "bad",
    [
        g("", "k", "p1", "read"),
        g("agent-a", " ", "p1", "read"),
        g("agent-a", "k", "", "read"),
        g("agent-a", "k", "p1", "admin"),
    ],
)
def test_invalid_grant_values(bad):
    with pytest.raises(ValueError):
        verify_key_matrix(PROJECTS, AUTH, [bad])


def test_invalid_types():
    with pytest.raises(TypeError):
        verify_key_matrix(PROJECTS, AUTH, [("agent-a", "k", "p1", "read")])
    with pytest.raises(TypeError):
        verify_key_matrix(PROJECTS, AUTH, [g("agent-a", 1, "p1", "read")])
    with pytest.raises(TypeError):
        verify_key_matrix(PROJECTS, {"agent-a": {"p1": "read"}}, [])


def test_invalid_matrix_definitions():
    with pytest.raises(ValueError):
        verify_key_matrix({"p1": "internal"}, {}, [])
    with pytest.raises(ValueError):
        verify_key_matrix(PROJECTS, {"agent-a": {"p9": ["read"]}}, [])
    with pytest.raises(ValueError):
        verify_key_matrix(PROJECTS, {"agent-a": {"p1": ["admin"]}}, [])
    with pytest.raises(ValueError):
        verify_key_matrix(PROJECTS, {"": {}}, [])
