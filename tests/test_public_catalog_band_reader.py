"""Deterministic tests for the public catalog band reader."""

import copy
from datetime import datetime, timezone

import pytest

from subnet_contracts.public_catalog_band_reader import (
    coarse_band,
    format_band,
    is_stale,
    parse_timestamp,
    read_catalog,
)

NOW = "2026-02-01T00:00:00Z"


def entry(size="small", low="12", high="23", updated="2026-01-20T00:00:00Z", **kw):
    d = {"size_class": size, "low": low, "high": high, "updated_at": updated}
    d.update(kw)
    return d


def test_parse_timestamp_variants():
    assert parse_timestamp("2026-01-01T00:00:00Z") == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert parse_timestamp("2026-01-01T02:00:00+02:00") == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert parse_timestamp("2026-01-01") == datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("bad", ["", "nope", None, 5])
def test_parse_timestamp_invalid(bad):
    with pytest.raises(ValueError):
        parse_timestamp(bad)


def test_is_stale_boundary():
    assert not is_stale("2026-01-02T00:00:00Z", NOW, 30)
    assert is_stale("2026-01-01T23:59:59Z", NOW, 30)


def test_is_stale_bad_max_age():
    for bad in (-1, True, 1.5):
        with pytest.raises(ValueError):
            is_stale(NOW, NOW, bad)


def test_coarse_band_rounds_outward():
    assert coarse_band("12", "23") == (10, 25)
    assert coarse_band(10, 25) == (10, 25)
    assert coarse_band("0", "0.5") == (0, 5)
    assert coarse_band(12, 23, step=10) == (10, 30)


def test_coarse_band_errors():
    with pytest.raises(ValueError):
        coarse_band(10, 5)
    with pytest.raises(ValueError):
        coarse_band(-1, 5)
    with pytest.raises(ValueError):
        coarse_band("x", 5)
    with pytest.raises(ValueError):
        coarse_band("NaN", 5)
    with pytest.raises(TypeError):
        coarse_band(1.5, 5)
    with pytest.raises(ValueError):
        coarse_band(1, 5, step=0)


def test_format_band():
    assert format_band(entry()) == "small: USD 10-25"
    assert format_band(entry(currency="eur")) == "small: EUR 10-25"


def test_format_band_errors():
    with pytest.raises(ValueError):
        format_band(entry(size=""))
    with pytest.raises(ValueError):
        format_band(entry(currency=" "))
    with pytest.raises(TypeError):
        format_band("x")


def test_read_catalog_sorted_and_flagged():
    rows = read_catalog(
        [
            entry("large", updated="2025-10-01T00:00:00Z"),
            entry("small"),
            entry("custom"),
            entry("medium"),
        ],
        NOW,
    )
    assert [r["size_class"] for r in rows] == ["small", "medium", "large", "custom"]
    assert [r["stale"] for r in rows] == [False, False, True, False]
    assert rows[0]["band"] == "small: USD 10-25"
    assert rows[0]["updated_at"] == "2026-01-20T00:00:00+00:00"


def test_read_catalog_does_not_mutate_and_is_deterministic():
    data = [entry("large"), entry("small")]
    before = copy.deepcopy(data)
    assert read_catalog(data, NOW) == read_catalog(data, NOW)
    assert data == before


def test_read_catalog_missing_timestamp_and_bad_input():
    with pytest.raises(ValueError):
        read_catalog([{"size_class": "small", "low": 1, "high": 2}], NOW)
    with pytest.raises(TypeError):
        read_catalog("abc", NOW)
    assert read_catalog([], NOW) == []


def test_custom_max_age():
    rows = read_catalog([entry()], NOW, max_age_days=5)
    assert rows[0]["stale"] is True
