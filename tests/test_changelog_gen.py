"""Deterministic tests for the Keep-a-Changelog governance renderer."""
import copy
import hashlib
import json
import re

import pytest

import subnet_contracts.changelog_gen as changelog_gen
from subnet_contracts.changelog_gen import render_governance_changelog
from subnet_contracts.finney_governance import diff_finney_snapshots
from subnet_contracts.governance_diff import SourceSnapshot, diff_snapshots


def snapshot(items, **overrides):
    values = {
        "source_url": "https://records.example.gov/agenda",
        "retrieved_at": "2026-03-01T00:00:00Z",
        "record_id": "agenda-1",
        "body_sha256": "a" * 64,
        "items": items,
    }
    values.update(overrides)
    return SourceSnapshot(**values)


def change(kind, record_id="r", field="value", before=None, after=None, **overrides):
    value = {
        "kind": kind,
        "record_id": record_id,
        "field": field,
        "before": before,
        "after": after,
        "source_url": "https://records.example.gov/agenda",
        "observed_at": "2026-03-01T00:00:00Z",
    }
    value.update(overrides)
    return value


def make_diff(changes, *, before=None, after=None, incomplete_fetch=False):
    return {
        "before": before,
        "after": after,
        "incomplete_fetch": incomplete_fetch,
        "changes": changes,
    }


def finney_metadata(block, hash_byte, retrieved_at, body_byte, netuid=7):
    return {
        "source_url": f"finney://netuid/{netuid}/block/{block}/0x{hash_byte * 32}",
        "retrieved_at": retrieved_at,
        "record_id": f"netuid:{netuid}",
        "body_sha256": body_byte * 64,
    }


def finney_diff(
    block,
    retrieved_at,
    changes,
    *,
    hash_byte="cd",
    body_byte="b",
    netuid=7,
    incomplete_fetch=False,
):
    before = finney_metadata(
        block - 1, "ab", "2026-03-01T00:00:00Z", "a", netuid
    )
    after = finney_metadata(block, hash_byte, retrieved_at, body_byte, netuid)
    for entry in changes:
        entry["source_url"] = after["source_url"]
        entry["observed_at"] = after["retrieved_at"]
    return make_diff(
        changes, before=before, after=after, incomplete_fetch=incomplete_fetch
    )


def finney_raw(**overrides):
    base = {
        "netuid": 7,
        "block_number": 4_200_000,
        "block_hash": "0x" + "ab" * 32,
        "timestamp_utc": "2026-12-01T12:00:00Z",
        "tempo": 360,
        "owner_cut_u16": 11_796,
        "emission_weights": {"0": 0.25, "1": 0.75},
        "hyperparameters": {"rho": 10, "kappa": 32_767},
    }
    base.update(overrides)
    return base


