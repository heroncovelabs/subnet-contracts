import hashlib
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts import SourceSnapshot, diff_snapshots
from subnet_contracts.rss_feed import render_governance_rss

PUB_DATE = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
CHANNEL = {
    "channel_title": "Subnet governance",
    "channel_link": "https://example.org/governance",
    "description": "Public governance changes",
    "pub_date_utc": PUB_DATE,
}


def _snapshot(items, *, retrieved_at, url="https://example.org/proposals"):
    return SourceSnapshot(
        source_url=url,
        retrieved_at=retrieved_at,
        record_id="proposals",
        body_sha256="a" * 64,
        items=items,
    )


def _diff(before, after, *, retrieved_at="2026-01-01T12:00:00Z", **kwargs):
    return diff_snapshots(
        _snapshot(before, retrieved_at="2025-12-31T12:00:00Z"),
        _snapshot(after, retrieved_at=retrieved_at, **kwargs),
    )


def _change(**overrides):
    change = {
        "kind": "modified",
        "record_id": "p-1",
        "field": "status",
        "before": "open",
        "after": "closed",
        "source_url": "https://example.org/proposals",
        "observed_at": "2026-01-01T12:00:00Z",
    }
    change.update(overrides)
    return change


def _render(diffs, **overrides):
    return render_governance_rss(diffs, **{**CHANNEL, **overrides})


def _items(xml):
    return ET.fromstring(xml).find("channel").findall("item")


def test_channel_metadata_is_well_formed_rss_2():
    root = ET.fromstring(_render([]))
    assert root.tag == "rss"
    assert root.get("version") == "2.0"
    channel = root.find("channel")
    assert channel.findtext("title") == "Subnet governance"
    assert channel.findtext("link") == "https://example.org/governance"
    assert channel.findtext("description") == "Public governance changes"
    assert channel.findtext("pubDate") == "Fri, 02 Jan 2026 03:04:05 GMT"
    assert channel.findall("item") == []


