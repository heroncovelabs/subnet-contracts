import pytest

from subnet_contracts.webhook_event_dedup_cache import (
    MAX_EVENT_ID_LENGTH,
    WebhookEventDedupCache,
)

TS = 1_767_225_600


def _cache(ttl_s=60, max_entries=4):
    return WebhookEventDedupCache(ttl_s=ttl_s, max_entries=max_entries)


def test_first_delivery_is_processed_and_retry_is_skipped():
    cache = _cache()
    assert cache.record("evt_public_repo_1", now_s=TS) is True
    assert cache.record("evt_public_repo_1", now_s=TS + 1) is False
    assert cache.record("evt_public_repo_1", now_s=TS + 59) is False
    assert len(cache) == 1


def test_distinct_ids_are_each_processed_once():
    cache = _cache()
    deliveries = ["evt_a", "evt_b", "evt_a", "evt_c", "evt_b", "evt_a"]
    processed = [event_id for event_id in deliveries if cache.record(event_id, now_s=TS)]
    assert processed == ["evt_a", "evt_b", "evt_c"]


def test_id_expires_after_ttl_and_is_processed_again():
    cache = _cache(ttl_s=60)
    assert cache.record("evt_private_repo", now_s=TS) is True
    assert cache.seen("evt_private_repo", now_s=TS + 59) is True
    assert cache.seen("evt_private_repo", now_s=TS + 60) is False
    assert len(cache) == 0
    assert cache.record("evt_private_repo", now_s=TS + 60) is True


def test_duplicate_does_not_extend_retention_window():
    cache = _cache(ttl_s=10)
    cache.record("evt_a", now_s=TS)
    assert cache.record("evt_a", now_s=TS + 9) is False
    assert cache.record("evt_a", now_s=TS + 10) is True


def test_seen_does_not_record():
    cache = _cache()
    assert cache.seen("evt_a", now_s=TS) is False
    assert len(cache) == 0
    assert cache.record("evt_a", now_s=TS) is True


def test_full_store_evicts_oldest_id():
    cache = _cache(ttl_s=100, max_entries=2)
    cache.record("evt_a", now_s=TS)
    cache.record("evt_b", now_s=TS + 1)
    cache.record("evt_c", now_s=TS + 2)
    assert len(cache) == 2
    assert cache.seen("evt_a", now_s=TS + 2) is False
    assert cache.seen("evt_b", now_s=TS + 2) is True
    assert cache.seen("evt_c", now_s=TS + 2) is True


def test_expired_ids_are_purged_before_evicting_live_ones():
    cache = _cache(ttl_s=10, max_entries=2)
    cache.record("evt_a", now_s=TS)
    cache.record("evt_b", now_s=TS + 5)
    assert cache.record("evt_c", now_s=TS + 10) is True
    assert cache.seen("evt_b", now_s=TS + 10) is True
    assert len(cache) == 2


def test_purge_expired_reports_count():
    cache = _cache(ttl_s=10)
    cache.record("evt_a", now_s=TS)
    cache.record("evt_b", now_s=TS + 3)
    cache.record("evt_c", now_s=TS + 8)
    assert cache.purge_expired(now_s=TS + 13) == 2
    assert len(cache) == 1
    assert cache.purge_expired(now_s=TS + 13) == 0


def test_release_allows_retry_after_failed_processing():
    cache = _cache()
    assert cache.record("evt_graded", now_s=TS) is True
    assert cache.release("evt_graded") is True
    assert cache.release("evt_graded") is False
    assert cache.record("evt_graded", now_s=TS + 1) is True


def test_same_timestamp_is_allowed():
    cache = _cache()
    cache.record("evt_a", now_s=TS)
    assert cache.record("evt_b", now_s=TS) is True


def test_time_moving_backwards_is_rejected():
    cache = _cache()
    cache.record("evt_a", now_s=TS)
    with pytest.raises(ValueError):
        cache.record("evt_b", now_s=TS - 1)
    with pytest.raises(ValueError):
        cache.seen("evt_a", now_s=TS - 1)
    with pytest.raises(ValueError):
        cache.purge_expired(now_s=TS - 1)


def test_properties_expose_limits():
    cache = _cache(ttl_s=30, max_entries=7)
    assert cache.ttl_s == 30
    assert cache.max_entries == 7


@pytest.mark.parametrize(
    "kwargs",
    [
        {"ttl_s": 0, "max_entries": 1},
        {"ttl_s": 1, "max_entries": 0},
        {"ttl_s": -5, "max_entries": 1},
    ],
)
def test_non_positive_limits_are_rejected(kwargs):
    with pytest.raises(ValueError):
        WebhookEventDedupCache(**kwargs)


@pytest.mark.parametrize("bad", [True, 1.5, "60", None])
def test_non_int_limits_are_rejected(bad):
    with pytest.raises(TypeError):
        WebhookEventDedupCache(ttl_s=bad, max_entries=1)
    with pytest.raises(TypeError):
        WebhookEventDedupCache(ttl_s=1, max_entries=bad)


@pytest.mark.parametrize("bad", [True, 1.0, "1", None])
def test_non_int_now_is_rejected(bad):
    cache = _cache()
    with pytest.raises(TypeError):
        cache.record("evt_a", now_s=bad)


def test_negative_now_is_rejected():
    with pytest.raises(ValueError):
        _cache().record("evt_a", now_s=-1)


@pytest.mark.parametrize("bad", [None, 42, b"evt_a"])
def test_non_str_event_id_is_rejected(bad):
    cache = _cache()
    with pytest.raises(TypeError):
        cache.record(bad, now_s=TS)
    with pytest.raises(TypeError):
        cache.release(bad)


@pytest.mark.parametrize("bad", ["", "   ", "x" * (MAX_EVENT_ID_LENGTH + 1)])
def test_invalid_event_id_is_rejected(bad):
    cache = _cache()
    with pytest.raises(ValueError):
        cache.record(bad, now_s=TS)
    with pytest.raises(ValueError):
        cache.seen(bad, now_s=TS)


def test_max_length_event_id_is_accepted():
    assert _cache().record("x" * MAX_EVENT_ID_LENGTH, now_s=TS) is True


def test_invalid_input_does_not_mutate_state():
    cache = _cache()
    cache.record("evt_a", now_s=TS)
    with pytest.raises(ValueError):
        cache.record("", now_s=TS + 100)
    assert cache.seen("evt_a", now_s=TS) is True
