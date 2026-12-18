"""Deterministic tests for the self-contained HTML and Atom reporters."""
import copy
import dataclasses
import json
import xml.etree.ElementTree as ET

import pytest

import subnet_contracts.report_html as report_html
from subnet_contracts.accessibility_index import (
    DIMENSIONS,
    TIMELINESS_THRESHOLD_DAYS,
    compute_accessibility_profile,
)
from subnet_contracts.governance_diff import SourceSnapshot, diff_snapshots
from subnet_contracts.report_html import (
    render_governance_atom,
    render_governance_html,
)

ATOM = {"atom": "http://www.w3.org/2005/Atom"}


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


def empty_diff(**overrides):
    return diff_snapshots(snapshot([]), snapshot({}), **overrides)


def make_diff():
    before = snapshot(
        {
            "alpha": {"title": "Before", "status": "active"},
            "removed": {"title": "Gone"},
        }
    )
    after = snapshot(
        {
            "added": {"title": "New"},
            "alpha": {"title": "After", "status": "active", "extra": 1},
        },
        retrieved_at="2026-03-02T00:00:00Z",
        body_sha256="b" * 64,
    )
    return diff_snapshots(before, after)


def _obs(**overrides):
    base = {
        "verified": True,
        "observed_at": "2026-03-01T00:00:00Z",
        "evidence_url": "https://records.example.gov/r/1",
        "machine_readable": True,
        "publication_lag_days": 3,
        "change_history": "source_provided",
        "structured_export": True,
        "complete": True,
    }
    base.update(overrides)
    return base


def make_profile():
    return compute_accessibility_profile(
        "us-ca-sf",
        "municipality",
        [
            _obs(),
            _obs(
                observed_at="2026-03-10T12:00:00+00:00",
                evidence_url="https://records.example.gov/r/2",
                machine_readable=False,
                publication_lag_days=TIMELINESS_THRESHOLD_DAYS + 1,
                change_history="crawler_reconstructed",
                structured_export=False,
                complete=False,
            ),
        ],
    )


def atom_root(xml):
    return ET.fromstring(xml)


def entry_ids(root):
    return [
        entry.find("atom:id", ATOM).text
        for entry in root.findall("atom:entry", ATOM)
    ]


def test_module_exports_only_the_documented_renderers():
    assert set(report_html.__all__) == {
        "render_governance_html",
        "render_governance_atom",
    }
    assert callable(report_html.render_governance_html)
    assert callable(report_html.render_governance_atom)


def test_html_happy_path_contains_timeline_and_accessibility_report():
    page = render_governance_html(make_diff(), make_profile())

    assert page.startswith("<!doctype html>")
    assert '<html lang="en">' in page
    assert '<meta charset="utf-8">' in page
    assert "Governance timeline" in page
    assert "5-D Accessibility Index" in page
    assert "Snapshots" in page
    assert "Before" in page and "After" in page
    assert "Gone" in page and "New" in page
    assert "No semantic changes." not in page

    for name in DIMENSIONS:
        assert f'data-dimension="{name}"' in page
    assert "0.5000 (50.0%)" in page
    assert "1/2" in page
    assert 'href="https://records.example.gov/r/1"' in page
    assert 'href="https://records.example.gov/r/2"' in page

    assert "<script" not in page
    assert "<link" not in page
    assert "src=" not in page
    assert "javascript:" not in page


def test_html_escapes_untrusted_text_and_never_activates_unsafe_urls():
    hostile = '<script>alert("x")</script>'
    result = diff_snapshots(
        snapshot({}),
        snapshot(
            {hostile: {"title": hostile, "nested": {"value": "<b>&"}}},
            source_url='javascript:alert("unsafe")',
            record_id=hostile,
        ),
        incomplete_fetch=True,
    )
    page = render_governance_html(result)

    assert "<script" not in page
    assert "<b>" not in page
    assert "&lt;script&gt;" in page
    assert "&lt;b&gt;" in page
    assert "&amp;" in page
    assert 'href="javascript:' not in page
    assert "Incomplete fetch" in page
    assert "suppressed" in page


