import copy
import hashlib
import json

import pytest

from subnet_contracts.sunlight.archive_manifest import (
    MANIFEST_VERSION,
    build_archive_manifest,
    verify_archive_manifest,
)

DAY = "2026-03-04"
CITY = "us-ny-city-example"
COUNTY = "us-sc-county-example"
CITY_AGENDA = "https://records.example.gov/city/agenda/2026-03-04"
CITY_MINUTES = "https://records.example.gov/city/minutes/2026-02-18"
COUNTY_AGENDA = "https://county.example.gov/meetings/agenda.pdf"


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def capture(jurisdiction_id, source_url, content):
    return {
        "jurisdiction_id": jurisdiction_id,
        "source_url": source_url,
        "sha256": digest(content),
    }


def leaf(entry):
    payload = json.dumps(
        [entry["jurisdiction_id"], entry["source_url"], entry["sha256"]],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(b"\x00" + payload).digest()


def node(left, right):
    return hashlib.sha256(b"\x01" + left + right).digest()


CAPTURES = [
    capture(COUNTY, COUNTY_AGENDA, b"county agenda"),
    capture(CITY, CITY_MINUTES, b"city minutes"),
    capture(CITY, CITY_AGENDA, b"city agenda"),
]


def build(captures=CAPTURES, **kwargs):
    kwargs.setdefault("archive_date", DAY)
    return build_archive_manifest(captures, **kwargs)


def test_manifest_lists_sorted_entries_with_counts():
    manifest = build(expected_sources={CITY: 2, COUNTY: 1})
    assert manifest["manifest_version"] == MANIFEST_VERSION
    assert manifest["archive_date"] == DAY
    assert [(e["jurisdiction_id"], e["source_url"]) for e in manifest["entries"]] == [
        (CITY, CITY_AGENDA),
        (CITY, CITY_MINUTES),
        (COUNTY, COUNTY_AGENDA),
    ]
    assert manifest["capture_count"] == 3
    assert manifest["source_count"] == 3
    assert manifest["expected_source_count"] == 3
    assert manifest["completeness_ratio"] == 1.0
    assert manifest["jurisdictions"] == {
        CITY: {
            "capture_count": 2,
            "source_count": 2,
            "expected_source_count": 2,
            "completeness_ratio": 1.0,
        },
        COUNTY: {
            "capture_count": 1,
            "source_count": 1,
            "expected_source_count": 1,
            "completeness_ratio": 1.0,
        },
    }


def test_merkle_root_matches_independent_rfc6962_computation():
    manifest = build()
    a, b, c = (leaf(entry) for entry in manifest["entries"])
    assert [e["leaf_hash"] for e in manifest["entries"]] == [x.hex() for x in (a, b, c)]
    assert manifest["merkle_root"] == node(node(a, b), c).hex()


def test_single_capture_root_is_its_leaf_hash():
    manifest = build([CAPTURES[0]])
    assert manifest["merkle_root"] == manifest["entries"][0]["leaf_hash"]


def test_four_leaf_tree_is_balanced():
    captures = [
        capture(CITY, f"https://records.example.gov/item/{n}", b"item %d" % n)
        for n in range(4)
    ]
    manifest = build(captures)
    a, b, c, d = (leaf(entry) for entry in manifest["entries"])
    assert manifest["merkle_root"] == node(node(a, b), node(c, d)).hex()


def test_empty_day_uses_empty_tree_root():
    manifest = build([])
    assert manifest["entries"] == []
    assert manifest["capture_count"] == 0
    assert manifest["merkle_root"] == hashlib.sha256(b"").hexdigest()
    assert manifest["completeness_ratio"] is None
    assert verify_archive_manifest(manifest)


def test_manifest_sha256_covers_all_other_fields():
    manifest = build(expected_sources={CITY: 2})
    body = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    canonical = json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert manifest["manifest_sha256"] == hashlib.sha256(canonical).hexdigest()


def test_build_is_deterministic_and_order_independent():
    first = build()
    second = build(list(reversed(CAPTURES)))
    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_root_changes_when_any_capture_content_changes():
    changed = copy.deepcopy(CAPTURES)
    changed[1]["sha256"] = digest(b"city minutes, revised")
    assert build(changed)["merkle_root"] != build()["merkle_root"]


def test_partial_completeness_and_missing_jurisdiction():
    other = "us-wy-county-example"
    manifest = build(expected_sources={CITY: 4, COUNTY: 1, other: 3})
    assert manifest["jurisdictions"][CITY]["completeness_ratio"] == 0.5
    assert manifest["jurisdictions"][other] == {
        "capture_count": 0,
        "source_count": 0,
        "expected_source_count": 3,
        "completeness_ratio": 0.0,
    }
    assert manifest["expected_source_count"] == 8
    assert manifest["completeness_ratio"] == 3 / 8


def test_unexpected_jurisdiction_has_no_ratio():
    manifest = build(expected_sources={CITY: 2})
    assert manifest["jurisdictions"][COUNTY]["expected_source_count"] is None
    assert manifest["jurisdictions"][COUNTY]["completeness_ratio"] is None
    assert manifest["completeness_ratio"] == 1.0


def test_completeness_is_capped_per_jurisdiction():
    manifest = build(expected_sources={CITY: 1, COUNTY: 2})
    assert manifest["jurisdictions"][CITY]["completeness_ratio"] == 1.0
    assert manifest["completeness_ratio"] == 2 / 3


def test_recapture_of_same_url_counts_one_source():
    revised = capture(CITY, CITY_AGENDA, b"city agenda, amended")
    manifest = build(CAPTURES + [revised], expected_sources={CITY: 2})
    city = manifest["jurisdictions"][CITY]
    assert city["capture_count"] == 3
    assert city["source_count"] == 2
    assert city["completeness_ratio"] == 1.0
    assert manifest["capture_count"] == 4


def test_without_expectations_ratios_are_none():
    manifest = build()
    assert manifest["expected_source_count"] is None
    assert manifest["completeness_ratio"] is None
    assert all(j["completeness_ratio"] is None for j in manifest["jurisdictions"].values())


def test_input_is_not_mutated():
    captures = copy.deepcopy(CAPTURES)
    build(captures)
    assert captures == CAPTURES


def test_exact_duplicate_capture_is_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        build(CAPTURES + [dict(CAPTURES[0])])


@pytest.mark.parametrize(
    "bad, error",
    [
        ({"source_url": CITY_AGENDA, "sha256": "0" * 64}, TypeError),
        ({"jurisdiction_id": " ", "source_url": CITY_AGENDA, "sha256": "0" * 64}, ValueError),
        ({"jurisdiction_id": "a\nb", "source_url": CITY_AGENDA, "sha256": "0" * 64}, ValueError),
        ({"jurisdiction_id": CITY, "source_url": "ftp://x.example/a", "sha256": "0" * 64}, ValueError),
        ({"jurisdiction_id": CITY, "source_url": "/relative", "sha256": "0" * 64}, ValueError),
        ({"jurisdiction_id": CITY, "source_url": CITY_AGENDA, "sha256": "A" * 64}, ValueError),
        ({"jurisdiction_id": CITY, "source_url": CITY_AGENDA, "sha256": "0" * 63}, ValueError),
        ({"jurisdiction_id": CITY, "source_url": CITY_AGENDA}, TypeError),
        (["not", "a", "mapping"], TypeError),
    ],
)
def test_invalid_captures_are_rejected(bad, error):
    with pytest.raises(error):
        build([bad])


@pytest.mark.parametrize(
    "archive_date, error",
    [("2026-02-30", ValueError), ("2026-3-4", ValueError), ("20260304", ValueError), (None, TypeError)],
)
def test_invalid_archive_date_is_rejected(archive_date, error):
    with pytest.raises(error):
        build(archive_date=archive_date)


@pytest.mark.parametrize(
    "expected, error",
    [({CITY: 0}, ValueError), ({CITY: True}, TypeError), ({CITY: 1.5}, TypeError), ([CITY], TypeError)],
)
def test_invalid_expectations_are_rejected(expected, error):
    with pytest.raises(error):
        build(expected_sources=expected)


def test_captures_must_be_an_iterable_of_mappings():
    with pytest.raises(TypeError):
        build_archive_manifest(CAPTURES[0], archive_date=DAY)


def test_verify_accepts_valid_and_json_roundtripped_manifest():
    manifest = build(expected_sources={CITY: 3, COUNTY: 1})
    assert verify_archive_manifest(manifest)
    assert verify_archive_manifest(json.loads(json.dumps(manifest)))


def test_verify_against_original_captures():
    manifest = build()
    assert verify_archive_manifest(manifest, list(reversed(CAPTURES)))
    assert not verify_archive_manifest(manifest, CAPTURES[:2])


@pytest.mark.parametrize(
    "tamper",
    [
        lambda m: m["entries"][0].update(sha256=digest(b"altered")),
        lambda m: m["entries"][0].update(leaf_hash="0" * 64),
        lambda m: m["entries"].pop(),
        lambda m: m.update(merkle_root="0" * 64),
        lambda m: m.update(manifest_sha256="0" * 64),
        lambda m: m.update(capture_count=99),
        lambda m: m.update(completeness_ratio=1.0),
        lambda m: m.update(archive_date="2026-03-05"),
        lambda m: m["jurisdictions"][CITY].update(capture_count=5),
        lambda m: m.update(extra_field="x"),
    ],
)
def test_verify_detects_tampering(tamper):
    manifest = build(expected_sources={CITY: 4, COUNTY: 1})
    tamper(manifest)
    assert verify_archive_manifest(manifest) is False


@pytest.mark.parametrize(
    "malformed",
    [None, "manifest", [], {}, {"manifest_version": 1}, {"manifest_version": 2}],
)
def test_verify_returns_false_for_malformed_input(malformed):
    assert verify_archive_manifest(malformed) is False
