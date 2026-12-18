"""Deterministic tests for longitudinal URL permanence measurement."""

import copy
import hashlib
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.url_permanence_check import evaluate_url_permanence

URL = "https://city.example.gov/documents/agenda-2026-03-10.pdf"
OTHER = "https://city.example.gov/documents/minutes-2026-02-24.pdf"
MOVED = "https://city.example.gov/archive/agenda-2026-03-10.pdf"
DIGEST_A = hashlib.sha256(b"agenda v1").hexdigest()
DIGEST_B = hashlib.sha256(b"agenda v2").hexdigest()


def capture(day, status=200, url=URL, **extra):
    record = {"url": url, "captured_at": f"2026-03-{day:02d}T12:00:00Z", "status": status}
    record.update(extra)
    return record


def only_url(captures):
    report = evaluate_url_permanence(captures)
    assert report["url_count"] == 1
    return report["urls"][0]


# --- per-URL classification ----------------------------------------------


def test_stable_url_full_report():
    report = evaluate_url_permanence([
        capture(1, sha256=DIGEST_A),
        capture(8, sha256=DIGEST_A),
        capture(15, sha256=DIGEST_A),
    ])
    assert report == {
        "url_count": 1,
        "capture_count": 3,
        "window_start": "2026-03-01T12:00:00Z",
        "window_end": "2026-03-15T12:00:00Z",
        "status_counts": {
            "stable": 1,
            "content_changed": 0,
            "redirected": 0,
            "intermittent": 0,
            "rotted": 0,
            "never_available": 0,
        },
        "url_stability_rate": 1.0,
        "link_rot_rate": 0.0,
        "urls": [
            {
                "url": URL,
                "status": "stable",
                "capture_count": 3,
                "reachable_count": 3,
                "reachability_rate": 1.0,
                "redirected_count": 0,
                "broken_count": 0,
                "content_changes": 0,
                "first_captured_at": "2026-03-01T12:00:00Z",
                "last_captured_at": "2026-03-15T12:00:00Z",
                "latest_http_status": 200,
                "latest_final_url": URL,
            }
        ],
    }


def test_stable_without_digests():
    assert only_url([capture(1), capture(2)])["status"] == "stable"


def test_final_url_equal_to_url_is_not_a_redirect():
    result = only_url([capture(1, final_url=URL), capture(2, final_url=URL)])
    assert result["status"] == "stable"
    assert result["redirected_count"] == 0


def test_content_changed_counts_each_digest_change():
    result = only_url([
        capture(1, sha256=DIGEST_A),
        capture(2, sha256=DIGEST_B),
        capture(3, sha256=DIGEST_B),
        capture(4, sha256=DIGEST_A),
    ])
    assert result["status"] == "content_changed"
    assert result["content_changes"] == 2


def test_missing_digest_is_skipped_when_comparing():
    result = only_url([capture(1, sha256=DIGEST_A), capture(2), capture(3, sha256=DIGEST_A)])
    assert result["status"] == "stable"
    assert result["content_changes"] == 0


def test_digest_is_case_insensitive():
    result = only_url([capture(1, sha256=DIGEST_A), capture(2, sha256=DIGEST_A.upper())])
    assert result["content_changes"] == 0


def test_redirect_via_final_url():
    result = only_url([capture(1), capture(2, final_url=MOVED)])
    assert result["status"] == "redirected"
    assert result["redirected_count"] == 1
    assert result["reachable_count"] == 2
    assert result["latest_final_url"] == MOVED


def test_unfollowed_3xx_counts_as_redirect():
    result = only_url([capture(1), capture(2, status=301)])
    assert result["status"] == "redirected"
    assert result["latest_http_status"] == 301


def test_earlier_redirect_then_original_is_stable():
    assert only_url([capture(1, final_url=MOVED), capture(2)])["status"] == "stable"


def test_rotted_after_being_available():
    result = only_url([capture(1), capture(2), capture(3, status=404)])
    assert result["status"] == "rotted"
    assert result["broken_count"] == 1
    assert result["reachability_rate"] == pytest.approx(0.666667)