def test_changes_become_items_with_evidence_links_and_guids():
    diff = _diff(
        {"p-1": {"status": "open"}},
        {"p-1": {"status": "closed"}, "p-2": {"status": "open"}},
    )
    items = _items(_render([diff]))
    assert [item.findtext("title") for item in items] == [
        "modified: p-1 [status]",
        "added: p-2",
    ]
    for item, change in zip(items, diff["changes"]):
        assert item.findtext("link") == "https://example.org/proposals"
        assert item.findtext("category") == change["kind"]
        assert item.findtext("pubDate") == "Thu, 01 Jan 2026 12:00:00 GMT"
        assert json.loads(item.findtext("description")) == change
        guid = item.find("guid")
        assert guid.get("isPermaLink") == "false"
        canonical = json.dumps(change, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        assert guid.text == f"urn:subnet-contracts:governance:rss:{digest}"


def test_output_is_deterministic_and_independent_of_input_order():
    first = _diff({"p-1": {"a": 1}}, {"p-1": {"a": 2}})
    second = _diff(
        {"p-2": {"b": 1}}, {"p-2": {"b": 2}}, retrieved_at="2026-01-03T00:00:00Z"
    )
    rendered = _render([first, second])
    assert rendered == _render([first, second])
    assert rendered == _render([second, first])
    assert rendered.startswith('<?xml version="1.0" encoding="utf-8"?>')


def test_items_are_ordered_by_observation_time():
    later = {"changes": [_change(record_id="late", observed_at="2026-03-01T00:00:00Z")]}
    earlier = {"changes": [_change(record_id="early", observed_at="2026-02-01T00:00:00+02:00")]}
    titles = [item.findtext("title") for item in _items(_render([later, earlier]))]
    assert titles == ["modified: early [status]", "modified: late [status]"]


def test_guid_changes_with_content_and_duplicates_are_collapsed():
    change = _change()
    items = _items(_render([{"changes": [change]}, {"changes": [dict(change)]}]))
    assert len(items) == 1

    other = _items(_render([{"changes": [_change(after="vetoed")]}]))
    assert other[0].findtext("guid") != items[0].findtext("guid")


def test_special_characters_are_escaped():
    hostile = "<script>alert('x')</script> & \"quotes\" ]]>"
    change = _change(record_id=hostile, field="<b>", after=hostile)
    xml = _render(
        [{"changes": [change]}],
        channel_title=hostile,
        description=hostile,
    )
    assert "<script>" not in xml
    channel = ET.fromstring(xml).find("channel")
    assert channel.findtext("title") == hostile
    assert channel.findtext("description") == hostile
    item = channel.find("item")
    assert item.findtext("title") == f"modified: {hostile} [<b>]"
    assert json.loads(item.findtext("description"))["after"] == hostile


def test_xml_illegal_characters_are_replaced():
    control = "bad" + chr(0) + chr(0x1B) + "title" + chr(0xFFFE)
    change = _change(record_id=control)
    xml = _render([{"changes": [change]}], channel_title=control)
    channel = ET.fromstring(xml).find("channel")
    replaced = "bad" + chr(0xFFFD) * 2 + "title" + chr(0xFFFD)
    assert channel.findtext("title") == replaced
    assert channel.find("item").findtext("title") == f"modified: {replaced} [status]"


def test_non_ascii_text_is_preserved():
    name = "Gouvernance " + chr(0xE9) + chr(0x1F680)
    channel = ET.fromstring(_render([], channel_title=name)).find("channel")
    assert channel.findtext("title") == name


def test_unsafe_evidence_urls_are_not_linked():
    change = _change(source_url="javascript:alert(1)")
    item = _items(_render([{"changes": [change]}]))[0]
    assert item.find("link") is None
    assert json.loads(item.findtext("description"))["source_url"] == (
        "[unsafe URL omitted]"
    )


def test_evidence_link_drops_credentials_query_and_fragment():
    change = _change(source_url="https://user:hunter2@example.org/p?id=1#frag")
    item = _items(_render([{"changes": [change]}]))[0]
    assert item.findtext("link") == "https://example.org/p"
    assert "hunter2" not in _render([{"changes": [change]}])


def test_unparseable_observed_at_omits_item_pub_date_and_sorts_last():
    changes = [
        _change(record_id="unknown", observed_at="not a date"),
        _change(record_id="known"),
    ]
    items = _items(_render([{"changes": changes}]))
    assert [item.findtext("title") for item in items] == [
        "modified: known [status]",
        "modified: unknown [status]",
    ]
    assert items[1].find("pubDate") is None


def test_whole_record_change_title_has_no_field():
    change = _change(kind="removed", field="", before={"x": 1}, after=None)
    item = _items(_render([{"changes": [change]}]))[0]
    assert item.findtext("title") == "removed: p-1"
    assert item.findtext("category") == "removed"


def test_pub_date_is_normalized_to_utc():
    offset = timezone(timedelta(hours=5))
    aware = datetime(2026, 1, 2, 8, 4, 5, tzinfo=offset)
    naive = datetime(2026, 1, 2, 3, 4, 5)
    expected = "Fri, 02 Jan 2026 03:04:05 GMT"
    for value in (aware, naive):
        channel = ET.fromstring(_render([], pub_date_utc=value)).find("channel")
        assert channel.findtext("pubDate") == expected


def test_input_is_not_mutated():
    diff = {"incomplete_fetch": False, "changes": [_change()]}
    snapshot = json.dumps(diff, sort_keys=True)
    _render([diff])
    assert json.dumps(diff, sort_keys=True) == snapshot


@pytest.mark.parametrize("diffs", ["not a list", b"bytes", {"changes": []}, None])
def test_rejects_non_sequence_diffs(diffs):
    with pytest.raises(TypeError):
        _render(diffs)


@pytest.mark.parametrize(
    "diff",
    [
        "nope",
        {"changes": "nope"},
        {"changes": [{"kind": "modified"}]},
        {"changes": [_change(kind="exploded")]},
        {"changes": [_change(record_id="")]},
        {"changes": [], "incomplete_fetch": 1},
    ],
)
def test_rejects_malformed_diffs(diff):
    with pytest.raises(ValueError):
        _render([diff])


@pytest.mark.parametrize(
    "overrides",
    [
        {"channel_title": ""},
        {"channel_title": None},
        {"description": "   "},
        {"channel_link": ""},
        {"channel_link": "ftp://example.org/feed"},
        {"channel_link": "javascript:alert(1)"},
    ],
)
def test_rejects_invalid_channel_metadata(overrides):
    with pytest.raises(ValueError):
        _render([], **overrides)


@pytest.mark.parametrize("value", ["2026-01-02T03:04:05Z", 0, None])
def test_rejects_non_datetime_pub_date(value):
    with pytest.raises(TypeError):
        _render([], pub_date_utc=value)