def test_html_sanitizes_source_and_evidence_urls():
    result = diff_snapshots(
        snapshot({}),
        snapshot(
            {"1": {}},
            source_url="https://user:secret@records.example.gov/a?token=abc#frag",
        ),
    )
    profile = compute_accessibility_profile(
        "us-ca-sf",
        "municipality",
        [
            _obs(
                evidence_url=(
                    "https://user:hunter2@records.example.gov/r/1"
                    "?token=abc#frag"
                )
            )
        ],
    )
    page = render_governance_html(result, profile)

    assert ">https://records.example.gov/a</span>" in page
    assert 'href="https://records.example.gov/a"' not in page
    assert 'href="https://records.example.gov/r/1"' in page
    for secret in ("user", "secret", "hunter2", "token", "abc", "frag"):
        assert secret not in page


def test_html_unsafe_evidence_urls_are_not_links():
    profile = {
        "jurisdiction_id": "us-tx",
        "jurisdiction_kind": "state",
        "dimensions": [
            {
                "name": "machine_readability",
                "numerator": 0,
                "denominator": 1,
                "ratio": 0.0,
                "status": "measured",
                "window_start": None,
                "window_end": None,
                "evidence_urls": [
                    "file:///etc/passwd",
                    "javascript:alert(1)",
                    "http://[::1]:8080/a?token=x",
                ],
            }
        ],
        "change_history_source_provided": 0,
        "change_history_crawler_reconstructed": 0,
        "methodology_version": "sunlight.accessibility-index.v1",
    }
    page = render_governance_html(empty_diff(), profile)
    assert 'href="http://[::1]:8080/a"' in page
    assert 'href="file:' not in page
    assert 'href="javascript:' not in page


def test_html_governance_source_urls_are_inert_text():
    page = render_governance_html(make_diff())
    assert "https://records.example.gov/agenda" in page
    assert "<a " not in page
    assert "href=" not in page


def test_html_empty_changes_and_unknown_dimensions():
    profile = compute_accessibility_profile("us-tx", "state", [])
    page = render_governance_html(empty_diff(), profile)

    assert "No semantic changes." in page
    assert "0/0" in page
    assert page.count("unknown") >= len(DIMENSIONS)


def test_html_without_profile_omits_accessibility_section():
    page = render_governance_html(make_diff())
    assert "5-D Accessibility Index" not in page
    assert "Accessibility dimensions" not in page


def test_html_is_deterministic_under_reordering_and_deepcopy():
    result = make_diff()
    profile = make_profile()
    baseline = render_governance_html(result, profile)

    assert render_governance_html(copy.deepcopy(result), profile) == baseline

    reordered = copy.deepcopy(result)
    reordered["changes"].reverse()
    assert render_governance_html(reordered, profile) == baseline

    profile_map = dataclasses.asdict(profile)
    profile_map["dimensions"] = list(reversed(profile_map["dimensions"]))
    assert render_governance_html(result, profile_map) == baseline

    key_reordered = {
        key: result[key] for key in reversed(list(result.keys()))
    }
    key_reordered["changes"] = [
        {key: change[key] for key in reversed(list(change.keys()))}
        for change in result["changes"]
    ]
    assert render_governance_html(key_reordered, profile) == baseline


def test_html_profile_keyword_aliases():
    result = make_diff()
    profile = make_profile()
    baseline = render_governance_html(result, profile)

    assert render_governance_html(result, profile=profile) == baseline
    assert (
        render_governance_html(result, accessibility_profile=profile) == baseline
    )
    assert render_governance_html(result, accessibility=profile) == baseline
    with pytest.raises(TypeError):
        render_governance_html(result, profile, accessibility_profile=profile)


def test_html_custom_title_is_escaped():
    page = render_governance_html(empty_diff(), title='<Report> & "Q"')
    assert "<title>&lt;Report&gt; &amp; &quot;Q&quot;</title>" in page
    assert "<h1>&lt;Report&gt; &amp; &quot;Q&quot;</h1>" in page
    assert "<Report>" not in page