def test_network_failure_counts_as_broken():
    result = only_url([capture(1), capture(2, status=None)])
    assert result["status"] == "rotted"
    assert result["latest_http_status"] is None


@pytest.mark.parametrize("status", [100, 403, 410, 500, 503])
def test_non_success_statuses_are_broken(status):
    assert only_url([capture(1), capture(2, status=status)])["status"] == "rotted"


def test_digest_on_broken_capture_is_ignored():
    result = only_url([capture(1, sha256=DIGEST_A), capture(2, status=500, sha256=DIGEST_B), capture(3, sha256=DIGEST_A)])
    assert result["content_changes"] == 0


def test_intermittent_when_recovered():
    result = only_url([capture(1), capture(2, status=503), capture(3)])
    assert result["status"] == "intermittent"


def test_never_available():
    result = only_url([capture(1, status=404), capture(2, status=None)])
    assert result["status"] == "never_available"
    assert result["reachability_rate"] == 0.0


def test_single_capture():
    result = only_url([capture(5)])
    assert result["status"] == "stable"
    assert result["first_captured_at"] == result["last_captured_at"]


# --- aggregation ---------------------------------------------------------


def test_rates_across_urls():
    third = "https://city.example.gov/documents/budget-2026.pdf"
    fourth = "https://city.example.gov/documents/ordinance-12.pdf"
    report = evaluate_url_permanence([
        capture(1),
        capture(2),
        capture(1, url=OTHER),
        capture(2, url=OTHER, status=404),
        capture(1, url=third, status=410),
        capture(1, url=fourth, sha256=DIGEST_A),
        capture(2, url=fourth, sha256=DIGEST_B),
    ])
    assert report["url_count"] == 4
    assert report["capture_count"] == 7
    assert report["status_counts"]["stable"] == 1
    assert report["status_counts"]["rotted"] == 1
    assert report["status_counts"]["never_available"] == 1
    assert report["status_counts"]["content_changed"] == 1
    assert report["url_stability_rate"] == 0.25
    assert report["link_rot_rate"] == 0.5


def test_rates_are_rounded_to_six_decimals():
    report = evaluate_url_permanence([
        capture(1),
        capture(1, url=OTHER),
        capture(1, url=MOVED, status=404),
    ])
    assert report["url_stability_rate"] == 0.666667
    assert report["link_rot_rate"] == 0.333333


def test_urls_sorted_and_captures_ordered_by_time():
    report = evaluate_url_permanence([
        capture(3, status=404),
        capture(1, url=OTHER),
        capture(1),
    ])
    assert [result["url"] for result in report["urls"]] == sorted([URL, OTHER])
    by_url = {result["url"]: result for result in report["urls"]}
    assert by_url[URL]["status"] == "rotted"
    assert by_url[URL]["first_captured_at"] == "2026-03-01T12:00:00Z"


def test_input_order_does_not_change_result():
    captures = [capture(1, sha256=DIGEST_A), capture(2, status=500), capture(3, sha256=DIGEST_B), capture(1, url=OTHER)]
    assert evaluate_url_permanence(captures) == evaluate_url_permanence(list(reversed(captures)))


def test_empty_log():
    report = evaluate_url_permanence([])
    assert report["url_count"] == 0
    assert report["capture_count"] == 0
    assert report["window_start"] is None
    assert report["window_end"] is None
    assert report["url_stability_rate"] is None
    assert report["link_rot_rate"] is None
    assert report["urls"] == []
    assert set(report["status_counts"].values()) == {0}


def test_accepts_generator_and_does_not_mutate_input():
    captures = [capture(1, sha256=DIGEST_A.upper()), capture(2)]
    snapshot = copy.deepcopy(captures)
    report = evaluate_url_permanence(record for record in captures)
    assert report["url_count"] == 1
    assert captures == snapshot


# --- timestamps ----------------------------------------------------------


