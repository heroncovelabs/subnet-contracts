import json
import re
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.civic_feed_builder import (
    PUSH_PAYLOAD_MAX_BYTES,
    build_push_notifications,
    render_civic_atom,
    render_civic_html,
    render_civic_rss,
)

ATOM = "{http://www.w3.org/2005/Atom}"
FEED = {"feed_title": "Civic changes", "feed_link": "https://example.org/feed"}
CHANNEL = {
    "channel_title": "Civic changes",
    "channel_link": "https://example.org/civic",
    "description": "Verified changes to public records",
}


def _event(**overrides):
    event = {
        "jurisdiction": "Springfield",
        "body": "City Council",
        "record_type": "budget",
        "record_id": "FY2027",
        "change_kind": "modified",
        "field": "total_usd",
        "before": 1000,
        "after": 1250,
        "observed_at": "2026-03-01T12:00:00Z",
        "source_url": "https://example.org/records/fy2027",
        "verification": {"status": "verified", "content_sha256": "a" * 64},
    }
    event.update(overrides)
    return event


def _events():
    return [
        _event(),
        _event(
            record_type="ordinance",
            record_id="ORD-14",
            change_kind="added",
            field="",
            before=None,
            after="Text of the ordinance",
            observed_at="2026-02-01T08:30:00+02:00",
        ),
        _event(
            jurisdiction="Shelbyville",
            record_type="minutes",
            record_id="M-7",
            field="body_text",
            before="short",
            after="much longer text",
            observed_at="2026-03-02T00:00:00Z",
        ),
    ]


# HTML


def test_html_is_self_contained_and_responsive():
    page = render_civic_html(_events(), title="Civic digest")
    assert page.startswith("<!DOCTYPE html>")
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in page
    assert "@media" in page
    assert "<script" not in page.lower()
    assert "<link" not in page.lower()
    assert "src=" not in page
    assert "@import" not in page
    assert "default-src &#x27;none&#x27;" in page
    assert "3 verified events; 0 unverified events excluded." in page


def test_html_escapes_untrusted_text():
    hostile = '<script>alert("x")</script>'
    page = render_civic_html(
        [_event(jurisdiction=hostile, record_id='a"b&c', field="<f>")],
        title="<b>digest</b>",
    )
    assert "<script>" not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in page
    assert "a&quot;b&amp;c" in page
    assert "&lt;b&gt;digest&lt;/b&gt;" in page
    assert "&lt;f&gt;" in page


def test_html_events_ordered_and_measured():
    page = render_civic_html(_events(), title="Digest")
    assert page.index("ORD-14") < page.index("FY2027") < page.index("M-7")
    assert "1000 → 1250 (change +250)" in page
    assert "absent → 21 characters" in page
    assert "5 characters → 16 characters (change +11 characters)" in page
    assert '<time datetime="2026-02-01T06:30:00Z">' in page


def test_html_never_reproduces_free_text_values():
    page = render_civic_html(
        [_event(before="Statement by a council member", after="Revised statement")],
        title="Digest",
    )
    assert "council member" not in page
    assert "Revised statement" not in page
    assert "29 characters → 17 characters (change -12 characters)" in page


def test_html_summary_counts():
    page = render_civic_html(_events(), title="Digest")
    assert "<tr><td>added</td><td>1</td></tr>" in page
    assert "<tr><td>modified</td><td>2</td></tr>" in page
    assert "<tr><td>Springfield</td><td>2</td></tr>" in page
    assert "<tr><td>Shelbyville</td><td>1</td></tr>" in page


def test_html_empty_and_unverified():
    unverified = _event(verification={"status": "pending"})
    missing = {k: v for k, v in _event().items() if k != "verification"}
    page = render_civic_html([unverified, missing], title="Digest")
    assert "0 verified events; 2 unverified events excluded." in page
    assert "No verified events." in page
    assert "FY2027" not in page


def test_html_is_deterministic_and_deduplicates():
    events = _events()
    first = render_civic_html(events + [_event()], title="Digest")
    second = render_civic_html(list(reversed(events)), title="Digest")
    assert first == second
    assert first.count('class="event"') == 3


# Atom


def test_atom_structure():
    root = ET.fromstring(render_civic_atom(_events(), **FEED))
    assert root.tag == f"{ATOM}feed"
    assert root.findtext(f"{ATOM}title") == "Civic changes"
    assert root.findtext(f"{ATOM}id") == "https://example.org/feed"
    assert root.findtext(f"{ATOM}updated") == "2026-03-02T00:00:00Z"
    assert root.findtext(f"{ATOM}author/{ATOM}name") == "Sunlight on Government"
    entries = root.findall(f"{ATOM}entry")
    assert [e.findtext(f"{ATOM}updated") for e in entries] == [
        "2026-03-02T00:00:00Z",
        "2026-03-01T12:00:00Z",
        "2026-02-01T06:30:00Z",
    ]
    for entry in entries:
        assert re.fullmatch(r"urn:sha256:[0-9a-f]{64}", entry.findtext(f"{ATOM}id"))
        assert entry.find(f"{ATOM}link").get("href").startswith("https://")
        assert entry.find(f"{ATOM}summary").get("type") == "text"
    assert entries[1].findtext(f"{ATOM}title") == (
        "Springfield · City Council: budget FY2027 modified [total_usd]"
    )
    assert entries[1].find(f"{ATOM}category").get("term") == "modified"


