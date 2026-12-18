import base64
import copy
import hashlib
import json

import pytest

from subnet_contracts.bundle_verify import (
    BUNDLE_SCHEMA_VERSION,
    build_evidence_bundle,
    verify_evidence_bundle,
)

CREATED_AT = "2026-01-01T00:00:00Z"
ARTIFACTS = {
    "report.json": b'{"ok":true}',
    "logs/run.txt": b"line one\nline two\n",
    "empty.bin": b"",
}


def _bundle(artifacts=None):
    return build_evidence_bundle(ARTIFACTS if artifacts is None else artifacts, created_at=CREATED_AT)


def test_build_shape_and_leaf_hashes():
    bundle = _bundle()
    assert bundle["schema_version"] == BUNDLE_SCHEMA_VERSION
    assert bundle["created_at"] == CREATED_AT
    assert [entry["name"] for entry in bundle["manifest"]] == sorted(ARTIFACTS)
    for entry in bundle["manifest"]:
        content = ARTIFACTS[entry["name"]]
        assert entry["sha256"] == hashlib.sha256(content).hexdigest()
        assert entry["size_bytes"] == len(content)
        assert base64.b64decode(bundle["artifacts"][entry["name"]]) == content
    assert len(bundle["root_sha256"]) == 64


def test_bundle_is_json_serializable_and_roundtrips():
    bundle = _bundle()
    restored = json.loads(json.dumps(bundle))
    assert restored == bundle
    assert verify_evidence_bundle(restored)["valid"] is True


def test_root_is_deterministic_and_order_independent():
    reversed_artifacts = dict(reversed(list(ARTIFACTS.items())))
    assert _bundle()["root_sha256"] == _bundle(reversed_artifacts)["root_sha256"]
    assert _bundle() == _bundle()


def test_root_independent_of_created_at():
    other = build_evidence_bundle(ARTIFACTS, created_at="2030-12-31T23:59:59Z")
    assert other["root_sha256"] == _bundle()["root_sha256"]


def test_root_changes_with_content_or_name():
    base = _bundle()["root_sha256"]
    changed_content = dict(ARTIFACTS, **{"report.json": b'{"ok":false}'})
    renamed = {("renamed.json" if k == "report.json" else k): v for k, v in ARTIFACTS.items()}
    assert _bundle(changed_content)["root_sha256"] != base
    assert _bundle(renamed)["root_sha256"] != base


def test_root_differs_for_swapped_contents():
    a = _bundle({"a": b"one", "b": b"two"})["root_sha256"]
    b = _bundle({"a": b"two", "b": b"one"})["root_sha256"]
    assert a != b


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 8, 9])
def test_various_tree_sizes_verify(count):
    artifacts = {f"artifact-{i:02d}": bytes([i]) * i for i in range(count)}
    result = verify_evidence_bundle(_bundle(artifacts))
    assert result["valid"] is True
    assert result["errors"] == []


def test_verify_happy_path():
    bundle = _bundle()
    result = verify_evidence_bundle(bundle)
    assert result == {
        "valid": True,
        "root_sha256": bundle["root_sha256"],
        "modified": [],
        "missing": [],
        "unexpected": [],
        "errors": [],
    }


def test_bytearray_content_accepted():
    bundle = _bundle({"a": bytearray(b"data")})
    assert bundle["manifest"][0]["sha256"] == hashlib.sha256(b"data").hexdigest()
    assert verify_evidence_bundle(bundle)["valid"] is True


def test_detects_modified_artifact():
    bundle = _bundle()
    bundle["artifacts"]["report.json"] = base64.b64encode(b'{"ok":false}').decode("ascii")
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["modified"] == ["report.json"]
    assert result["missing"] == []


def test_detects_appended_bytes_on_empty_artifact():
    bundle = _bundle()
    bundle["artifacts"]["empty.bin"] = base64.b64encode(b"x").decode("ascii")
    assert verify_evidence_bundle(bundle)["modified"] == ["empty.bin"]


def test_detects_undecodable_artifact():
    bundle = _bundle()
    bundle["artifacts"]["report.json"] = "not base64!!"
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["modified"] == ["report.json"]


