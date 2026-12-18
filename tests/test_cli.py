"""Deterministic tests for the subnet-contracts command-line interface."""
import dataclasses
import json
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts import build_envelope
from subnet_contracts.cli import main

ATOM = {"atom": "http://www.w3.org/2005/Atom"}


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def snapshot(items, **overrides):
    values = {
        "source_url": "https://records.example.gov/agenda",
        "retrieved_at": "2026-03-01T00:00:00Z",
        "record_id": "agenda-1",
        "body_sha256": "a" * 64,
        "items": items,
    }
    values.update(overrides)
    return values


@pytest.fixture
def snapshots(tmp_path):
    before = write_json(
        tmp_path / "before.json",
        snapshot({"alpha": {"title": "Before"}, "gone": {"title": "Gone"}}),
    )
    after = write_json(
        tmp_path / "after.json",
        snapshot(
            {"alpha": {"title": "After"}},
            retrieved_at="2026-03-02T00:00:00Z",
            body_sha256="b" * 64,
        ),
    )
    return before, after


@pytest.fixture
def diff_file(tmp_path, snapshots, capsys):
    assert main(["diff-governance", *snapshots]) == 1
    path = tmp_path / "diff.json"
    path.write_text(capsys.readouterr().out, encoding="utf-8")
    return str(path)


@pytest.fixture
def accessibility_file(tmp_path):
    return write_json(
        tmp_path / "accessibility.json",
        {
            "jurisdiction_id": "springfield",
            "jurisdiction_kind": "municipality",
            "observations": [
                {
                    "verified": True,
                    "observed_at": "2026-03-01T00:00:00Z",
                    "evidence_url": "https://records.example.gov/r/1",
                    "machine_readable": True,
                    "complete": False,
                }
            ],
        },
    )


# validate-envelope


def envelope_files(tmp_path, payload=b'{"ok":true}', **overrides):
    envelope = dataclasses.asdict(
        build_envelope(payload, media_type="application/json", storage_uri="hippius://b/o")
    )
    envelope.update(overrides)
    payload_path = tmp_path / "payload.bin"
    payload_path.write_bytes(payload)
    return write_json(tmp_path / "envelope.json", envelope), str(payload_path)


def test_validate_envelope_accepts_matching_payload(tmp_path, capsys):
    envelope, payload = envelope_files(tmp_path)
    assert main(["validate-envelope", envelope, payload]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["valid"] is True
    assert report["size_bytes"] == len(b'{"ok":true}')


def test_validate_envelope_rejects_tampered_payload(tmp_path, capsys):
    envelope, payload = envelope_files(tmp_path)
    (tmp_path / "payload.bin").write_bytes(b'{"ok":false}')
    assert main(["validate-envelope", envelope, payload]) == 1
    assert json.loads(capsys.readouterr().out)["valid"] is False


def test_validate_envelope_rejects_size_mismatch(tmp_path, capsys):
    envelope, payload = envelope_files(tmp_path, size_bytes=1)
    assert main(["validate-envelope", envelope, payload]) == 1


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"size_bytes": "11"}, "size_bytes must be of type int"),
        ({"size_bytes": True}, "size_bytes must be of type int"),
        ({"sha256": None}, "sha256 must be of type str"),
        ({"schema_version": "v0"}, "unsupported schema_version"),
        ({"extra": 1}, "unknown fields: extra"),
    ],
)
def test_validate_envelope_rejects_malformed_envelope(tmp_path, capsys, overrides, message):
    envelope, payload = envelope_files(tmp_path, **overrides)
    assert main(["validate-envelope", envelope, payload]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err


def test_validate_envelope_reports_missing_fields(tmp_path, capsys):
    envelope = write_json(tmp_path / "envelope.json", {"sha256": "0" * 64})
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"")
    assert main(["validate-envelope", envelope, str(payload)]) == 2
    assert "missing fields" in capsys.readouterr().err


def test_validate_envelope_rejects_non_object_and_invalid_json(tmp_path, capsys):
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"")
    listed = write_json(tmp_path / "list.json", [])
    assert main(["validate-envelope", listed, str(payload)]) == 2
    assert "must contain a JSON object" in capsys.readouterr().err
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert main(["validate-envelope", str(broken), str(payload)]) == 2
    assert "invalid JSON" in capsys.readouterr().err


def test_validate_envelope_missing_payload_file(tmp_path, capsys):
    envelope, _ = envelope_files(tmp_path)
    assert main(["validate-envelope", envelope, str(tmp_path / "absent")]) == 2
    assert capsys.readouterr().err.startswith("subnet-contracts: error:")


# diff-governance


def test_diff_governance_reports_changes(snapshots, capsys):
    assert main(["diff-governance", *snapshots]) == 1
    result = json.loads(capsys.readouterr().out)
    assert [(c["kind"], c["record_id"]) for c in result["changes"]] == [
        ("modified", "alpha"),
        ("removed", "gone"),
    ]
    assert result["incomplete_fetch"] is False


def test_diff_governance_without_changes_exits_zero(snapshots, capsys):
    before, _ = snapshots
    assert main(["diff-governance", before, before]) == 0
    assert json.loads(capsys.readouterr().out)["changes"] == []


