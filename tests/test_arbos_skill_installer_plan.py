import json

import pytest

from subnet_contracts.arbos_skill_installer_plan import (
    InstallerPlan,
    build_installer_plan,
    render_install_markdown,
    render_manifest_json,
)


def _spec(**overrides):
    spec = {
        "skill_id": "weather-digest",
        "version": "1.4.0",
        "source": "public repo",
        "env_vars": ["WEATHER_API_BASE_URL"],
        "scopes": ["feeds:read"],
    }
    spec.update(overrides)
    return spec


def test_public_repo_plan_merges_base_requirements_sorted():
    plan = build_installer_plan(_spec())
    assert isinstance(plan, InstallerPlan)
    assert plan.skill_id == "weather-digest"
    assert plan.version == "1.4.0"
    assert plan.source == "public repo"
    assert plan.env_vars == (
        "ARBOS_BRIDGE_TOKEN",
        "ARBOS_BRIDGE_URL",
        "WEATHER_API_BASE_URL",
    )
    assert plan.scopes == ("bridge:connect", "feeds:read", "skills:install")
    assert [step.name for step in plan.smoke_steps] == [
        "env-present",
        "bridge-reachable",
        "token-scopes",
        "skill-install",
        "skill-dry-run",
    ]
    assert [step.order for step in plan.smoke_steps] == [1, 2, 3, 4, 5]


def test_private_repo_adds_repo_token_scope_and_step():
    plan = build_installer_plan(_spec(source="private repo"))
    assert "ARBOS_REPO_READ_TOKEN" in plan.env_vars
    assert "repo:read" in plan.scopes
    names = [step.name for step in plan.smoke_steps]
    assert names.index("repo-access") == names.index("token-scopes") + 1
    assert [step.order for step in plan.smoke_steps] == list(range(1, 7))


def test_optional_lists_default_to_base_only():
    plan = build_installer_plan(
        {"skill_id": "echo", "version": "0.1.0", "source": "public repo"}
    )
    assert plan.env_vars == ("ARBOS_BRIDGE_TOKEN", "ARBOS_BRIDGE_URL")
    assert plan.scopes == ("bridge:connect", "skills:install")


def test_overlap_with_base_is_deduplicated():
    plan = build_installer_plan(
        _spec(env_vars=["ARBOS_BRIDGE_URL"], scopes=["skills:install"])
    )
    assert plan.env_vars == ("ARBOS_BRIDGE_TOKEN", "ARBOS_BRIDGE_URL")
    assert plan.scopes == ("bridge:connect", "skills:install")


def test_env_present_step_lists_every_required_name():
    plan = build_installer_plan(_spec(source="private repo"))
    action = plan.smoke_steps[0].action
    for name in plan.env_vars:
        assert name in action


def test_output_is_deterministic_and_input_order_independent():
    first = build_installer_plan(_spec(env_vars=["B_VAR", "A_VAR"], scopes=["b:x", "a:y"]))
    second = build_installer_plan(_spec(env_vars=["A_VAR", "B_VAR"], scopes=["a:y", "b:x"]))
    assert first == second
    assert render_manifest_json(first) == render_manifest_json(second)
    assert render_install_markdown(first) == render_install_markdown(second)


def test_input_is_not_mutated():
    spec = _spec(env_vars=["Z_VAR", "A_VAR"])
    snapshot = json.dumps(spec, sort_keys=True)
    build_installer_plan(spec)
    assert json.dumps(spec, sort_keys=True) == snapshot


def test_manifest_json_is_canonical_roundtrip():
    plan = build_installer_plan(_spec())
    text = render_manifest_json(plan)
    assert text.endswith("\n")
    data = json.loads(text)
    assert data == plan.to_dict()
    assert text == json.dumps(data, sort_keys=True, indent=2) + "\n"
    assert data["smoke_steps"][0] == {
        "order": 1,
        "name": "env-present",
        "action": plan.smoke_steps[0].action,
        "expect": "all names present; values are never printed",
    }


