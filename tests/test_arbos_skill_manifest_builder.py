import copy

import pytest

from subnet_contracts.arbos_skill_manifest_builder import build_skill_manifest
from subnet_contracts.canonical_json import canonical_sha256


def _spec() -> dict:
    return {
        "skill_id": "repo-sync",
        "version": "1.2.0",
        "repo_visibility": "private repo",
        "read_scopes": ["repo.contents:read", "jobs:read"],
        "write_scopes": ["repo.contents:write"],
        "endpoints": [
            {
                "name": "push_patch",
                "method": "POST",
                "path": "/repos/{repo_id}/patches",
                "scope": "repo.contents:write",
                "spend": {"amount": 250, "unit": "credits"},
            },
            {
                "name": "list_jobs",
                "method": "GET",
                "path": "/jobs",
                "scope": "jobs:read",
            },
            {
                "name": "read_file",
                "method": "GET",
                "path": "/repos/{repo_id}/files/{file_path}",
                "scope": "repo.contents:read",
            },
        ],
    }


def test_builds_expected_manifest():
    manifest = build_skill_manifest(_spec())
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}

    assert manifest["schema"] == "arbos-skill-manifest/v1"
    assert manifest["review"] == "Graded"
    assert manifest["signed_by"] == "The Ormas team"
    assert manifest["repo_visibility"] == "private repo"
    assert manifest["scopes"] == {
        "read": ["jobs:read", "repo.contents:read"],
        "write": ["repo.contents:write"],
    }
    assert [endpoint["name"] for endpoint in manifest["endpoints"]] == [
        "list_jobs",
        "push_patch",
        "read_file",
    ]
    assert manifest["endpoints"][0] == {
        "name": "list_jobs",
        "method": "GET",
        "path": "/jobs",
        "scope": "jobs:read",
        "access": "read",
        "spend": None,
    }
    assert manifest["endpoints"][1]["access"] == "write"
    assert manifest["endpoints"][1]["spend"] == {"amount": 250, "unit": "credits"}
    assert manifest["manifest_sha256"] == canonical_sha256(body)


def test_spend_approval_prompt_text():
    manifest = build_skill_manifest(_spec())
    assert manifest["spend_approvals"] == [
        {
            "endpoint": "push_patch",
            "amount": 250,
            "unit": "credits",
            "prompt": (
                "Skill 'repo-sync' requests approval to spend 250 credits via "
                "'push_patch' (POST /repos/{repo_id}/patches) on the private repo. "
                "Reply 'approve' or 'deny'. - The Ormas team"
            ),
        }
    ]


def test_public_repo_without_spend_has_no_approvals():
    spec = _spec()
    spec["repo_visibility"] = "public repo"
    del spec["endpoints"][0]["spend"]
    manifest = build_skill_manifest(spec)
    assert manifest["repo_visibility"] == "public repo"
    assert manifest["spend_approvals"] == []


def test_null_spend_is_treated_as_absent():
    spec = _spec()
    spec["endpoints"][0]["spend"] = None
    assert build_skill_manifest(spec)["spend_approvals"] == []


def test_output_is_independent_of_input_order():
    spec = _spec()
    shuffled = copy.deepcopy(spec)
    shuffled["endpoints"].reverse()
    shuffled["read_scopes"].reverse()
    shuffled = dict(reversed(list(shuffled.items())))
    assert build_skill_manifest(spec) == build_skill_manifest(shuffled)


def test_build_is_repeatable_and_does_not_mutate_input():
    spec = _spec()
    original = copy.deepcopy(spec)
    first = build_skill_manifest(spec)
    second = build_skill_manifest(spec)
    assert first == second
    assert spec == original


def test_digest_changes_with_content():
    spec = _spec()
    bumped = _spec()
    bumped["version"] = "1.2.1"
    assert (
        build_skill_manifest(spec)["manifest_sha256"]
        != build_skill_manifest(bumped)["manifest_sha256"]
    )


def test_root_path_is_accepted():
    spec = _spec()
    spec["endpoints"][1]["path"] = "/"
    assert build_skill_manifest(spec)["endpoints"][0]["path"] == "/"


@pytest.mark.parametrize("value", [None, "spec", ["skill_id"]])
def test_rejects_non_mapping_spec(value):
    with pytest.raises(TypeError, match="spec: must be a mapping"):
        build_skill_manifest(value)


def test_rejects_missing_and_unknown_fields():
    spec = _spec()
    del spec["version"]
    with pytest.raises(ValueError, match=r"missing fields \['version'\]"):
        build_skill_manifest(spec)
    spec = _spec()
    spec["notes"] = 1
    with pytest.raises(ValueError, match=r"unknown fields \['notes'\]"):
        build_skill_manifest(spec)


@pytest.mark.parametrize(
    "field, value",
    [
        ("skill_id", "Repo"),
        ("skill_id", ""),
        ("skill_id", 7),
        ("version", "1.2"),
        ("version", "01.2.0"),
        ("version", "v1.2.0"),
    ],
)
def test_rejects_invalid_identity(field, value):
    spec = _spec()
    spec[field] = value
    with pytest.raises(ValueError, match=field):
        build_skill_manifest(spec)


