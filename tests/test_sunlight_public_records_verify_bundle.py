import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.public_records_verify_bundle import (
    BUNDLE_VERSION,
    build_verify_bundle,
    canonical_diff_digest,
    dump_bundle,
    verify_bundle,
)

URL = "https://records.example.gov/council/2026/agenda-0412.pdf"
SNAPSHOT = b"%PDF-1.7\nItem 1: Approve minutes\nItem 2: Zoning variance 26-114\n"
DIFF = {"added": [{"item": 2, "title": "Zoning variance 26-114"}], "removed": []}
RETRIEVED = "2026-04-12T09:30:00Z"


def _bundle(**overrides):
    kwargs = {
        "source_url": URL,
        "retrieved_at_utc": RETRIEVED,
        "snapshot": SNAPSHOT,
        "diff": DIFF,
    }
    kwargs.update(overrides)
    return build_verify_bundle(**kwargs)


def _rehash(bundle):
    body = {k: v for k, v in bundle.items() if k != "bundle_digest"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {**bundle, "bundle_digest": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def test_build_bundle_fields():
    bundle = _bundle()
    assert bundle["bundle_version"] == BUNDLE_VERSION
    assert bundle["source_url"] == URL
    assert bundle["retrieved_at_utc"] == RETRIEVED
    assert bundle["snapshot_sha256"] == hashlib.sha256(SNAPSHOT).hexdigest()
    assert bundle["snapshot_size_bytes"] == len(SNAPSHOT)
    assert bundle["diff_digest"] == canonical_diff_digest(DIFF)
    assert bundle == _rehash(bundle)


def test_build_is_deterministic_and_json_roundtrips():
    first, second = _bundle(), _bundle()
    assert first == second
    assert dump_bundle(first) == dump_bundle(second)
    assert json.loads(dump_bundle(first)) == first


def test_dump_bundle_is_canonical():
    text = dump_bundle(_bundle())
    assert " " not in text
    assert list(json.loads(text)) == sorted(json.loads(text))


def test_canonical_diff_digest_ignores_key_order():
    a = {"removed": [], "added": [{"title": "x", "item": 1}]}
    b = {"added": [{"item": 1, "title": "x"}], "removed": []}
    assert canonical_diff_digest(a) == canonical_diff_digest(b)
    expected = hashlib.sha256(b'{"added":[{"item":1,"title":"x"}],"removed":[]}').hexdigest()
    assert canonical_diff_digest(a) == expected


def test_canonical_diff_digest_list_order_matters():
    assert canonical_diff_digest([1, 2]) != canonical_diff_digest([2, 1])


def test_canonical_diff_digest_keeps_unicode_as_utf8():
    expected = hashlib.sha256('["café"]'.encode("utf-8")).hexdigest()
    assert canonical_diff_digest(["café"]) == expected


@pytest.mark.parametrize("bad", [{"x": float("nan")}, {"x": float("inf")}, {"x": object()}, {"x": {1, 2}}])
def test_canonical_diff_digest_rejects_non_json(bad):
    with pytest.raises(ValueError, match="diff"):
        canonical_diff_digest(bad)


def test_empty_snapshot_and_empty_diff():
    bundle = _bundle(snapshot=b"", diff=[])
    assert bundle["snapshot_size_bytes"] == 0
    assert bundle["snapshot_sha256"] == hashlib.sha256(b"").hexdigest()
    assert verify_bundle(bundle, snapshot=b"", diff=[]) == []


def test_snapshot_accepts_bytearray_and_memoryview():
    expected = _bundle()
    assert _bundle(snapshot=bytearray(SNAPSHOT)) == expected
    assert _bundle(snapshot=memoryview(SNAPSHOT)) == expected


def test_timestamp_normalised_from_offset_and_datetime():
    plus_two = datetime(2026, 4, 12, 11, 30, tzinfo=timezone(timedelta(hours=2)))
    assert _bundle(retrieved_at_utc=plus_two)["retrieved_at_utc"] == RETRIEVED
    assert _bundle(retrieved_at_utc="2026-04-12T05:30:00-04:00")["retrieved_at_utc"] == RETRIEVED
    assert _bundle(retrieved_at_utc="2026-04-12T09:30:00z")["retrieved_at_utc"] == RETRIEVED


def test_timestamp_keeps_microseconds():
    bundle = _bundle(retrieved_at_utc="2026-04-12T09:30:00.123456+00:00")
    assert bundle["retrieved_at_utc"] == "2026-04-12T09:30:00.123456Z"
    assert verify_bundle(bundle) == []


@pytest.mark.parametrize(
    "stamp, message",
    [
        ("2026-04-12T09:30:00", "UTC offset"),
        (datetime(2026, 4, 12, 9, 30), "UTC offset"),
        ("yesterday", "ISO 8601"),
        (1776000000, "datetime or ISO 8601"),
    ],
)
def test_invalid_timestamps_rejected(stamp, message):
    with pytest.raises(ValueError, match=message):
        _bundle(retrieved_at_utc=stamp)


@pytest.mark.parametrize(
    "url, message",
    [
        ("", "non-empty"),
        (None, "non-empty"),
        ("ftp://records.example.gov/a.pdf", "absolute http"),
        ("/relative/path.pdf", "absolute http"),
        ("https://records.example.gov/a b.pdf", "whitespace"),
        ("https://clerk:hunter2@records.example.gov/a.pdf", "credentials"),
    ],
)
def test_invalid_urls_rejected(url, message):
    with pytest.raises(ValueError, match=message):
        _bundle(source_url=url)


@pytest.mark.parametrize("snapshot", ["text", None, 42])
def test_non_bytes_snapshot_rejected(snapshot):
    with pytest.raises(ValueError, match="snapshot: must be bytes"):
        _bundle(snapshot=snapshot)


def test_unserialisable_diff_rejected_by_builder():
    with pytest.raises(ValueError, match="diff"):
        _bundle(diff={"when": datetime(2026, 1, 1)})


def test_verify_valid_bundle_with_and_without_material():
    bundle = _bundle()
    assert verify_bundle(bundle) == []
    assert verify_bundle(bundle, snapshot=SNAPSHOT) == []
    assert verify_bundle(bundle, diff=DIFF) == []
    assert verify_bundle(bundle, snapshot=SNAPSHOT, diff=DIFF) == []


def test_verify_accepts_json_text_and_bytes():
    text = dump_bundle(_bundle())
    assert verify_bundle(text, snapshot=SNAPSHOT, diff=DIFF) == []
    assert verify_bundle(text.encode("utf-8"), snapshot=SNAPSHOT, diff=DIFF) == []


def test_verify_detects_tampered_field():
    bundle = {**_bundle(), "source_url": "https://records.example.gov/other.pdf"}
    assert verify_bundle(bundle) == ["bundle_digest: does not match bundle contents"]


def test_verify_detects_snapshot_mismatch():
    problems = verify_bundle(_bundle(), snapshot=SNAPSHOT + b"!")
    assert problems == [
        "snapshot_sha256: does not match the supplied snapshot",
        "snapshot_size_bytes: does not match the supplied snapshot",
    ]


def test_verify_detects_same_length_snapshot_mismatch():
    altered = SNAPSHOT.replace(b"114", b"115")
    assert verify_bundle(_bundle(), snapshot=altered) == [
        "snapshot_sha256: does not match the supplied snapshot"
    ]


def test_verify_detects_diff_mismatch():
    assert verify_bundle(_bundle(), diff={"added": [], "removed": []}) == [
        "diff_digest: does not match the supplied diff"
    ]


def test_verify_none_diff_is_checked():
    bundle = _bundle(diff=None)
    assert verify_bundle(bundle, diff=None) == []
    assert verify_bundle(_bundle(), diff=None) == ["diff_digest: does not match the supplied diff"]


def test_verify_reports_bad_supplied_material():
    problems = verify_bundle(_bundle(), snapshot="text", diff={"x": float("nan")})
    assert problems[0] == "snapshot: must be bytes"
    assert problems[1].startswith("diff: not canonical-JSON serialisable")


def test_verify_missing_and_unexpected_fields():
    bundle = _bundle()
    del bundle["diff_digest"]
    bundle["note"] = "extra"
    assert verify_bundle(bundle) == ["diff_digest: missing", "note: unexpected field"]


def test_verify_field_shape_problems():
    bundle = _rehash(
        {
            **_bundle(),
            "bundle_version": "sunlight.verify-bundle/9",
            "source_url": "ftp://records.example.gov/a.pdf",
            "retrieved_at_utc": "2026-04-12T09:30:00+00:00",
            "snapshot_sha256": "ABC",
            "snapshot_size_bytes": True,
        }
    )
    assert verify_bundle(bundle) == [
        "bundle_version: unsupported 'sunlight.verify-bundle/9'",
        "source_url: must be an absolute http(s) URL",
        "retrieved_at_utc: not in normalised UTC form",
        "snapshot_sha256: must be 64 lowercase hex characters",
        "snapshot_size_bytes: must be a non-negative integer",
    ]


@pytest.mark.parametrize("size", [-1, 1.5, "10"])
def test_verify_rejects_bad_sizes(size):
    bundle = _rehash({**_bundle(), "snapshot_size_bytes": size})
    assert verify_bundle(bundle) == ["snapshot_size_bytes: must be a non-negative integer"]


def test_verify_reports_unparseable_timestamp():
    bundle = _rehash({**_bundle(), "retrieved_at_utc": "not-a-time"})
    assert verify_bundle(bundle) == [
        "retrieved_at_utc: not an ISO 8601 timestamp: 'not-a-time'"
    ]


@pytest.mark.parametrize(
    "raw, message",
    [
        ("{not json", "bundle: invalid JSON"),
        (b"\xff\xfe", "bundle: not valid UTF-8"),
        ("[1, 2]", "bundle: must be a mapping"),
        (42, "bundle: must be a mapping"),
        ('{"a": 1, "a": 2}', "duplicate key 'a'"),
    ],
)
def test_verify_rejects_malformed_input(raw, message):
    problems = verify_bundle(raw)
    assert len(problems) == 1
    assert message in problems[0]


def test_verify_does_not_mutate_bundle():
    bundle = _bundle()
    snapshot = dict(bundle)
    verify_bundle(bundle, snapshot=SNAPSHOT, diff=DIFF)
    assert bundle == snapshot