@pytest.mark.parametrize(
    "value",
    [None, [], "invalid", {}, {"changes": "invalid"}, {"changes": None}],
)
def test_html_rejects_malformed_diff_results(value):
    with pytest.raises(ValueError):
        render_governance_html(value)


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"kind": "added"},
        {
            "kind": "bogus",
            "record_id": "1",
            "field": "",
            "before": None,
            "after": None,
            "source_url": "https://records.example.gov",
            "observed_at": "2026-01-01T00:00:00Z",
        },
        {
            "kind": "added",
            "record_id": "",
            "field": "",
            "before": None,
            "after": None,
            "source_url": "https://records.example.gov",
            "observed_at": "2026-01-01T00:00:00Z",
        },
        {
            "kind": "added",
            "record_id": "1",
            "field": 1,
            "before": None,
            "after": None,
            "source_url": "https://records.example.gov",
            "observed_at": "2026-01-01T00:00:00Z",
        },
        {
            "kind": "added",
            "record_id": "1",
            "field": "",
            "before": float("nan"),
            "after": None,
            "source_url": "https://records.example.gov",
            "observed_at": "2026-01-01T00:00:00Z",
        },
    ],
)
def test_html_rejects_malformed_changes(change):
    with pytest.raises(ValueError):
        render_governance_html({"changes": [change]})


def test_html_rejects_non_boolean_incomplete_fetch():
    with pytest.raises(ValueError):
        render_governance_html({"changes": [], "incomplete_fetch": 1})


@pytest.mark.parametrize(
    "profile",
    [
        object(),
        {},
        {"jurisdiction_id": "us", "jurisdiction_kind": "state"},
        {
            "jurisdiction_id": "us",
            "jurisdiction_kind": "state",
            "dimensions": [
                {
                    "name": "timeliness",
                    "numerator": 1,
                    "denominator": 0,
                    "ratio": float("inf"),
                    "status": "measured",
                    "evidence_urls": [],
                }
            ],
        },
        {
            "jurisdiction_id": "us",
            "jurisdiction_kind": "state",
            "dimensions": [
                {
                    "name": "timeliness",
                    "numerator": 1,
                    "denominator": 1,
                    "ratio": 1.0,
                    "status": "measured",
                    "evidence_urls": "https://records.example.gov",
                }
            ],
        },
    ],
)
def test_html_rejects_malformed_profiles(profile):
    with pytest.raises(ValueError):
        render_governance_html(empty_diff(), profile)


def test_html_does_not_mutate_inputs():
    result = make_diff()
    profile_map = dataclasses.asdict(make_profile())
    saved_result = copy.deepcopy(result)
    saved_profile = copy.deepcopy(profile_map)

    render_governance_html(result, profile_map)
    render_governance_atom(result, profile_map)

    assert result == saved_result
    assert profile_map == saved_profile


def test_atom_structure_entries_and_content():
    result = make_diff()
    xml = render_governance_atom(result)

    assert xml.startswith('<?xml version="1.0" encoding="utf-8"?>')
    root = atom_root(xml)
    assert root.tag == "{http://www.w3.org/2005/Atom}feed"
    for child in ("id", "title", "updated", "author", "generator"):
        assert root.find(f"atom:{child}", ATOM) is not None
    assert root.find("atom:author/atom:name", ATOM).text == "subnet-contracts"

    entries = root.findall("atom:entry", ATOM)
    assert len(entries) == len(result["changes"])
    for entry in entries:
        assert entry.find("atom:id", ATOM).text.startswith(
            "urn:subnet-contracts:governance:change:"
        )
        assert entry.find("atom:title", ATOM).text
        assert entry.find("atom:updated", ATOM).text == "2026-03-02T00:00:00Z"
        summary = entry.find("atom:summary", ATOM)
        content = entry.find("atom:content", ATOM)
        assert summary.get("type") == "text"
        assert content.get("type") == "text"
        assert json.loads(summary.text) == json.loads(content.text)
        assert summary.text == content.text


