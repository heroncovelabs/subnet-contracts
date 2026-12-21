import copy
import hashlib

import pytest

from subnet_contracts.teutonic_replay_manifest_lint import (
    MAX_SEED,
    REPLAY_MANIFEST_SCHEMA,
    LintFinding,
    LintReport,
    lint_replay_manifest,
)

FIXTURE_BYTES = b'{"sample":1}\n'
FIXTURE_SHA = hashlib.sha256(FIXTURE_BYTES).hexdigest()
CONTENTS = {"fixtures/batch.jsonl": FIXTURE_BYTES}


def _manifest():
    return {
        "schema_version": REPLAY_MANIFEST_SCHEMA,
        "netuid": 3,
        "runs": [
            {
                "id": "eval-001",
                "seed": 1234,
                "fixtures": [
                    {"path": "fixtures/batch.jsonl", "sha256": FIXTURE_SHA, "immutable": True}
                ],
                "command": ["python", "-m", "teutonic.replay", "--seed", "1234", "--deterministic"],
            }
        ],
    }


def _run(manifest):
    return manifest["runs"][0]


def test_valid_manifest_is_ok():
    report = lint_replay_manifest(_manifest(), CONTENTS)
    assert report.ok
    assert report.findings == ()
    assert report.to_dict() == {"ok": True, "findings": []}


def test_valid_without_contents_and_equals_seed_form():
    manifest = _manifest()
    _run(manifest)["command"] = ["teutonic-replay", "--seed=1234", "--deterministic"]
    assert lint_replay_manifest(manifest).ok


def test_lint_does_not_mutate_and_is_deterministic():
    manifest = _manifest()
    _run(manifest)["seed"] = "1234"
    _run(manifest)["fixtures"][0]["immutable"] = False
    before = copy.deepcopy(manifest)
    first = lint_replay_manifest(manifest)
    assert lint_replay_manifest(manifest) == first
    assert manifest == before
    assert list(first.findings) == sorted(first.findings)


@pytest.mark.parametrize("manifest", [None, [], "manifest", 3])
def test_non_mapping_manifest(manifest):
    report = lint_replay_manifest(manifest)
    assert report.codes == ("manifest.type",)
    assert not report.ok


def test_schema_and_netuid():
    manifest = _manifest()
    manifest["schema_version"] = "sn3.teutonic-replay-manifest.v0"
    manifest["netuid"] = True
    assert set(lint_replay_manifest(manifest).codes) == {"manifest.schema", "manifest.netuid"}
    manifest = _manifest()
    manifest["netuid"] = 4
    assert lint_replay_manifest(manifest).codes == ("manifest.netuid",)


@pytest.mark.parametrize("runs", [None, [], {}, "eval-001"])
def test_runs_must_be_non_empty_list(runs):
    manifest = _manifest()
    manifest["runs"] = runs
    assert lint_replay_manifest(manifest).codes == ("manifest.runs",)


def test_run_type_and_ids():
    manifest = _manifest()
    manifest["runs"].append("not-a-run")
    manifest["runs"].append(copy.deepcopy(_run(manifest)))
    blank = copy.deepcopy(_run(manifest))
    blank["id"] = "  "
    manifest["runs"].append(blank)
    report = lint_replay_manifest(manifest)
    assert report.findings == (
        LintFinding("$.runs[1]", "run.type", "run must be an object"),
        LintFinding("$.runs[2].id", "run.duplicate", "duplicate run id eval-001"),
        LintFinding("$.runs[3].id", "run.id", "id must be a non-empty string"),
    )


@pytest.mark.parametrize(
    ("seed", "code"),
    [
        (None, "seed.missing"),
        ("1234", "seed.type"),
        (True, "seed.type"),
        (12.0, "seed.type"),
        (-1, "seed.range"),
        (MAX_SEED + 1, "seed.range"),
    ],
)
def test_unpinned_seed(seed, code):
    manifest = _manifest()
    _run(manifest)["seed"] = seed
    assert lint_replay_manifest(manifest).codes == (code,)


def test_missing_seed_key():
    manifest = _manifest()
    del _run(manifest)["seed"]
    assert lint_replay_manifest(manifest).codes == ("seed.missing",)


@pytest.mark.parametrize("seed", [0, MAX_SEED])
def test_seed_bounds_accepted(seed):
    manifest = _manifest()
    _run(manifest)["seed"] = seed
    _run(manifest)["command"] = ["replay", f"--seed={seed}", "--deterministic"]
    assert lint_replay_manifest(manifest).ok