def test_markdown_is_signed_and_lists_requirements():
    plan = build_installer_plan(_spec(source="private repo"))
    text = render_install_markdown(plan)
    assert text.startswith("# Install weather-digest 1.4.0\n")
    assert "Source: private repo" in text
    assert "- `ARBOS_REPO_READ_TOKEN`" in text
    assert "- `repo:read`" in text
    assert "6. **skill-dry-run**" in text
    assert text.endswith("-- The Ormas team\n")


def test_rendered_output_never_contains_credential_values():
    stand_in = "hunter2"
    plan = build_installer_plan(_spec())
    assert stand_in not in render_manifest_json(plan)
    assert stand_in not in render_install_markdown(plan)


@pytest.mark.parametrize("key", ["secrets", "values", "env"])
def test_unknown_keys_rejected_so_values_cannot_be_embedded(key):
    with pytest.raises(ValueError, match="unknown keys"):
        build_installer_plan(_spec(**{key: {"WEATHER_API_BASE_URL": "hunter2"}}))


@pytest.mark.parametrize("key", ["skill_id", "version", "source"])
def test_missing_required_key_rejected(key):
    spec = _spec()
    del spec[key]
    with pytest.raises(ValueError, match="missing keys"):
        build_installer_plan(spec)


def test_non_mapping_spec_rejected():
    with pytest.raises(TypeError):
        build_installer_plan([("skill_id", "echo")])


@pytest.mark.parametrize("key", ["skill_id", "version", "source"])
def test_non_string_scalar_rejected(key):
    with pytest.raises(TypeError, match=key):
        build_installer_plan(_spec(**{key: 1}))


@pytest.mark.parametrize(
    "skill_id", ["", "Weather", "weather_digest", "-weather", "weather-", "a--b", "9lives", "a" * 65]
)
def test_invalid_skill_id_rejected(skill_id):
    with pytest.raises(ValueError, match="skill_id"):
        build_installer_plan(_spec(skill_id=skill_id))


@pytest.mark.parametrize("version", ["", "1", "1.2", "1.2.3.4", "01.2.3", "v1.2.3", "1.2.3-rc1"])
def test_invalid_version_rejected(version):
    with pytest.raises(ValueError, match="version"):
        build_installer_plan(_spec(version=version))


@pytest.mark.parametrize("source", ["", "public", "Public repo", "PRIVATE REPO", "repo"])
def test_invalid_source_rejected(source):
    with pytest.raises(ValueError, match="source"):
        build_installer_plan(_spec(source=source))


@pytest.mark.parametrize(
    "name",
    ["", "lower_case", "1VAR", "WITH SPACE", "WEATHER_API_KEY=hunter2", "A-B", "A" * 65],
)
def test_invalid_env_var_name_rejected(name):
    with pytest.raises(ValueError, match=r"env_vars\[0\]"):
        build_installer_plan(_spec(env_vars=[name]))


@pytest.mark.parametrize("scope", ["", "read", "Feeds:read", "feeds:", ":read", "feeds:read:all", "feeds read"])
def test_invalid_scope_rejected(scope):
    with pytest.raises(ValueError, match=r"scopes\[0\]"):
        build_installer_plan(_spec(scopes=[scope]))


@pytest.mark.parametrize("key", ["env_vars", "scopes"])
@pytest.mark.parametrize("value", ["NOT_A_LIST", b"bytes", None, 3, {"A": 1}])
def test_non_sequence_lists_rejected(key, value):
    with pytest.raises(TypeError, match=key):
        build_installer_plan(_spec(**{key: value}))


def test_non_string_list_items_rejected():
    with pytest.raises(TypeError, match=r"env_vars\[1\]"):
        build_installer_plan(_spec(env_vars=["OK_VAR", 7]))
    with pytest.raises(TypeError, match=r"scopes\[0\]"):
        build_installer_plan(_spec(scopes=[None]))


def test_duplicate_list_items_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        build_installer_plan(_spec(env_vars=["A_VAR", "A_VAR"]))
    with pytest.raises(ValueError, match="duplicate"):
        build_installer_plan(_spec(scopes=["feeds:read", "feeds:read"]))