def test_atom_is_byte_identical_for_reordered_and_deepcopy_inputs():
    result = make_diff()
    baseline = render_governance_atom(result)

    assert render_governance_atom(copy.deepcopy(result)) == baseline

    reordered = copy.deepcopy(result)
    reordered["changes"].reverse()
    assert render_governance_atom(reordered) == baseline

    key_reordered = {
        key: result[key] for key in reversed(list(result.keys()))
    }
    key_reordered["changes"] = [
        {key: change[key] for key in reversed(list(change.keys()))}
        for change in result["changes"]
    ]
    assert render_governance_atom(key_reordered) == baseline

    root = atom_root(baseline)
    ids = entry_ids(root)
    assert len(ids) == len(set(ids))
    assert root.find("atom:updated", ATOM).text == "2026-03-02T00:00:00Z"


def test_atom_normalizes_offsets_and_preserves_fractional_seconds():
    result = diff_snapshots(
        snapshot({}),
        snapshot(
            {"1": {"value": 1}},
            retrieved_at="2026-03-02T05:30:15.250000+05:30",
        ),
    )
    root = atom_root(render_governance_atom(result))

    assert root.find("atom:updated", ATOM).text == "2026-03-02T00:00:15.25Z"
    entry = root.find("atom:entry", ATOM)
    assert entry.find("atom:updated", ATOM).text == "2026-03-02T00:00:15.25Z"


def test_atom_feed_updated_fallbacks_are_deterministic():
    assert (
        "<updated>1970-01-01T00:00:00Z</updated>"
        in render_governance_atom({"changes": []})
    )
    with_after = {
        "changes": [],
        "after": {"retrieved_at": "2026-01-02T03:04:05Z"},
    }
    assert (
        "<updated>2026-01-02T03:04:05Z</updated>"
        in render_governance_atom(with_after)
    )
    invalid = {"changes": [], "after": {"retrieved_at": "not-a-date"}}
    assert (
        "<updated>1970-01-01T00:00:00Z</updated>"
        in render_governance_atom(invalid)
    )


def test_atom_entry_with_invalid_timestamp_uses_feed_updated():
    change = {
        "kind": "added",
        "record_id": "1",
        "field": "",
        "before": None,
        "after": {"title": "New"},
        "source_url": "https://records.example.gov/agenda",
        "observed_at": "not-a-date",
    }
    root = atom_root(
        render_governance_atom(
            {
                "changes": [change],
                "after": {"retrieved_at": "2026-01-02T00:00:00Z"},
            }
        )
    )
    assert root.find("atom:updated", ATOM).text == "2026-01-02T00:00:00Z"
    entry = root.find("atom:entry", ATOM)
    assert entry.find("atom:updated", ATOM).text == "2026-01-02T00:00:00Z"


def test_atom_escapes_hostile_content_and_omits_unsafe_links():
    hostile = '<script>alert("x")</script>'
    result = diff_snapshots(
        snapshot({}),
        snapshot(
            {hostile: {"title": hostile}},
            source_url="javascript:alert(1)",
            record_id=hostile,
        ),
    )
    xml = render_governance_atom(result)

    assert "<script" not in xml
    root = atom_root(xml)
    texts = [element.text or "" for element in root.iter()]
    assert any(hostile in text for text in texts)
    assert root.find("atom:entry/atom:link", ATOM) is None
    for element in root.iter():
        assert not (element.get("href") or "").startswith("javascript:")


def test_atom_includes_accessibility_metadata_and_safe_evidence_links():
    profile = compute_accessibility_profile(
        "us-ca-sf",
        "municipality",
        [
            _obs(
                evidence_url=(
                    "https://user:hunter2@records.example.gov/r/1"
                    "?token=abc#frag"
                )
            )
        ],
    )
    xml = render_governance_atom(empty_diff(), profile)
    root = atom_root(xml)

    subtitle = root.find("atom:subtitle", ATOM).text
    assert "us-ca-sf" in subtitle
    assert "machine_readability" in subtitle
    categories = {
        element.get("term") for element in root.findall("atom:category", ATOM)
    }
    assert categories == set(DIMENSIONS)
    links = [
        element.get("href") for element in root.findall("atom:link", ATOM)
    ]
    assert links == ["https://records.example.gov/r/1"]
    assert "hunter2" not in xml
    assert "token" not in xml