@pytest.mark.parametrize(
    ("command", "code"),
    [
        (["replay", "--deterministic"], "command.seed_missing"),
        (["replay", "--deterministic", "--seed"], "command.seed_mismatch"),
        (["replay", "--seed", "99", "--deterministic"], "command.seed_mismatch"),
        (["replay", "--seed=1234", "--seed", "1234", "--deterministic"], "command.seed_repeated"),
        (["replay", "--seed", "1234"], "command.flag_missing"),
        (["replay", "--seed", "1234", "--deterministic", "--shuffle"], "command.flag_forbidden"),
        (
            ["replay", "--seed", "1234", "--deterministic", "--random-seed=7"],
            "command.flag_forbidden",
        ),
        ([], "command.type"),
        ("replay --seed 1234 --deterministic", "command.type"),
        (["replay", "", "--seed", "1234", "--deterministic"], "command.argument"),
        (["replay", 1234, "--deterministic"], "command.argument"),
    ],
)
def test_command_flags(command, code):
    manifest = _manifest()
    _run(manifest)["command"] = command
    assert lint_replay_manifest(manifest).codes == (code,)


def test_seed_presence_checked_even_when_seed_invalid():
    manifest = _manifest()
    _run(manifest)["seed"] = "random"
    _run(manifest)["command"] = ["replay", "--deterministic"]
    assert lint_replay_manifest(manifest).codes == ("command.seed_missing", "seed.type")


@pytest.mark.parametrize("fixtures", [None, [], {"path": "x"}])
def test_fixtures_must_be_non_empty_list(fixtures):
    manifest = _manifest()
    _run(manifest)["fixtures"] = fixtures
    assert lint_replay_manifest(manifest).codes == ("fixtures.type",)


def test_fixture_entry_type():
    manifest = _manifest()
    _run(manifest)["fixtures"].append("fixtures/other.jsonl")
    assert lint_replay_manifest(manifest).findings == (
        LintFinding("$.runs[0].fixtures[1]", "fixture.type", "fixture must be an object"),
    )


@pytest.mark.parametrize(
    "path", ["", "/abs/batch.jsonl", "../batch.jsonl", "a/./b", "a//b", "a\\b", None, 5]
)
def test_unsafe_fixture_path(path):
    manifest = _manifest()
    _run(manifest)["fixtures"][0]["path"] = path
    assert lint_replay_manifest(manifest, CONTENTS).codes == ("fixture.path",)


def test_duplicate_fixture_path():
    manifest = _manifest()
    _run(manifest)["fixtures"].append(dict(_run(manifest)["fixtures"][0]))
    assert lint_replay_manifest(manifest).codes == ("fixture.duplicate",)


@pytest.mark.parametrize("immutable", [False, None, 1, "true"])
def test_fixture_must_be_immutable(immutable):
    manifest = _manifest()
    _run(manifest)["fixtures"][0]["immutable"] = immutable
    assert lint_replay_manifest(manifest).codes == ("fixture.mutable",)


@pytest.mark.parametrize("digest", [None, "", FIXTURE_SHA.upper(), FIXTURE_SHA[:-1], "g" * 64])
def test_malformed_checksum(digest):
    manifest = _manifest()
    _run(manifest)["fixtures"][0]["sha256"] = digest
    assert lint_replay_manifest(manifest, CONTENTS).codes == ("fixture.checksum",)


def test_checksum_mismatch_and_missing_content():
    manifest = _manifest()
    report = lint_replay_manifest(manifest, {"fixtures/batch.jsonl": b"tampered"})
    assert report.codes == ("fixture.checksum_mismatch",)
    assert lint_replay_manifest(manifest, {}).codes == ("fixture.content_missing",)


def test_bytearray_contents_accepted():
    contents = {"fixtures/batch.jsonl": bytearray(FIXTURE_BYTES)}
    assert lint_replay_manifest(_manifest(), contents).ok


@pytest.mark.parametrize("contents", [[("fixtures/batch.jsonl", FIXTURE_BYTES)], {1: b"x"}, {"a": "x"}])
def test_bad_fixture_contents_raises(contents):
    with pytest.raises(TypeError):
        lint_replay_manifest(_manifest(), contents)


def test_report_serialisation_and_ordering():
    manifest = _manifest()
    manifest["netuid"] = 1
    _run(manifest)["fixtures"][0]["immutable"] = False
    report = lint_replay_manifest(manifest)
    assert isinstance(report, LintReport)
    assert report.to_dict() == {
        "ok": False,
        "findings": [
            {"path": "$.netuid", "code": "manifest.netuid", "message": "netuid must be 3"},
            {
                "path": "$.runs[0].fixtures[0].immutable",
                "code": "fixture.mutable",
                "message": "fixture must be immutable",
            },
        ],
    }
