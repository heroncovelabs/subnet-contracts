import pytest

from subnet_contracts.contract_diff_md import render_manifest_diff_markdown
from subnet_contracts.manifest import diff_manifests


def _manifest(**overrides):
    doc = {
        "schema_version": "1.0.0",
        "netuid": 21,
        "capability_class": "inference",
        "auth_mode": "hotkey_signature",
        "endpoints": [{"name": "generate", "path": "/generate", "streaming": True}],
        "error_codes": ["RATE_LIMITED"],
    }
    doc.update(overrides)
    return doc


FULL_DIFF = {
    "from_version": "1.4.0",
    "to_version": "2.0.0",
    "added": ["rerank", {"name": "embed", "description": "Dense vectors"}],
    "removed": [{"name": "classify", "breaking": True}],
    "changed": [
        {"name": "generate.path", "before": "/gen", "after": "/generate", "breaking": True},
        {"name": "generate.max_tokens", "before": 512, "after": 1024},
    ],
    "breaking": ["Clients calling /gen must switch to /generate."],
    "migration_steps": ["Update the generate path.", "Stop calling classify."],
}


def test_full_diff_renders_expected_markdown():
    assert render_manifest_diff_markdown(FULL_DIFF) == "\n".join([
        "# Contract Diff",
        "",
        "From: 1.4.0 | To: 2.0.0",
        "",
        "- Added: 2",
        "- Removed: 1",
        "- Changed: 2",
        "- Breaking alerts: 1",
        "",
        "## Breaking changes",
        "",
        "> [!WARNING]",
        "> 1 breaking change may require client updates.",
        "",
        "- Clients calling /gen must switch to /generate.",
        "",
        "## Added capabilities",
        "",
        "- embed — Dense vectors",
        "- rerank",
        "",
        "## Removed capabilities",
        "",
        "- classify **(breaking)**",
        "",
        "## Changed capabilities",
        "",
        "- generate.max\\_tokens: 512 → 1024",
        "- generate.path: /gen → /generate **(breaking)**",
        "",
        "## Migration steps",
        "",
        "1. Update the generate path.",
        "2. Stop calling classify.",
        "",
    ])


def test_output_is_deterministic_regardless_of_capability_order():
    shuffled = dict(FULL_DIFF, added=list(reversed(FULL_DIFF["added"])),
                    changed=list(reversed(FULL_DIFF["changed"])))
    assert render_manifest_diff_markdown(shuffled) == render_manifest_diff_markdown(FULL_DIFF)


def test_custom_title_is_escaped():
    out = render_manifest_diff_markdown({}, title="Subnet #21 *v2*")
    assert out.splitlines()[0] == "# Subnet \\#21 \\*v2\\*"


def test_empty_diff_reports_no_changes():
    assert render_manifest_diff_markdown({}) == "\n".join([
        "# Contract Diff",
        "",
        "- Added: 0",
        "- Removed: 0",
        "- Changed: 0",
        "- Breaking alerts: 0",
        "",
        "No contract changes.",
        "",
    ])


def test_empty_sections_are_omitted():
    out = render_manifest_diff_markdown({"added": ["embed"]})
    assert "## Added capabilities" in out
    for heading in ("Removed", "Changed", "Breaking", "Migration"):
        assert f"## {heading}" not in out
    assert "No contract changes." not in out


def test_only_one_version_is_shown_when_one_given():
    out = render_manifest_diff_markdown({"to_version": "2.0.0"})
    assert "To: 2.0.0" in out
    assert "From:" not in out


def test_multiple_breaking_alerts_use_plural_and_keep_order():
    out = render_manifest_diff_markdown({"breaking": ["second", "first"]})
    assert "> 2 breaking changes may require client updates." in out
    assert out.index("- second") < out.index("- first")


def test_migration_steps_keep_given_order():
    out = render_manifest_diff_markdown({"migration_steps": ["b", "a", "c"]})
    assert "1. b\n2. a\n3. c\n" in out


def test_changed_entry_with_missing_side_and_structured_values():
    out = render_manifest_diff_markdown({
        "changed": [
            {"name": "limits", "before": {"rps": 5, "burst": 10}, "after": None},
            {"name": "streaming", "after": True},
        ],
    })
    assert '- limits: {"burst": 10, "rps": 5} → null' in out
    assert "- streaming: (unset) → true" in out


def test_untrusted_text_is_single_line_and_escaped():
    out = render_manifest_diff_markdown({
        "added": [{"name": "evil|cap", "description": "line one\n## injected"}],
        "migration_steps": ["Run `rm`\n\n# heading"],
    })
    assert "- evil\\|cap — line one \\#\\# injected" in out
    assert "1. Run \\`rm\\` \\# heading" in out
    assert "\n## injected" not in out
    assert "\n# heading" not in out


def test_accepts_diff_manifests_entries():
    before = _manifest()
    after = _manifest(
        endpoints=[{"name": "embed", "path": "/embed", "streaming": False}],
        error_codes=["RATE_LIMITED", "TIMEOUT"],
    )
    changes = diff_manifests(before, after)
    diff = {
        "added": [c for c in changes if c["change"] == "added"],
        "removed": [c for c in changes if c["change"] == "removed"],
    }
    out = render_manifest_diff_markdown(diff)
    assert "- endpoints.embed: null → " in out
    assert "- error\\_codes.TIMEOUT: null → TIMEOUT" in out
    assert "- endpoints.generate: " in out
    assert out.count("**(breaking)**") == 1


def test_input_is_not_mutated():
    diff = {"added": [{"name": "b"}, {"name": "a"}]}
    render_manifest_diff_markdown(diff)
    assert diff == {"added": [{"name": "b"}, {"name": "a"}]}


@pytest.mark.parametrize("value", [None, [], "added", 3])
def test_non_mapping_diff_is_rejected(value):
    with pytest.raises(TypeError, match="diff_dict"):
        render_manifest_diff_markdown(value)


def test_unknown_key_is_rejected():
    with pytest.raises(ValueError, match="unsupported keys"):
        render_manifest_diff_markdown({"addded": ["x"]})


@pytest.mark.parametrize(
    ("diff", "label"),
    [
        ({"added": "embed"}, "added: must be a list"),
        ({"removed": [3]}, r"removed\[0\]: must be a string or an object"),
        ({"added": [""]}, r"added\[0\]"),
        ({"changed": [{"before": 1}]}, r"changed\[0\]\.name"),
        ({"changed": [{"name": "x", "breaking": "yes"}]}, r"changed\[0\]\.breaking"),
        ({"added": [{"name": "x", "description": 5}]}, r"added\[0\]\.description"),
        ({"breaking": ["ok", None]}, r"breaking\[1\]"),
        ({"migration_steps": ["  "]}, r"migration_steps\[0\]"),
        ({"from_version": 2}, "from_version"),
    ],
)
def test_malformed_entries_are_rejected(diff, label):
    with pytest.raises(ValueError, match=label):
        render_manifest_diff_markdown(diff)


@pytest.mark.parametrize(
    "diff",
    [{"hunter2": []}, {"added": [{"name": "hunter2", "breaking": "hunter2"}]}],
)
def test_error_messages_do_not_echo_values(diff):
    with pytest.raises(ValueError) as excinfo:
        render_manifest_diff_markdown(diff)
    assert "hunter2" not in str(excinfo.value)


def test_blank_title_is_rejected():
    with pytest.raises(ValueError, match="title"):
        render_manifest_diff_markdown({}, title=" ")