@pytest.mark.parametrize("value", ["public", "Private Repo", None])
def test_rejects_unknown_repo_visibility(value):
    spec = _spec()
    spec["repo_visibility"] = value
    with pytest.raises(ValueError, match="repo_visibility"):
        build_skill_manifest(spec)


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("read_scopes", "jobs:read", "must be a sequence"),
        ("read_scopes", ["jobs:write", "repo.contents:read"], "not a read scope"),
        ("write_scopes", ["repo.contents:read"], "not a write scope"),
        ("read_scopes", ["jobs:read", "jobs:read", "repo.contents:read"], "duplicate scope"),
        ("read_scopes", ["jobs", "repo.contents:read"], "invalid value"),
        ("write_scopes", ["repo.contents:admin"], "invalid value"),
    ],
)
def test_rejects_invalid_scope_declarations(field, value, message):
    spec = _spec()
    spec[field] = value
    with pytest.raises(ValueError, match=message):
        build_skill_manifest(spec)


def test_rejects_declared_but_unused_scope():
    spec = _spec()
    spec["write_scopes"].append("jobs:write")
    with pytest.raises(ValueError, match=r"declared but unused \['jobs:write'\]"):
        build_skill_manifest(spec)


def test_rejects_undeclared_endpoint_scope():
    spec = _spec()
    spec["read_scopes"].remove("jobs:read")
    with pytest.raises(ValueError, match="undeclared scope 'jobs:read'"):
        build_skill_manifest(spec)


def test_rejects_read_method_bound_to_write_scope():
    spec = _spec()
    spec["endpoints"][1]["scope"] = "repo.contents:write"
    with pytest.raises(ValueError, match="GET endpoints must bind a read scope"):
        build_skill_manifest(spec)


def test_rejects_write_method_bound_to_read_scope():
    spec = _spec()
    spec["endpoints"][0]["scope"] = "repo.contents:read"
    with pytest.raises(ValueError, match="POST endpoints must bind a write scope"):
        build_skill_manifest(spec)


@pytest.mark.parametrize("value", [[], "endpoints", None])
def test_rejects_empty_or_non_sequence_endpoints(value):
    spec = _spec()
    spec["endpoints"] = value
    with pytest.raises(ValueError, match="endpoints"):
        build_skill_manifest(spec)


def test_rejects_non_mapping_endpoint():
    spec = _spec()
    spec["endpoints"].append("GET /jobs")
    with pytest.raises(TypeError, match=r"endpoints\[3\]: must be a mapping"):
        build_skill_manifest(spec)


def test_rejects_endpoint_missing_and_unknown_fields():
    spec = _spec()
    del spec["endpoints"][1]["scope"]
    with pytest.raises(ValueError, match=r"endpoints\[1\]: missing fields \['scope'\]"):
        build_skill_manifest(spec)
    spec = _spec()
    spec["endpoints"][1]["timeout"] = 3
    with pytest.raises(ValueError, match=r"endpoints\[1\]: unknown fields \['timeout'\]"):
        build_skill_manifest(spec)


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("name", "List-Jobs", "name"),
        ("method", "get", "unsupported method"),
        ("method", "TRACE", "unsupported method"),
        ("path", "jobs", "absolute path"),
        ("path", "/jobs/../admin", "invalid path segment '..'"),
        ("path", "/jobs//all", "invalid path segment ''"),
        ("path", "/jobs?limit=5", "invalid path segment"),
        ("path", "/jobs/{Job}", "invalid path segment"),
    ],
)
def test_rejects_invalid_endpoint_values(field, value, message):
    spec = _spec()
    spec["endpoints"][1][field] = value
    with pytest.raises(ValueError, match=message):
        build_skill_manifest(spec)


def test_rejects_duplicate_endpoint_name():
    spec = _spec()
    spec["endpoints"][2]["name"] = "list_jobs"
    with pytest.raises(ValueError, match="duplicate name 'list_jobs'"):
        build_skill_manifest(spec)


def test_rejects_duplicate_route():
    spec = _spec()
    spec["endpoints"][2]["path"] = "/jobs"
    with pytest.raises(ValueError, match="duplicate route GET /jobs"):
        build_skill_manifest(spec)


def test_rejects_spend_on_read_endpoint():
    spec = _spec()
    spec["endpoints"][1]["spend"] = {"amount": 1, "unit": "credits"}
    with pytest.raises(ValueError, match="only write endpoints may spend"):
        build_skill_manifest(spec)


@pytest.mark.parametrize(
    "spend, error, message",
    [
        ("250 credits", TypeError, "must be a mapping"),
        ({"amount": 250}, ValueError, r"missing fields \['unit'\]"),
        ({"amount": 1, "unit": "credits", "cap": 9}, ValueError, r"unknown fields \['cap'\]"),
        ({"amount": 0, "unit": "credits"}, ValueError, "positive integer"),
        ({"amount": -5, "unit": "credits"}, ValueError, "positive integer"),
        ({"amount": 2.5, "unit": "credits"}, ValueError, "positive integer"),
        ({"amount": True, "unit": "credits"}, ValueError, "positive integer"),
        ({"amount": 1, "unit": ""}, ValueError, "unit"),
        ({"amount": 1, "unit": "two words"}, ValueError, "unit"),
    ],
)
def test_rejects_invalid_spend(spend, error, message):
    spec = _spec()
    spec["endpoints"][0]["spend"] = spend
    with pytest.raises(error, match=message):
        build_skill_manifest(spec)
