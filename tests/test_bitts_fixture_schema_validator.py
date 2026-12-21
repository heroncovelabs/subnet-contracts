import copy

import pytest

from subnet_contracts.bitts_fixture_schema_validator import (
    FixtureIssue,
    compute_fixture_sha256,
    validate_fixture,
)


def _fixture(**overrides):
    fixture = {
        "fixture_id": "sn114-graded-001",
        "schema_version": 1,
        "netuid": 114,
        "repo_visibility": "public repo",
        "created_at": "2026-01-15T12:00:00Z",
        "task": {"prompt": "Add a pure function.", "files": ["src/example.py"]},
        "verification": {
            "command": ["python", "-m", "pytest", "-q", "tests/test_example.py"],
            "timeout_s": 300,
            "env": {"PYTHONHASHSEED": "0"},
        },
    }
    fixture.update(overrides)
    fixture["fixture_sha256"] = compute_fixture_sha256(fixture)
    return fixture


def _with_command(command):
    verification = dict(_fixture()["verification"], command=command)
    return _fixture(verification=verification)


def _paths(report):
    return [issue.path for issue in report.issues]


def test_valid_fixture_passes():
    report = validate_fixture(_fixture())
    assert report.valid
    assert report.issues == ()
    assert report.fixture_id == "sn114-graded-001"


def test_private_repo_visibility_is_accepted():
    assert validate_fixture(_fixture(repo_visibility="private repo")).valid


def test_hash_is_independent_of_key_order():
    fixture = _fixture()
    reordered = dict(reversed(list(fixture.items())))
    assert compute_fixture_sha256(reordered) == fixture["fixture_sha256"]
    assert validate_fixture(reordered).valid


def test_hash_ignores_declared_hash_field():
    fixture = _fixture()
    assert compute_fixture_sha256(fixture) == compute_fixture_sha256(
        dict(fixture, fixture_sha256="0" * 64)
    )


def test_hash_mismatch_after_tampering():
    fixture = _fixture()
    fixture["task"] = {"prompt": "tampered"}
    report = validate_fixture(fixture)
    assert not report.valid
    assert report.issues[0].path == "fixture_sha256"
    assert report.issues[0].message.startswith("mismatch: computed ")


@pytest.mark.parametrize("declared", ["", "ABC", "A" * 64, "g" * 64, 123, None])
def test_malformed_hash_is_rejected(declared):
    report = validate_fixture(dict(_fixture(), fixture_sha256=declared))
    assert report.issues == (
        FixtureIssue("fixture_sha256", "must be 64 lowercase hex characters"),
    )


def test_non_canonical_body_is_reported():
    fixture = dict(_fixture(), task={"score": float("nan")})
    fixture["fixture_sha256"] = "0" * 64
    report = validate_fixture(fixture)
    assert FixtureIssue("fixture_sha256", "fixture body is not canonical JSON") in report.issues


def test_non_mapping_fixture():
    for value in (None, [], "fixture", 7):
        report = validate_fixture(value)
        assert report.fixture_id is None
        assert report.issues == (FixtureIssue("$", "fixture must be a mapping"),)


def test_missing_and_unknown_fields_are_sorted():
    fixture = _fixture()
    del fixture["task"]
    del fixture["created_at"]
    fixture["extra"] = True
    report = validate_fixture(fixture)
    assert FixtureIssue("created_at", "missing required field") in report.issues
    assert FixtureIssue("task", "missing required field") in report.issues
    assert FixtureIssue("extra", "unknown field") in report.issues
    assert list(report.issues) == sorted(report.issues)


def test_empty_mapping_reports_every_required_field():
    report = validate_fixture({})
    assert _paths(report) == [
        "created_at",
        "fixture_id",
        "fixture_sha256",
        "netuid",
        "repo_visibility",
        "schema_version",
        "task",
        "verification",
    ]


@pytest.mark.parametrize(
    "field, value",
    [
        ("fixture_id", ""),
        ("fixture_id", "Upper-Case"),
        ("fixture_id", "-leading-dash"),
        ("fixture_id", "a" * 129),
        ("fixture_id", 42),
        ("schema_version", 2),
        ("schema_version", True),
        ("schema_version", "1"),
        ("netuid", 113),
        ("netuid", True),
        ("repo_visibility", "public"),
        ("repo_visibility", "Public Repo"),
        ("created_at", "2026-01-15"),
        ("created_at", "2026-01-15T12:00:00+00:00"),
        ("created_at", "2026-02-30T12:00:00Z"),
        ("created_at", 1700000000),
        ("task", {}),
        ("task", ["not", "a", "mapping"]),
    ],
)
def test_invalid_metadata_field(field, value):
    report = validate_fixture(_fixture(**{field: value}))
    assert _paths(report) == [field]