def test_atom_without_profile_omits_accessibility_metadata():
    root = atom_root(render_governance_atom(empty_diff()))
    assert root.find("atom:subtitle", ATOM) is None
    assert root.findall("atom:category", ATOM) == []
    assert root.findall("atom:link", ATOM) == []


def test_atom_profile_keyword_aliases():
    result = make_diff()
    profile = make_profile()
    baseline = render_governance_atom(result, profile)

    assert render_governance_atom(result, profile=profile) == baseline
    assert (
        render_governance_atom(result, accessibility_profile=profile) == baseline
    )
    assert render_governance_atom(result, accessibility=profile) == baseline
    with pytest.raises(TypeError):
        render_governance_atom(result, profile, accessibility_profile=profile)


def test_atom_entry_ids_change_with_semantic_content():
    result = make_diff()
    before_root = atom_root(render_governance_atom(result))
    before_ids = entry_ids(before_root)
    feed_id = before_root.find("atom:id", ATOM).text

    tampered = copy.deepcopy(result)
    tampered["changes"][0]["after"] = {"title": "Tampered"}
    after_root = atom_root(render_governance_atom(tampered))

    assert entry_ids(after_root) != before_ids
    assert after_root.find("atom:id", ATOM).text == feed_id


def test_atom_duplicate_changes_get_unique_stable_ids():
    change = {
        "kind": "modified",
        "record_id": "1",
        "field": "title",
        "before": "Old",
        "after": "New",
        "source_url": "https://records.example.gov/agenda",
        "observed_at": "2026-03-01T00:00:00Z",
    }
    xml = render_governance_atom(
        {"changes": [copy.deepcopy(change), copy.deepcopy(change)]}
    )
    ids = entry_ids(atom_root(xml))

    assert len(ids) == 2
    assert len(set(ids)) == 2
    assert ids[1] == ids[0] + ":1"
    assert xml == render_governance_atom(
        {"changes": [copy.deepcopy(change), copy.deepcopy(change)]}
    )


def test_atom_custom_title_is_escaped():
    xml = render_governance_atom(empty_diff(), title="<Report> & News")
    assert "<title>&lt;Report&gt; &amp; News</title>" in xml
    assert "<Report>" not in xml


@pytest.mark.parametrize(
    "value",
    [None, [], "invalid", {}, {"changes": "invalid"}, {"changes": None}],
)
def test_atom_rejects_malformed_diff_results(value):
    with pytest.raises(ValueError):
        render_governance_atom(value)


def test_atom_rejects_non_boolean_incomplete_fetch():
    with pytest.raises(ValueError):
        render_governance_atom({"changes": [], "incomplete_fetch": 0})


@pytest.mark.parametrize(
    "change",
    [
        {},
        {
            "kind": "unknown",
            "record_id": "1",
            "field": "",
            "before": None,
            "after": None,
            "source_url": "https://records.example.gov",
            "observed_at": "2026-01-01T00:00:00Z",
        },
        {
            "kind": "added",
            "record_id": "1",
            "field": "",
            "before": None,
            "after": None,
            "source_url": "",
            "observed_at": "2026-01-01T00:00:00Z",
        },
        {
            "kind": "added",
            "record_id": "1",
            "field": "",
            "before": {"bad": {1, 2}},
            "after": None,
            "source_url": "https://records.example.gov",
            "observed_at": "2026-01-01T00:00:00Z",
        },
    ],
)
def test_atom_rejects_malformed_changes(change):
    with pytest.raises(ValueError):
        render_governance_atom({"changes": [change]})