def test_diff_governance_incomplete_fetch_suppresses_removals(snapshots, capsys):
    assert main(["diff-governance", *snapshots, "--incomplete-fetch"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["incomplete_fetch"] is True
    assert [c["kind"] for c in result["changes"]] == ["modified"]


def test_diff_governance_output_is_deterministic(snapshots, capsys):
    main(["diff-governance", *snapshots])
    first = capsys.readouterr().out
    main(["diff-governance", *snapshots])
    assert capsys.readouterr().out == first


def test_diff_governance_rejects_invalid_snapshot(tmp_path, snapshots, capsys):
    bad = write_json(tmp_path / "bad.json", snapshot({}, body_sha256="nothex"))
    assert main(["diff-governance", snapshots[0], bad]) == 2
    assert "body_sha256" in capsys.readouterr().err


def test_diff_governance_rejects_missing_snapshot_field(tmp_path, snapshots, capsys):
    partial = snapshot({})
    del partial["items"]
    bad = write_json(tmp_path / "bad.json", partial)
    assert main(["diff-governance", bad, snapshots[1]]) == 2
    assert "missing fields: items" in capsys.readouterr().err


# render-report


def test_render_report_defaults_to_html(diff_file, capsys):
    assert main(["render-report", diff_file]) == 0
    out = capsys.readouterr().out
    assert out.startswith("<!doctype html>")
    assert "<script" not in out


def test_render_report_html_with_accessibility_and_title(
    diff_file, accessibility_file, capsys
):
    argv = [
        "render-report", diff_file, "--format", "html",
        "--accessibility", accessibility_file, "--title", "Council <report>",
    ]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "<title>Council &lt;report&gt;</title>" in out
    assert "springfield" in out


def test_render_report_atom_is_well_formed(diff_file, accessibility_file, capsys):
    argv = [
        "render-report", diff_file, "--format", "atom",
        "--accessibility", accessibility_file,
    ]
    assert main(argv) == 0
    feed = ET.fromstring(capsys.readouterr().out.encode("utf-8"))
    assert len(feed.findall("atom:entry", ATOM)) == 2
    assert "springfield" in feed.find("atom:subtitle", ATOM).text


def test_render_report_json_includes_profile(diff_file, accessibility_file, capsys):
    argv = [
        "render-report", diff_file, "--format", "json",
        "--accessibility", accessibility_file,
    ]
    assert main(argv) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["diff"]["changes"]) == 2
    profile = report["accessibility"]
    assert profile["jurisdiction_id"] == "springfield"
    scores = {d["name"]: d for d in profile["dimensions"]}
    assert scores["machine_readability"]["ratio"] == 1.0
    assert scores["completeness"]["ratio"] == 0.0
    assert scores["timeliness"]["status"] == "unknown"


def test_render_report_json_without_profile(diff_file, capsys):
    assert main(["render-report", diff_file, "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["accessibility"] is None


@pytest.mark.parametrize("fmt", ["json", "html", "atom"])
def test_render_report_writes_output_file(tmp_path, diff_file, capsys, fmt):
    output = tmp_path / f"report.{fmt}"
    assert main(["render-report", diff_file, "--format", fmt, "--output", str(output)]) == 0
    assert capsys.readouterr().out == ""
    written = output.read_text(encoding="utf-8")
    main(["render-report", diff_file, "--format", fmt])
    assert capsys.readouterr().out == written


@pytest.mark.parametrize("fmt", ["json", "html", "atom"])
def test_render_report_rejects_malformed_diff(tmp_path, capsys, fmt):
    bad = write_json(tmp_path / "diff.json", {"changes": "nope"})
    assert main(["render-report", bad, "--format", fmt]) == 2
    assert "diff_result.changes" in capsys.readouterr().err


def test_render_report_rejects_invalid_accessibility(tmp_path, diff_file, capsys):
    bad = write_json(
        tmp_path / "a.json",
        {"jurisdiction_id": "jane-doe", "jurisdiction_kind": "person", "observations": []},
    )
    assert main(["render-report", diff_file, "--accessibility", bad]) == 2
    assert "jurisdiction_kind" in capsys.readouterr().err


def test_render_report_rejects_non_list_observations(tmp_path, diff_file, capsys):
    bad = write_json(
        tmp_path / "a.json",
        {"jurisdiction_id": "x", "jurisdiction_kind": "county", "observations": {}},
    )
    assert main(["render-report", diff_file, "--accessibility", bad]) == 2
    assert "observations must be a list" in capsys.readouterr().err


def test_render_report_rejects_blank_title(diff_file, capsys):
    assert main(["render-report", diff_file, "--title", " "]) == 2
    assert "title" in capsys.readouterr().err


def test_render_report_unwritable_output(tmp_path, diff_file, capsys):
    target = tmp_path / "missing-dir" / "report.html"
    assert main(["render-report", diff_file, "--output", str(target)]) == 2
    assert "error" in capsys.readouterr().err


# usage


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["unknown"],
        ["validate-envelope"],
        ["render-report", "diff.json", "--format", "pdf"],
    ],
)
def test_usage_errors_exit_two(argv, capsys):
    assert main(argv) == 2
    assert "usage:" in capsys.readouterr().err


def test_help_exits_zero(capsys):
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    for command in ("validate-envelope", "diff-governance", "render-report"):
        assert command in out