def test_non_string_fixture_id_is_not_echoed():
    assert validate_fixture(_fixture(fixture_id=42)).fixture_id is None


def test_fractional_seconds_timestamp_is_accepted():
    assert validate_fixture(_fixture(created_at="2026-01-15T12:00:00.123Z")).valid


def test_verification_must_be_mapping():
    report = validate_fixture(_fixture(verification=["python"]))
    assert report.issues == (FixtureIssue("verification", "must be a mapping"),)


def test_verification_missing_and_unknown_fields():
    report = validate_fixture(_fixture(verification={"command": ["make", "test"], "cwd": "."}))
    assert _paths(report) == [
        "verification.cwd",
        "verification.env",
        "verification.timeout_s",
    ]


@pytest.mark.parametrize("command", ["pytest -q", [], None])
def test_command_must_be_non_empty_argv_list(command):
    report = validate_fixture(_with_command(command))
    assert report.issues == (
        FixtureIssue("verification.command", "must be a non-empty argv list"),
    )


def test_command_argument_count_is_bounded():
    report = validate_fixture(_with_command(["pytest"] + ["-q"] * 64))
    assert report.issues == (
        FixtureIssue("verification.command", "must have at most 64 arguments"),
    )


@pytest.mark.parametrize(
    "command, path, message",
    [
        (["pytest", ""], "verification.command[1]", "must be a non-empty string"),
        (["pytest", 3], "verification.command[1]", "must be a non-empty string"),
        (["pytest", "-q\n"], "verification.command[1]", "must not contain control characters"),
        (["pytest", "a;b"], "verification.command[1]", "must not contain shell metacharacters"),
        (["pytest", "$HOME"], "verification.command[1]", "must not contain shell metacharacters"),
        (["pytest", "a|b"], "verification.command[1]", "must not contain shell metacharacters"),
        (["pytest", "/tmp/x"], "verification.command[1]", "must not reference a host-specific path"),
        (["pytest", "~/x"], "verification.command[1]", "must not reference a host-specific path"),
        (["bash", "run.sh"], "verification.command[0]", "must not invoke a shell interpreter"),
        (["bin/sh", "run.sh"], "verification.command[0]", "must not invoke a shell interpreter"),
        (["curl", "example.invalid"], "verification.command[0]", "must not invoke a network fetcher"),
    ],
)
def test_command_reproducibility_constraints(command, path, message):
    report = validate_fixture(_with_command(command))
    assert report.issues == (FixtureIssue(path, message),)


def test_absolute_shell_path_reports_both_problems():
    report = validate_fixture(_with_command(["/bin/sh", "run.sh"]))
    assert [issue.message for issue in report.issues] == [
        "must not invoke a shell interpreter",
        "must not reference a host-specific path",
    ]


@pytest.mark.parametrize("timeout", [0, -1, 3601, 1.5, True, "300", None])
def test_invalid_timeout(timeout):
    verification = dict(_fixture()["verification"], timeout_s=timeout)
    report = validate_fixture(_fixture(verification=verification))
    assert report.issues == (
        FixtureIssue("verification.timeout_s", "must be an integer between 1 and 3600"),
    )


@pytest.mark.parametrize("timeout", [1, 3600])
def test_timeout_bounds_are_inclusive(timeout):
    verification = dict(_fixture()["verification"], timeout_s=timeout)
    assert validate_fixture(_fixture(verification=verification)).valid


@pytest.mark.parametrize(
    "env, issue",
    [
        (["A=1"], FixtureIssue("verification.env", "must be a mapping of variable name to value")),
        ({"lower": "1"}, FixtureIssue("verification.env", "invalid variable name 'lower'")),
        ({"1ABC": "1"}, FixtureIssue("verification.env", "invalid variable name '1ABC'")),
        (
            {"SEED": 1},
            FixtureIssue("verification.env.SEED", "must be a string without control characters"),
        ),
        (
            {"SEED": "1\n2"},
            FixtureIssue("verification.env.SEED", "must be a string without control characters"),
        ),
    ],
)
def test_invalid_env(env, issue):
    verification = dict(_fixture()["verification"], env=env)
    assert validate_fixture(_fixture(verification=verification)).issues == (issue,)


def test_empty_env_is_accepted():
    verification = dict(_fixture()["verification"], env={})
    assert validate_fixture(_fixture(verification=verification)).valid


def test_validation_is_deterministic_and_does_not_mutate_input():
    fixture = _fixture(netuid=1, repo_visibility="internal", extra=1)
    snapshot = copy.deepcopy(fixture)
    first = validate_fixture(fixture)
    second = validate_fixture(copy.deepcopy(fixture))
    assert first == second
    assert fixture == snapshot
    assert _paths(first) == ["extra", "netuid", "repo_visibility"]