def test_atom_empty_feed_uses_epoch():
    root = ET.fromstring(render_civic_atom([], **FEED))
    assert root.findtext(f"{ATOM}updated") == "1970-01-01T00:00:00Z"
    assert root.findall(f"{ATOM}entry") == []


def test_atom_escapes_and_replaces_illegal_characters():
    feed = render_civic_atom(
        [_event(record_id="<x>&\x01", source_url='https://example.org/a?b=1&c="2"')],
        **FEED,
    )
    entry = ET.fromstring(feed).find(f"{ATOM}entry")
    assert "<x>&\N{REPLACEMENT CHARACTER}" in entry.findtext(f"{ATOM}title")
    assert entry.find(f"{ATOM}link").get("href") == 'https://example.org/a?b=1&c="2"'


def test_atom_is_deterministic():
    assert render_civic_atom(_events(), **FEED) == render_civic_atom(
        list(reversed(_events())), **FEED
    )


def test_atom_entry_ids_depend_on_content():
    feed = render_civic_atom([_event(), _event(after=1251)], **FEED)
    ids = [e.findtext(f"{ATOM}id") for e in ET.fromstring(feed).findall(f"{ATOM}entry")]
    assert len(set(ids)) == 2


# RSS


def test_rss_structure():
    root = ET.fromstring(render_civic_rss(_events(), **CHANNEL))
    assert root.tag == "rss" and root.get("version") == "2.0"
    channel = root.find("channel")
    assert channel.findtext("link") == "https://example.org/civic"
    assert channel.findtext("lastBuildDate") == "Mon, 02 Mar 2026 00:00:00 GMT"
    items = channel.findall("item")
    assert len(items) == 3
    assert items[2].findtext("pubDate") == "Sun, 01 Feb 2026 06:30:00 GMT"
    assert items[2].findtext("category") == "added"
    assert items[2].find("guid").get("isPermaLink") == "false"
    assert "Verified content SHA-256 " + "a" * 64 in items[0].findtext("description")


def test_rss_empty_channel():
    channel = ET.fromstring(render_civic_rss([], **CHANNEL)).find("channel")
    assert channel.findall("item") == []
    assert channel.findtext("lastBuildDate") == "Thu, 01 Jan 1970 00:00:00 GMT"


def test_rss_guids_match_atom_ids():
    atom = ET.fromstring(render_civic_atom(_events(), **FEED))
    rss = ET.fromstring(render_civic_rss(_events(), **CHANNEL))
    assert [e.findtext(f"{ATOM}id") for e in atom.findall(f"{ATOM}entry")] == [
        i.findtext("guid") for i in rss.find("channel").findall("item")
    ]


# Push notifications


def test_push_payloads():
    payloads = build_push_notifications(_events())
    assert len(payloads) == 3
    first = json.loads(payloads[0])
    assert first["title"] == "Springfield · City Council: ordinance ORD-14 added"
    assert first["body"] == "Value: absent → 21 characters"
    assert first["timestamp"] == 1769927400000
    assert first["lang"] == "en"
    assert first["tag"] == first["data"]["event_id"]
    assert first["data"]["url"] == "https://example.org/records/fy2027"
    assert first["data"]["content_sha256"] == "a" * 64
    for payload in payloads:
        assert payload == json.dumps(
            json.loads(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )


def test_push_clips_long_text():
    payload = json.loads(build_push_notifications([_event(record_id="R" * 500)])[0])
    assert len(payload["title"]) == 100
    assert payload["title"].endswith("…")


def test_push_rejects_oversized_payload():
    url = "https://example.org/" + "a" * PUSH_PAYLOAD_MAX_BYTES
    with pytest.raises(ValueError, match="exceeds"):
        build_push_notifications([_event(source_url=url)])


def test_push_empty_and_unverified():
    assert build_push_notifications([]) == []
    assert build_push_notifications([_event(verification={"status": "rejected"})]) == []


def test_float_measurement():
    payload = json.loads(build_push_notifications([_event(before=0.1, after=0.3)])[0])
    assert payload["body"] == "Value: 0.1 → 0.3 (change +0.2)"


# Validation


@pytest.mark.parametrize(
    "overrides",
    [
        {"jurisdiction": ""},
        {"body": None},
        {"record_id": "   "},
        {"change_kind": "deleted"},
        {"field": 7},
        {"before": True},
        {"after": float("nan")},
        {"after": [1]},
        {"observed_at": "yesterday"},
        {"observed_at": "2026-03-01T12:00:00"},
        {"source_url": "javascript:alert(1)"},
        {"source_url": "https://example.org/a b"},
        {"verification": {"status": "verified", "content_sha256": "A" * 64}},
        {"verification": {"status": "verified"}},
    ],
)
def test_invalid_events_rejected(overrides):
    with pytest.raises(ValueError):
        render_civic_html([_event(**overrides)], title="Digest")


@pytest.mark.parametrize("events", ["text", b"bytes", {"a": 1}, None])
def test_events_must_be_sequence(events):
    with pytest.raises(TypeError):
        build_push_notifications(events)


def test_event_must_be_mapping():
    with pytest.raises(TypeError):
        render_civic_rss([["not", "a", "mapping"]], **CHANNEL)


def test_feed_arguments_validated():
    with pytest.raises(ValueError):
        render_civic_html(_events(), title=" ")
    with pytest.raises(ValueError):
        render_civic_atom(_events(), feed_title="t", feed_link="ftp://example.org")
    with pytest.raises(ValueError):
        render_civic_rss(_events(), **{**CHANNEL, "description": ""})