def test_detects_missing_artifact():
    bundle = _bundle()
    del bundle["artifacts"]["logs/run.txt"]
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["missing"] == ["logs/run.txt"]
    assert result["modified"] == []


def test_detects_unexpected_artifact():
    bundle = _bundle()
    bundle["artifacts"]["extra.txt"] = base64.b64encode(b"extra").decode("ascii")
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["unexpected"] == ["extra.txt"]


def test_detects_manifest_entry_tampering_via_root():
    bundle = _bundle()
    forged = b'{"ok":false}'
    bundle["artifacts"]["report.json"] = base64.b64encode(forged).decode("ascii")
    entry = next(e for e in bundle["manifest"] if e["name"] == "report.json")
    entry["sha256"] = hashlib.sha256(forged).hexdigest()
    entry["size_bytes"] = len(forged)
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["modified"] == []
    assert result["root_sha256"] != bundle["root_sha256"]
    assert any("root_sha256" in error for error in result["errors"])


def test_detects_removed_manifest_entry_and_artifact():
    bundle = _bundle()
    bundle["manifest"] = [e for e in bundle["manifest"] if e["name"] != "empty.bin"]
    del bundle["artifacts"]["empty.bin"]
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert any("root_sha256" in error for error in result["errors"])


def test_detects_tampered_root():
    bundle = _bundle()
    bundle["root_sha256"] = "0" * 64
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["root_sha256"] == _bundle()["root_sha256"]


def test_reports_multiple_problems_sorted():
    bundle = _bundle()
    del bundle["artifacts"]["report.json"]
    del bundle["artifacts"]["empty.bin"]
    bundle["artifacts"]["logs/run.txt"] = base64.b64encode(b"changed").decode("ascii")
    result = verify_evidence_bundle(bundle)
    assert result["missing"] == ["empty.bin", "report.json"]
    assert result["modified"] == ["logs/run.txt"]
    assert len(result["errors"]) == 3


def test_verify_does_not_mutate_bundle():
    bundle = _bundle()
    snapshot = copy.deepcopy(bundle)
    verify_evidence_bundle(bundle)
    assert bundle == snapshot


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.update(schema_version="other.v1"),
        lambda b: b.update(manifest=[]),
        lambda b: b.update(manifest="nope"),
        lambda b: b.update(artifacts=[]),
        lambda b: b["manifest"][0].pop("sha256"),
        lambda b: b["manifest"][0].update(size_bytes=-1),
        lambda b: b["manifest"][0].update(size_bytes=True),
        lambda b: b["manifest"][0].update(sha256="abc"),
        lambda b: b["manifest"][0].update(sha256="z" * 64),
        lambda b: b["manifest"][0].update(name=""),
        lambda b: b["manifest"].append(dict(b["manifest"][0])),
    ],
)
def test_malformed_bundles_are_invalid_without_raising(mutate):
    bundle = _bundle()
    mutate(bundle)
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["root_sha256"] is None
    assert result["errors"]


@pytest.mark.parametrize("bundle", [None, "bundle", 42, []])
def test_non_object_bundle_is_invalid(bundle):
    result = verify_evidence_bundle(bundle)
    assert result["valid"] is False
    assert result["errors"] == ["bundle: must be an object"]


def test_build_rejects_empty_artifacts():
    with pytest.raises(ValueError):
        build_evidence_bundle({}, created_at=CREATED_AT)


def test_build_rejects_empty_name():
    with pytest.raises(ValueError):
        build_evidence_bundle({"": b"x"}, created_at=CREATED_AT)


@pytest.mark.parametrize(
    "artifacts",
    [
        {1: b"x"},
        {"a": "text"},
        {"a": None},
        [("a", b"x")],
    ],
)
def test_build_rejects_bad_types(artifacts):
    with pytest.raises(TypeError):
        build_evidence_bundle(artifacts, created_at=CREATED_AT)


def test_build_rejects_non_string_created_at():
    with pytest.raises(TypeError):
        build_evidence_bundle(ARTIFACTS, created_at=1700000000)


def test_created_at_is_keyword_only():
    with pytest.raises(TypeError):
        build_evidence_bundle(ARTIFACTS, CREATED_AT)