def test_datetime_and_offsets_normalized_to_utc():
    report = evaluate_url_permanence([
        {"url": URL, "captured_at": datetime(2026, 3, 1, 12, tzinfo=timezone.utc), "status": 200},
        {"url": URL, "captured_at": "2026-03-01T09:00:00-05:00", "status": 404},
    ])
    result = report["urls"][0]
    assert result["status"] == "rotted"
    assert result["last_captured_at"] == "2026-03-01T14:00:00Z"
    assert report["window_start"] == "2026-03-01T12:00:00Z"


def test_microsecond_ordering():
    base = datetime(2026, 3, 1, tzinfo=timezone.utc)
    result = only_url([
        {"url": URL, "captured_at": base + timedelta(microseconds=1), "status": 404},
        {"url": URL, "captured_at": base, "status": 200},
    ])
    assert result["status"] == "rotted"


def test_duplicate_timestamp_for_same_url_rejected():
    with pytest.raises(ValueError, match="duplicate capture"):
        evaluate_url_permanence([capture(1), {"url": URL, "captured_at": "2026-03-01T07:00:00-05:00", "status": 404}])


def test_same_timestamp_for_different_urls_allowed():
    assert evaluate_url_permanence([capture(1), capture(1, url=OTHER)])["url_count"] == 2


@pytest.mark.parametrize("value", ["2026-03-01T12:00:00", datetime(2026, 3, 1, 12)])
def test_naive_timestamp_rejected(value):
    with pytest.raises(ValueError, match="timezone"):
        evaluate_url_permanence([{"url": URL, "captured_at": value, "status": 200}])


def test_invalid_timestamp_rejected():
    with pytest.raises(ValueError, match="ISO-8601"):
        evaluate_url_permanence([{"url": URL, "captured_at": "yesterday", "status": 200}])
    with pytest.raises(TypeError, match="captured_at"):
        evaluate_url_permanence([{"url": URL, "captured_at": 1_700_000_000, "status": 200}])


# --- validation ----------------------------------------------------------


@pytest.mark.parametrize("captures", [{"url": URL}, "captures", b"captures"])
def test_non_iterable_of_mappings_rejected(captures):
    with pytest.raises(TypeError, match="iterable of mappings"):
        evaluate_url_permanence(captures)


def test_non_mapping_capture_rejected():
    with pytest.raises(TypeError, match="capture 0 must be a mapping"):
        evaluate_url_permanence([(URL, "2026-03-01T12:00:00Z", 200)])


@pytest.mark.parametrize("key", ["url", "captured_at", "status"])
def test_missing_required_key_rejected(key):
    record = capture(1)
    del record[key]
    with pytest.raises(ValueError, match=f"missing '{key}'"):
        evaluate_url_permanence([record])


@pytest.mark.parametrize("url", ["", "   ", None, 42])
def test_invalid_url_rejected(url):
    with pytest.raises(ValueError, match="url"):
        evaluate_url_permanence([capture(1, url=url)])


def test_invalid_final_url_rejected():
    with pytest.raises(ValueError, match="final_url"):
        evaluate_url_permanence([capture(1, final_url="")])


@pytest.mark.parametrize("status", [True, "200", 200.0])
def test_status_type_rejected(status):
    with pytest.raises(TypeError, match="status"):
        evaluate_url_permanence([capture(1, status=status)])


@pytest.mark.parametrize("status", [0, 99, 600])
def test_status_range_rejected(status):
    with pytest.raises(ValueError, match="between 100 and 599"):
        evaluate_url_permanence([capture(1, status=status)])


@pytest.mark.parametrize("digest", ["abc", "g" * 64, DIGEST_A + "0"])
def test_malformed_digest_rejected(digest):
    with pytest.raises(ValueError, match="SHA-256"):
        evaluate_url_permanence([capture(1, sha256=digest)])


def test_non_string_digest_rejected():
    with pytest.raises(TypeError, match="sha256"):
        evaluate_url_permanence([capture(1, sha256=b"\x00" * 32)])