def evidence_id(entry):
    canonical = json.dumps(
        entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_module_exports_only_the_documented_renderer():
    assert changelog_gen.__all__ == ["render_governance_changelog"]
    assert callable(changelog_gen.render_governance_changelog)


def test_empty_and_changeless_input_have_exact_output():
    expected = (
        "# Governance Changelog\n"
        "\n"
        "All notable changes to this project will be documented in this file.\n"
        "\n"
        "The format is based on "
        "[Keep a Changelog](https://keepachangelog.com/en/1.0.0/).\n"
        "\n"
        "No governance changes observed.\n"
    )
    assert render_governance_changelog([]) == expected
    assert render_governance_changelog(()) == expected
    assert render_governance_changelog([{"changes": []}]) == expected
    assert render_governance_changelog(({"changes": []},)) == expected
    assert not expected.endswith("\n\n")


def test_exact_representative_output():
    before = finney_metadata(
        100, "ab", "2026-03-01T23:30:00-02:00", "a"
    )
    after = finney_metadata(101, "cd", "2026-03-02T01:30:00Z", "b")
    changes = [
        change("modified", "subnet", "tempo", 360, 720),
        change("removed", "emission_weight:0", "", {"value": 0.25}, None),
        change("added", "hyperparameter:rho", "", None, {"value": 10}),
        change(
            "attachment_changed",
            "doc",
            "attachments",
            [{"id": "a", "sha256": "c" * 64}],
            [{"id": "a", "sha256": "d" * 64}],
        ),
    ]
    for entry in changes:
        entry["source_url"] = after["source_url"]
        entry["observed_at"] = after["retrieved_at"]
    diff = make_diff(changes, before=before, after=after)

    expected = """# Governance Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [Block 101] - 2026-03-02

- Finalized block: `101`
- Block hash: `0xcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd`
- Record: `netuid:7`
- Source: `finney://netuid/7/block/101/0xcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd`
- Observed at: `2026-03-02T01:30:00Z`
- Evidence hashes: before `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`, after `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb`
- Changes: 4 (added 1, changed 2, removed 1)
- **BREAKING:** 1 removed change.

### Breaking Changes

- **BREAKING** `emission_weight:0` `(record)`: removed; before `{"value":0.25}`; evidence `9b2aacff82c888f2fd4fd4b93f81851ca5fdb7d27aea67a8a927691c686f7465`

### Added

- `hyperparameter:rho` `(record)`: added; after `{"value":10}`; evidence `8fc9004ee033a6b6cf3620ea83323f5640fa6791a0ab3df31e157fa38a5d9750`

### Changed

- `doc` `attachments`: attachment changed; before `[{"id":"a","sha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"}]`; after `[{"id":"a","sha256":"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"}]`; evidence `56b69746097357e7a77dc71f507d672fd30db2f9cb7d9e74103651630420ee3d`
- `subnet` `tempo`: changed; before `360`; after `720`; evidence `37701f7e87e221d70d8f44087b4c9e6ca54dc602da1cf97b007eb2bd8de21a49`

### Removed

- **BREAKING** `emission_weight:0` `(record)`: removed; before `{"value":0.25}`; evidence `9b2aacff82c888f2fd4fd4b93f81851ca5fdb7d27aea67a8a927691c686f7465`
"""
    assert render_governance_changelog([diff]) == expected
    assert expected.endswith("\n") and not expected.endswith("\n\n")


def test_groups_by_finalized_block_and_utc_date_newest_first():
    oldest = finney_diff(
        99,
        "2026-03-01T12:00:00",
        [change("modified", "subnet", "tempo", 1, 2)],
        hash_byte="aa",
        body_byte="1",
    )
    middle = finney_diff(
        100,
        "2026-03-01T23:30:00-02:00",
        [change("added", "hyperparameter:rho", "", None, {"value": 1})],
        hash_byte="bb",
        body_byte="2",
    )
    newest = finney_diff(
        101,
        "2026-03-02T05:30:00+05:30",
        [change("removed", "subnet", "tempo", 2, None)],
        hash_byte="cc",
        body_byte="3",
    )
    markdown = render_governance_changelog([oldest, newest, middle])

    assert "## [Block 101] - 2026-03-02" in markdown
    assert "## [Block 100] - 2026-03-02" in markdown
    assert "## [Block 99] - 2026-03-01" in markdown
    assert markdown.index("## [Block 101]") < markdown.index("## [Block 100]")
    assert markdown.index("## [Block 100]") < markdown.index("## [Block 99]")
    assert render_governance_changelog([middle, oldest, newest]) == markdown


def test_same_block_and_date_merges_changes_and_evidence():
    first = finney_diff(
        5,
        "2026-03-02T00:00:00Z",
        [change("added", "a", "", None, {"v": 1})],
        hash_byte="ab",
        body_byte="a",
    )
    second = finney_diff(
        5,
        "2026-03-02T01:00:00Z",
        [change("modified", "b", "value", 1, 2)],
        hash_byte="ab",
        body_byte="b",
    )
    markdown = render_governance_changelog([first, second])
    assert markdown.count("## [Block 5] - 2026-03-02") == 1
    assert "- Changes: 2 (added 1, changed 1, removed 0)" in markdown
    assert markdown.count("- Evidence hashes:") == 2
    assert "before `" + "a" * 64 + "`, after `" + "a" * 64 + "`" in markdown
    assert "before `" + "a" * 64 + "`, after `" + "b" * 64 + "`" in markdown


def test_generic_provenance_fallbacks():
    generic = make_diff(
        [change("modified", "r", "value", 1, 2)],
        after={
            "source_url": "https://records.example.gov/agenda",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "record_id": "agenda-1",
            "body_sha256": "a" * 64,
        },
    )
    markdown = render_governance_changelog([generic])
    assert "## [agenda-1] - 2026-03-02" in markdown
    assert "- Source: `https://records.example.gov/agenda`" in markdown
    assert "- Evidence hashes: before `unknown`, after `" + "a" * 64 + "`" in markdown

    block = make_diff(
        [change("added", "r", "", None, {})],
        after={
            "source_url": "https://records.example.gov/block/42/0xabc",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "record_id": "agenda-1",
            "body_sha256": "b" * 64,
        },
    )
    block_md = render_governance_changelog([block])
    assert "## [Block 42] - 2026-03-02" in block_md
    assert "- Block hash: `0xabc`" in block_md

    no_hash = make_diff(
        [change("added", "r", "", None, {})],
        after={
            "source_url": "https://records.example.gov/block/43",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": "c" * 64,
        },
    )
    no_hash_md = render_governance_changelog([no_hash])
    assert "## [Block 43] - 2026-03-02" in no_hash_md
    assert "- Block hash:" not in no_hash_md

    metadata_less = make_diff(
        [
            change(
                "added",
                "r",
                "",
                None,
                {},
                source_url="https://records.example.gov/agenda",
            )
        ]
    )
    fallback_md = render_governance_changelog([metadata_less])
    assert "## [https://records.example.gov/agenda] - unknown" in fallback_md
    assert "- Evidence hashes: before `unknown`, after `unknown`" in fallback_md


def test_generic_source_groups_include_record_identity_order_independently():
    source_url = "https://records.example.gov/agenda"

    def generic(record_id, value, *, include_record=True):
        after = {
            "source_url": source_url,
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": value * 64,
        }
        if include_record:
            after["record_id"] = record_id
        entry = change(
            "added",
            value,
            "",
            None,
            {"v": value},
            source_url=source_url,
            observed_at=after["retrieved_at"],
        )
        return make_diff([entry], after=after)

    first = generic("agenda-a", "a")
    second = generic("agenda-b", "b")
    forward = render_governance_changelog([first, second])
    reverse = render_governance_changelog([second, first])

    assert forward == reverse
    assert forward.count("## [agenda-a] - 2026-03-02") == 1
    assert forward.count("## [agenda-b] - 2026-03-02") == 1
    assert forward.index("## [agenda-b]") < forward.index("## [agenda-a]")
    a_group = forward.split("## [agenda-a] - 2026-03-02", 1)[1]
    a_group = a_group.split("## [", 1)[0]
    b_group = forward.split("## [agenda-b] - 2026-03-02", 1)[1]
    b_group = b_group.split("## [", 1)[0]
    assert "`a`" in a_group and "`b`" not in a_group
    assert "`b`" in b_group and "`a`" not in b_group

    anonymous = generic(None, "c", include_record=False)
    with_anonymous = render_governance_changelog([first, anonymous])
    assert with_anonymous == render_governance_changelog([anonymous, first])
    assert "## [agenda-a] - 2026-03-02" in with_anonymous
    assert f"## [{source_url}] - 2026-03-02" in with_anonymous


def test_finney_integration_hashes_categories_and_breaking_sections():
    result = diff_finney_snapshots(
        finney_raw(),
        finney_raw(
            block_number=4_200_360,
            block_hash="0x" + "cd" * 32,
            timestamp_utc="2026-12-01T13:12:00Z",
            tempo=720,
            emission_weights={"1": 0.5, "2": 0.5},
            hyperparameters={"rho": 12, "kappa": 32_767, "max_validators": 64},
        ),
    )
    markdown = render_governance_changelog([result])

    assert "## [Block 4200360] - 2026-12-01" in markdown
    assert result["before"]["body_sha256"] in markdown
    assert result["after"]["body_sha256"] in markdown
    assert "0x" + "cd" * 32 in markdown
    assert "**BREAKING**" in markdown
    assert "### Breaking Changes" in markdown
    assert "### Added" in markdown
    assert "### Changed" in markdown
    assert "### Removed" in markdown
    assert markdown.index("### Breaking Changes") < markdown.index("### Added")
    assert markdown.index("### Added") < markdown.index("### Changed")
    assert markdown.index("### Changed") < markdown.index("### Removed")
    assert markdown.count("emission_weight:0") == 2
    assert "hyperparameter:max_validators" in markdown
    assert "subnet" in markdown and "tempo" in markdown


def test_attachment_changes_fold_into_changed_only():
    diff = make_diff(
        [
            change(
                "attachment_changed",
                "doc",
                "attachments",
                [{"id": "a", "sha256": "a" * 64}],
                [{"id": "a", "sha256": "b" * 64}],
            )
        ],
        after={
            "source_url": "https://records.example.gov/agenda",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": "c" * 64,
        },
    )
    markdown = render_governance_changelog([diff])
    assert "### Added" not in markdown
    assert "### Removed" not in markdown
    assert "### Changed" in markdown
    assert "attachment changed" in markdown
    assert "doc" in markdown


def test_custom_title_is_validated_collapsed_and_escaped():
    markdown = render_governance_changelog([], title="Council <report> *Q*")
    assert markdown.startswith(r"# Council \<report\> \*Q\*" + "\n")
    assert render_governance_changelog([], title="A\nB").startswith("# A B\n")
    assert render_governance_changelog([], title="Governance Changelog").startswith(
        "# Governance Changelog\n"
    )

    for title in (None, "", "   ", 7):
        with pytest.raises(ValueError):
            render_governance_changelog([], title=title)


def test_untrusted_markdown_is_escaped_and_collapsed():
    hostile = "a|b\n<script>*x*"
    diff = make_diff(
        [
            change(
                "added",
                hostile,
                "f`oo\nbar",
                None,
                {"html": "<script>alert(1)</script>", "items": ["*x*"]},
            )
        ],
        after={
            "source_url": "https://records.example.gov/agenda",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": "a" * 64,
        },
    )
    markdown = render_governance_changelog([diff])
    assert "<script>" not in markdown
    assert r"a\|b \<script\>\*x\*" in markdown
    assert r"f\`oo bar" in markdown
    assert r"\<script\>alert(1)\</script\>" in markdown


@pytest.mark.parametrize(
    "stamp, expected",
    [
        ("2026-03-02T05:30:15+05:30", "2026-03-02"),
        ("2026-03-01T23:30:00-02:00", "2026-03-02"),
        ("2026-03-02T00:00:00", "2026-03-02"),
        ("2026-03-02T00:00:00z", "2026-03-02"),
        ("not-a-date", "unknown"),
    ],
)
def test_timestamp_handling_uses_utc_and_unknown_fallback(stamp, expected):
    diff = make_diff(
        [change("modified", "r", "value", 1, 2)],
        after={
            "source_url": "finney://netuid/7/block/7/0xabc",
            "retrieved_at": stamp,
            "body_sha256": "a" * 64,
        },
    )
    assert f"## [Block 7] - {expected}" in render_governance_changelog([diff])

    missing = make_diff(
        [change("modified", "r", "value", 1, 2)],
        after={
            "source_url": "finney://netuid/7/block/7/0xabc",
            "body_sha256": "a" * 64,
        },
    )
    assert "## [Block 7] - unknown" in render_governance_changelog([missing])


def test_incomplete_fetch_note_is_rendered_and_merged():
    first = finney_diff(
        8,
        "2026-03-02T00:00:00Z",
        [change("modified", "a", "value", 1, 2)],
        incomplete_fetch=False,
    )
    second = finney_diff(
        8,
        "2026-03-02T01:00:00Z",
        [change("modified", "b", "value", 1, 2)],
        incomplete_fetch=True,
    )
    markdown = render_governance_changelog([first, second])
    assert markdown.count("## [Block 8]") == 1
    assert "- Incomplete fetch: removal alerts are suppressed." in markdown


def test_canonical_json_values_are_rendered_exactly():
    diff = make_diff(
        [
            change(
                "modified",
                "r",
                "value",
                {"b": 1, "a": [1, 2]},
                {"a": [1, 3], "b": True},
            )
        ],
        after={
            "source_url": "https://records.example.gov/agenda",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": "a" * 64,
        },
    )
    markdown = render_governance_changelog([diff])
    assert 'before `{"a":[1,2],"b":1}`; after `{"a":[1,3],"b":true}`' in markdown


def test_input_isolation_and_order_independence():
    result = diff_snapshots(
        snapshot(
            {
                "alpha": {"title": "Before", "status": "active"},
                "removed": {"title": "Gone"},
            }
        ),
        snapshot(
            {
                "added": {"title": "New"},
                "alpha": {"title": "After", "status": "active", "extra": 1},
            },
            retrieved_at="2026-03-02T00:00:00Z",
            body_sha256="b" * 64,
        ),
    )
    saved = copy.deepcopy(result)
    baseline = render_governance_changelog([result])
    assert render_governance_changelog([result]) == baseline
    assert result == saved

    reordered = copy.deepcopy(result)
    reordered["changes"].reverse()
    reordered = {key: reordered[key] for key in reversed(list(reordered))}
    reordered["changes"] = [
        {key: entry[key] for key in reversed(list(entry))}
        for entry in reordered["changes"]
    ]
    assert render_governance_changelog([reordered]) == baseline
    assert render_governance_changelog((result,)) == baseline

    second = diff_snapshots(
        snapshot({"x": {"v": 1}}),
        snapshot({"x": {"v": 2}}, retrieved_at="2026-03-03T00:00:00Z"),
    )
    assert render_governance_changelog([result, second]) == (
        render_governance_changelog([second, result])
    )
    assert result == saved


def test_duplicate_changes_are_preserved_deterministically():
    duplicate = change("modified", "r", "value", 1, 2)
    diff = make_diff(
        [duplicate, copy.deepcopy(duplicate)],
        after={
            "source_url": "https://records.example.gov/agenda",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": "a" * 64,
        },
    )
    markdown = render_governance_changelog([diff])
    assert markdown.count("evidence `") == 2
    assert markdown == render_governance_changelog([copy.deepcopy(diff)])


def test_evidence_ids_are_full_sha256_digests():
    entry = change("modified", "r", "value", 1, 2)
    diff = make_diff(
        [entry],
        after={
            "source_url": "https://records.example.gov/agenda",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "body_sha256": "a" * 64,
        },
    )
    markdown = render_governance_changelog([diff])
    assert evidence_id(entry) in markdown
    assert re.search(r"evidence `[0-9a-f]{64}`", markdown)


def test_missing_evidence_hashes_render_unknown_and_sort_safely():
    hashed = finney_diff(
        9,
        "2026-03-02T00:00:00Z",
        [change("added", "a", "", None, {})],
        hash_byte="ab",
        body_byte="a",
    )
    unhashed = finney_diff(
        9,
        "2026-03-02T01:00:00Z",
        [change("added", "b", "", None, {})],
        hash_byte="ab",
        body_byte="b",
    )
    del unhashed["before"]["body_sha256"]
    del unhashed["after"]["body_sha256"]
    markdown = render_governance_changelog([hashed, unhashed])
    assert "- Evidence hashes: before `unknown`, after `unknown`" in markdown
    assert "- Evidence hashes: before `" + "a" * 64 in markdown


@pytest.mark.parametrize(
    "diffs",
    [None, "diffs", b"diffs", bytearray(b"diffs"), {}, 42, {1, 2}],
)
def test_rejects_non_sequence_diffs(diffs):
    with pytest.raises(TypeError):
        render_governance_changelog(diffs)


@pytest.mark.parametrize(
    "diffs",
    [
        [42],
        [None],
        [{}],
        [{"changes": "not-a-list"}],
        [{"changes": None}],
        [{"changes": [42]}],
        [{"changes": [], "incomplete_fetch": 1}],
        [{"changes": [], "before": 42}],
        [{"changes": [], "after": []}],
        [{"changes": [], "before": {"body_sha256": "x"}}],
        [{"changes": [], "after": {"body_sha256": "A" * 63}}],
        [{"changes": [], "after": {"source_url": ""}}],
        [{"changes": [], "after": {"retrieved_at": 1}}],
        [{"changes": [], "after": {"record_id": ""}}],
    ],
)
def test_rejects_malformed_diffs_and_metadata(diffs):
    with pytest.raises(ValueError):
        render_governance_changelog(diffs)


@pytest.mark.parametrize(
    "field",
    [
        "kind",
        "record_id",
        "field",
        "before",
        "after",
        "source_url",
        "observed_at",
    ],
)
def test_rejects_missing_required_change_fields(field):
    entry = change("added")
    del entry[field]
    with pytest.raises(ValueError):
        render_governance_changelog([make_diff([entry])])


@pytest.mark.parametrize(
    "entry",
    [
        change("renamed"),
        change(None),
        change("added", record_id=""),
        change("added", record_id=None),
        change("added", field=None),
        change("added", source_url=""),
        change("added", observed_at=""),
        change("added", before=float("nan")),
        change("added", after=float("inf")),
        change("added", before={1, 2}),
        change("added", before={1: "non-string key"}),
    ],
)
def test_rejects_malformed_changes(entry):
    with pytest.raises(ValueError):
        render_governance_changelog([make_diff([entry])])


def test_rejects_cycles_without_echoing_contents():
    secret = "credential-do-not-echo"
    cyclic = {"secret": secret}
    cyclic["cycle"] = cyclic
    with pytest.raises(ValueError) as error:
        render_governance_changelog([make_diff([change("added", before=cyclic)])])
    assert secret not in str(error.value)


def test_no_trailing_blank_line_for_any_output():
    populated = finney_diff(
        10,
        "2026-03-02T00:00:00Z",
        [change("added", "r", "", None, {})],
    )
    for markdown in (
        render_governance_changelog([]),
        render_governance_changelog([populated]),
    ):
        assert markdown.endswith("\n")
        assert not markdown.endswith("\n\n")
        assert "\n\n\n" not in markdown